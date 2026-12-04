from fastapi import Request, FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from typing import List, Optional

from ai import (
    anthropic_budget_left,
    llm_tier,
    ask_llm,
    teach,
    followup,
    make_quiz,
    make_flashcards,
    exam_plan,
    build_learning_path,
    explain_three_levels,
    diagnose_misconception,
    evaluate_teachback_explanation,
    make_topic_pack,
)
from db import (
    init_db,
    get_progress,
    save_progress,
    adjust_topic_mastery,
    get_sessions,
    add_session,
    delete_session,
    save_learning_path,
    get_learning_paths,
    due_revisions,
    review_revision,
    log_confidence_check,
    log_misconception,
    resolve_misconception,
    clear_student_data,
    get_student_model,
    usage_summary,
)
from config import AI_PROVIDERS, ANTHROPIC_MODEL, ANTHROPIC_MONTHLY_BUDGET_USD, GROQ_MODEL
from documents import extract_text_from_upload
from lesson_builder import build_lesson, build_lesson_stream, make_topic_facts, ndjson
from games import make_games
from studio import (
    ask_my_notes,
    build_study_plan,
    concept_map,
    explain_mistake,
    generate_cbt,
    make_variation,
    notes_study_pack,
)

try:
    from research import gather_topic_research, research_context, public_sources, public_videos
except Exception as _research_err:  # make a broken research module LOUD instead of silently disabling it
    import logging as _logging

    _logging.getLogger("studypilot").error("research.py failed to import, web/video research is OFF: %s", _research_err)
    gather_topic_research = None
    research_context = lambda sources, limit=6000, videos=None: ""
    public_sources = lambda s: s
    public_videos = lambda v: v

import logging

log = logging.getLogger("studypilot")

init_db()



app = FastAPI(title="StudyPilot AI Backend")

# Early-testing mode: only the first TRIAL_MAX_TESTERS people can use the app (see trial.py).
# Registered before CORS so CORS wraps it and the browser can read its "please join first" reply.
from trial import init_trial_tables, router as trial_router, touch as trial_touch, trial_gate  # noqa: E402

init_trial_tables()
app.middleware("http")(trial_gate)
app.include_router(trial_router)

from social import init_social_tables, router as social_router  # noqa: E402  (challenges, class codes, exam-night rescue)

init_social_tables()
app.include_router(social_router)

from lesson_jobs import router as lesson_jobs_router  # noqa: E402  (lessons that survive leaving the app)

app.include_router(lesson_jobs_router)
try:
    from webpush import init_push_tables

    init_push_tables()
except Exception as _exc:  # notifications are a bonus: never stop the app starting
    log.warning("Phone notifications disabled: %s", _exc)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class TopicsRequest(BaseModel):
    notes: str = ""
    subject: str = "General"
    education_level: str = "University / College"


class ExplainRequest(BaseModel):
    topic: str
    notes: str = ""
    level: str = "Very detailed, step-by-step"
    subject: str = "General"
    education_level: str = "University / College"
    teaching_style: str = "Adaptive (Socratic by default)"
    learner_context: str = ""
    student_id: str = "student-default"


class LearnTopicRequest(BaseModel):
    topic: str
    subject: str = "General"
    education_level: str = "University / College"
    level: str = "Very detailed, step-by-step"
    teaching_style: str = "Adaptive (Socratic by default)"
    learner_context: str = ""
    student_id: str = "student-default"
    length: str = "full"  # "full" (~12-20 printed pages) or "standard" (~6-8 pages)
    notes: str = ""
    force: bool = False  # True = ignore the lesson library and write a fresh lesson


class TopicPackRequest(BaseModel):
    topic: str
    subject: str = "General"
    education_level: str = "University / College"
    notes: str = ""


class TopicFactRequest(BaseModel):
    topic: str
    subject: str = "General"
    education_level: str = "University / College"


class ChatMessage(BaseModel):
    role: str
    content: str


