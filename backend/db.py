import json
import os
import re
import sqlite3
import threading
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from config import DATABASE_PATH


# ---------------------------------------------------------------------------
# Where the data lives
#   - On your PC (no DATABASE_URL): a SQLite file, exactly as before.
#   - On the server: set DATABASE_URL to a Postgres database (Neon, Supabase, SnapDeploy add-on...).
#     Container files are wiped on every restart, so the server MUST use Postgres or testers, feedback,
#     progress and the lesson library disappear.
# All SQL in this project is written once, SQLite-style; _pg_sql() translates it for Postgres.
# ---------------------------------------------------------------------------
DATABASE_URL = os.getenv("DATABASE_URL", "").strip()
USING_POSTGRES = DATABASE_URL.startswith(("postgres://", "postgresql://"))

_PG_NOW = "to_char(now() at time zone 'utc', 'YYYY-MM-DD HH24:MI:SS')"
# tables with an automatic numeric id: INSERTs into them get "RETURNING id" so cur.lastrowid works
_SERIAL_TABLES = {
    "progress", "timetable", "learning_paths", "revision_queue", "mastery_events", "misconception_logs",
    "confidence_logs", "ai_usage", "feedback", "waitlist",
}


def _pg_sql(sql: str, has_params: bool) -> str:
    """Translate this project's SQLite SQL into Postgres SQL."""
    m = re.match(r"\s*PRAGMA\s+table_info\((\w+)\)", sql, re.I)
    if m:  # rows look like PRAGMA's: row[1] is the column name
        return (
            "SELECT ordinal_position, column_name FROM information_schema.columns "
            f"WHERE table_schema = current_schema() AND table_name = '{m.group(1).lower()}'"
        )
    q = re.sub(r"INTEGER\s+PRIMARY\s+KEY\s+AUTOINCREMENT", "SERIAL PRIMARY KEY", sql, flags=re.I)
    q = re.sub(r"\bREAL\b", "DOUBLE PRECISION", q)
    q = re.sub(
        r"datetime\('now',\s*'-(\d+) days'\)",
        lambda mm: f"to_char(now() at time zone 'utc' - interval '{mm.group(1)} days', 'YYYY-MM-DD HH24:MI:SS')",
        q,
    )
    q = re.sub(r"\bCURRENT_TIMESTAMP\b", _PG_NOW, q)  # same 'YYYY-MM-DD HH:MM:SS' text format as SQLite
    if has_params:
        q = q.replace("%", "%%").replace("?", "%s")
    return q


class _Row(tuple):
    """Behaves like sqlite3.Row: row[0], row['name'], dict(row), unpacking."""

    def __new__(cls, values, columns):
        obj = super().__new__(cls, values)
        obj._cols = columns
        return obj

    def __getitem__(self, key):
        if isinstance(key, str):
            return tuple.__getitem__(self, self._cols.index(key))
        return tuple.__getitem__(self, key)

    def keys(self):
        return list(self._cols)


class _PgCursor:
    def __init__(self, cur, lastrowid=None):
        self._cur = cur
        self.lastrowid = lastrowid
        self._cols = [d[0] for d in cur.description] if cur.description else []

    def fetchone(self):
        if not self._cols:
            return None
        r = self._cur.fetchone()
        return _Row(r, self._cols) if r is not None else None

    def fetchall(self):
        if not self._cols:
            return []
        return [_Row(r, self._cols) for r in self._cur.fetchall()]

    def __iter__(self):
        return iter(self.fetchall())


class _PgConnection:
    def __init__(self, raw):
        self.raw = raw

    def execute(self, sql, params=()):
        params = tuple(params) if params else None
        q = _pg_sql(sql, bool(params))
        ins = re.match(r"\s*INSERT\s+INTO\s+(\w+)", q, re.I)
        want_id = bool(ins) and ins.group(1).lower() in _SERIAL_TABLES and "RETURNING" not in q.upper()
        if want_id:
            q = q.rstrip().rstrip(";") + " RETURNING id"
        cur = self.raw.cursor()
        cur.execute(q, params)
        rid = None
        if want_id:
            row = cur.fetchone()
            rid = row[0] if row else None
        return _PgCursor(cur, rid)

    def commit(self):
        self.raw.commit()


