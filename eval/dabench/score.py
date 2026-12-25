"""Score a reformatted DABench run by the benchmark's own matching rules:

uv run python -m eval.dabench.score --run-dir eval/reports/dabench/run-1

This is the only module that reads the labels. A sub-answer is right when its string equals the
label or both parse as floats within 1e-6, as InfiAgent's eval_closed_form.py decides. The
headline, accuracy by question, needs every sub-answer right and counts a question with no
response as wrong; answered_accuracy drops those, as the official script does, for the parity
check. Per-question details are written for dev only; test leaves as aggregates
(docs/design/2026-12-23-dabench-eval.md).
"""

import argparse
import json
import math
import re
import sys
from collections import Counter
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from eval.dabench.download import DABENCH_DIR, LABELS_FILE
from eval.dabench.splits import SPLITS_PATH, load_questions, load_split, split_ids
from eval.scorer.scoring import load_jsonl

_PAIR = re.compile(r"@(\w+)\[(.*?)\]")
NO_VALUE_KINDS = (None, "unanswerable")


def extract_answers(response: str) -> dict[str, str]:
    """The @name[value] pairs of a response; a name given twice keeps its last value."""
    return dict(_PAIR.findall(response))


def is_equal(response: str | None, label: str) -> bool:
    if response is None:
        return False
    if response == label:
        return True
    try:
        return abs(float(response) - float(label)) < 1e-6
    except ValueError:
        return False


def correctness(labels: list[list[str]], response: str) -> dict[str, bool]:
    given = extract_answers(response)
    return {name: is_equal(given.get(name), label) for name, label in labels}


def _rounds_to_label(value: Any, label: str) -> bool:
    """Whether a raw numeric value, rounded to the label's decimals, equals the label."""
    if isinstance(value, bool) or not isinstance(value, int | float | str):
        return False
    try:
        number, target = Decimal(str(value)), Decimal(label)
    except InvalidOperation:
        return False
    if not number.is_finite() or not target.is_finite():
        return False
    exponent = target.as_tuple().exponent
    places = Decimal(1).scaleb(exponent if isinstance(exponent, int) else 0)
    return number.quantize(places, rounding=ROUND_HALF_UP) == target


def miss_kind(labels: list[list[str]], response: str, raw_answer: dict[str, Any]) -> str | None:
    """None when every sub-answer is right; else why not: no_answer (the agent gave no value),
    format (a label name is missing), reformat (one numeric sub-answer whose raw value rounds to
    the label: the agent was right), or value."""
    if all(correctness(labels, response).values()):
        return None
    if raw_answer.get("kind") in NO_VALUE_KINDS:
        return "no_answer"
    # Checked before format: a reformat that dropped a right value is still the reformat's miss.
    if len(labels) == 1 and _rounds_to_label(raw_answer.get("value"), labels[0][1]):
        return "reformat"
    if any(name not in extract_answers(response) for name, _ in labels):
        return "format"
    return "value"


def wilson(correct: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n == 0:
        return (0.0, 0.0)
    p = correct / n
    centre = p + z * z / (2 * n)
    spread = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    denominator = 1 + z * z / n
    return (round((centre - spread) / denominator, 4), round((centre + spread) / denominator, 4))


def _ratio(part: float, whole: float) -> float:
    return round(part / whole, 4) if whole else 0.0


def _aggregate(items: list[dict[str, Any]]) -> dict[str, Any]:
    n = len(items)
    correct = sum(item["miss_kind"] is None for item in items)
    answered = [item for item in items if item["response"]]
    sub_right = sum(sum(item["correctness"].values()) for item in items)
    sub_total = sum(len(item["correctness"]) for item in items)
    proportional = sum(
        sum(item["correctness"].values()) / len(item["correctness"]) for item in items
    )
    by_concept: dict[str, dict[str, Any]] = {}
    by_level: dict[str, dict[str, Any]] = {}
    for item in items:
        groups = [(by_concept, c) for c in item["concepts"]] + [(by_level, item["level"])]
        for table, key in groups:
            row = table.setdefault(key, {"n": 0, "correct": 0})
            row["n"] += 1
            row["correct"] += item["miss_kind"] is None
    for table in (by_concept, by_level):
        for row in table.values():
            row["accuracy"] = _ratio(row["correct"], row["n"])
    return {
        "n": n,
        "correct": correct,
        "accuracy_by_question": _ratio(correct, n),
        "accuracy_interval": wilson(correct, n),
        "proportional_by_sub_question": _ratio(proportional, n),
        "accuracy_by_sub_question": _ratio(sub_right, sub_total),
        "answered": len(answered),
        "answered_accuracy": _ratio(sum(i["miss_kind"] is None for i in answered), len(answered)),
        "miss_kinds": dict(Counter(i["miss_kind"] for i in items if i["miss_kind"] is not None)),
        "by_concept": dict(sorted(by_concept.items())),
        "by_level": dict(sorted(by_level.items())),
    }


def score(
    questions: list[dict[str, Any]],
    labels: list[dict[str, Any]],
    reformatted: list[dict[str, Any]],
    split: dict[str, Any],
) -> dict[str, Any]:
    """Aggregates for all, dev, and test, and per-question details for dev only."""
    labels_by_id = {row["id"]: row["common_answers"] for row in labels}
    rows = {row["id"]: row for row in reformatted}
    items = []
    for question in questions:
        row = rows.get(f"dab_{question['id']}", {"response": "", "raw_answer": {"kind": None}})
        answers = labels_by_id[question["id"]]
        items.append(
            {
                "id": question["id"],
                "concepts": question["concepts"],
                "level": question["level"],
                "response": row["response"],
                "correctness": correctness(answers, row["response"]),
                "miss_kind": miss_kind(answers, row["response"], row["raw_answer"]),
            }
        )
    dev, test = split_ids(split, "dev"), split_ids(split, "test")
    return {
        "all": _aggregate([i for i in items if i["id"] in dev | test]),
        "dev": _aggregate([i for i in items if i["id"] in dev]),
        "test": _aggregate([i for i in items if i["id"] in test]),
        "dev_details": [
            {
                "id": f"dab_{i['id']}",
                "concepts": i["concepts"],
                "level": i["level"],
                "miss_kind": i["miss_kind"],
                "correctness": i["correctness"],
            }
            for i in items
            if i["id"] in dev
        ],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Score a reformatted DABench run.")
    parser.add_argument("--run-dir", type=Path, required=True)
    parser.add_argument("--dabench-dir", type=Path, default=DABENCH_DIR)
    parser.add_argument("--splits", type=Path, default=SPLITS_PATH)
    args = parser.parse_args(argv)
    try:
        result = score(
            load_questions(args.dabench_dir),
            load_jsonl(args.dabench_dir / LABELS_FILE),
            load_jsonl(args.run_dir / "reformatted.jsonl"),
            load_split(args.splits),
        )
    except (OSError, ValueError, KeyError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    details = result.pop("dev_details")
    (args.run_dir / "dev_details.jsonl").write_text(
        "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in details), encoding="utf-8"
    )
    (args.run_dir / "score.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps({k: result[k]["accuracy_by_question"] for k in ("all", "dev", "test")}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
