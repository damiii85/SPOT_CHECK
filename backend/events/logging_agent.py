"""Persist and retrieve the public execution events without using an LLM."""
import json

from backend.storage.database import connect


class LogSubscriber:
    """Buffer the published events until the associated run has been saved."""

    def __init__(self):
        self.events = []

    def collect(self, event):
        self.events.append(event)


def save_events(path, events):
    with connect(path) as db:
        db.executemany("INSERT INTO execution_events VALUES (?, ?, ?, ?, ?)", (
            (event["session_id"], event["run_id"], event["sequence"], event["occurred_at"], json.dumps(event))
            for event in events
        ))


def list_logs(path, limit, offset):
    with connect(path) as db:
        total = db.execute("SELECT count(DISTINCT session_id) FROM execution_events").fetchone()[0]
        rows = db.execute(
            """SELECT session_id, count(*) AS event_count, max(occurred_at) AS updated_at
               FROM execution_events GROUP BY session_id ORDER BY updated_at DESC, session_id
               LIMIT ? OFFSET ?""", (limit, offset),
        )
        return {"items": [dict(row) for row in rows], "total": total}


def read_log(path, session_id):
    with connect(path) as db:
        rows = db.execute(
            """SELECT event FROM execution_events WHERE session_id=?
               ORDER BY min(occurred_at) OVER (PARTITION BY run_id), run_id, sequence""",
            (session_id,),
        )
        return [json.loads(row[0]) for row in rows]


def delete_log(path, session_id):
    with connect(path) as db:
        return bool(db.execute("DELETE FROM execution_events WHERE session_id=?", (session_id,)).rowcount)
