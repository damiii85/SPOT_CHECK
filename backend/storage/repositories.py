"""SQLite persistence for conversation state, runs and visit reports."""
import json
from uuid import uuid4

from backend.events.publisher import utc_now
from backend.storage.database import connect


class ConcurrentSessionUpdate(Exception):
    pass


def get_session(path, session_id):
    with connect(path) as db:
        row = db.execute("SELECT state, revision FROM sessions WHERE id=?", (session_id,)).fetchone()
        return (json.loads(row["state"]), row["revision"]) if row else None


def save_run(path, session_id, run_id, state, analysis, revision):
    with connect(path) as db:
        if revision is None:
            db.execute("INSERT INTO sessions VALUES (?, ?, 1)", (session_id, json.dumps(state)))
        else:
            changed = db.execute(
                "UPDATE sessions SET state=?, revision=revision+1 WHERE id=? AND revision=?",
                (json.dumps(state), session_id, revision),
            )
            if not changed.rowcount:
                raise ConcurrentSessionUpdate()
        db.execute("INSERT INTO runs VALUES (?, ?, ?)", (run_id, session_id, json.dumps(analysis)))


def _report(row):
    item = dict(row)
    return {
        "report_id": item["id"], "run_id": item["run_id"], "title": item["title"],
        "memo": item["memo"], "created_at": item["created_at"], "updated_at": item["updated_at"],
        "visit_status": item.get("status") or "scheduled",
        "visit": {"candidate_id": item["candidate_id"], "date": item["visit_date"],
                  "start_time": item["start_time"] or None, "end_time": item["end_time"] or None},
        **({"analysis": json.loads(item["analysis"]), "listings": json.loads(item["listings"] or "[]")}
           if "analysis" in item else {}),
    }


def _report_row(db, report_id):
    return db.execute(
        """SELECT reports.*, runs.analysis, notes.status, notes.listings
           FROM reports JOIN runs ON runs.id=reports.run_id
           LEFT JOIN report_visit_notes AS notes ON notes.report_id=reports.id WHERE reports.id=?""",
        (report_id,),
    ).fetchone()


def report_detail(path, report_id):
    with connect(path) as db:
        row = _report_row(db, report_id)
        return _report(row) if row else None


def report_list(path, limit, offset):
    with connect(path) as db:
        total = db.execute("SELECT count(*) FROM reports").fetchone()[0]
        rows = db.execute(
            """SELECT reports.*, notes.status FROM reports
               LEFT JOIN report_visit_notes AS notes ON notes.report_id=reports.id
               ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?""", (limit, offset),
        )
        return {"items": [_report(row) for row in rows], "total": total}


def store_report(path, payload, report_id=None):
    now = utc_now()
    with connect(path) as db:
        db.execute("BEGIN IMMEDIATE")
        if report_id:
            current = _report_row(db, report_id)
            if current is None:
                raise LookupError("REPORT_NOT_FOUND")
            report = _report(current)
            report.update(payload)
        else:
            row = db.execute("SELECT analysis FROM runs WHERE id=?", (payload["run_id"],)).fetchone()
            if row is None:
                raise LookupError("RUN_NOT_FOUND")
            report_id = str(uuid4())
            report = {**payload, "analysis": json.loads(row["analysis"])}
        visit = report["visit"]
        if not any(visit["candidate_id"] == candidate["candidate_id"] for candidate in report["analysis"]["candidates"]):
            raise ValueError("INVALID_CANDIDATE")
        values = (
            report["title"], report.get("memo"), visit["candidate_id"], visit["date"],
            visit.get("start_time") or "", visit.get("end_time") or "",
        )
        if "created_at" in report:
            db.execute(
                "UPDATE reports SET title=?, memo=?, candidate_id=?, visit_date=?, start_time=?, end_time=?, updated_at=? WHERE id=?",
                (*values, now, report_id),
            )
        else:
            db.execute("INSERT INTO reports VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                       (report_id, report["run_id"], *values, now, now))
        db.execute(
            """INSERT INTO report_visit_notes(report_id, status, listings) VALUES (?, ?, ?)
               ON CONFLICT(report_id) DO UPDATE SET status=excluded.status, listings=excluded.listings""",
            (report_id, report.get("visit_status", "scheduled"), json.dumps(report.get("listings", []))),
        )
        conflicts = []
        if visit.get("start_time") and visit.get("end_time"):
            conflicts = db.execute(
                """SELECT reports.*, notes.status FROM reports
                   LEFT JOIN report_visit_notes AS notes ON notes.report_id=reports.id
                   WHERE visit_date=? AND start_time<? AND end_time>? AND id<>? ORDER BY start_time, id""",
                (visit["date"], visit["end_time"], visit["start_time"], report_id),
            )
        return {"report": _report(_report_row(db, report_id)), "conflicts": [_report(row) for row in conflicts]}


def delete_report(path, report_id):
    with connect(path) as db:
        return bool(db.execute("DELETE FROM reports WHERE id=?", (report_id,)).rowcount)
