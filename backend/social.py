"""Learning together: Challenge a friend, Class codes, Exam-night rescue.

Challenge a friend
  POST /api/challenges            (testers only) make 10 questions on a topic -> code
  GET  /api/challenge/{code}      (anyone with the link) the questions, WITHOUT answers, + scoreboard
  POST /api/challenge/{code}/submit  (anyone with the link) mark answers on the server -> score + corrections
  A friend who isn't a tester can still play the challenge from a WhatsApp link: that's how new students find us.

Class codes
  POST /api/class/create  {name}                 -> 6-letter code a teacher / class rep shares
  POST /api/class/join    {code}
  POST /api/class/sync    {xp, streak}           -> keeps your scoreboard entry fresh
  GET  /api/class/mine                           -> the classes you're in, with scoreboards
  The class owner also sees which topics the class finds hardest (from everyone's progress).

Exam-night rescue
  POST /api/rescue-plan  {subject, topics, hours_left} -> a calm, timed crash plan for the night before.
"""
import json
import logging
import random
import re
import string

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from db import connection

log = logging.getLogger("studypilot.social")
router = APIRouter()

_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"  # no 0/O, 1/I/L: easy to read out loud


def _new_code(n=6):
    return "".join(random.choice(_ALPHABET) for _ in range(n))


def _sid(request: Request) -> str:
    return request.headers.get("X-Student-Id", "").strip()[:80]


def _name(x: str, default="A student") -> str:
    x = re.sub(r"\s+", " ", str(x or "")).strip()[:40]
    return x or default


def init_social_tables():
    with connection() as db:
        db.execute(
            """CREATE TABLE IF NOT EXISTS challenges (
            code TEXT PRIMARY KEY, creator_id TEXT, creator_name TEXT, topic TEXT, subject TEXT,
            questions_json TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP)"""
        )
        db.execute(
            """CREATE TABLE IF NOT EXISTS challenge_results (
            id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT, student_id TEXT, name TEXT,
            score INTEGER, total INTEGER, seconds INTEGER, created_at TEXT DEFAULT CURRENT_TIMESTAMP)"""
        )
        db.execute(
            """CREATE TABLE IF NOT EXISTS classes (
            code TEXT PRIMARY KEY, name TEXT, owner_id TEXT, owner_name TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP)"""
        )
        db.execute(
            """CREATE TABLE IF NOT EXISTS class_members (
            id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT NOT NULL, student_id TEXT NOT NULL, name TEXT,
            xp INTEGER DEFAULT 0, streak INTEGER DEFAULT 0, updated_at TEXT DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(code, student_id))"""
        )


# ------------------------------------------------------------------ challenge a friend
class ChallengeCreate(BaseModel):
    topic: str
    subject: str = "General"
    education_level: str = ""
    name: str = ""
    count: int = 10


class ChallengeSubmit(BaseModel):
    student_id: str = ""
    name: str = ""
    answers: list = []
    seconds: int = 0


@router.post("/api/challenges")
def create_challenge(req: ChallengeCreate, request: Request):
    from studio import generate_cbt

    topic = re.sub(r"\s+", " ", req.topic or "").strip()[:100]
    if not topic:
        raise HTTPException(status_code=400, detail="Pick a topic for the challenge first.")
    try:
        qs = generate_cbt(req.subject or "General", [topic], req.education_level or "Secondary school", max(5, min(int(req.count or 10), 15)), "general")
    except Exception as exc:
        raise HTTPException(status_code=503, detail=str(exc) or "Couldn't make the questions right now. Try again in a minute.")
    qs = [q for q in qs if q.get("options") and len(q["options"]) >= 2][:15]
    if len(qs) < 3:
        raise HTTPException(status_code=503, detail="Couldn't make enough good questions on that topic. Try again or pick another topic.")
    with connection() as db:
        for _ in range(8):
            code = _new_code()
            if not db.execute("SELECT 1 FROM challenges WHERE code = ?", (code,)).fetchone():
                break
        db.execute(
            "INSERT INTO challenges (code, creator_id, creator_name, topic, subject, questions_json) VALUES (?,?,?,?,?,?)",
            (code, _sid(request), _name(req.name), topic, req.subject or "General", json.dumps(qs)),
        )
    log.info("CHALLENGE %s made by %s on %s (%d questions)", code, _name(req.name), topic, len(qs))
    return {"code": code, "topic": topic, "count": len(qs)}