_pg_pool = None
_pg_lock = threading.Lock()


def _pool():
    global _pg_pool
    with _pg_lock:
        if _pg_pool is None:
            import psycopg2.pool  # only needed on the server (see requirements.txt)

            _pg_pool = psycopg2.pool.ThreadedConnectionPool(1, 15, DATABASE_URL, connect_timeout=15)
    return _pg_pool


def _healthy_pg_connection():
    """Get a pooled connection, replacing it if the database closed it while idle (Neon does this)."""
    pool = _pool()
    for _ in range(3):
        raw = pool.getconn()
        try:
            if not raw.closed:
                cur = raw.cursor()
                cur.execute("SELECT 1")
                cur.fetchone()
                raw.rollback()
                return raw
        except Exception:
            pass
        pool.putconn(raw, close=True)
    raise RuntimeError("Could not connect to the database (DATABASE_URL). Check the address and that the database is awake.")


@contextmanager
def connection():
    if not USING_POSTGRES:
        conn = sqlite3.connect(DATABASE_PATH)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()
        return
    raw = _healthy_pg_connection()
    broken = False
    try:
        yield _PgConnection(raw)
        raw.commit()
    except Exception:
        try:
            raw.rollback()
        except Exception:
            broken = True
        raise
    finally:
        _pool().putconn(raw, close=broken or bool(raw.closed))


def database_kind() -> str:
    return "postgres" if USING_POSTGRES else f"sqlite ({DATABASE_PATH})"


def init_db():
    with connection() as db:
        db.execute('''CREATE TABLE IF NOT EXISTS progress (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            student_id TEXT NOT NULL, topic TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'started',
            score REAL,
            hint_count INTEGER NOT NULL DEFAULT 0,
            preferred_style TEXT NOT NULL DEFAULT 'worked_example',
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(student_id, topic))''')
        db.execute('''CREATE TABLE IF NOT EXISTS timetable (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            student_id TEXT NOT NULL, title TEXT NOT NULL,
            study_date TEXT NOT NULL, start_time TEXT NOT NULL,
            duration_minutes INTEGER NOT NULL, notes TEXT DEFAULT '')''')
        # Ensure new columns exist on older SQLite databases
        cols = {row[1] for row in db.execute("PRAGMA table_info(progress)").fetchall()}
        if "hint_count" not in cols:
            db.execute("ALTER TABLE progress ADD COLUMN hint_count INTEGER NOT NULL DEFAULT 0")
        if "preferred_style" not in cols:
            db.execute("ALTER TABLE progress ADD COLUMN preferred_style TEXT NOT NULL DEFAULT 'worked_example'")
    init_adaptive_tables()
    init_usage_and_cache_tables()


def save_progress(student_id, topic, status, score=None, hints_used=0, preferred_style=None):
    with connection() as db:
        row = db.execute(
            "SELECT score, hint_count, preferred_style FROM progress WHERE student_id=? AND topic=?",
            (student_id, topic),
        ).fetchone()
        if row is None:
            init_score = float(score) if score is not None else 20.0
            style = preferred_style or "worked_example"
            db.execute(
                '''INSERT INTO progress(student_id,topic,status,score,hint_count,preferred_style,updated_at)
                VALUES(?,?,?,?,?,?,CURRENT_TIMESTAMP)''',
                (student_id, topic, status, init_score, max(0, int(hints_used)), style),
            )
        else:
            new_score = float(score) if score is not None else (float(row["score"]) if row["score"] is not None else 20.0)
            new_hints = int(row["hint_count"] or 0) + max(0, int(hints_used))
            style = preferred_style or row["preferred_style"] or "worked_example"
            final_status = "mastered" if new_score >= 75.0 else status
            db.execute(
                '''UPDATE progress SET status=?, score=?, hint_count=?, preferred_style=?, updated_at=CURRENT_TIMESTAMP
                WHERE student_id=? AND topic=?''',
                (final_status, new_score, new_hints, style, student_id, topic),
            )


