import json
from pathlib import Path
from typing import List, Optional

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from ai import (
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
)
from documents import extract_text_from_upload

try:
    from research import gather_topic_research
except Exception:
    gather_topic_research = None

init_db()

app = FastAPI(title="StudyPilot AI Backend")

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
        pack = make_topic_pack(req.topic, req.subject, req.education_level, req.notes)
    except Exception:
        pack = {"topic": req.topic}
    return {"pack": pack}


@app.post("/api/three-levels")
def get_three_levels(req: ThreeLevelRequest):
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
            detail="Couldn't grade your explanation right now (the AI is busy). Your mastery score was not changed - please try again.",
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
        return {"fact": ""}
    try:
        fact = ask_llm(
            system_prompt=(
                "You are a vivid science and history storyteller hooking a student BEFORE a lesson begins. "
                "Write 2 to 3 engaging sentences covering: (1) who created, discovered, or formalized the topic and "
                "approximately when/where, (2) why or what problem motivated it, and (3) one intriguing, surprising, "
                "or counterintuitive twist to spark curiosity. Do NOT teach formulas, steps, or homework rules."
            ),
            user_prompt=f"Topic: {t}\nSubject: {req.subject}\nLevel: {req.education_level}",
            max_tokens=190,
            temperature=0.45,
        )
        return {"fact": fact.strip() or _fallback_topic_fact(t)}
    except Exception:
        return {"fact": _fallback_topic_fact(t)}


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
    trimmed = (content or "")[:7000]
    result = extract_topics(TopicsRequest(notes=trimmed, subject=subject, education_level=education_level))
    return {"notes": trimmed, "topics": result["topics"], "filename": file.filename}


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


@app.post("/api/learn-topic")
def learn_topic(req: LearnTopicRequest):
    research_data = {"sources": [], "videos": []}
    if callable(gather_topic_research):
        try:
            research_data = gather_topic_research(req.topic, req.subject)
        except Exception:
            research_data = {"sources": [], "videos": []}

    model = get_student_model(req.student_id)
    misc_tags = [m["tag"] for m in model.get("misconceptions", [])[:3]]
    misc_context = f" Address these past misconceptions directly: {', '.join(misc_tags)}." if misc_tags else ""

    explanation = teach(
        topic=req.topic,
        notes="",
        sources=research_data.get("sources", []),
        level=req.level,
        subject=req.subject,
        education_level=req.education_level,
        teaching_style=req.teaching_style,
        learner_context=f"{req.learner_context}{misc_context}",
    )
    return {
        "topic": req.topic,
        "explanation": explanation,
        "sources": research_data.get("sources", []),
        "videos": research_data.get("videos", []),
    }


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


STATIC_DIR = Path(__file__).resolve().parent / "static"
INDEX_FILE = STATIC_DIR / "index.html"

if STATIC_DIR.is_dir():
    assets_dir = STATIC_DIR / "assets"
    if assets_dir.is_dir():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

    @app.get("/", include_in_schema=False)
    def serve_root():
        if INDEX_FILE.is_file():
            return FileResponse(str(INDEX_FILE))
        return {"detail": "Not Found"}

    @app.get("/{full_path:path}", include_in_schema=False)
    def serve_spa_fallback(full_path: str):
        if full_path.startswith("api/"):
            raise HTTPException(status_code=404, detail="Not Found")
        candidate = (STATIC_DIR / full_path).resolve()
        if candidate.is_file() and str(candidate).startswith(str(STATIC_DIR.resolve())):
            return FileResponse(str(candidate))
        if INDEX_FILE.is_file():
            return FileResponse(str(INDEX_FILE))
        raise HTTPException(status_code=404, detail="Not Found")
