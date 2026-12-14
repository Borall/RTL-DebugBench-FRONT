"""RTL-DebugBench JSONL validation and diagnosis metrics (standard library only).

The public output contract and metric denominators follow
rtl-benchmark-build/agent/experiments/agent_baseline.md. Matching is at the
independent root-cause (entry) level. Hit@K counts individual ranked hunks.
"""
from __future__ import annotations

from collections import Counter
from io import BytesIO
import json
from math import lcm
from typing import Iterator


MAX_PREDICTION_BYTES = 8 * 1024 * 1024
MAX_DATASET_BYTES = 256 * 1024 * 1024
MAX_ENTRIES = 64
MAX_GOLD_ENTRIES = 20
MAX_HUNKS = 64
BUG_TYPES = frozenset({
    ("Functional Bug", "Logic Operation Bug"),
    ("Functional Bug", "State Machine Control Flow Bug"),
    ("Functional Bug", "General Control Flow Bug"),
    ("Functional Bug", "Data Flow Bug"),
    ("Functional Bug", "Boundary Condition Bug"),
    ("Functional Bug", "Exception Scenario Bug"),
    ("Non-functional Bug", "Configuration Bug"),
    ("Non-functional Bug", "Syntax Error"),
})
Hunk = tuple[str, int, int]
Location = tuple[Hunk, ...]


def _unique_object(pairs: list[tuple]) -> dict:
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("Duplicate JSON keys")
    return obj


def _invalid_constant(value: str):
    raise ValueError("Invalid number")


def _records(raw: bytes, *, reference: bool) -> Iterator[tuple[int, dict]]:
    limit = MAX_DATASET_BYTES if reference else MAX_PREDICTION_BYTES
    if not isinstance(raw, bytes) or not raw or len(raw) > limit:
        raise ValueError(f"JSONL must contain 1 to {limit} bytes.")
    for line_number, line in enumerate(BytesIO(raw), 1):
        if len(line) > (32 * 1024 * 1024 if reference else 256 * 1024):
            raise ValueError(f"JSONL line {line_number} is too large.")
        try:
            text = line.decode("utf-8-sig" if line_number == 1 else "utf-8")
            record = json.loads(text, object_pairs_hook=_unique_object,
                                parse_constant=_invalid_constant)
        except (ValueError, RecursionError):
            raise ValueError(f"Invalid UTF-8 JSON on line {line_number}.") from None
        if not isinstance(record, dict):
            raise ValueError(f"JSONL line {line_number} must be an object.")
        yield line_number, record


def _text(value, limit: int) -> bool:
    if not isinstance(value, str) or not 0 < len(value) <= limit or not value.strip():
        return False
    try:
        value.encode("utf-8")  # Escaped unpaired surrogates can survive json.loads.
    except UnicodeEncodeError:
        return False
    return True


def _line_counts(task: dict) -> dict[str, int]:
    paths = task.get("rtl_files")
    code = task.get("buggy_code")
    if (not isinstance(paths, list) or not 1 <= len(paths) <= 256
            or not all(_text(path, 1024) for path in paths) or len(set(paths)) != len(paths)):
        raise ValueError("input.rtl_files must contain unique target paths.")
    if not _text(code, 10_000_000):
        raise ValueError("Expected input.buggy_code with pre-merge RTL.")
    if len(paths) == 1 and "buggy_files" not in task:
        return {paths[0]: len(code.splitlines())}
    files = task.get("buggy_files")
    if not isinstance(files, list) or len(files) != len(paths):
        raise ValueError("Expected one input.buggy_files entry per target.")
    counts = {}
    for path, item in zip(paths, files):
        if (not isinstance(item, dict) or set(item) != {"file", "code"}
                or item["file"] != path or not _text(item["code"], 10_000_000)):
            raise ValueError("input.buggy_files must follow input.rtl_files.")
        counts[path] = len(item["code"].splitlines())
    if files[0]["code"] != code:
        raise ValueError("input.buggy_code must match the first source file.")
    return counts


def _location(raw, counts: dict[str, int]) -> Location:
    if not isinstance(raw, list) or not 1 <= len(raw) <= MAX_HUNKS:
        raise ValueError("bug_lineno must be a nonempty list of up to 64 locations.")
    if len(counts) == 1:
        raw = [{"file": next(iter(counts)), "lines": raw}]
    hunks = []
    seen = set()
    for location in raw:
        if not isinstance(location, dict) or set(location) != {"file", "lines"}:
            raise ValueError("Multi-file locations require file and lines.")
        path, ranges = location["file"], location["lines"]
        if not isinstance(path, str) or path not in counts or path in seen:
            raise ValueError("Unknown or duplicate file in bug_lineno.")
        seen.add(path)
        if not isinstance(ranges, list) or not 1 <= len(ranges) <= MAX_HUNKS - len(hunks):
            raise ValueError("Each location needs 1 to 64 total ranges.")
        previous = 0
        for pair in ranges:
            if (not isinstance(pair, list) or len(pair) != 2
                    or any(type(number) is not int for number in pair)):
                raise ValueError("Each line range must be [start, end] with integers.")
            start, end = pair
            if not previous < start <= end <= counts[path]:
                raise ValueError("Expected sorted, disjoint, one-based ranges within the file.")
            hunks.append((path, start, end))
            previous = end
    return tuple(hunks)