def adjust_topic_mastery(student_id, topic, delta=0.0, hints_used=0, preferred_style=None):
    with connection() as db:
        row = db.execute(
            "SELECT score, status FROM progress WHERE student_id=? AND topic=?",
            (student_id, topic),
        ).fetchone()
        base = float(row["score"]) if (row and row["score"] is not None) else 20.0
        updated = max(0.0, min(100.0, base + float(delta)))
        status = "mastered" if updated >= 75.0 else (row["status"] if row else "in_progress")
    save_progress(student_id, topic, status, score=updated, hints_used=hints_used, preferred_style=preferred_style)
    return updated


def get_progress(student_id):
    with connection() as db:
        rows = db.execute(
            "SELECT topic,status,score,hint_count,preferred_style,updated_at FROM progress WHERE student_id=? ORDER BY updated_at DESC",
            (student_id,),
        ).fetchall()
        return [dict(r) for r in rows]


def add_session(student_id, title, study_date, start_time, duration_minutes, notes):
    with connection() as db:
        cur = db.execute(
            "INSERT INTO timetable(student_id,title,study_date,start_time,duration_minutes,notes) VALUES(?,?,?,?,?,?)",
            (student_id, title, study_date, start_time, duration_minutes, notes),
        )
        return cur.lastrowid


def get_sessions(student_id):
    with connection() as db:
        rows = db.execute("SELECT * FROM timetable WHERE student_id=? ORDER BY study_date,start_time", (student_id,)).fetchall()
        return [dict(r) for r in rows]


def delete_session(student_id, session_id):
    with connection() as db:
        db.execute("DELETE FROM timetable WHERE id=? AND student_id=?", (session_id, student_id))


# Adaptive-learning additions. Existing progress and timetable data are preserved.
def init_adaptive_tables():
    with connection() as db:
        db.execute('''CREATE TABLE IF NOT EXISTS learning_paths (
            id INTEGER PRIMARY KEY AUTOINCREMENT, student_id TEXT NOT NULL,
            subject TEXT NOT NULL, goal TEXT NOT NULL, path_json TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(student_id, subject, goal))''')
        db.execute('''CREATE TABLE IF NOT EXISTS revision_queue (
            id INTEGER PRIMARY KEY AUTOINCREMENT, student_id TEXT NOT NULL,
            topic TEXT NOT NULL, due_date TEXT NOT NULL, interval_days INTEGER NOT NULL DEFAULT 1,
            repetitions INTEGER NOT NULL DEFAULT 0, last_score REAL,
            UNIQUE(student_id, topic))''')
        db.execute('''CREATE TABLE IF NOT EXISTS mastery_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT, student_id TEXT NOT NULL,
            topic TEXT NOT NULL, concept TEXT NOT NULL DEFAULT '',
            correct INTEGER NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)''')
        db.execute('''CREATE TABLE IF NOT EXISTS misconception_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            student_id TEXT NOT NULL,
            topic TEXT NOT NULL,
            tag TEXT NOT NULL,
            detail TEXT NOT NULL DEFAULT '',
            resolved INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)''')
        db.execute('''CREATE TABLE IF NOT EXISTS confidence_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            student_id TEXT NOT NULL,
            topic TEXT NOT NULL,
            confidence INTEGER NOT NULL,
            is_correct INTEGER NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)''')


def save_learning_path(student_id, subject, goal, path_json):
    with connection() as db:
        db.execute('''INSERT INTO learning_paths(student_id,subject,goal,path_json)
        VALUES(?,?,?,?) ON CONFLICT(student_id,subject,goal) DO UPDATE SET
        path_json=excluded.path_json, created_at=CURRENT_TIMESTAMP''',
        (student_id, subject, goal, path_json))


