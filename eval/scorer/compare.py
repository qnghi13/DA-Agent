"""Compare two submissions question by question, for a paired ablation:

uv run python -m eval.scorer.compare --answers A --a SUB_A --b SUB_B --ids IDS_FILE

IDS_FILE has one question id per line. A question missing from a submission counts as abstained.
The output lists question ids and outcomes only, never answers.
"""

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from eval.scorer.scoring import Outcome, load_jsonl, score_submission

_LABELS = {Outcome.CORRECT: "correct", Outcome.WRONG: "wrong", Outcome.ABSTAIN: "abstained"}


def compare_runs(
    truths: list[dict[str, Any]],
    a: list[dict[str, Any]],
    b: list[dict[str, Any]],
    ids: list[str],
) -> dict[str, Any]:
    """Score both submissions on the given ids and list the questions whose outcome differs."""
    by_id = {row["id"]: row for row in truths}
    missing = [id_ for id_ in ids if id_ not in by_id]
    if missing:
        raise ValueError(f"ids without an answer: {missing[:5]}")
    wanted = [by_id[id_] for id_ in ids]
    report_a, report_b = score_submission(wanted, a), score_submission(wanted, b)
    outcomes_b = {item.id: item.outcome for item in report_b.items}
    flips = [
        {"id": item.id, "a": _LABELS[item.outcome], "b": _LABELS[outcomes_b[item.id]]}
        for item in report_a.items
        if item.outcome is not outcomes_b[item.id]
    ]
    return {
        "n": len(wanted),
        "a": report_a.summary(),
        "b": report_b.summary(),
        "diff": report_b.score - report_a.score,
        "flips": sorted(flips, key=lambda flip: flip["id"]),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Compare two DataMate submissions.")
    parser.add_argument("--answers", type=Path, required=True)
    parser.add_argument("--a", type=Path, required=True, help="the baseline submission")
    parser.add_argument("--b", type=Path, required=True, help="the changed submission")
    parser.add_argument("--ids", type=Path, required=True, help="one question id per line")
    args = parser.parse_args()
    try:
        ids = [line.strip() for line in args.ids.read_text(encoding="utf-8").splitlines()]
        result = compare_runs(
            load_jsonl(args.answers), load_jsonl(args.a), load_jsonl(args.b), [i for i in ids if i]
        )
    except (OSError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
