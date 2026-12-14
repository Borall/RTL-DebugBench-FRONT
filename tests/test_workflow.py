import io
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from zipfile import ZipFile

from app import create_app
from benchmark import ROOT


def upload(raw, name="results.jsonl"):
    return io.BytesIO(raw), name


class Workflow(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.config = dict(DATABASE=self.root / "app.db", TESTING=True, ADMIN_TOKEN="x" * 32,
                           VERSION=None, DATASET=None)
        self.admin = {"Authorization": "Bearer " + self.config["ADMIN_TOKEN"]}
        self.client = create_app(self.config).test_client()
        self.results = self.client.get("/api/demo/results").data
        self.source = self.client.get("/api/demo/source").data
        self.meta = dict(agent="GateChecker", model="rules", team="test", version="demo-v1",
                         instructions="python agent.py tasks.jsonl results.jsonl")

    def submit(self, **kwargs):
        data = {**self.meta, "results": upload(self.results), **kwargs}
        if "github" not in data and "source" not in data:
            data["source"] = upload(self.source, "agent.zip")
        return self.client.post("/api/submissions", data=data)

    def create(self, **kwargs):
        response = self.submit(**kwargs)
        self.assertEqual(response.status_code, 201, response.data)
        receipt = response.json["receipt"]
        self.user = {"Authorization": "Bearer " + receipt}
        self.path = "/api/reviews/" + response.json["submission"]["id"] + "/"
        return response.json["submission"]

    def retest(self, data):
        return self.client.post(self.path + "retest", headers=self.admin, data={"results": upload(data)})

    def decision(self, action="publish", note=""):
        return self.client.post(self.path + action, headers=self.admin, json={"note": note})

    def board(self):
        return self.client.get("/api/leaderboard").json["items"]

    def test_demo_rerun_and_publish(self):
        record = self.create()
        self.assertEqual(record["status"], "pending")
        self.assertEqual(record["initial"]["f1"], 1)
        self.assertEqual(self.board(), [])
        self.assertEqual(self.decision().status_code, 409)
        self.assertEqual(self.client.get(self.path + "source", headers=self.admin).data, self.source)
        self.assertEqual(self.client.get(self.path + "results", headers=self.admin).data, self.results)
        self.assertEqual(self.retest(b'{}').status_code, 400)
        tasks = self.client.get("/api/tasks").data
        self.assertNotIn(b"bug_info", tasks)
        (self.root / "tasks.jsonl").write_bytes(tasks)
        # Only run our trusted local fixture, never a participant's archive.
        subprocess.run([sys.executable, str(ROOT / "demo/agent.py"), "tasks.jsonl", "run.jsonl"],
                       cwd=self.root, check=True, timeout=10)
        rerun = (self.root / "run.jsonl").read_bytes()
        result = self.retest(rerun).json
        self.assertEqual(result["status"], "retested")
        self.assertFalse(result["changed"])
        self.assertEqual(self.board(), [])
        self.assertEqual(self.decision().json["status"], "published")
        self.assertEqual(self.decision("reject", "oops").status_code, 409)
        self.assertEqual(self.retest(rerun).status_code, 409)
        self.client = create_app(self.config).test_client()
        public, = self.board()
        self.assertEqual(public["score"]["matched"], 2)
        self.assertEqual(set(public), {"id","agent","model","team","score","version","updated_at"})
        history = self.client.get("/api/status", headers=self.user).json["history"]
        self.assertEqual([e["status"] for e in history], ["pending", "retested", "published"])

    def test_bundled_demo_only(self):
        self.create()
        result = self.client.post(self.path + "demo-retest", headers=self.admin, json={})
        self.assertEqual(result.json["retest"]["f1"], 1)
        self.assertFalse(result.json["changed"])
        other = io.BytesIO()
        with ZipFile(other, "w") as z:
            z.writestr("agent.py", b"pass")
        self.create(source=upload(other.getvalue(), "agent.zip"))
        self.assertEqual(self.client.post(self.path+"demo-retest", headers=self.admin, json={}).status_code, 403)
        self.create(github="https://github.com/org/example", commit="a"*40)
        self.assertEqual(self.client.post(self.path+"demo-retest", headers=self.admin, json={}).status_code, 403)

    def test_unauthorized(self):
        self.create()
        for path in ("/api/reviews", self.path+"source", self.path+"results"):
            self.assertEqual(self.client.get(path, headers=self.user).status_code, 401)
        self.assertEqual(self.client.post(self.path + "publish").status_code, 401)
        self.assertEqual(self.client.get("/api/status").status_code, 401)
        for path in ("/demo/gold.jsonl", "/../var/bench.sqlite3", "/app.py", "/.env"):
            self.assertEqual(self.client.get(path).status_code, 404)

    def test_changed_retest(self):
        self.create()
        empty = self.client.get("/api/template").data
        self.assertTrue(self.retest(empty).json["changed"])
        self.assertEqual(self.decision().status_code, 400)
        self.assertEqual(self.decision(note="No detections on rerun").status_code, 200)
        self.assertEqual(self.client.get(self.path + "rerun", headers=self.admin).data, empty)
        self.assertEqual(self.board()[0]["score"]["f1"], 0)

    def test_github_and_reject(self):
        url = "https://github.com/team/example"
        self.assertEqual(self.submit(github=url, commit="main").status_code, 400)
        self.assertEqual(self.submit(github="https://example.com/team/repo", commit="b"*40).status_code, 400)
        item = self.create(github=url, commit="a" * 40)
        self.assertEqual(item["source_type"], "github")
        self.assertEqual(self.decision("reject").status_code, 400)
        self.assertEqual(self.decision("reject", "Cannot reproduce").json["status"], "rejected")
        self.assertEqual(self.retest(self.results).status_code, 409)
        self.assertEqual(self.board(), [])

    def test_validation(self):
        bad = io.BytesIO()
        with ZipFile(bad, "w") as z:
            z.writestr("../agent.py", b"pass")
        for data in (bad.getvalue(), b"not a zip"):
            self.assertEqual(self.submit(source=upload(data, "agent.zip")).status_code, 400)
        self.assertEqual(self.submit(source=None).status_code, 400)
        self.assertEqual(self.submit(version="stale").status_code, 409)
        self.assertEqual(self.submit(results=upload(b"x" * (8*1024**2+1))).status_code, 400)
        self.assertEqual(self.client.get("/api/reviews", headers=self.admin).json["items"], [])

    def test_dataset_version_lock(self):
        self.create()
        private = self.root / "private.jsonl"
        private.write_bytes((ROOT/"demo/gold.jsonl").read_bytes())
        cfg = {**self.config, "DATASET": private, "VERSION":"rtl-unit"}
        self.client = create_app(cfg).test_client()
        self.assertEqual(self.client.get("/api/demo/source").status_code, 404)
        self.assertEqual(self.client.get("/api/reviews", headers=self.admin).json["items"], [])
        self.assertEqual(self.client.get(self.path+"results", headers=self.admin).status_code, 404)
        private.write_bytes(b"  " + private.read_bytes())
        with self.assertRaisesRegex(ValueError, "changed"):
            create_app(cfg)


if __name__ == "__main__":
    unittest.main()