def _entries(values, counts: dict, *, ranking=False, gold=False) -> list[Location]:
    limit = MAX_GOLD_ENTRIES if gold else MAX_ENTRIES
    if not isinstance(values, list) or len(values) > limit:
        raise ValueError(f"Expected an array with at most {limit} entries.")
    expected = {"bug_lineno"} if ranking else {"bug_lineno", "bug_type", "bug_desc", "fix_hint"}
    positions = []
    for index, item in enumerate(values):
        if not isinstance(item, dict) or set(item) != expected:
            raise ValueError(f"Entry {index + 1} requires exactly {', '.join(sorted(expected))}.")
        positions.append(_location(item["bug_lineno"], counts))
        if ranking:
            continue
        label = item["bug_type"]
        if (not isinstance(label, dict) or set(label) != {"level1", "level2"}
                or not all(isinstance(v, str) for v in label.values())
                or (label["level1"], label["level2"]) not in BUG_TYPES):
            raise ValueError(f"Entry {index + 1} has an invalid bug_type pair.")
        if not all(_text(item[key], 16_384) for key in ("bug_desc", "fix_hint")):
            raise ValueError("bug_desc and fix_hint must each contain 1 to 16384 characters.")
    return positions


def load_dataset(raw: bytes) -> dict[str, dict]:
    """Read an export_dataset JSONL file; keep reference answers server-side."""
    dataset = {}
    for number, record in _records(raw, reference=True):
        if set(record) - {"input", "bug_info", "task_id"} or not isinstance(record.get("input"), dict):
            raise ValueError(f"Invalid dataset fields on line {number}.")
        task = record["input"]
        if any(key in task and not _text(task[key], 256)
               for key in ("repo", "lang", "commit_id", "timestamp")):
            raise ValueError(f"Invalid public task metadata on dataset line {number}.")
        if "pr_id" in task and (type(task["pr_id"]) is not int or task["pr_id"] < 1):
            raise ValueError(f"Invalid input.pr_id on dataset line {number}.")
        task_id = record.get("task_id")
        if "task_id" not in record:
            repo, pr = task.get("repo"), task.get("pr_id")
            if repo is None or pr is None:
                raise ValueError(f"Missing input.repo or input.pr_id on line {number}.")
            task_id = f"{repo}#{pr}"
        if (not _text(task_id, 200) or not task_id.isprintable()
                or task_id != task_id.strip() or task_id in dataset):
            raise ValueError(f"Duplicate or invalid task_id on dataset line {number}.")
        specs = task.get("specs")
        if (not isinstance(specs, list) or not specs
                or any(not isinstance(spec, dict) or set(spec) != {"file", "spec"}
                       or not _text(spec["file"], 1024) or not _text(spec["spec"], 10_000_000)
                       for spec in specs)):
            raise ValueError(f"Invalid input.specs on dataset line {number}.")
        try:
            _entries(record.get("bug_info"), _line_counts(task), gold=True)
        except ValueError as exc:
            raise ValueError(f"Dataset line {number}: {exc}") from None
        dataset[task_id] = record
    if not any(row["bug_info"] for row in dataset.values()):
        raise ValueError("The dataset must include at least one annotated root cause.")
    return dataset


def _intersection(left: Location, right: Location) -> int:
    """Count shared source lines from sorted ranges without expanding huge sets."""
    i = j = total = 0
    while i < len(left) and j < len(right):
        path_a, start_a, end_a = left[i]
        path_b, start_b, end_b = right[j]
        if path_a == path_b:
            total += max(0, min(end_a, end_b) - max(start_a, start_b) + 1)
        if (path_a, end_a) <= (path_b, end_b):
            i += 1
        else:
            j += 1
    return total