class ChatRequest(BaseModel):
    topic: str = ""
    notes: str = ""
    history: List[ChatMessage] = []
    question: str
    subject: str = "General"
    education_level: str = "University / College"
    teaching_style: str = "Adaptive (Socratic by default)"
    learner_context: str = ""
    homework_mode: bool = True
    student_id: str = "student-default"


class QuizRequest(BaseModel):
    topic: str = ""
    notes: str = ""
    count: int = 6
    difficulty: str = "Mixed"
    subject: str = "General"
    education_level: str = "University / College"


class FlashcardsRequest(BaseModel):
    topic: str = ""
    notes: str = ""
    count: int = 10
    subject: str = "General"
    education_level: str = "University / College"


class ExamPlanRequest(BaseModel):
    topic: str = ""
    notes: str = ""
    subject: str = "General"
    education_level: str = "University / College"


class ProgressItem(BaseModel):
    student_id: str
    topic: str
    status: str = "started"
    score: Optional[float] = None
    hints_used: int = 0
    preferred_style: Optional[str] = None


class TimetableItem(BaseModel):
    student_id: str
    title: str
    study_date: str
    start_time: str = "17:00"
    duration_minutes: int = 45
    notes: str = ""


class ConfidenceCheckRequest(BaseModel):
    student_id: str = "student-default"
    topic: str
    confidence: int
    is_correct: bool
    misconception_tag: Optional[str] = None
    misconception_detail: str = ""


class MisconceptionDiagnoseRequest(BaseModel):
    student_id: str = "student-default"
    topic: str
    question: str
    student_answer: str
    expected_answer: str = ""


class TeachBackRequest(BaseModel):
    student_id: str = "student-default"
    topic: str
    explanation: str
    notes: str = ""


class ThreeLevelRequest(BaseModel):
    topic: str
    subject: str = "General"
    education_level: str = "University / College"
    notes: str = ""


class RevisionReviewRequest(BaseModel):
    student_id: str = "student-default"
    topic: str
    score: int


class LearningPathRequest(BaseModel):
    student_id: str = "student-default"
    goal: str
    subject: str = "General"
    education_level: str = "University / College"
    curriculum: str = "Standard"
    diagnostic_context: str = ""


@app.get("/health")
@app.get("/api/health")
def health():
    return {"status": "ok"}


class GamesRequest(BaseModel):
    topic: str
    subject: str = "General"
    education_level: str = "University / College"
    force: bool = False


@app.post("/api/games")
def games_for_topic(req: GamesRequest):
    """Content for the five learning games (Groq by default; cached in the lesson library)."""
    try:
        return make_games(req.topic, req.subject, req.education_level, req.force)
    except Exception as exc:
        raise HTTPException(status_code=503, detail=str(exc))


# ---------------------------------------------------------------------------
# Studio: Exam & Planner, Concept Map, My Notes
# ---------------------------------------------------------------------------
class CbtRequest(BaseModel):
    subject: str = "General"
    topics: list[str] = []
    education_level: str = "University / College"
    count: int = 20
    style: str = "jamb"


class CbtQuestion(BaseModel):
    q: str
    options: list[str]
    correct: int
    chosen: int | None = None
    topic: str = ""
    education_level: str = "University / College"


class PlanRequest(BaseModel):
    exam_date: str
    minutes_per_day: int = 45
    topics: list[str] = []
    weak_topics: list[str] = []


class MapRequest(BaseModel):
    topic: str
    subject: str = "General"
    education_level: str = "University / College"
    force: bool = False


class NotesAskRequest(BaseModel):
    notes: str
    question: str


class NotesPackRequest(BaseModel):
    notes: str
    subject: str = "General"
    education_level: str = "University / College"


def _studio(fn, *args):
    try:
        return fn(*args)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=503, detail=str(exc))


@app.post("/api/cbt/generate")
def cbt_generate(req: CbtRequest):
    return {"questions": _studio(generate_cbt, req.subject, req.topics, req.education_level, req.count, req.style)}