def get_learning_paths(student_id):
    with connection() as db:
        rows = db.execute('SELECT subject,goal,path_json,created_at FROM learning_paths WHERE student_id=? ORDER BY created_at DESC', (student_id,)).fetchall()
        return [{**dict(r), 'path': json.loads(r['path_json'])} for r in rows]


def schedule_revision(student_id, topic, days=1):
    due = (date.today() + timedelta(days=days)).isoformat()
    with connection() as db:
        db.execute('''INSERT INTO revision_queue(student_id,topic,due_date,interval_days,repetitions)
        VALUES(?,?,?,?,0) ON CONFLICT(student_id,topic) DO UPDATE SET
        due_date=excluded.due_date, interval_days=excluded.interval_days''',
        (student_id, topic, due, days))


def due_revisions(student_id):
    with connection() as db:
        rows = db.execute('''SELECT * FROM revision_queue WHERE student_id=? AND due_date<=?
        ORDER BY due_date ASC''', (student_id, date.today().isoformat())).fetchall()
        return [dict(r) for r in rows]


def review_revision(student_id, topic, score):
    with connection() as db:
        row = db.execute('SELECT interval_days,repetitions FROM revision_queue WHERE student_id=? AND topic=?', (student_id, topic)).fetchone()
        if row is None:
            interval, reps = 1, 0
        else:
            interval, reps = row['interval_days'], row['repetitions']
        if score >= 4:
            interval = min(60, max(2, interval * 2))
            reps += 1
        elif score >= 3:
            interval = max(2, interval + 1)
            reps += 1
        else:
            interval, reps = 1, 0
        due = (date.today() + timedelta(days=interval)).isoformat()
        db.execute('''INSERT INTO revision_queue(student_id,topic,due_date,interval_days,repetitions,last_score)
        VALUES(?,?,?,?,?,?) ON CONFLICT(student_id,topic) DO UPDATE SET due_date=excluded.due_date,
        interval_days=excluded.interval_days,repetitions=excluded.repetitions,last_score=excluded.last_score''',
        (student_id, topic, due, interval, reps, score))
        return {'topic': topic, 'due_date': due, 'interval_days': interval, 'repetitions': reps}


def record_mastery_event(student_id, topic, concept, correct):
    with connection() as db:
        db.execute('INSERT INTO mastery_events(student_id,topic,concept,correct) VALUES(?,?,?,?)',
                   (student_id, topic, concept or '', int(bool(correct))))


def get_mastery_summary(student_id):
    with connection() as db:
        rows = db.execute('''SELECT topic,concept,COUNT(*) attempts,SUM(correct) correct
        FROM mastery_events WHERE student_id=? GROUP BY topic,concept ORDER BY topic,concept''', (student_id,)).fetchall()
        return [{**dict(r), 'mastery': round((r['correct'] / r['attempts']) * 100) if r['attempts'] else 0} for r in rows]


def log_misconception(student_id, topic, tag, detail=""):
    with connection() as db:
        existing = db.execute(
            "SELECT id FROM misconception_logs WHERE student_id=? AND topic=? AND tag=? AND resolved=0",
            (student_id, topic, tag),
        ).fetchone()
        if not existing:
            db.execute(
                "INSERT INTO misconception_logs(student_id,topic,tag,detail,resolved) VALUES(?,?,?,?,0)",
                (student_id, topic, tag, detail or tag),
            )
    schedule_revision(student_id, topic, days=1)


def resolve_misconception(student_id, misconception_id):
    with connection() as db:
        db.execute(
            "UPDATE misconception_logs SET resolved=1 WHERE id=? AND student_id=?",
            (misconception_id, student_id),
        )


