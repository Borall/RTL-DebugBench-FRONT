PRAGMA journal_mode = WAL;
CREATE TABLE IF NOT EXISTS benchmarks (
    version TEXT PRIMARY KEY,
    fingerprint TEXT NOT NULL,
    scoring_version TEXT NOT NULL,
    demo INTEGER NOT NULL,
    tasks INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS submissions (
    id TEXT PRIMARY KEY,
    receipt_hash TEXT UNIQUE NOT NULL,
    version TEXT NOT NULL REFERENCES benchmarks(version),
    agent TEXT NOT NULL,
    model TEXT NOT NULL,
    team TEXT NOT NULL,
    instructions TEXT NOT NULL,
    source_type TEXT NOT NULL CHECK (source_type IN ('zip', 'github')),
    github TEXT,
    "commit" TEXT,
    sha256 TEXT,
    status TEXT NOT NULL CHECK (status IN ('pending','retested','published','rejected')),
    initial TEXT NOT NULL,
    retest TEXT,
    changed INTEGER,
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    CHECK ((source_type='zip' AND sha256 IS NOT NULL AND github IS NULL AND "commit" IS NULL)
        OR (source_type='github' AND sha256 IS NULL AND github IS NOT NULL AND "commit" IS NOT NULL)),
    CHECK (status NOT IN ('retested','published') OR retest IS NOT NULL)
);
CREATE INDEX IF NOT EXISTS by_version ON submissions(version,status,created_at);

-- Keeping the uploaded files in a separate table avoids loading blobs for list views.
CREATE TABLE IF NOT EXISTS artifacts (
    submission_id TEXT PRIMARY KEY REFERENCES submissions(id),
    source BLOB,
    results BLOB NOT NULL,
    rerun BLOB
);

CREATE TABLE IF NOT EXISTS events (
    seq INTEGER PRIMARY KEY,
    submission_id TEXT NOT NULL REFERENCES submissions(id),
    status TEXT NOT NULL,
    note TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS event_history ON events(submission_id,seq);