@app.post("/api/cbt/explain")
def cbt_explain(req: CbtQuestion):
    return {"lesson": _studio(explain_mistake, req.q, req.options, req.correct, req.chosen, req.topic, req.education_level)}


@app.post("/api/cbt/variation")
def cbt_variation(req: CbtQuestion):
    return {"question": _studio(make_variation, req.q, req.options, req.correct, req.topic, req.education_level)}


@app.post("/api/study-plan")
def study_plan(req: PlanRequest):
    return _studio(build_study_plan, req.exam_date, req.minutes_per_day, req.topics, req.weak_topics)


@app.post("/api/concept-map")
def concept_map_endpoint(req: MapRequest):
    return _studio(concept_map, req.topic, req.subject, req.education_level, req.force)


@app.post("/api/notes/ask")
def notes_ask(req: NotesAskRequest):
    return _studio(ask_my_notes, req.notes, req.question)


@app.post("/api/notes/study-pack")
def notes_pack(req: NotesPackRequest):
    return _studio(notes_study_pack, req.notes, req.subject, req.education_level)


@app.get("/api/usage")
def ai_usage():
    """How much AI was used this month, and how much Claude budget is left."""
    return {
        "providers": AI_PROVIDERS,
        "claude_model": ANTHROPIC_MODEL,
        "groq_model": GROQ_MODEL,
        "claude_budget_usd": ANTHROPIC_MONTHLY_BUDGET_USD,
        "claude_budget_left_usd": round(anthropic_budget_left(), 4),
        **usage_summary(),
    }


@app.get("/api/student-model/{student_id}")
def read_student_model(student_id: str):
    return get_student_model(student_id)


@app.delete("/api/student-model/{student_id}")
def wipe_student_model(student_id: str):
    clear_student_data(student_id)
    return {"status": "deleted", "student_model": get_student_model(student_id)}


@app.post("/api/topic-pack")
def get_topic_pack(req: TopicPackRequest):
    """Diagnostic, practice + hints, transfer, quiz, flashcards, cram points, worked examples.
    Always returns 200; missing keys make the frontend fall back to its simple defaults."""
    try:
        with llm_tier("fast"):
            pack = make_topic_pack(req.topic, req.subject, req.education_level, req.notes)
    except Exception:
        pack = {"topic": req.topic}
    return {"pack": pack}


@app.post("/api/three-levels")
def get_three_levels(req: ThreeLevelRequest):
    with llm_tier("fast"):
        levels = explain_three_levels(req.topic, req.subject, req.education_level, req.notes)
    return {"topic": req.topic, "levels": levels}


@app.post("/api/confidence-check")
def submit_confidence_check(req: ConfidenceCheckRequest):
    log_confidence_check(
        student_id=req.student_id,
        topic=req.topic,
        confidence=req.confidence,
        is_correct=req.is_correct,
        misconception_tag=req.misconception_tag,
        misconception_detail=req.misconception_detail,
    )
    return {"student_model": get_student_model(req.student_id)}


@app.post("/api/diagnose-misconception")
def run_misconception_diagnosis(req: MisconceptionDiagnoseRequest):
    diagnosis = diagnose_misconception(req.topic, req.question, req.student_answer, req.expected_answer)
    log_misconception(
        student_id=req.student_id,
        topic=req.topic,
        tag=diagnosis["misconception_tag"],
        detail=diagnosis["explanation"],
    )
    return {"diagnosis": diagnosis, "student_model": get_student_model(req.student_id)}


@app.post("/api/resolve-misconception/{student_id}/{misconception_id}")
def mark_misconception_resolved(student_id: str, misconception_id: int):
    resolve_misconception(student_id, misconception_id)
    return {"student_model": get_student_model(student_id)}


