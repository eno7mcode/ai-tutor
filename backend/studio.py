"""StudyPilot Studio: the engines behind the Exam & Planner, Concept Map, My Notes and Progress tabs.

Everything here runs on free Groq by default (AI_PROVIDERS order), except the study plan, which is
plain Python (instant, free, always consistent). AI answers are validated so a bad reply can never
break a screen.
"""
from __future__ import annotations

import logging
import math
import random
import re
from collections import Counter
from datetime import date, datetime, timedelta

from ai import JSON_MATH_RULES, _json, ask, llm_tier
from config import LESSON_CACHE_DAYS
from db import get_cached_lesson, save_cached_lesson

log = logging.getLogger("studypilot.studio")

EXAM_STYLES = {
    "jamb": "JAMB UTME (CBT, 4 options, about 1 minute per question, tests understanding not memorising)",
    "waec": "WAEC / NECO SSCE objective paper (4 options, secondary-school syllabus)",
    "university": "university course test / exam (100L-400L), 4 options, calculation and concept questions",
    "general": "general practice test, 4 options",
}

JSON_SYSTEM = (
    "You write accurate exam questions and study material for students. Return valid JSON only, no commentary. "
    "Double-check every answer and calculation; a wrong answer key is the worst possible mistake.\n" + JSON_MATH_RULES
)


# ---------------------------------------------------------------------------
# CBT questions
# ---------------------------------------------------------------------------
def _clean_question(q: dict, default_topic: str) -> dict | None:
    if not isinstance(q, dict):
        return None
    text = str(q.get("q") or q.get("question") or "").strip()
    opts = [re.sub(r"^[A-Da-d][).:]\s+", "", str(o)).strip() for o in (q.get("options") or []) if str(o).strip()]
    try:
        correct = int(q.get("correct", q.get("answer", 0)))
    except Exception:
        letter = str(q.get("correct", "A")).strip().upper()[:1]
        correct = "ABCD".find(letter)
    if not text or len(opts) != 4 or not (0 <= correct < 4) or len(set(o.lower() for o in opts)) < 4:
        return None
    # Shuffle the options so the right answer is not always in the same place.
    order = list(range(4))
    random.shuffle(order)
    return {
        "q": text,
        "options": [opts[i] for i in order],
        "correct": order.index(correct),
        "explain": str(q.get("explain") or q.get("explanation") or "").strip(),
        "topic": str(q.get("topic") or default_topic).strip()[:80] or default_topic,
        "difficulty": str(q.get("difficulty") or "medium").strip().lower()[:10],
    }


def generate_cbt(subject: str, topics: list, level: str, count: int = 20, style: str = "jamb") -> list:
    """`count` multiple-choice questions spread over the topics (batches of 10 per AI call)."""
    count = max(5, min(int(count or 20), 50))
    topics = [t.strip() for t in (topics or []) if str(t).strip()][:12] or [subject or "General knowledge"]
    style_text = EXAM_STYLES.get((style or "general").lower(), EXAM_STYLES["general"])
    questions, seen, attempts = [], set(), 0
    while len(questions) < count and attempts < math.ceil(count / 10) + 2:
        attempts += 1
        need = min(10, count - len(questions))
        focus = ", ".join(topics)
        avoid = "\n".join(f"- {q['q'][:90]}" for q in questions[-15:])
        prompt = f"""Write {need} multiple-choice questions for a {style_text}.
Subject: {subject}. Level: {level}. Spread the questions across these topics: {focus}.
Mix: about 30% easy, 50% medium, 20% hard. Include calculation questions where the subject has them,
and "same idea, unusual wording" questions that test real understanding.
Each question has exactly 4 options and ONE correct answer.
{"Do NOT repeat these questions:" + chr(10) + avoid if avoid else ""}
Return {{"questions":[{{"q":"question text","options":["A","B","C","D"],"correct":0,
"explain":"1-2 sentences: why the answer is right","topic":"which topic","difficulty":"easy|medium|hard"}}]}}"""
        try:
            raw = ask([{"role": "system", "content": JSON_SYSTEM}, {"role": "user", "content": prompt}], temperature=0.5, max_tokens=3500)
            batch = _json(raw).get("questions", [])
        except Exception as exc:
            log.warning("CBT batch failed: %s", exc)
            continue
        for item in batch:
            q = _clean_question(item, topics[0])
            if q and q["q"].lower()[:80] not in seen:
                seen.add(q["q"].lower()[:80])
                questions.append(q)
    if not questions:
        raise RuntimeError("Could not create exam questions right now. Please try again in a minute.")
    return questions[:count]


