import json
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from config import DATABASE_PATH


@contextmanager
def connection():
    conn = sqlite3.connect(DATABASE_PATH)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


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