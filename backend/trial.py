"""Early-testing mode ("trial"): only the first N people can use StudyPilot.

How it works
- Someone opens the site, sees "StudyPilot is in early testing: 7 of 10 places left", types their name, joins.
- When all places are taken, new visitors can join a waiting list (name + WhatsApp number).
- Every tester action shows in the server log, e.g.  "NEW TESTER #3 joined: Ada"  and  "Ada (#3) opened a lesson".
- You see everything on a private page:  /admin?key=YOUR_FEEDBACK_ADMIN_KEY

Settings (.env or Snap Deploy environment variables)
  TRIAL_MODE=on              on = limit to TRIAL_MAX_TESTERS people, off = open to everyone
  TRIAL_MAX_TESTERS=10       how many people may join
  TRIAL_INVITE_CODE=         optional: if set, people must type this code to join (share it only with your testers)
"""
import html
import logging
import os
import time

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel

from db import USING_POSTGRES, connection

log = logging.getLogger("studypilot.trial")
router = APIRouter()


def _mode_on() -> bool:
    return os.getenv("TRIAL_MODE", "on").strip().lower() not in ("off", "0", "false", "no")


def _max() -> int:
    try:
        return max(1, int(os.getenv("TRIAL_MAX_TESTERS", "10")))
    except ValueError:
        return 10


def _code() -> str:
    return os.getenv("TRIAL_INVITE_CODE", "").strip()


def init_trial_tables():
    with connection() as db:
        db.execute(
            """CREATE TABLE IF NOT EXISTS testers (
            student_id TEXT PRIMARY KEY, number INTEGER, name TEXT,
            joined_at TEXT DEFAULT CURRENT_TIMESTAMP, last_seen TEXT DEFAULT CURRENT_TIMESTAMP,
            lessons INTEGER DEFAULT 0, actions INTEGER DEFAULT 0, last_action TEXT DEFAULT '')"""
        )
        cols = [r[1] for r in db.execute("PRAGMA table_info(testers)")]
        if "contact" not in cols:  # older databases: add the WhatsApp column without losing anyone
            db.execute("ALTER TABLE testers ADD COLUMN contact TEXT DEFAULT ''")
        db.execute(
            """CREATE TABLE IF NOT EXISTS waitlist (
            id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, contact TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP)"""
        )


def _tester(student_id: str):
    if not student_id:
        return None
    with connection() as db:
        row = db.execute("SELECT * FROM testers WHERE student_id = ?", (student_id,)).fetchone()
    return dict(row) if row else None


def _count() -> int:
    with connection() as db:
        return db.execute("SELECT COUNT(*) FROM testers").fetchone()[0]


# what each request means, for the activity log
_ACTIONS = {
    "/api/learn-topic-stream": "opened a lesson",
    "/api/cbt/generate": "started a CBT practice exam",
    "/api/cbt/explain": "asked why an answer was wrong",
    "/api/study-plan": "made a study plan",
    "/api/concept-map": "opened a concept map",
    "/api/analyze": "uploaded notes",
    "/api/notes/ask": "asked a question about their notes",
    "/api/chat": "asked the tutor a question",
    "/api/games": "played a learning game",
    "/api/snap": "snapped a photo question",
    "/api/challenges": "made a challenge for a friend",
    "/api/rescue-plan": "used exam-night rescue",
    "/api/class/create": "created a class",
    "/api/class/join": "joined a class",
}

# requests that never need a place (joining, feedback, owner pages, health checks,
# and playing a friend's challenge from a shared link: that's how new students discover StudyPilot)
_OPEN = ("/api/trial/", "/api/challenge/", "/api/feedback", "/api/ai-status", "/admin", "/docs", "/openapi.json", "/health")
_last_log = {}


def touch(student_id: str, path: str, detail: str = "") -> None:
    """Update a tester's 'last seen', and log what they did (at most once a minute per tester+action)."""
    t = _tester(student_id)
    if not t:
        return
    action = _ACTIONS.get(path)
    with connection() as db:
        db.execute(
            "UPDATE testers SET last_seen = CURRENT_TIMESTAMP, actions = actions + 1"
            + (", lessons = lessons + 1" if path == "/api/learn-topic-stream" else "")
            + (", last_action = ?" if action else "")
            + " WHERE student_id = ?",
            ((action + (f": {detail}" if detail else ""), student_id) if action else (student_id,)),
        )
    if action:
        key = (student_id, path, detail)
        if time.time() - _last_log.get(key, 0) > 60:
            _last_log[key] = time.time()
            log.info("TESTER  %s (#%s) %s%s", t["name"], t["number"], action, f": {detail}" if detail else "")


