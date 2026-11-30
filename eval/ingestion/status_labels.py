"""Score runs of the status step against hand labels (docs/design/2026-11-29-status-groups.md).

Write a template from a build with no groups, fill each value's label by hand (or set a column to
null when it is not a status; the key "" stands for blank cells, deleted when their meaning is
unclear), then score prepare outputs:

uv run python -m eval.ingestion.status_labels --template eval/reports/rebuild-spellings/datasets \\
    --out eval/reports/status-labels.json
uv run python -m eval.ingestion.status_labels --labels eval/reports/status-labels.json \\
    --runs eval/reports/status-run1/datasets eval/reports/status-run2/datasets

Labels hold cell values, so they stay out of git, like the runs.
"""

import argparse
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any

from da_agent.ingestion.build import BuildReport
from da_agent.ingestion.status_groups import status_candidates

Labels = dict[str, dict[str, dict[str, str] | None]]  # shop -> "table.column" -> value -> label
Run = dict[str, dict[str, dict[str, str]]]  # shop -> "table.column" -> value -> label


def _reports(datasets: Path) -> dict[str, BuildReport]:
    return {
        path.parent.name: BuildReport.model_validate_json(path.read_text(encoding="utf-8"))
        for path in sorted(datasets.glob("*/build_report.json"))
    }


def template(datasets: Path) -> dict[str, dict[str, dict[str, str]]]:
    """Every candidate column of each shop, with its values to label by hand."""
    return {
        shop: {
            f"{c.table}.{c.column}": dict.fromkeys([*c.values, *([""] if c.blank_rows else [])], "")
            for c in status_candidates(report)
        }
        for shop, report in _reports(datasets).items()
    }


def predictions(datasets: Path) -> Run:
    """The mappings a prepare output kept, by shop and column."""
    return {
        shop: {
            f"{t.name}.{c.name}": dict(c.status_groups)
            for t in report.tables
            for c in t.columns
            if c.status_groups
        }
        for shop, report in _reports(datasets).items()
    }


def _score_run(labels: Labels, run: Run) -> dict[str, int]:
    result = Counter(values=0, values_right=0, status_columns=0, found=0, missed=0, false_columns=0)
    for shop, columns in labels.items():
        predicted = run.get(shop, {})
        for key, gold in columns.items():
            guess = predicted.get(key)
            if gold is None:
                result["false_columns"] += guess is not None
                continue
            result["status_columns"] += 1
            result["values"] += len(gold)
            if guess is None:
                result["missed"] += 1
                continue
            result["found"] += 1
            result["values_right"] += sum(guess.get(v) == label for v, label in gold.items())
    return dict(result)


def score(labels: Labels, runs: list[Run]) -> list[dict[str, Any]]:
    """One score per run; with several runs, the last also says how many status columns got the
    same mapping in at least two runs."""
    results: list[dict[str, Any]] = [_score_run(labels, run) for run in runs]
    if len(runs) > 1:
        agreed = status_columns = 0
        for shop, columns in labels.items():
            for key, gold in columns.items():
                if gold is None:
                    continue
                status_columns += 1
                seen = Counter(
                    json.dumps(run.get(shop, {}).get(key), sort_keys=True) for run in runs
                )
                agreed += seen.most_common(1)[0][1] >= 2
        results[-1]["agreement"] = {"agreed": agreed, "status_columns": status_columns}
    return results


def main() -> int:
    parser = argparse.ArgumentParser(description="Score status groups against hand labels.")
    parser.add_argument("--template", type=Path, help="a datasets directory to list candidates")
    parser.add_argument("--out", type=Path, help="where to write the template")
    parser.add_argument("--labels", type=Path)
    parser.add_argument("--runs", type=Path, nargs="*", default=[])
    args = parser.parse_args()
    if args.template:
        if args.out is None or args.out.exists():
            parser.error("--template needs an --out file that does not exist yet")
        text = json.dumps(template(args.template), ensure_ascii=False, indent=1)
        args.out.write_text(text, encoding="utf-8")
        return 0
    if not args.labels or not args.runs:
        parser.error("give --labels and --runs, or --template")
    labels = json.loads(args.labels.read_text(encoding="utf-8"))
    for run, result in zip(
        args.runs, score(labels, [predictions(r) for r in args.runs]), strict=True
    ):
        print(json.dumps({"run": str(run), **result}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