def _challenge(code: str):
    code = (code or "").strip().upper()[:12]
    with connection() as db:
        row = db.execute("SELECT * FROM challenges WHERE code = ?", (code,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="That challenge link isn't valid any more. Ask your friend to send a new one.")
    return dict(row)


def _board(code: str):
    with connection() as db:
        rows = db.execute(
            "SELECT name, score, total, seconds, student_id FROM challenge_results WHERE code = ? ORDER BY score DESC, seconds ASC, id ASC",
            (code,),
        ).fetchall()
    out, seen = [], set()
    for r in rows:  # each person's best try only
        r = dict(r)
        if r["student_id"] in seen:
            continue
        seen.add(r["student_id"])
        out.append({"name": r["name"], "score": r["score"], "total": r["total"], "seconds": r["seconds"], "student_id": r["student_id"]})
    return out[:30]


@router.get("/api/challenge/{code}")
def get_challenge(code: str):
    c = _challenge(code)
    qs = json.loads(c["questions_json"] or "[]")
    public = [{"q": q["q"], "options": q["options"], "topic": q.get("topic", "")} for q in qs]  # no answers
    return {"code": c["code"], "topic": c["topic"], "subject": c["subject"], "from": c["creator_name"], "questions": public, "board": _public(_board(c["code"]))}


def _public(board, sid=""):
    """Scoreboard without anyone's internal id (only a 'me' flag)."""
    return [{"name": b["name"], "score": b["score"], "total": b["total"], "seconds": b["seconds"], "me": bool(sid) and b["student_id"] == sid} for b in board]


@router.post("/api/challenge/{code}/submit")
def submit_challenge(code: str, req: ChallengeSubmit, request: Request):
    c = _challenge(code)
    qs = json.loads(c["questions_json"] or "[]")
    answers = list(req.answers or [])[: len(qs)] + [None] * max(0, len(qs) - len(req.answers or []))
    review, score = [], 0
    for q, a in zip(qs, answers):
        ok = isinstance(a, int) and a == q.get("correct")
        score += 1 if ok else 0
        review.append({"q": q["q"], "options": q["options"], "correct": q.get("correct"), "chosen": a, "explain": q.get("explain", ""), "right": ok})
    sid = (req.student_id or _sid(request) or ("guest-" + _new_code(8)))[:80]
    secs = max(0, min(int(req.seconds or 0), 6 * 3600))
    with connection() as db:
        db.execute(
            "INSERT INTO challenge_results (code, student_id, name, score, total, seconds) VALUES (?,?,?,?,?,?)",
            (c["code"], sid, _name(req.name, "A friend"), score, len(qs), secs),
        )
    log.info("CHALLENGE %s played by %s: %d/%d", c["code"], _name(req.name, "A friend"), score, len(qs))
    board = _board(c["code"])
    rank = next((i + 1 for i, r in enumerate(board) if r["student_id"] == sid), None)
    return {"score": score, "total": len(qs), "review": review, "board": _public(board, sid), "rank": rank, "topic": c["topic"], "student_id": sid}


# ------------------------------------------------------------------ class codes
class ClassCreate(BaseModel):
    name: str
    owner_name: str = ""


class ClassJoin(BaseModel):
    code: str
    name: str = ""


class ClassSync(BaseModel):
    xp: int = 0
    streak: int = 0
    name: str = ""


@router.post("/api/class/create")
def class_create(req: ClassCreate, request: Request):
    sid = _sid(request)
    if not sid:
        raise HTTPException(status_code=400, detail="Missing student id.")
    cname = _name(req.name, "")
    if not cname:
        raise HTTPException(status_code=400, detail="Give the class a name, e.g. 'SS2 Science A'.")
    with connection() as db:
        owned = db.execute("SELECT COUNT(*) FROM classes WHERE owner_id = ?", (sid,)).fetchone()[0]
        if owned >= 5:
            raise HTTPException(status_code=400, detail="You already run 5 classes. That's the limit for now.")
        for _ in range(8):
            code = _new_code()
            if not db.execute("SELECT 1 FROM classes WHERE code = ?", (code,)).fetchone():
                break
        db.execute("INSERT INTO classes (code, name, owner_id, owner_name) VALUES (?,?,?,?)", (code, cname, sid, _name(req.owner_name)))
        db.execute(
            "INSERT INTO class_members (code, student_id, name) VALUES (?,?,?) ON CONFLICT(code, student_id) DO NOTHING",
            (code, sid, _name(req.owner_name)),
        )
    log.info("CLASS %s created: %s by %s", code, cname, _name(req.owner_name))
    return {"code": code, "name": cname}


@router.post("/api/class/join")
def class_join(req: ClassJoin, request: Request):
    sid = _sid(request)
    code = (req.code or "").strip().upper().replace(" ", "")[:12]
    with connection() as db:
        cls = db.execute("SELECT * FROM classes WHERE code = ?", (code,)).fetchone()
        if not cls:
            raise HTTPException(status_code=404, detail="No class with that code. Check the letters with your teacher or class rep.")
        n = db.execute("SELECT COUNT(*) FROM class_members WHERE code = ?", (code,)).fetchone()[0]
        if n >= 200:
            raise HTTPException(status_code=400, detail="That class is full (200 students).")
        db.execute(
            "INSERT INTO class_members (code, student_id, name) VALUES (?,?,?) "
            "ON CONFLICT(code, student_id) DO UPDATE SET name = excluded.name",
            (code, sid, _name(req.name)),
        )
    return {"code": code, "name": dict(cls)["name"]}


@router.post("/api/class/leave/{code}")
def class_leave(code: str, request: Request):
    with connection() as db:
        db.execute("DELETE FROM class_members WHERE code = ? AND student_id = ?", (code.strip().upper(), _sid(request)))
    return {"ok": True}


@router.post("/api/class/sync")
def class_sync(req: ClassSync, request: Request):
    sid = _sid(request)
    xp = max(0, min(int(req.xp or 0), 10_000_000))
    streak = max(0, min(int(req.streak or 0), 5000))
    with connection() as db:
        if req.name.strip():
            db.execute(
                "UPDATE class_members SET xp = ?, streak = ?, name = ?, updated_at = CURRENT_TIMESTAMP WHERE student_id = ?",
                (xp, streak, _name(req.name), sid),
            )
        else:
            db.execute("UPDATE class_members SET xp = ?, streak = ?, updated_at = CURRENT_TIMESTAMP WHERE student_id = ?", (xp, streak, sid))
    return {"ok": True}


def _class_insight(db, code: str) -> dict:
    """For the class owner: which topics the class is finding hard."""
    ids = [r[0] for r in db.execute("SELECT student_id FROM class_members WHERE code = ?", (code,)).fetchall()]
    if not ids:
        return {"hard_topics": [], "mistakes": []}
    marks = ",".join("?" for _ in ids)
    hard = db.execute(
        f"SELECT topic, COUNT(*) AS n, AVG(score) AS avg FROM progress WHERE student_id IN ({marks}) AND score IS NOT NULL AND score < 50 "
        f"GROUP BY topic ORDER BY n DESC, avg ASC LIMIT 8",
        tuple(ids),
    ).fetchall()
    mistakes = db.execute(
        f"SELECT topic, tag, COUNT(*) AS n FROM misconception_logs WHERE student_id IN ({marks}) AND resolved = 0 "
        f"GROUP BY topic, tag ORDER BY n DESC LIMIT 8",
        tuple(ids),
    ).fetchall()
    return {
        "hard_topics": [{"topic": r[0], "students": r[1], "average": round(float(r[2] or 0))} for r in hard],
        "mistakes": [{"topic": r[0], "mistake": r[1], "students": r[2]} for r in mistakes],
    }


@router.get("/api/class/mine")
def class_mine(request: Request):
    sid = _sid(request)
    out = []
    with connection() as db:
        codes = [r[0] for r in db.execute("SELECT code FROM class_members WHERE student_id = ?", (sid,)).fetchall()]
        for code in codes[:8]:
            cls = db.execute("SELECT * FROM classes WHERE code = ?", (code,)).fetchone()
            if not cls:
                continue
            cls = dict(cls)
            members = db.execute(
                "SELECT student_id, name, xp, streak FROM class_members WHERE code = ? ORDER BY xp DESC, streak DESC, id ASC LIMIT 100",
                (code,),
            ).fetchall()
            board = [{"name": m[1], "xp": m[2], "streak": m[3], "me": m[0] == sid} for m in members]
            item = {"code": code, "name": cls["name"], "owner": cls["owner_name"], "is_owner": cls["owner_id"] == sid, "members": len(board), "board": board}
            if item["is_owner"]:
                item["insight"] = _class_insight(db, code)
            out.append(item)
    return {"classes": out}


# ------------------------------------------------------------------ exam-night rescue
class RescueRequest(BaseModel):
    subject: str = "General"
    topics: list = []
    education_level: str = "Secondary school"
    exam: str = ""
    hours_left: float = 4


RESCUE_RULES = """You are StudyPilot, a calm, experienced Nigerian exam coach. A student has an exam very soon and is anxious.
Write a crash plan in Markdown that is honest, kind and practical. No waffle, no motivational speeches.

Structure exactly:
## Your plan for tonight
A timed schedule for the hours they have (short blocks, a 10-minute break each hour, and a firm bedtime: sleep beats cramming).
## The must-know points
For EACH topic: a "### Topic name" heading, then the 3-5 points examiners test most often (WAEC/NECO/JAMB/university style),
key formulas or definitions in $...$, and one typical exam question with a 3-line solution.
## Traps examiners set
5 short bullets of classic mistakes across these topics.
## In the exam hall
4 short bullets: how to read the paper, which questions first, time per question, what to do when stuck.
Use simple English. Keep it to what can really be revised in the time given."""


@router.post("/api/rescue-plan")
def rescue_plan(req: RescueRequest):
    from ai import ask_complete, fix_dangling_math, strip_meta_talk

    topics = [re.sub(r"\s+", " ", str(t)).strip()[:80] for t in (req.topics or []) if str(t).strip()][:8]
    if not topics:
        raise HTTPException(status_code=400, detail="Add at least one topic you're writing tomorrow.")
    hours = max(0.5, min(float(req.hours_left or 4), 12))
    user = (
        f"Exam: {req.exam or req.subject}. Subject: {req.subject}. Level: {req.education_level}.\n"
        f"Topics: {', '.join(topics)}.\nTime left to revise tonight: about {hours:g} hours."
    )
    try:
        text = ask_complete([{"role": "system", "content": RESCUE_RULES}, {"role": "user", "content": user}], temperature=0.3, max_tokens=2600)
    except Exception as exc:
        log.warning("Rescue plan failed: %s", exc)
        raise HTTPException(status_code=503, detail="Couldn't make your plan right now. Try again in a minute.")
    return {"markdown": fix_dangling_math(strip_meta_talk(text)), "topics": topics, "hours": hours}