@app.post("/api/evaluate-teachback")
def run_teachback_evaluation(req: TeachBackRequest):
    try:
        evaluation = evaluate_teachback_explanation(req.topic, req.explanation, req.notes)
    except Exception:
        raise HTTPException(
            status_code=503,
            detail="We couldn't check your explanation just now. Your score hasn't changed. Please try again.",
        )
    avg = (evaluation["accuracy"] + evaluation["completeness"]) / 2.0
    delta = 16.0 if avg >= 75 else 6.0
    adjust_topic_mastery(req.student_id, req.topic, delta=delta)
    if evaluation["misconception_tag"] and evaluation["misconception_tag"] != "None":
        log_misconception(
            student_id=req.student_id,
            topic=req.topic,
            tag=evaluation["misconception_tag"],
            detail=evaluation["feedback"],
        )
    return {"evaluation": evaluation, "student_model": get_student_model(req.student_id)}


@app.get("/api/revisions/{student_id}")
def get_due_revisions(student_id: str):
    return {"due": due_revisions(student_id)}


@app.post("/api/revisions/review")
def post_revision_review(req: RevisionReviewRequest):
    updated = review_revision(req.student_id, req.topic, req.score)
    return {"review": updated, "student_model": get_student_model(req.student_id)}


@app.post("/api/learning-path")
def create_learning_path(req: LearningPathRequest):
    import json
    path_data = build_learning_path(req.goal, req.subject, req.education_level, req.curriculum, req.diagnostic_context)
    save_learning_path(req.student_id, req.subject, req.goal, json.dumps(path_data))
    return {"path": path_data, "paths": get_learning_paths(req.student_id)}


def _fallback_topic_fact(topic_text: str) -> str:
    low = topic_text.lower()
    if "newton" in low and "law" not in low:
        return (
            "Isaac Newton first demonstrated this tangent-line root-finding idea around 1669–1671 on cubic equations, "
            "and Joseph Raphson published the streamlined iterative form in 1690 so mathematicians could solve equations "
            "without re-deriving new formulas from scratch each time. Intriguingly, a poorly chosen starting guess or a "
            "flat tangent can send the iterates flying far away instead of landing cleanly on the root."
        )
    if "bisection" in low:
        return (
            "Guaranteed sign-change root bracketing rests on the Intermediate Value Theorem—formalized in the early 1800s "
            "by Bernard Bolzano and Augustin-Louis Cauchy—and became a foundational numerical method as computing "
            "spread in the 20th century. What makes it intriguing is that it never needs derivatives and is guaranteed "
            "to shrink the error bracket every single step, yet it moves at a steady, patient crawl compared to tangent methods."
        )
    if "binary search tree" in low or "bst" in low:
        return (
            "Binary search trees emerged in computer science around 1960 (linked to early sorting and search research "
            "by Windley, Booth, Colin, and Hibbard) to let programs look up sorted records without scanning every item "
            "one by one. Intriguingly, if data arrives already sorted, a plain BST turns into a lopsided chain—which "
            "is why self-balancing trees like AVL and Red-Black trees were invented."
        )
    if "newton's law" in low or "laws of motion" in low:
        return (
            "Isaac Newton published his three laws of motion in *Principia Mathematica* (1687) to unite everyday "
            "motion on Earth with the orbits of planets under a single set of principles. What surprises many learners "
            "is that a moving object needs no force at all just to keep moving at constant speed in a straight line."
        )
    return (
        f"{topic_text} grew out of real-world problems where thinkers needed a reliable way to model, measure, or "
        f"solve what direct guesswork couldn't settle. What makes {topic_text} intriguing is how one clear core idea "
        f"connects simple starting cases to surprisingly deep applications."
    )


