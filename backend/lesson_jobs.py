"""Lessons that keep being written when the student leaves the app.

Before: the lesson came down one long connection. When a phone switched to WhatsApp, the browser paused the
page, the connection died, the server stopped writing and the student got "network error".

Now:
  POST /api/lesson-jobs            -> starts writing in the background, returns a job id at once
  GET  /api/lesson-jobs/{id}?after=N&wait=20
                                   -> the parts written since part N (waits up to 20 s for new ones)
  POST /api/lesson-jobs/{id}/cancel-> stop (the student started a different topic)
  GET  /api/lesson-jobs/latest     -> the student's newest job (to pick up after the phone closed the tab)
  GET  /api/push/key, POST /api/push/subscribe -> phone notification when the lesson is ready

The writing itself is unchanged: it is the same build_lesson_stream() the old connection used.
Jobs live in memory for 3 hours (finished lessons are also kept in the lesson library by lesson_builder).
"""
import contextvars
import logging
import secrets
import threading
import time

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

log = logging.getLogger("studypilot.jobs")
router = APIRouter()

KEEP_SECONDS = 3 * 3600
MAX_RUNNING = 8  # protects the free Groq limits if many students start lessons at once
WATCHING_SECONDS = 8  # if the phone asked for news this recently, the student is looking: no notification needed


class Job:
    def __init__(self, student_id: str, topic: str):
        self.id = secrets.token_urlsafe(9)
        self.student_id = student_id
        self.topic = topic
        self.asked = topic.strip().lower()  # what the student typed (the server may tidy the name later)
        self.events = []
        self.done = False
        self.failed = False
        self.cancelled = False
        self.created = time.time()
        self.finished = 0.0
        self.last_seen = time.time()
        self.cond = threading.Condition()

    def add(self, ev: dict):
        with self.cond:
            self.events.append(ev)
            if ev.get("type") == "topic" and ev.get("topic"):
                self.topic = str(ev["topic"])[:120]
            self.cond.notify_all()

    def finish(self, failed=False):
        with self.cond:
            self.done = True
            self.failed = failed
            self.finished = time.time()
            self.cond.notify_all()


_JOBS = {}
_LOCK = threading.Lock()


def _tidy():
    now = time.time()
    with _LOCK:
        for jid in [j.id for j in _JOBS.values() if now - j.created > KEEP_SECONDS]:
            _JOBS.pop(jid, None)


def _running():
    return sum(1 for j in _JOBS.values() if not j.done)


def _notify(job: Job):
    """Phone notification, only if the student isn't looking at the app right now."""
    if job.cancelled or time.time() - job.last_seen < WATCHING_SECONDS:
        return
    try:
        from webpush import notify_student

        if job.failed:
            payload = {"title": "Your lesson needs another try", "body": f'We couldn\'t finish "{job.topic}". Tap to try again.', "url": "/", "tag": f"lesson-{job.id}"}
        else:
            payload = {"title": "Your lesson is ready ✅", "body": f'"{job.topic}" is written. Tap to start reading.', "url": "/", "tag": f"lesson-{job.id}"}
        n = notify_student(job.student_id, payload)
        if n:
            log.info("Notified %s that %s is ready", job.student_id[:12], job.topic)
    except Exception as exc:
        log.info("Notification skipped: %s", str(exc)[:160])