def explain_mistake(question: str, options: list, correct: int, chosen: int | None, topic: str, level: str) -> str:
    """A 2-minute micro-lesson for one wrong answer."""
    opts = "\n".join(f"{'ABCD'[i]}. {o}" for i, o in enumerate(options[:4]))
    chosen_txt = f"The student chose {'ABCD'[chosen]} ({options[chosen]})." if chosen is not None and 0 <= chosen < len(options) else "The student did not answer."
    prompt = f"""Question ({topic}, {level}):
{question}
{opts}
Correct answer: {'ABCD'[correct]} ({options[correct]}). {chosen_txt}

Write a short, kind micro-lesson (max 220 words) in Markdown with these parts:
**Why your answer was tempting:** the likely thinking behind the student's choice (skip if no answer).
**The right way, step by step:** numbered steps with every small calculation shown.
**Remember:** one memorable rule or trick.
**Quick check:** one similar mini-question, then its answer on the next line starting "Answer:"."""
    with llm_tier("main"):
        return ask(
            [
                {"role": "system", "content": "You are a patient tutor who explains mistakes simply and accurately. Use $...$ for maths."},
                {"role": "user", "content": prompt},
            ],
            temperature=0.3,
            max_tokens=1200,
        ).strip()


def make_variation(question: str, options: list, correct: int, topic: str, level: str) -> dict:
    """A NEW question that tests the same idea with different numbers/wording."""
    prompt = f"""Original question ({topic}, {level}): {question}
Options: {options}. Correct: {options[correct] if 0 <= correct < len(options) else ''}
Write ONE new multiple-choice question that tests exactly the same concept but with different numbers, context
or wording, so a student who only memorised the original would be caught out.
Return {{"q":"...","options":["A","B","C","D"],"correct":0,"explain":"...","topic":"{topic}","difficulty":"medium"}}"""
    raw = ask([{"role": "system", "content": JSON_SYSTEM}, {"role": "user", "content": prompt}], temperature=0.6, max_tokens=1200)
    data = _json(raw)
    q = _clean_question(data.get("question", data) if isinstance(data, dict) else {}, topic)
    if not q:
        raise RuntimeError("Could not create a new version of this question. Try again.")
    return q