@app.post("/api/topic-fact")
def topic_fact(req: TopicFactRequest):
    t = (req.topic or "").strip()
    if not t:
        return {"fact": "", "sources": []}
    research_data = {"sources": []}
    if callable(gather_topic_research):
        try:
            research_data = gather_topic_research(t, req.subject)
        except Exception:
            pass
    sources = research_data.get("sources", [])
    evidence = research_context(sources, 3500) if sources else "No web sources were available. Do not invent historical attributions, dates, quotations, or named discoverers. State uncertainty plainly."
    try:
        fact = ask_llm(
            system_prompt=(
                "You are StudyPilot's careful educational historian. Write a complete, self-contained background note "
                "in 3-5 sentences. Use only the supplied evidence for specific names, dates, places, quotations and "
                "historical priority. If evidence is insufficient, say so and explain the broadly established context "
                "without inventing an origin story. Never fabricate a quotation. Finish every sentence; do not end mid-thought."
            ),
            user_prompt=f"Topic: {t}\nSubject: {req.subject}\nLearner level: {req.education_level}\nWEB EVIDENCE:\n{evidence}\nWrite a clear background paragraph for a student.",
            max_tokens=360,
            temperature=0.2,
        )
        fact = (fact or "").strip().strip('"“”')
        # Never send a visibly truncated paragraph to the frontend.
        if not fact or fact.endswith(("...", "…", ",", ";", ":")) or fact[-1:] not in ".!?)]}”’":
            fact = _fallback_topic_fact(t)
        return {"fact": fact, "sources": public_sources(sources), "research_status": research_data.get("research_status", "unavailable")}
    except Exception:
        return {"fact": _fallback_topic_fact(t), "sources": public_sources(sources),
                "research_status": research_data.get("research_status", "unavailable")}


@app.post("/api/research")
def research_topic_endpoint(req: TopicFactRequest):
    if not callable(gather_topic_research):
        return {"sources": [], "videos": [], "research_status": "unavailable"}
    try:
        r = gather_topic_research(req.topic, req.subject)
        return {**r, "sources": public_sources(r.get("sources", [])), "videos": public_videos(r.get("videos", []))}
    except Exception as exc:
        return {"sources": [], "videos": [], "research_status": "unavailable", "message": str(exc)[:240]}


@app.post("/api/topics")
def extract_topics(req: TopicsRequest):
    trimmed_notes = (req.notes or "")[:7000]
    raw = ask_llm(
        system_prompt=(
            "Extract 4 to 8 study topics from the user's notes. "
            "Format each line strictly as: Title | Short description"
        ),
        user_prompt=f"Subject: {req.subject}\nLevel: {req.education_level}\nNotes:\n{trimmed_notes}",
        max_tokens=700,
        temperature=0.3,
    )
    topics = []
    for line in raw.splitlines():
        line = line.strip().lstrip("-*0123456789. ")
        if not line:
            continue
        if "|" in line:
            title, desc = line.split("|", 1)
            topics.append({"title": title.strip(), "description": desc.strip()})
        else:
            topics.append({"title": line, "description": "Core concept from your study material"})
    if not topics:
        topics = [{"title": f"{req.subject} Core Concepts", "description": "Overview of your provided material"}]
    return {"notes": trimmed_notes, "topics": topics}


@app.post("/api/analyze")
async def analyze_file(
    file: UploadFile = File(...),
    subject: str = Form("General"),
    education_level: str = Form("University / College"),
):
    content = await extract_text_from_upload(file)
    full = (content or "")[:400_000]  # keep the whole document for "My Notes" questions
    try:
        with llm_tier("fast"):
            result = extract_topics(TopicsRequest(notes=full[:7000], subject=subject, education_level=education_level))
        topics = result["topics"]
    except Exception:
        topics = []
    return {"notes": full, "topics": topics, "filename": file.filename, "characters": len(full)}


@app.post("/api/explain")
def explain_topic(req: ExplainRequest):
    explanation = teach(
        topic=req.topic,
        notes=(req.notes or "")[:6000],
        sources=[],
        level=req.level,
        subject=req.subject,
        education_level=req.education_level,
        teaching_style=req.teaching_style,
        learner_context=req.learner_context,
    )
    return {"topic": req.topic, "explanation": explanation, "sources": []}


