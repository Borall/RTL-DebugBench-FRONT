"""Load server-owned labels and export only the public task contract."""
import hashlib
import io
import json
import re
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from benchscore import load_dataset, score_predictions
from demo.agent import diagnose

ROOT = Path(__file__).resolve().parent
SITE = ROOT / "site"
SCORING_VERSION = "entry-v1"
MIB = 1024 * 1024


def jsonl(records):
    return b"".join((json.dumps(row, ensure_ascii=False) + "\n").encode() for row in records)


def public_task(task_id, record):
    source = record["input"]
    data = {key: source[key] for key in (
        "repo", "pr_id", "lang", "rtl_files", "commit_id", "timestamp", "buggy_code"
    ) if key in source}
    data["specs"] = [{"file": item["file"], "spec": item["spec"]} for item in source["specs"]]
    if "buggy_files" in source:
        data["buggy_files"] = [
            {"file": item["file"], "code": item["code"]} for item in source["buggy_files"]
        ]
    return {"task_id": task_id, "input": data}


class Benchmark:
    def __init__(self, dataset_path=None, version=None):
        self.demo = not dataset_path
        if self.demo:
            if version and version != "demo-v1":
                raise ValueError("Set RTL_DATASET for a custom benchmark version.")
            version = "demo-v1"
            path = ROOT / "demo/gold.jsonl"
        else:
            path = Path(dataset_path).resolve()
            if path.is_relative_to(SITE) or path.is_relative_to(ROOT / "demo"):
                raise ValueError("Keep the labeled dataset outside the website and demo directories.")
            if not version or version.lower().startswith("demo"):
                raise ValueError("Set a unique, non-demo RTL_VERSION for the labeled dataset.")
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}", version):
            raise ValueError("Use a short version name, for example rtl-2026.12.")
        if path.stat().st_size > 256 * MIB:
            raise ValueError("Dataset exceeds 256 MiB.")
        raw = path.read_bytes()
        self.version = version
        self.records = load_dataset(raw)
        self.info = {
            "version": version, "demo": self.demo, "tasks": len(self.records),
            "fingerprint": hashlib.sha256(raw).hexdigest(),
            "scoring_version": SCORING_VERSION, "max_result_mb": 8, "max_source_mb": 20,
        }
        self.tasks = jsonl(public_task(key, record) for key, record in self.records.items())
        self.template = jsonl(
            {"task_id": key, "candidate_ranking": [], "bug_info": []} for key in self.records
        )

    def score(self, raw):
        return score_predictions(raw, self.records)

    def example_results(self):
        if not self.demo:
            raise ValueError("Examples are available in demo mode only.")
        return jsonl(diagnose(json.loads(line)) for line in self.tasks.splitlines())


def example_source():
    output = io.BytesIO()
    with ZipFile(output, "w", compression=ZIP_DEFLATED) as package:
        package.writestr(ZipInfo("agent.py"), (ROOT / "demo/agent.py").read_bytes(), compress_type=ZIP_DEFLATED)
    return output.getvalue()
