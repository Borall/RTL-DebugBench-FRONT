"""End-to-end metric checks against the RTL-DebugBench diagnosis contract."""

import json
import unittest

from benchscore import MAX_PREDICTION_BYTES, load_dataset, score_predictions


def jsonl(*records):
    return b"".join((json.dumps(row) + "\n").encode() for row in records)


def bug(lines, subtype="Data Flow Bug"):
    return {
        "bug_lineno": lines,
        "bug_type": {"level1": "Functional Bug", "level2": subtype},
        "bug_desc": "Input path is inverted during reset.",
        "fix_hint": "Use the original polarity.",
    }


def sample(gold, files=("a.sv",), pr_id=42):
    code = "\n".join(f"assign data_{i} = !d;" for i in range(10))
    task = {
        "repo": "team/rtl", "pr_id": pr_id, "rtl_files": list(files),
        "specs": [{"file": path, "spec": "Preserve data."} for path in files],
        "buggy_code": code, "lang": "sv", "commit_id": "b" * 40,
        "timestamp": "2026-01-01T00:00:00Z",
    }
    if len(files) > 1:
        task["buggy_files"] = [{"file": path, "code": code} for path in files]
    return {"input": task, "bug_info": gold}


def prediction(entries, task_id="team/rtl#42"):
    return {
        "task_id": task_id,
        "candidate_ranking": [{"bug_lineno": b["bug_lineno"]} for b in entries],
        "bug_info": entries,
    }


class ScoringTests(unittest.TestCase):
    def test_match_cardinality_precedes_iou(self):
        # A greedy choice for the first prediction would leave the second unmatched.
        dataset = load_dataset(jsonl(sample([bug([[1, 3]]), bug([[5, 5]])])))
        raw = jsonl(prediction([bug([[1, 5]]), bug([[2, 2]])]))
        result = score_predictions(raw, dataset)
        self.assertEqual(result["matched"], 2)
        self.assertEqual(result["f1"], 1)
        self.assertAlmostEqual(result["mean_line_iou"], (1 / 5 + 1 / 3) / 2, places=6)

    def test_overlap_cannot_count_twice_and_best_iou_wins(self):
        dataset = load_dataset(jsonl(sample([bug([[2, 2]])])))
        raw = jsonl(prediction([bug([[1, 2]], "Logic Operation Bug"), bug([[2, 2]])]))
        result = score_predictions(raw, dataset)
        self.assertEqual(result["type_accuracy"], 1)
        self.assertEqual(result["mean_line_iou"], 1)
        self.assertEqual(result["precision"], 0.5)
        self.assertAlmostEqual(result["f1"], 2 / 3, places=6)

    def test_multi_file_and_hit_rank_are_file_qualified(self):
        def position(path, lines):
            return [{"file": path, "lines": lines}]

        gold = [bug(position("a.sv", [[2, 2]])), bug(position("b.sv", [[5, 5]]))]
        multi = sample(gold, files=("a.sv", "b.sv"))
        multi["task_id"] = "two-files"
        dataset = load_dataset(jsonl(multi, sample([bug([[7, 7]])], pr_id=43)))
        entries = [bug(position("b.sv", [[2, 2], [5, 5]]))]
        raw = jsonl(prediction([], "team/rtl#43"), prediction(entries, "two-files"))
        result = score_predictions(raw, dataset)
        self.assertEqual((result["tasks"], result["gold"], result["matched"]), (2, 3, 1))
        self.assertEqual(result["hit_at_1"], 0)
        self.assertEqual(result["hit_at_5"], 0.5)
        self.assertAlmostEqual(result["type_accuracy"], 1 / 3, places=6)
        self.assertAlmostEqual(result["mean_line_iou"], 1 / 6, places=6)
        self.assertEqual(result["f1"], 0.5)

    def test_reject_malformed_or_incomplete_results(self):
        row = prediction([bug([[2, 3]])])
        dataset = load_dataset(jsonl(sample([bug([[2, 2]])])))
        invalid = [
            b"", b"{", b"\xff", b"x" * (MAX_PREDICTION_BYTES + 1),
            b'{"task_id":"a","task_id":"team/rtl#42","bug_info":[],"candidate_ranking":[]}',
            jsonl(row, row), jsonl({**row, "task_id": "unknown"}),
            jsonl({**row, "candidate_ranking": []}),
            jsonl({**row, "score": 1}), jsonl({**row, "task_id": []}),
            jsonl(prediction([bug([[2, 3]], [])])),
            jsonl(prediction([bug([[2, 3]], "Other")])),
            jsonl(prediction([bug([[2, 3]])] * 65)),
        ]
        for ranges in ([[0, 1]], [[True, 2]], [[3, 2]], [[1, 2], [2, 4]], [[1, 10**8]], []):
            invalid.append(jsonl(prediction([bug(ranges)])))
        for index, raw in enumerate(invalid):
            with self.subTest(index=index), self.assertRaises(ValueError):
                score_predictions(raw, dataset)
        second = sample([bug([[9, 9]])], pr_id=7)
        with self.assertRaises(ValueError):
            score_predictions(jsonl(row), load_dataset(jsonl(sample([]), second)))

    def test_bad_dataset_fails_at_load(self):
        gold = sample([bug([[1, 1]])])
        for raw in (b"", jsonl(gold, gold), jsonl(sample([bug([[1, 11]])]))):
            with self.assertRaises(ValueError):
                load_dataset(raw)


if __name__ == "__main__":
    unittest.main()