async def trial_gate(request: Request, call_next):
    """Middleware: when early-testing mode is on, only joined testers may use the app's features."""
    path = request.url.path
    if request.method == "OPTIONS" or not path.startswith("/api/") or path.startswith(_OPEN) or not _mode_on():
        return await call_next(request)
    sid = request.headers.get("X-Student-Id", "").strip()
    if not _tester(sid):
        return JSONResponse(
            status_code=403,
            content={"detail": "StudyPilot is in early testing. Please join from the home page first.", "trial": "not_joined"},
        )
    if path != "/api/learn-topic-stream":  # lessons are logged with their topic in main.py
        touch(sid, path)
    return await call_next(request)


class JoinRequest(BaseModel):
    student_id: str
    name: str = ""
    code: str = ""
    contact: str = ""


class WaitlistRequest(BaseModel):
    name: str = ""
    contact: str = ""


@router.get("/api/trial/status")
def trial_status(student_id: str = ""):
    t = _tester(student_id)
    taken = _count()
    return {
        "mode": "on" if _mode_on() else "off",
        "joined": bool(t) or not _mode_on(),
        "name": t["name"] if t else "",
        "number": t["number"] if t else None,
        "max": _max(),
        "taken": taken,
        "places_left": max(0, _max() - taken),
        "needs_code": bool(_code()),
    }


@router.post("/api/trial/join")
def trial_join(req: JoinRequest):
    sid = (req.student_id or "").strip()[:80]
    name = " ".join((req.name or "").split())[:40]
    if not sid:
        raise HTTPException(status_code=400, detail="Missing student id.")
    t = _tester(sid)
    if t:
        return {"joined": True, "name": t["name"], "number": t["number"]}
    if len(name) < 2:
        raise HTTPException(status_code=400, detail="Please type your name.")
    if _code() and req.code.strip().lower() != _code().lower():
        raise HTTPException(status_code=400, detail="That invite code isn't right. Ask the person who sent you the link.")
    with connection() as db:
        taken = db.execute("SELECT COUNT(*) FROM testers").fetchone()[0]
        if taken >= _max():
            log.info("TRIAL FULL  %s tried to join (all %d places taken)", name, _max())
            return {"joined": False, "full": True, "max": _max()}
        number = taken + 1
        contact = (req.contact or "").strip()[:60]
        db.execute("INSERT INTO testers(student_id, number, name, contact) VALUES(?,?,?,?)", (sid, number, name, contact))
    log.info("NEW TESTER #%d joined: %s %s  (%d of %d places now taken)", number, name, f"({contact})" if contact else "", number, _max())
    return {"joined": True, "name": name, "number": number}


@router.post("/api/trial/waitlist")
def trial_waitlist(req: WaitlistRequest):
    name = " ".join((req.name or "").split())[:40]
    contact = (req.contact or "").strip()[:60]
    if len(name) < 2 or len(contact) < 5:
        raise HTTPException(status_code=400, detail="Please add your name and a WhatsApp number or email.")
    with connection() as db:
        db.execute("INSERT INTO waitlist(name, contact) VALUES(?,?)", (name, contact))
        n = db.execute("SELECT COUNT(*) FROM waitlist").fetchone()[0]
    log.info("WAITLIST  %s (%s) wants a place  (%d waiting)", name, contact, n)
    return {"ok": True, "position": n}


def _admin_ok(key: str) -> bool:
    admin = os.getenv("FEEDBACK_ADMIN_KEY", "")
    return bool(admin) and key == admin


@router.get("/api/trial/report")
def trial_report(key: str = ""):
    if not _admin_ok(key):
        raise HTTPException(status_code=403, detail="Not allowed.")
    with connection() as db:
        testers = [dict(r) for r in db.execute("SELECT * FROM testers ORDER BY number")]
        waiting = [dict(r) for r in db.execute("SELECT * FROM waitlist ORDER BY id")]
        fb = [dict(r) for r in db.execute("SELECT * FROM feedback ORDER BY id DESC LIMIT 100")]
    return {"max": _max(), "testers": testers, "waitlist": waiting, "feedback": fb}