def log_confidence_check(student_id, topic, confidence, is_correct, misconception_tag=None, misconception_detail=""):
    conf = max(1, min(5, int(confidence)))
    ok = bool(is_correct)
    with connection() as db:
        db.execute(
            "INSERT INTO confidence_logs(student_id,topic,confidence,is_correct) VALUES(?,?,?,?)",
            (student_id, topic, conf, 1 if ok else 0),
        )
    record_mastery_event(student_id, topic, misconception_tag or "confidence-check", ok)
    delta = 14.0 if ok else (-9.0 if conf >= 4 else -4.0)
    adjust_topic_mastery(student_id, topic, delta=delta)
    if not ok and misconception_tag:
        log_misconception(student_id, topic, misconception_tag, misconception_detail)
    elif ok:
        schedule_revision(student_id, topic, days=3)


def clear_student_data(student_id):
    with connection() as db:
        for tbl in (
            "progress",
            "timetable",
            "learning_paths",
            "revision_queue",
            "mastery_events",
            "misconception_logs",
            "confidence_logs",
        ):
            db.execute(f"DELETE FROM {tbl} WHERE student_id=?", (student_id,))


def get_student_model(student_id):
    progress = get_progress(student_id)
    with connection() as db:
        misc_rows = db.execute(
            "SELECT id,topic,tag,detail,created_at FROM misconception_logs WHERE student_id=? AND resolved=0 ORDER BY created_at DESC",
            (student_id,),
        ).fetchall()
        conf_rows = db.execute(
            "SELECT topic,confidence,is_correct,created_at FROM confidence_logs WHERE student_id=? ORDER BY created_at DESC LIMIT 30",
            (student_id,),
        ).fetchall()

    misconceptions = [dict(r) for r in misc_rows]
    conf_logs = [dict(r) for r in conf_rows]
    overconfident_misses = sum(1 for c in conf_logs if int(c["confidence"]) >= 4 and int(c["is_correct"]) == 0)
    calibrated = sum(
        1
        for c in conf_logs
        if (int(c["confidence"]) >= 4 and int(c["is_correct"]) == 1)
        or (int(c["confidence"]) <= 2 and int(c["is_correct"]) == 0)
    )
    calibration_score = round((calibrated / len(conf_logs)) * 100) if conf_logs else 100

    return {
        "student_id": student_id,
        "progress": progress,
        "misconceptions": misconceptions,
        "confidence_logs": conf_logs,
        "calibration_score": calibration_score,
        "overconfident_misses": overconfident_misses,
        "due_reviews": due_revisions(student_id),
        "mastery_summary": get_mastery_summary(student_id),
        "timetable": get_sessions(student_id),
    }

# ---------------------------------------------------------------------------
# AI usage + spending (so the Claude budget can never be overspent)
# ---------------------------------------------------------------------------
def init_usage_and_cache_tables():
    with connection() as db:
        db.execute('''CREATE TABLE IF NOT EXISTS ai_usage (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            provider TEXT NOT NULL, model TEXT NOT NULL,
            input_tokens INTEGER NOT NULL DEFAULT 0, output_tokens INTEGER NOT NULL DEFAULT 0,
            cost_usd REAL NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)''')
        db.execute('''CREATE TABLE IF NOT EXISTS feedback (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            student_id TEXT, rating INTEGER, message TEXT, contact TEXT,
            page TEXT, topic TEXT, education_level TEXT,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)''')
        db.execute('''CREATE TABLE IF NOT EXISTS lesson_cache (
            cache_key TEXT PRIMARY KEY,
            topic TEXT NOT NULL,
            payload_json TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)''')


def record_ai_usage(provider, model, input_tokens, output_tokens, cost_usd):
    try:
        with connection() as db:
            db.execute(
                "INSERT INTO ai_usage(provider,model,input_tokens,output_tokens,cost_usd) VALUES(?,?,?,?,?)",
                (provider, model, int(input_tokens or 0), int(output_tokens or 0), float(cost_usd or 0)),
            )
    except Exception:
        pass  # usage logging must never break a lesson