def start_job(student_id: str, topic: str, make_events) -> Job:
    """make_events() returns the lesson's event generator. Runs it on its own thread."""
    _tidy()
    with _LOCK:
        # tapping "Teach me" twice for the same topic shouldn't write it twice
        for j in _JOBS.values():
            if j.student_id == student_id and not j.done and topic.strip().lower() in (j.asked, j.topic.lower()):
                return j
        # a new topic replaces the student's older unfinished lesson
        for j in _JOBS.values():
            if j.student_id == student_id and not j.done:
                j.cancelled = True
        if _running() >= MAX_RUNNING:
            raise HTTPException(status_code=503, detail="Lots of students are learning right now. Please try again in a minute.")
        job = Job(student_id, topic)
        _JOBS[job.id] = job

    def run():
        failed = False
        gen = None
        try:
            gen = make_events()
            for ev in gen:
                if job.cancelled:
                    break
                job.add(ev)
                if isinstance(ev, dict) and ev.get("type") == "error":
                    failed = True
        except Exception as exc:
            log.exception("Background lesson stopped")
            job.add({"type": "error", "detail": "Something went wrong while writing your lesson. Please try again.", "debug": str(exc)})
            failed = True
        finally:
            try:
                if gen is not None:
                    gen.close()
            except Exception:
                pass
            job.finish(failed)
            log.info("Lesson job %s %s: %s (%d parts, %.0fs)", job.id, "cancelled" if job.cancelled else ("failed" if failed else "done"), job.topic, len(job.events), job.finished - job.created)
            _notify(job)

    ctx = contextvars.copy_context()  # keep any per-request settings (e.g. cost caps) the lesson code relies on
    threading.Thread(target=ctx.run, args=(run,), daemon=True, name=f"lesson-{job.id}").start()
    return job


def _job_for(job_id: str, request: Request) -> Job:
    job = _JOBS.get(job_id)
    sid = request.headers.get("X-Student-Id", "")
    if not job or (job.student_id and sid and job.student_id != sid):
        raise HTTPException(status_code=404, detail="This lesson isn't on the server any more. Please tap Teach me again.")
    return job


@router.get("/api/lesson-jobs/latest")
def latest_job(request: Request):
    sid = request.headers.get("X-Student-Id", "")
    mine = sorted((j for j in _JOBS.values() if j.student_id == sid and not j.cancelled), key=lambda j: j.created, reverse=True)
    if not mine:
        return {"job": None}
    j = mine[0]
    return {"job": {"id": j.id, "topic": j.topic, "done": j.done, "failed": j.failed, "parts": len(j.events), "age": int(time.time() - j.created)}}


@router.get("/api/lesson-jobs/{job_id}")
def job_events(job_id: str, request: Request, after: int = 0, wait: float = 20):
    """The parts written since `after`. Waits (up to `wait` s) for news so the phone doesn't have to keep asking."""
    job = _job_for(job_id, request)
    job.last_seen = time.time()
    after = max(0, int(after))
    deadline = time.time() + max(0.0, min(float(wait), 25.0))
    with job.cond:
        while len(job.events) <= after and not job.done:
            left = deadline - time.time()
            if left <= 0:
                break
            job.cond.wait(timeout=left)
        events = job.events[after:]
        done = job.done
    job.last_seen = time.time()
    return {"events": events, "next": after + len(events), "done": done, "topic": job.topic}


@router.post("/api/lesson-jobs/{job_id}/cancel")
def cancel_job(job_id: str, request: Request):
    try:
        job = _job_for(job_id, request)
    except HTTPException:
        return {"ok": True}
    job.cancelled = True
    return {"ok": True}


# ------------------------------------------------------------------ phone notifications
class PushSubscription(BaseModel):
    subscription: dict


@router.get("/api/push/key")
def push_key():
    try:
        from webpush import vapid_keys

        return {"key": vapid_keys()[1]}
    except Exception as exc:
        log.warning("Notifications unavailable: %s", exc)
        raise HTTPException(status_code=503, detail="Notifications aren't available right now.")


@router.post("/api/push/subscribe")
def push_subscribe(req: PushSubscription, request: Request):
    from webpush import save_subscription

    sid = request.headers.get("X-Student-Id", "")
    if not sid:
        raise HTTPException(status_code=400, detail="Missing student id.")
    try:
        save_subscription(sid, req.subscription)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {"ok": True}


@router.post("/api/push/test")
def push_test(request: Request):
    """'Send me a test notification' button."""
    from webpush import notify_student

    sid = request.headers.get("X-Student-Id", "")
    n = notify_student(sid, {"title": "Notifications are on 🔔", "body": "We'll tell you when your lessons are ready.", "url": "/", "tag": "test"})
    return {"sent": n}