def _assignment(weights: list[list[int]]) -> list[tuple[int, int]]:
    """Hungarian assignment: one column per row. Columns include 'unmatched' slots."""
    rows, cols = len(weights), len(weights[0])
    row_cost = [0] * (rows + 1)
    col_cost = [0] * (cols + 1)
    owner = [0] * (cols + 1)
    previous = [0] * (cols + 1)
    # Index 0 is a temporary column for each augmenting path.
    for row in range(1, rows + 1):
        owner[0] = row
        slack = [float("inf")] * (cols + 1)
        used = [False] * (cols + 1)
        col = 0
        while owner[col]:
            used[col] = True
            current = owner[col]
            step = float("inf")
            for option in range(1, cols + 1):
                if used[option]:
                    continue
                cost = -weights[current - 1][option - 1] - row_cost[current] - col_cost[option]
                if cost < slack[option]:
                    slack[option] = cost
                    previous[option] = col
                if slack[option] < step:
                    step, next_col = slack[option], option
            for index in range(cols + 1):
                if used[index]:
                    row_cost[owner[index]] += step
                    col_cost[index] -= step
                else:
                    slack[index] -= step
            col = next_col
        while col:
            owner[col] = owner[previous[col]]
            col = previous[col]
    return [(r - 1, c - 1) for c, r in enumerate(owner[1:], 1) if r and weights[r - 1][c - 1]]


def _match(predicted: list[Location], gold: list[Location]) -> list[tuple[int, int, float]]:
    if not predicted or not gold:
        return []
    predicted = [tuple(sorted(entry)) for entry in predicted]
    gold = [tuple(sorted(entry)) for entry in gold]
    lengths = {entry: sum(b - a + 1 for _, a, b in entry) for entry in predicted + gold}
    overlaps = {}
    for i, pred in enumerate(predicted):
        for j, ref in enumerate(gold):
            common = _intersection(pred, ref)
            if common:
                overlaps[i, j] = (common, lengths[pred] + lengths[ref] - common)
    if not overlaps:
        return []
    # Lexicographic objective: overlap count, total IoU, then earlier (prediction, gold)
    # indices. A common denominator avoids changing an exact tie by float rounding.
    scale = lcm(*(union for _, union in overlaps.values()))
    base = len(gold) + 1
    tie_scale = base ** len(predicted)
    weights = [[0] * max(len(predicted), len(gold)) for _ in gold]
    for (i, j), (common, union) in overlaps.items():
        iou = common * (scale // union)
        tie = (len(gold) - j) * base ** (len(predicted) - i - 1)
        weights[j][i] = (base * scale + iou) * tie_scale + tie
    matches = []
    for j, i in _assignment(weights):
        common, union = overlaps[i, j]
        matches.append((i, j, common / union))
    return matches


def score_predictions(raw: bytes, dataset: dict) -> dict[str, int | float]:
    """Return aggregate metrics only. Neither per-task scores nor Gold leave this function."""
    seen = set()
    predicted = gold = matched = correct = hit1 = hit5 = 0
    iou_sum = 0.0
    for number, row in _records(raw, reference=False):
        task_id = row.get("task_id")
        if set(row) != {"task_id", "candidate_ranking", "bug_info"}:
            raise ValueError(f"Line {number} requires task_id, candidate_ranking and bug_info.")
        if not isinstance(task_id, str) or task_id not in dataset or task_id in seen:
            raise ValueError(f"Unknown or duplicate task_id on line {number}.")
        seen.add(task_id)
        reference = dataset[task_id]
        counts = _line_counts(reference["input"])
        try:
            ranking = _entries(row["candidate_ranking"], counts, ranking=True)
            accepted = _entries(row["bug_info"], counts)
            if Counter(accepted) - Counter(ranking):
                raise ValueError("Each bug_info location must occur in candidate_ranking.")
        except ValueError as exc:
            raise ValueError(f"Line {number}: {exc}") from None
        expected = _entries(reference["bug_info"], counts, gold=True)
        pairs = _match(accepted, expected)
        predicted += len(accepted)
        gold += len(expected)
        matched += len(pairs)
        for i, j, iou in pairs:
            iou_sum += iou
            correct += row["bug_info"][i]["bug_type"] == reference["bug_info"][j]["bug_type"]
        first_five = [hunk for location in ranking for hunk in location][:5]
        for rank, hunk in enumerate(first_five, 1):
            if any(_intersection((hunk,), tuple(sorted(entry))) for entry in expected):
                hit1 += rank == 1
                hit5 += 1
                break
    tasks = len(dataset)
    if len(seen) != tasks:
        raise ValueError(f"Expected all {tasks} tasks, received {len(seen)}.")
    return {
        "tasks": tasks, "predicted": predicted, "gold": gold, "matched": matched,
        "precision": matched / predicted if predicted else 0.0,
        "recall": matched / gold,
        "f1": 2 * matched / (predicted + gold),
        "type_accuracy": correct / gold,
        "mean_line_iou": iou_sum / gold,
        "hit_at_1": hit1 / tasks,
        "hit_at_5": hit5 / tasks,
    }