def _wa(contact: str) -> str:
    """Show a phone number as a tap-to-chat WhatsApp link (Nigerian 080... numbers become 23480...)."""
    c = (contact or "").strip()
    if not c:
        return "<span style='color:#9ca3af'>—</span>"
    digits = "".join(ch for ch in c if ch.isdigit())
    if "@" in c or len(digits) < 7:
        return html.escape(c)
    if digits.startswith("0") and len(digits) == 11:
        digits = "234" + digits[1:]
    return f"<a href='https://wa.me/{digits}' target='_blank'>{html.escape(c)}</a>"


GROQ_DAILY_TOKENS = 200_000  # free tier, per model, per day (Groq resets it daily)


def _usage_and_db_html() -> str:
    """AI usage (today / 7 days / this month) and what's in the database, for the owner page."""
    from datetime import datetime, timedelta, timezone

    e = html.escape
    now = datetime.now(timezone.utc)
    fmt = "%Y-%m-%d %H:%M:%S"
    periods = [
        ("Today", now.strftime("%Y-%m-%d 00:00:00")),
        ("Last 7 days", (now - timedelta(days=7)).strftime(fmt)),
        ("This month", now.strftime("%Y-%m-01 00:00:00")),
    ]
    out = []
    try:
        with connection() as db:
            for label, since in periods:
                rows = db.execute(
                    "SELECT provider, model, COUNT(*), SUM(input_tokens), SUM(output_tokens), SUM(cost_usd) "
                    "FROM ai_usage WHERE created_at >= ? GROUP BY provider, model ORDER BY provider, model",
                    (since,),
                ).fetchall()
                total = sum(float(r[5] or 0) for r in rows)
                body = ""
                for r in rows:
                    tokens = int(r[3] or 0) + int(r[4] or 0)
                    note = ""
                    if label == "Today" and r[0] == "groq":
                        pct = 100 * tokens / GROQ_DAILY_TOKENS
                        colour = "#b91c1c" if pct >= 85 else "#b45309" if pct >= 60 else "#047857"
                        note = f" <b style='color:{colour}'>({pct:.0f}% of today's free limit)</b>"
                    body += (
                        f"<tr><td>{e(r[0])}</td><td>{e(r[1])}</td><td>{r[2]}</td>"
                        f"<td>{int(r[3] or 0):,}</td><td>{int(r[4] or 0):,}</td><td>{tokens:,}{note}</td><td>${float(r[5] or 0):.4f}</td></tr>"
                    )
                body = body or "<tr><td colspan=7>No AI calls yet.</td></tr>"
                out.append(
                    f"<h4>{label} · <b>${total:.4f}</b> spent</h4><table><tr><th>Provider</th><th>Model</th><th>Calls</th>"
                    f"<th>Tokens in</th><th>Tokens out</th><th>Total tokens</th><th>Cost</th></tr>{body}</table>"
                )

            def count(sql):
                try:
                    return db.execute(sql).fetchone()[0]
                except Exception:
                    return "–"

            stats = [
                ("Lessons in the library", count("SELECT COUNT(*) FROM lesson_cache WHERE cache_key NOT LIKE 'route|%' AND cache_key NOT LIKE 'map|%' AND cache_key NOT LIKE 'games|%'")),
                ("Students who studied", count("SELECT COUNT(DISTINCT student_id) FROM progress")),
                ("Topics studied (all students)", count("SELECT COUNT(*) FROM progress")),
                ("Feedback messages", count("SELECT COUNT(*) FROM feedback")),
                ("Friend challenges made", count("SELECT COUNT(*) FROM challenges")),
                ("Challenge games played", count("SELECT COUNT(*) FROM challenge_results")),
                ("Classes", count("SELECT COUNT(*) FROM classes")),
                ("Students in classes", count("SELECT COUNT(*) FROM class_members")),
                ("Phones with notifications on", count("SELECT COUNT(*) FROM push_subscriptions")),
            ]
    except Exception as exc:
        return f"<div class='card'><h3>AI usage</h3><p>Couldn't read usage: {e(str(exc)[:200])}</p></div>"

    try:
        from lesson_jobs import _JOBS

        writing = [j for j in list(_JOBS.values()) if not j.done]
        jobs = f"{len(writing)} lesson(s) being written right now" + (": " + ", ".join(e(j.topic) for j in writing[:6]) if writing else "")
    except Exception:
        jobs = ""
    db_rows = "".join(f"<tr><td>{e(k)}</td><td><b>{v}</b></td></tr>" for k, v in stats)
    return (
        f"<div class='card'><h3>AI usage</h3><small>Groq free limit: about {GROQ_DAILY_TOKENS:,} tokens per model per day. "
        f"Claude is the paid backup. Times are UTC.</small>{''.join(out)}</div>"
        f"<div class='card'><h3>Database</h3><small>{jobs}</small><table>{db_rows}</table></div>"
    )