def month_spend_usd(provider="anthropic"):
    with connection() as db:
        row = db.execute(
            "SELECT COALESCE(SUM(cost_usd),0) s FROM ai_usage WHERE provider=? AND created_at >= ?",
            (provider, date.today().replace(day=1).isoformat()),
        ).fetchone()
        return float(row["s"] or 0)


def usage_summary():
    with connection() as db:
        rows = db.execute(
            '''SELECT provider, model, COUNT(*) calls, SUM(input_tokens) input_tokens,
                      SUM(output_tokens) output_tokens, ROUND(CAST(SUM(cost_usd) AS NUMERIC), 4) cost_usd
               FROM ai_usage WHERE created_at >= ? GROUP BY provider, model''',
            (date.today().replace(day=1).isoformat(),),
        ).fetchall()
        lessons = db.execute("SELECT COUNT(*) n FROM lesson_cache").fetchone()["n"]
        return {"this_month": [dict(r) for r in rows], "lessons_in_library": lessons}


# ---------------------------------------------------------------------------
# Lesson library (a lesson generated once is instant for every later student)
# ---------------------------------------------------------------------------
def get_cached_lesson(cache_key, max_age_days=30):
    with connection() as db:
        row = db.execute(
            "SELECT payload_json, created_at FROM lesson_cache WHERE cache_key=? AND created_at >= ?",
            (cache_key, (datetime.now(timezone.utc) - timedelta(days=max_age_days)).strftime("%Y-%m-%d %H:%M:%S")),
        ).fetchone()
        return json.loads(row["payload_json"]) if row else None


def save_cached_lesson(cache_key, topic, payload):
    with connection() as db:
        db.execute(
            '''INSERT INTO lesson_cache(cache_key, topic, payload_json, created_at) VALUES(?,?,?,CURRENT_TIMESTAMP)
               ON CONFLICT(cache_key) DO UPDATE SET payload_json=excluded.payload_json, topic=excluded.topic,
               created_at=CURRENT_TIMESTAMP''',
            (cache_key, topic, json.dumps(payload, ensure_ascii=False)),
        )


def save_feedback(student_id, rating, message, contact, page, topic, education_level):
    with connection() as db:
        db.execute(
            "INSERT INTO feedback(student_id,rating,message,contact,page,topic,education_level) VALUES(?,?,?,?,?,?,?)",
            (student_id, rating, message, contact, page, topic, education_level),
        )


def feedback_report(limit=500):
    """Everything you need to judge the student trial: feedback, average rating, active students, top topics."""
    with connection() as db:
        rows = [dict(r) for r in db.execute("SELECT * FROM feedback ORDER BY id DESC LIMIT ?", (int(limit),))]
        avg = db.execute("SELECT AVG(rating), COUNT(*) FROM feedback WHERE rating IS NOT NULL").fetchone()
        students = db.execute("SELECT COUNT(DISTINCT student_id) FROM progress").fetchone()[0]
        active_7d = db.execute(
            "SELECT COUNT(DISTINCT student_id) FROM progress WHERE updated_at >= datetime('now','-7 days')"
        ).fetchone()[0]
        top = [dict(r) for r in db.execute(
            "SELECT MIN(topic) AS topic, COUNT(*) AS students FROM progress GROUP BY lower(topic) ORDER BY students DESC LIMIT 15"
        )]
        lessons = db.execute("SELECT COUNT(*) FROM lesson_cache WHERE cache_key NOT LIKE 'route|%' AND cache_key NOT LIKE 'map|%' AND cache_key NOT LIKE 'games|%'").fetchone()[0]
    return {
        "average_rating": round(avg[0], 2) if avg[0] is not None else None,
        "ratings": avg[1],
        "students_total": students,
        "students_last_7_days": active_7d,
        "lessons_in_library": lessons,
        "top_topics": top,
        "feedback": rows,
    }