# ---------------------------------------------------------------------------
# Study plan (pure Python: free, instant, consistent)
# ---------------------------------------------------------------------------
def build_study_plan(exam_date: str, minutes_per_day: int, topics: list, weak_topics: list | None = None, start: str | None = None) -> dict:
    """Day-by-day plan: learn -> practise (2 days later) -> review (7 days later), weak topics first and twice,
    a mixed quiz every 7th day, and mock CBTs plus mistake review in the final days."""
    try:
        exam = datetime.strptime(exam_date, "%Y-%m-%d").date()
    except Exception:
        raise ValueError("Please choose a valid exam date.")
    today = datetime.strptime(start, "%Y-%m-%d").date() if start else date.today()
    total_days = (exam - today).days
    if total_days < 1:
        raise ValueError("The exam date must be after today.")
    total_days = min(total_days, 180)
    block = 25  # minutes per study block (Pomodoro)
    slots = max(1, int(minutes_per_day or 45) // block)
    weak = [t for t in (weak_topics or []) if t]
    ordered = list(dict.fromkeys(weak + [t for t in (topics or []) if t]))
    if not ordered:
        raise ValueError("Add at least one topic to plan for.")

    days = [{"date": (today + timedelta(days=i)).isoformat(), "tasks": []} for i in range(total_days)]
    mock_days = 2 if total_days >= 10 else (1 if total_days >= 4 else 0)

    def place(task, earliest):
        for d in days[earliest : total_days - mock_days or None]:
            if len(d["tasks"]) < slots:
                d["tasks"].append(task)
                return True
        return False

    unplaced = []
    for idx, topic in enumerate(ordered):
        is_weak = topic in weak
        start_day = min(idx * max(1, (total_days - mock_days) // max(1, len(ordered) * 2)), max(0, total_days - mock_days - 1))
        plan_items = [
            ({"type": "learn", "topic": topic, "minutes": block, "label": f"Learn: {topic}"}, start_day),
            ({"type": "practice", "topic": topic, "minutes": block, "label": f"Practice questions: {topic}"}, start_day + 2),
            ({"type": "review", "topic": topic, "minutes": block, "label": f"Quick review: {topic}"}, start_day + 7),
        ]
        if is_weak:
            plan_items.insert(2, ({"type": "practice", "topic": topic, "minutes": block, "label": f"Extra practice (weak spot): {topic}"}, start_day + 4))
        for task, earliest in plan_items:
            if earliest >= total_days - mock_days:
                earliest = max(0, total_days - mock_days - 1)
            if not place(task, earliest):
                unplaced.append(task["label"])

    for i in range(6, total_days - mock_days, 7):  # weekly mixed quiz
        if len(days[i]["tasks"]) < slots:
            days[i]["tasks"].append({"type": "quiz", "topic": "mixed", "minutes": block, "label": "Mixed quiz on everything so far"})
    for k in range(mock_days):
        d = days[total_days - mock_days + k]
        d["tasks"] = [
            {"type": "mock", "topic": "all", "minutes": min(60, max(block, minutes_per_day)), "label": "Full mock CBT under exam conditions"},
            {"type": "review", "topic": "mistakes", "minutes": block, "label": "Review every mistake from the mock"},
        ][: max(1, slots)]
    for d in days:
        if not d["tasks"]:
            d["tasks"].append({"type": "rest", "topic": "", "minutes": 10, "label": "Light day: flip through your flashcards"})

    return {
        "exam_date": exam.isoformat(),
        "days_left": (exam - today).days,
        "minutes_per_day": int(minutes_per_day or 45),
        "days": days,
        "unplaced": unplaced,
        "note": (
            f"{len(unplaced)} sessions did not fit. Add more minutes per day or fewer topics."
            if unplaced
            else "Every topic is learned, practised and reviewed at least once before the exam."
        ),
    }


# ---------------------------------------------------------------------------
# Concept map
# ---------------------------------------------------------------------------
def concept_map(topic: str, subject: str, level: str, force: bool = False) -> dict:
    if not subject or subject.strip().lower() == "general":
        try:
            from lesson_builder import route_topic  # local import: lesson_builder imports a lot

            subject = route_topic(topic, subject, level)["subject"]
        except Exception:
            pass
    key = f"map|{topic.strip().lower()}|{(subject or '').strip().lower()}|{level.strip().lower()}"
    if not force:
        hit = get_cached_lesson(key, LESSON_CACHE_DAYS)
        if hit:
            return hit
    prompt = f"""Topic: "{topic}" ({subject}, {level}).
Build a learning map. Return JSON:
{{"summary":"one plain sentence: what this topic is",
 "prerequisites":[{{"name":"topic a student must know first","why":"how it is used in {topic} (max 15 words)"}}],
 "key_ideas":["3-5 core ideas of {topic}, max 8 words each"],
 "next":[{{"name":"topic that builds on {topic}","why":"max 15 words"}}],
 "related":[{{"name":"related topic","why":"max 12 words"}}],
 "common_blocker":"the prerequisite students most often lack when they struggle with {topic}"}}
Give 3-5 prerequisites (most basic first), 3-4 next topics, 2-3 related topics. Use standard topic names a student
could type into a search box."""
    data = {}
    for _ in range(2):
        try:
            with llm_tier("fast"):
                data = _json(ask([{"role": "system", "content": JSON_SYSTEM}, {"role": "user", "content": prompt}], temperature=0.3, max_tokens=1800))
            if data.get("prerequisites"):
                break
        except Exception as exc:
            log.warning("Concept map failed: %s", exc)

    def items(lst, n):
        out = []
        for it in (lst or [])[:n]:
            if isinstance(it, dict) and str(it.get("name", "")).strip():
                out.append({"name": str(it["name"]).strip()[:60], "why": str(it.get("why", "")).strip()[:140]})
            elif isinstance(it, str) and it.strip():
                out.append({"name": it.strip()[:60], "why": ""})
        return out

    result = {
        "topic": topic,
        "summary": str(data.get("summary", "")).strip(),
        "prerequisites": items(data.get("prerequisites"), 5),
        "key_ideas": [str(k).strip()[:80] for k in (data.get("key_ideas") or [])[:5] if str(k).strip()],
        "next": items(data.get("next"), 4),
        "related": items(data.get("related"), 3),
        "common_blocker": str(data.get("common_blocker", "")).strip()[:80],
    }
    if not result["prerequisites"] and not result["next"]:
        raise RuntimeError("Could not build the map right now. Try again in a moment.")
    try:
        save_cached_lesson(key, topic, result)
    except Exception:
        pass
    return result


# ---------------------------------------------------------------------------
# My Notes: answers ONLY from the student's own notes
# ---------------------------------------------------------------------------
_STOP = set(
    "the a an and or of to in on for is are was were be been with as by at from that this these those it its into "
    "what which who how why when where does do did can could should would will shall may might about explain tell me "
    "please give using use".split()
)


def _tokens(text: str) -> list:
    return [w for w in re.findall(r"[a-z0-9]+", text.lower()) if w not in _STOP and len(w) > 1]


def note_chunks(notes: str, size: int = 1200) -> list:
    """Split notes into chunks that remember which page/slide they came from."""
    chunks, label = [], "Part 1"
    parts = re.split(r"(\[(?:Page|Slide) \d+\])", notes or "")
    current_label, buf, n = None, "", 0

    def flush(lbl, text):
        nonlocal n
        text = text.strip()
        while text:
            n += 1
            piece, text = text[:size], text[size:]
            if text:  # do not cut words in half
                cut = piece.rfind(" ")
                if cut > size * 0.6:
                    text = piece[cut:] + text
                    piece = piece[:cut]
            chunks.append({"label": lbl or f"Part {n}", "text": piece.strip()})

    for p in parts:
        m = re.fullmatch(r"\[((?:Page|Slide) \d+)\]", p.strip()) if p else None
        if m:
            if buf.strip():
                flush(current_label, buf)
            current_label, buf = m.group(1), ""
        else:
            buf += p
    if buf.strip():
        flush(current_label, buf)
    return chunks


def ask_my_notes(notes: str, question: str, top_k: int = 4) -> dict:
    chunks = note_chunks(notes)
    if not chunks:
        raise ValueError("Add or upload your notes first.")
    q_tokens = _tokens(question)
    df = Counter()
    for c in chunks:
        df.update(set(_tokens(c["text"])))
    N = len(chunks)

    def score(c):
        toks = Counter(_tokens(c["text"]))
        return sum(toks[t] * math.log(1 + N / (1 + df[t])) for t in q_tokens)

    ranked = sorted(chunks, key=score, reverse=True)
    best = [c for c in ranked[:top_k] if score(c) > 0] or ranked[:2]
    context = "\n\n".join(f"[{c['label']}]\n{c['text']}" for c in best)
    prompt = f"""STUDENT'S NOTES (excerpts):
{context}

QUESTION: {question}

Answer using ONLY the notes above, explained simply and step by step, in the same style and notation the notes use.
After each fact from the notes, cite where it came from like (Page 3) or (Part 2), using the labels shown.
If the notes do not contain the answer, say clearly: "Your notes don't cover this." and then, under a heading
"**Outside your notes:**", give a short general answer."""
    answer = ask(
        [
            {"role": "system", "content": "You are a tutor who answers strictly from the student's own lecture notes. Use $...$ for maths."},
            {"role": "user", "content": prompt},
        ],
        temperature=0.2,
        max_tokens=1600,
    ).strip()
    return {"answer": answer, "parts": [{"label": c["label"], "snippet": c["text"][:240]} for c in best]}


def notes_study_pack(notes: str, subject: str, level: str) -> dict:
    """Flashcards and a quiz made only from the student's notes."""
    chunks = note_chunks(notes, 1500)
    if not chunks:
        raise ValueError("Add or upload your notes first.")
    step = max(1, len(chunks) // 8)
    sample = "\n\n".join(f"[{c['label']}] {c['text']}" for c in chunks[::step][:8])
    prompt = f"""From these lecture notes ({subject}, {level}) create study material that uses ONLY facts in the notes.
NOTES:
{sample[:11000]}
Return {{"flashcards":[{{"front":"question or term","back":"answer (max 30 words)","source":"Page 2"}}],
"quiz":[{{"q":"...","options":["A","B","C","D"],"correct":0,"explain":"...","topic":"...","difficulty":"medium"}}]}}
Make 10 flashcards and 8 quiz questions covering different parts of the notes."""
    data = _json(ask([{"role": "system", "content": JSON_SYSTEM}, {"role": "user", "content": prompt}], temperature=0.4, max_tokens=3500))
    cards = [
        {"front": str(c.get("front", "")).strip(), "back": str(c.get("back", "")).strip(), "source": str(c.get("source", "")).strip()}
        for c in (data.get("flashcards") or [])
        if isinstance(c, dict) and str(c.get("front", "")).strip() and str(c.get("back", "")).strip()
    ]
    quiz = [q for q in (_clean_question(x, subject) for x in (data.get("quiz") or [])) if q]
    if not cards and not quiz:
        raise RuntimeError("Could not create study material from these notes. Try again.")
    return {"flashcards": cards[:12], "quiz": quiz[:10]}