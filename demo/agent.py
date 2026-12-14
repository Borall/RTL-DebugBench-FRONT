"""A small rule-based demonstration for the two bundled RTL tasks."""
import json
import sys
from pathlib import Path


def diagnose(task):
    source = task["input"]
    files = source.get("buggy_files") or [
        {"file": source["rtl_files"][0], "code": source["buggy_code"]}
    ]
    diagnoses = []
    for item in files:
        for line, text in enumerate(item["code"].splitlines(), 1):
            if "assign both = a | b;" in text:
                kind = "Logic Operation Bug"
                reason = "With one input high, OR raises both even though both inputs must be high."
                hint = "Require both inputs to be asserted."
            elif "assign ready = full;" in text:
                kind = "General Control Flow Bug"
                reason = "A full buffer signals ready and allows an invalid transfer."
                hint = "Assert ready only when the buffer has room."
            else:
                continue
            location = [[line, line]]
            if len(files) > 1:
                location = [{"file": item["file"], "lines": location}]
            diagnoses.append({
                "bug_lineno": location,
                "bug_type": {"level1": "Functional Bug", "level2": kind},
                "bug_desc": reason,
                "fix_hint": hint,
            })
    return {
        "task_id": task["task_id"],
        "candidate_ranking": [{"bug_lineno": bug["bug_lineno"]} for bug in diagnoses],
        "bug_info": diagnoses,
    }


if __name__ == "__main__":
    with Path(sys.argv[1]).open(encoding="utf-8") as tasks, Path(sys.argv[2]).open(
        "w", encoding="utf-8", newline="\n"
    ) as output:
        for row in tasks:
            print(json.dumps(diagnose(json.loads(row))), file=output)