@router.get("/admin", response_class=HTMLResponse)
def admin_page(key: str = ""):
    """Owner dashboard: open /admin?key=YOUR_FEEDBACK_ADMIN_KEY on your phone. Refreshes every 30 seconds."""
    if not _admin_ok(key):
        return HTMLResponse("<h3>Not allowed.</h3><p>Open /admin?key=YOUR_FEEDBACK_ADMIN_KEY</p>", status_code=403)
    data = trial_report(key)
    e = html.escape
    names = {t["student_id"]: t["name"] for t in data["testers"]}
    rows = "".join(
        f"<tr><td>#{t['number']}</td><td><b>{e(t['name'] or '')}</b></td><td>{_wa(t.get('contact') or '')}</td><td>{e(t['joined_at'] or '')}</td>"
        f"<td>{e(t['last_seen'] or '')}</td><td>{t['lessons']}</td><td>{t['actions']}</td><td>{e(t['last_action'] or '')}</td></tr>"
        for t in data["testers"]
    ) or "<tr><td colspan=8>Nobody has joined yet.</td></tr>"
    wait = "".join(f"<li>{e(w['name'])} · {_wa(w['contact'])} · {e(w['created_at'])}</li>" for w in data["waitlist"]) or "<li>Empty</li>"
    faces = {1: "😣", 2: "😕", 3: "😐", 4: "🙂", 5: "😍"}
    contacts = {x["student_id"]: (x.get("contact") or "") for x in data["testers"]}
    fbs = "".join(
        f"<li>{faces.get(f['rating'], '')} {f['rating'] or ''}/5 <b>{e(names.get(f['student_id'], 'someone'))}</b> "
        f"{_wa(f['contact'] or contacts.get(f['student_id'], ''))} "
        f"<small>({e(f['created_at'])}, {e(f['page'] or '')}{', ' + e(f['topic']) if f['topic'] else ''})</small>"
        f"<br>{e(f['message'] or '') or '<i>(no written comment)</i>'}</li>"
        for f in data["feedback"]
    ) or "<li>No feedback yet.</li>"
    taken = len(data["testers"])
    return f"""<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="refresh" content="30"><title>StudyPilot testers</title>
<style>body{{font-family:system-ui,sans-serif;margin:16px;color:#1f2937;background:#f8fafc}}h1{{font-size:20px}}
.big{{font-size:28px;font-weight:800}}table{{border-collapse:collapse;width:100%;font-size:13px;background:#fff}}
td,th{{border:1px solid #e5e7eb;padding:6px;text-align:left}}th{{background:#eef2ff}}li{{margin:6px 0}}
.card{{background:#fff;border:1px solid #e5e7eb;border-radius:12px;padding:12px;margin:12px 0;overflow-x:auto}}</style></head><body>
<h1>StudyPilot · early testing</h1>
<div class="card"><span class="big">{taken} / {data['max']}</span> places taken · {len(data['waitlist'])} on the waiting list
<br><small>Mode: {'ON (limited)' if _mode_on() else 'OFF (open to everyone)'} · times are UTC · page refreshes every 30 s</small>
<br><small>Storage: {'<b style="color:#047857">Postgres database (kept safely across restarts)</b>' if USING_POSTGRES else '<b style="color:#b91c1c">Local file: on Snap Deploy this is WIPED on every restart. Set DATABASE_URL.</b>'}</small></div>
<div class="card"><h3>Testers</h3><table><tr><th>#</th><th>Name</th><th>WhatsApp</th><th>Joined</th><th>Last active</th><th>Lessons</th><th>Actions</th><th>Last thing they did</th></tr>{rows}</table></div>
<div class="card"><h3>Feedback</h3><ul>{fbs}</ul></div>
{_usage_and_db_html()}
<div class="card"><h3>Waiting list</h3><ul>{wait}</ul></div>
</body></html>"""