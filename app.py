"""HTTP entry points for RTL-DebugBench."""
import hashlib
import hmac
import json
import os
import re

from flask import Flask, Response, g, jsonify, request, send_from_directory
from werkzeug.exceptions import HTTPException

from benchmark import Benchmark, MIB, ROOT, SITE, example_source
import storage
from tools.retest import validate_archive


def field(data, name, maximum=100, *, required=True):
    value = data.get(name, "")
    if not isinstance(value, str):
        raise ValueError(f"Invalid {name}.")
    value = value.strip()
    if required and not value:
        raise ValueError(f"Please provide {name}.")
    if len(value) > maximum or "\0" in value:
        raise ValueError(f"{name} must be at most {maximum} characters without nulls.")
    if name in ("agent", "model", "team") and not value.isprintable():
        raise ValueError(f"Use a single line of printable characters for {name}.")
    try:
        value.encode("utf-8")
    except UnicodeError:
        raise ValueError(f"Invalid Unicode in {name}.") from None
    return value


def uploaded(name, limit):
    parts = request.files.getlist(name)
    if len(parts) != 1 or not parts[0].filename:
        raise ValueError(f"Provide one {name} file.")
    raw = parts[0].read(limit * MIB + 1)
    if not raw or len(raw) > limit * MIB:
        raise ValueError(f"The {name} file must be nonempty and at most {limit} MiB.")
    return raw


def source_details():
    url = field(request.form, "github", 240, required=False)
    commit = field(request.form, "commit", 40, required=False)
    if request.files.get("source"):
        if url or commit:
            raise ValueError("Choose either a ZIP or a GitHub revision.")
        raw = uploaded("source", 20)
        validate_archive(raw)
        return raw, {"source_type": "zip", "sha256": hashlib.sha256(raw).hexdigest(),
                     "github": None, "commit": None}
    url = url.rstrip("/").removesuffix(".git")
    if not re.fullmatch(r"https://github\.com/[A-Za-z0-9-]{1,39}/[A-Za-z0-9_.-]{1,100}", url) or (
        url.split("/")[-1] in (".", "..")
    ):
        raise ValueError("Upload a ZIP or enter https://github.com/owner/repository.")
    if not re.fullmatch("[a-fA-F0-9]{40}", commit):
        raise ValueError("Enter the full 40-character Git commit SHA.")
    return None, {"source_type": "github", "github": url, "commit": commit.lower(), "sha256": None}


def attachment(data, name):
    return Response(data, mimetype="application/octet-stream", headers={
        "Content-Disposition": f'attachment; filename="{name}"',
    })


def by_task(raw):
    # Both inputs have already passed schema and uniqueness checks.
    return {item["task_id"]: item for item in map(json.loads, raw.splitlines())}


def bearer():
    scheme, _, value = request.headers.get("Authorization", "").partition(" ")
    return value if scheme.lower() == "bearer" else ""