def _misconception_context(student_id: str) -> str:
    try:
        model = get_student_model(student_id)
        tags = [m["tag"] for m in model.get("misconceptions", [])[:3]]
        return f" Address these past misconceptions directly: {', '.join(tags)}." if tags else ""
    except Exception:
        return ""


def _lesson_kwargs(req: "LearnTopicRequest") -> dict:
    return dict(
        subject=req.subject,
        education_level=req.education_level,
        level=req.level,
        teaching_style=req.teaching_style,
        learner_context=f"{req.learner_context}{_misconception_context(req.student_id)}",
        length=req.length,
        notes=(req.notes or "")[:4000],
        force=req.force,
    )


@app.post("/api/learn-topic-stream")
def learn_topic_stream(req: LearnTopicRequest, request: Request):
    """Streams the lesson as newline-delimited JSON events (see lesson_builder.py)."""
    try:
        trial_touch(request.headers.get("X-Student-Id", ""), "/api/learn-topic-stream", (req.topic or "")[:60])
    except Exception:
        pass

    def events():
        try:
            yield from build_lesson_stream(req.topic, **_lesson_kwargs(req))
        except Exception as exc:  # never break the stream without telling the UI why
            log.exception("Lesson stream stopped")
            yield {"type": "error", "detail": "Something went wrong while writing your lesson. Please try again.", "debug": str(exc)}

    return StreamingResponse(
        ndjson(events()),
        media_type="application/x-ndjson",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.post("/api/lesson-jobs")
def start_lesson_job(req: LearnTopicRequest, request: Request):
    """Start writing a lesson in the background. The phone collects the parts with GET /api/lesson-jobs/{id},
    so switching to WhatsApp (or losing signal) no longer kills the lesson."""
    from lesson_jobs import start_job

    sid = request.headers.get("X-Student-Id", "") or req.student_id
    try:
        trial_touch(sid, "/api/learn-topic-stream", (req.topic or "")[:60])
    except Exception:
        pass
    job = start_job(sid, (req.topic or "").strip(), lambda: build_lesson_stream(req.topic, **_lesson_kwargs(req)))
    return {"job_id": job.id, "topic": job.topic}


@app.post("/api/learn-topic")
def learn_topic(req: LearnTopicRequest):
    """Same lesson, returned in one response (for clients that cannot read a stream)."""
    try:
        return build_lesson(req.topic, **_lesson_kwargs(req))
    except Exception as exc:
        raise HTTPException(status_code=503, detail=str(exc))


@app.post("/api/topic-facts")
def topic_facts(req: TopicFactRequest):
    """'Did you know?' facts for a topic, grounded in web research."""
    research = {"sources": [], "videos": []}
    if callable(gather_topic_research):
        try:
            research = gather_topic_research(req.topic, req.subject)
        except Exception:
            pass
    with llm_tier("fast"):
        facts = make_topic_facts(req.topic, req.subject, research.get("sources", []), research.get("videos", []))
    return {"facts": facts, "sources": public_sources(research.get("sources", []))}


@app.post("/api/chat")
def chat_with_tutor(req: ChatRequest):
    recent_history = [{"role": m.role, "content": _trim_for_chat(m.content)} for m in req.history[-6:]]
    trimmed_notes = (req.notes or "")[:3500]
    anti_cheat = (
        "ANTI-CHEATING HOMEWORK DEFAULT: Never hand over the final homework answer directly. "
        "Provide a graduated Socratic nudge or next step and ask the student to attempt it first unless they explicitly request the full solution."
        if req.homework_mode
        else "Provide a clear, complete step-by-step walkthrough."
    )
    reply = followup(
        topic=req.topic or req.subject,
        notes=trimmed_notes,
        history=recent_history,
        question=req.question,
        subject=req.subject,
        education_level=req.education_level,
        teaching_style=req.teaching_style,
        learner_context=f"{anti_cheat} {req.learner_context}",
        homework_mode=req.homework_mode,
    )
    return {"reply": reply}


def _trim_for_chat(text: str) -> str:
    s = (text or "").strip()
    return s[:800] + "..." if len(s) > 800 else s


@app.post("/api/quiz")
def generate_quiz(req: QuizRequest):
    trimmed_notes = (req.notes or "")[:4500]
    safe_count = max(1, min(int(req.count or 6), 12))
    try:
        questions = make_quiz(req.topic, trimmed_notes, safe_count, req.difficulty, req.subject, req.education_level)
        return {"questions": questions}
    except Exception:
        return {"questions": []}


@app.post("/api/flashcards")
def generate_flashcards(req: FlashcardsRequest):
    trimmed_notes = (req.notes or "")[:4500]
    safe_count = max(1, min(int(req.count or 10), 16))
    try:
        cards = make_flashcards(req.topic, trimmed_notes, safe_count, req.subject, req.education_level)
        return {"cards": cards}
    except Exception:
        return {"cards": []}


@app.post("/api/exam-plan")
def generate_exam_plan(req: ExamPlanRequest):
    trimmed_notes = (req.notes or "")[:4500]
    guide = exam_plan(req.topic, trimmed_notes, req.subject, req.education_level)
    return {"guide": guide}


@app.get("/api/progress/{student_id}")
def read_progress(student_id: str):
    return {"progress": get_progress(student_id), "student_model": get_student_model(student_id)}


@app.post("/api/progress")
def write_progress(item: ProgressItem):
    save_progress(
        item.student_id,
        item.topic,
        item.status,
        score=item.score,
        hints_used=item.hints_used,
        preferred_style=item.preferred_style,
    )
    return {"progress": get_progress(item.student_id), "student_model": get_student_model(item.student_id)}


@app.get("/api/timetable/{student_id}")
def read_timetable(student_id: str):
    return {"sessions": get_sessions(student_id)}


@app.post("/api/timetable")
def create_timetable(item: TimetableItem):
    add_session(item.student_id, item.title, item.study_date, item.start_time, item.duration_minutes, item.notes)
    return {"sessions": get_sessions(item.student_id)}


@app.delete("/api/timetable/{student_id}/{session_id}")
def remove_timetable(student_id: str, session_id: int):
    delete_session(student_id, session_id)
    return {"sessions": get_sessions(student_id)}


class FeedbackRequest(BaseModel):
    student_id: str = ""
    rating: Optional[int] = None
    message: str = ""
    contact: str = ""
    page: str = ""
    topic: str = ""
    education_level: str = ""


@app.post("/api/feedback")
def send_feedback(req: FeedbackRequest):
    from db import save_feedback

    rating = max(1, min(5, int(req.rating))) if req.rating else None
    message = (req.message or "").strip()[:3000]
    if not rating and not message:
        raise HTTPException(status_code=400, detail="Pick a face or write a few words first.")
    save_feedback(req.student_id[:80], rating, message, (req.contact or "").strip()[:120], req.page[:40], req.topic[:120], req.education_level[:60])
    # Also printed to the server log, so feedback is never lost even if the database file is reset on redeploy.
    log.info("FEEDBACK rating=%s page=%s topic=%r contact=%r message=%r", rating, req.page, req.topic, req.contact, message)
    return {"ok": True}


@app.get("/api/feedback/report")
def feedback_report_view(key: str = ""):
    """Trial dashboard data. Set FEEDBACK_ADMIN_KEY in the environment, then open /api/feedback/report?key=YOUR_KEY"""
    import os

    from db import feedback_report

    admin = os.getenv("FEEDBACK_ADMIN_KEY", "")
    if not admin or key != admin:
        raise HTTPException(status_code=403, detail="Not allowed.")
    return feedback_report()


@app.get("/api/ai-status")
def ai_status(key: str = ""):
    """For you, the owner: is each AI model working right now? Open /api/ai-status?key=YOUR_FEEDBACK_ADMIN_KEY"""
    import os

    from ai import provider_status

    admin = os.getenv("FEEDBACK_ADMIN_KEY", "")
    # Always locked: each check makes small paid AI calls, so strangers must not be able to trigger it.
    if not admin or key != admin:
        raise HTTPException(status_code=403, detail="Not allowed. Set FEEDBACK_ADMIN_KEY and add ?key=... to the address.")
    return provider_status()



class LessonPdfRequest(BaseModel):
    title: str = "Lesson"
    subtitle: str = ""
    markdown: str
    sources: list = []
    videos: list = []


@app.post("/api/lesson-pdf")
def lesson_pdf(req: LessonPdfRequest):
    """Make the lesson PDF on the server (phones are too slow to build it themselves) and send it as a download."""
    import re as _re

    from fastapi.responses import Response

    from pdf_maker import build_lesson_pdf

    if not (req.markdown or "").strip():
        raise HTTPException(status_code=400, detail="There is no lesson to save yet.")
    try:
        data = build_lesson_pdf(req.title, req.subtitle, req.markdown[:400_000], req.sources[:20], req.videos[:12])
    except Exception as exc:
        log.exception("PDF failed")
        raise HTTPException(status_code=500, detail=f"Could not make the PDF: {exc}")
    name = (_re.sub(r"[^A-Za-z0-9 _-]+", "", req.title).strip().replace(" ", "-") or "lesson") + "-StudyPilot.pdf"
    return Response(content=data, media_type="application/pdf", headers={"Content-Disposition": f'attachment; filename="{name}"'})


class SnapRequest(BaseModel):
    image: str  # base64 (or a data: URL) of the photo, already shrunk by the phone
    media_type: str = "image/jpeg"
    subject: str = ""
    education_level: str = ""
    note: str = ""


@app.post("/api/snap")
def snap_question(req: SnapRequest, request: Request):
    """A photo of a question -> the question typed out and solved step by step."""
    from snap import solve_photo

    trial_touch(request.headers.get("X-Student-Id", ""), "/api/snap", (req.note or "photo")[:60])
    try:
        return solve_photo(req.image, req.media_type, req.subject, req.education_level, req.note)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc))


