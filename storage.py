"""SQLite data access. Scores, artifacts and state transitions commit together."""
import hashlib
import json
import secrets
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from benchmark import ROOT, SITE


class StateConflict(Exception):
    pass


def connect(path):
    db = sqlite3.connect(path, timeout=10)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    return db


def initialize(path, info):
    path = Path(path).resolve()
    if path.is_relative_to(SITE):
        raise ValueError("Choose a database outside the static site.")
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(connect(path)) as db, db:
        db.executescript((ROOT / "schema.sql").read_text(encoding="utf-8"))
        db.execute("""
            INSERT INTO benchmarks(version,fingerprint,scoring_version,demo,tasks)
            VALUES (:version,:fingerprint,:scoring_version,:demo,:tasks)
            ON CONFLICT(version) DO NOTHING
        """, info)
        row = db.execute("SELECT * FROM benchmarks WHERE version=?", (info["version"],)).fetchone()
        if any(row[key] != info[key] for key in row.keys()):
            raise ValueError("Dataset or scorer has changed. Choose a new RTL_VERSION.")
    return path


def timestamp():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def receipt_digest(receipt):
    return hashlib.sha256(receipt.encode()).hexdigest()


def record(row):
    if row is None:
        return None
    data = dict(row)
    data.pop("receipt_hash", None)
    for key in ("initial", "retest"):
        if data[key] is not None:
            data[key] = json.loads(data[key])
    if data["changed"] is not None:
        data["changed"] = bool(data["changed"])
    return data


def get_record(db, submission_id, version):
    return record(db.execute(
        "SELECT * FROM submissions WHERE id=? AND version=?", (submission_id, version)
    ).fetchone())


def add_submission(db, meta, score, results, source):
    receipt = secrets.token_urlsafe(32)
    key = uuid4().hex
    now = timestamp()
    with db:
        db.execute("""
            INSERT INTO submissions(id,receipt_hash,version,agent,model,team,instructions,
              source_type,github,"commit",sha256,status,initial,created_at,updated_at)
            VALUES (:id,:receipt_hash,:version,:agent,:model,:team,:instructions,
              :source_type,:github,:commit,:sha256,'pending',:initial,:now,:now)
        """, {**meta, "id": key, "receipt_hash": receipt_digest(receipt),
              "initial": json.dumps(score), "now": now})
        db.execute("INSERT INTO artifacts(submission_id,results,source) VALUES (?,?,?)",
                   (key, results, source))
        db.execute("INSERT INTO events(submission_id,status,note,created_at) VALUES (?,'pending','',?)",
                   (key, now))
        submission = get_record(db, key, meta["version"])
    return {"receipt": receipt, "submission": submission}


def transition(db, previous, status, note, *, rerun=None, score=None, changed=None):
    # A stale reviewer must never overwrite an intervening decision.
    now = timestamp()
    key = previous["id"]
    with db:
        result = db.execute("""
            UPDATE submissions SET status=?,note=?,updated_at=?,
                retest=coalesce(?,retest),changed=coalesce(?,changed)
            WHERE id=? AND version=? AND status=?
        """, (status, note, now, json.dumps(score) if score is not None else None,
              changed, key, previous["version"], previous["status"]))
        if result.rowcount != 1:
            raise StateConflict("Another reviewer updated this record. Reload the queue.")
        if rerun is not None:
            db.execute("UPDATE artifacts SET rerun=? WHERE submission_id=?", (rerun, key))
        db.execute("INSERT INTO events(submission_id,status,note,created_at) VALUES (?,?,?,?)",
                   (key, status, note, now))
        updated = get_record(db, key, previous["version"])
    return updated


def leaderboard(db, version):
    rows = db.execute("""
        SELECT id,agent,team,model,version,retest,updated_at FROM submissions
        WHERE version=? AND status='published'
        ORDER BY updated_at,id
    """, (version,))
    items = []
    for row in rows:
        entry = dict(row)
        entry["score"] = json.loads(entry.pop("retest"))
        items.append(entry)
    return sorted(items, key=lambda item: item["score"]["f1"], reverse=True)