def create_app(config=None):
    app = Flask(__name__, static_folder=None)
    app.config.from_mapping(
        DATABASE=os.getenv("RTL_DATABASE") or ROOT / "var/bench.sqlite3",
        DATASET=os.getenv("RTL_DATASET"), VERSION=os.getenv("RTL_VERSION"),
        ADMIN_TOKEN=os.getenv("RTL_ADMIN_TOKEN"),
        MAX_CONTENT_LENGTH=30 * MIB, MAX_FORM_PARTS=16, MAX_FORM_MEMORY_SIZE=MIB,
    )
    if config:
        app.config.update(config)
    token = app.config["ADMIN_TOKEN"] or ""
    if not re.fullmatch(r"[!-~]{24,256}", token):
        raise ValueError("RTL_ADMIN_TOKEN must contain 24–256 printable ASCII characters without spaces.")
    bench = Benchmark(app.config["DATASET"], app.config["VERSION"])
    demo_hash = hashlib.sha256(example_source()).hexdigest() if bench.demo else None
    db_path = storage.initialize(app.config["DATABASE"], bench.info)

    def db():
        if "db" not in g:
            g.db = storage.connect(db_path)
        return g.db

    @app.teardown_appcontext
    def close_db(error):
        connection = g.pop("db", None)
        if connection is not None:
            connection.close()

    @app.before_request
    def protect_reviews():
        if request.path == "/api/reviews" or request.path.startswith("/api/reviews/"):
            if not hmac.compare_digest(bearer().encode(), token.encode()):
                return jsonify(error="Reviewer token required or invalid."), 401
        if request.method == "POST" and request.headers.get("Sec-Fetch-Site") == "cross-site":
            return jsonify(error="Cross-site uploads are disabled."), 403

    @app.after_request
    def headers(response):
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Frame-Options"] = "DENY"
        if request.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.errorhandler(HTTPException)
    def http_error(error):
        return jsonify(error=error.description), error.code

    @app.errorhandler(ValueError)
    def invalid(error):
        return jsonify(error=str(error)), 400

    @app.errorhandler(storage.StateConflict)
    def conflict(error):
        return jsonify(error=str(error)), 409

    @app.get("/api/benchmark")
    def benchmark():
        return jsonify(bench.info)

    @app.get("/api/tasks")
    def tasks():
        return attachment(bench.tasks, "tasks.jsonl")

    @app.get("/api/template")
    def template():
        return attachment(bench.template, "results.jsonl")

    @app.get("/api/demo/<kind>")
    def sample(kind):
        if not bench.demo or kind not in ("source", "results"):
            return jsonify(error="Demo files are unavailable."), 404
        if kind == "source":
            return attachment(example_source(), "agent.zip")
        return attachment(bench.example_results(), "demo-results.jsonl")

    @app.get("/api/retest-guide")
    def guide():
        return Response((ROOT / "tools/RETEST.md").read_text(encoding="utf-8"), mimetype="text/plain")

    @app.post("/api/submissions")
    def submit():
        if field(request.form, "version") != bench.version:
            return jsonify(error="Benchmark version changed. Reload and download the current tasks."), 409
        meta = {key: field(request.form, key) for key in ("agent", "model", "team")}
        meta["instructions"] = field(request.form, "instructions", 4000)
        meta["version"] = bench.version
        raw = uploaded("results", 8)
        source, details = source_details()
        score = bench.score(raw)
        created = storage.add_submission(db(), {**meta, **details}, score, raw, source)
        return jsonify(created), 201

    @app.get("/api/status")
    def status():
        row = db().execute("SELECT * FROM submissions WHERE receipt_hash=?",
                           (storage.receipt_digest(bearer()),)).fetchone()
        if row is None:
            return jsonify(error="Invalid submission receipt."), 401
        result = storage.record(row)
        result["history"] = [dict(item) for item in db().execute(
            "SELECT status,note,created_at FROM events WHERE submission_id=? ORDER BY seq",
            (row["id"],))]
        return jsonify(result)

    @app.get("/api/leaderboard")
    def leaderboard():
        return jsonify(benchmark=bench.info, items=storage.leaderboard(db(), bench.version))

    @app.get("/api/reviews")
    def reviews():
        rows = db().execute("""
            SELECT * FROM submissions WHERE version=?
            ORDER BY CASE status WHEN 'pending' THEN 0 WHEN 'retested' THEN 1 ELSE 2 END, updated_at DESC
        """, (bench.version,))
        items = [storage.record(row) for row in rows]
        for item in items:
            item["bundled_demo"] = bench.demo and item["sha256"] == demo_hash
        return jsonify(items=items)

    @app.get("/api/reviews/<key>/<kind>")
    def download(key, kind):
        files = {"source": "agent.zip", "results": "submitted.jsonl", "rerun": "rerun.jsonl"}
        if kind not in files or not storage.get_record(db(), key, bench.version):
            return jsonify(error="Unknown artifact."), 404
        data = db().execute(f"SELECT {kind} FROM artifacts WHERE submission_id=?", (key,)).fetchone()[0]
        if data is None:
            return jsonify(error="No file stored for this artifact."), 404
        return attachment(data, files[kind])

    @app.post("/api/reviews/<key>/<action>")
    def review(key, action):
        row = storage.get_record(db(), key, bench.version)
        allowed = {"demo-retest": ("pending",), "retest": ("pending",), "publish": ("retested",), "reject": ("pending", "retested")}
        if not row or action not in allowed:
            return jsonify(error="Unknown submission or action."), 404
        if row["status"] not in allowed[action]:
            return jsonify(error="This action is unavailable in the current state. Reload the queue."), 409
        if action in ("retest", "demo-retest"):
            if action == "demo-retest":
                # Only use the trusted built-in rule set on synthetic tasks. Never import an upload.
                if not bench.demo or row["sha256"] != demo_hash:
                    return jsonify(error="Only the bundled demo ZIP can use this action."), 403
                raw = bench.example_results()
                note = "Reran the bundled demo Agent on the two synthetic tasks."
            else:
                note = field(request.form, "note", 2000, required=False)
                raw = uploaded("results", 8)
            score = bench.score(raw)
            original = db().execute("SELECT results FROM artifacts WHERE submission_id=?", (key,)).fetchone()[0]
            changed = by_task(original) != by_task(raw)
            return jsonify(storage.transition(db(), row, "retested", note,
                                              rerun=raw, score=score, changed=changed))
        body = request.get_json()
        if not isinstance(body, dict):
            raise ValueError("Expected a JSON object.")
        note = field(body, "note", 2000, required=action == "reject" or row["changed"])
        state = "published" if action == "publish" else "rejected"
        return jsonify(storage.transition(db(), row, state, note))

    @app.get("/")
    def home():
        return send_from_directory(SITE, "index.html")

    @app.get("/<path:filename>")
    def static_file(filename):
        return send_from_directory(SITE, filename)

    return app
