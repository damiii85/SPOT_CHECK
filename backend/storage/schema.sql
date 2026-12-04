CREATE TABLE IF NOT EXISTS sessions (
    id TEXT PRIMARY KEY,
    state TEXT NOT NULL,
    revision INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS runs (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES sessions(id),
    analysis TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS reports (
    id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES runs(id),
    title TEXT NOT NULL,
    memo TEXT,
    candidate_id TEXT NOT NULL,
    visit_date TEXT NOT NULL,
    start_time TEXT NOT NULL,
    end_time TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS reports_by_visit ON reports(visit_date, start_time, end_time);
CREATE TABLE IF NOT EXISTS report_visit_notes (
    report_id TEXT PRIMARY KEY REFERENCES reports(id) ON DELETE CASCADE,
    status TEXT NOT NULL CHECK(status IN ('scheduled', 'in_progress', 'completed')),
    listings TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS execution_events (
    session_id TEXT NOT NULL,
    run_id TEXT NOT NULL,
    sequence INTEGER NOT NULL,
    occurred_at TEXT NOT NULL,
    event TEXT NOT NULL,
    PRIMARY KEY(run_id, sequence)
);
CREATE INDEX IF NOT EXISTS events_by_session ON execution_events(session_id, occurred_at);