# ---------------------------------------------------------------------------
# The website itself. Snap Deploy runs only this backend, so the backend also serves the built frontend:
# copy frontend/dist into backend/static after `npm run build` (see the deploy steps). Anything that is not
# an /api/... address gets the website; the app's own pages (Home, Lesson, ...) all live in index.html.
# Keep this at the very END of main.py so every /api route above wins.
# ---------------------------------------------------------------------------
from pathlib import Path as _Path

from fastapi.responses import FileResponse as _FileResponse
from fastapi.staticfiles import StaticFiles as _StaticFiles

_STATIC_DIR = _Path(__file__).resolve().parent / "static"

if (_STATIC_DIR / "index.html").is_file():
    if (_STATIC_DIR / "assets").is_dir():
        app.mount("/assets", _StaticFiles(directory=str(_STATIC_DIR / "assets")), name="assets")

    @app.get("/{full_path:path}", include_in_schema=False)
    def website(full_path: str):
        if full_path.startswith("api/"):
            raise HTTPException(status_code=404, detail="Not Found")
        wanted = (_STATIC_DIR / full_path).resolve()
        if full_path and wanted.is_file() and _STATIC_DIR in wanted.parents:
            if full_path in ("sw.js", "manifest.json"):  # always check for a newer app version
                return _FileResponse(str(wanted), headers={"Cache-Control": "no-cache"})
            return _FileResponse(str(wanted))  # icons, images, etc.
        return _FileResponse(str(_STATIC_DIR / "index.html"), headers={"Cache-Control": "no-cache"})

else:

    @app.get("/", include_in_schema=False)
    def home():
        return {
            "status": "StudyPilot backend is running",
            "website": "not built yet: run `npm run build` in frontend and copy frontend/dist to backend/static",
        }