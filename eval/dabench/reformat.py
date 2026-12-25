"""Reformat a finished DABench run's answers into the benchmark's @answer_name[value] lines:

uv run --env-file .env python -m eval.dabench.reformat --run-dir eval/reports/dabench/run-1 \\
    --routes groq:openai/gpt-oss-20b

The benchmark's own pipeline reformats every response with one model call before exact matching.
This step does the same with the run's route. The call sees the question's format text and the
agent's final answer (kind, value, reason), never the data, the trace, or a label, so it can word
and round an answer but cannot compute one. The prompt is versioned and frozen before the first
score (docs/design/2026-12-23-dabench-eval.md).
"""

import argparse
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

from da_agent.llm.client import CostLedger, LLMClient, Route
from da_agent.llm.factory import build_routes
from da_agent.llm.types import LLMRequest, Message
from eval.dabench.download import DABENCH_DIR
from eval.dabench.splits import load_questions
from eval.scorer.scoring import load_jsonl

# v1 capped output at 256 tokens, which a reasoning model can spend before answering (8 empty
# responses in the first run). v2 allows 2048. A version change makes a test number a re-run.
REFORMAT_VERSION = 2
_NAME = re.compile(r"@(\w+)\[")
NO_VALUE_KINDS = (None, "unanswerable")

SYSTEM = """\
You rewrite a finished data analysis answer into a required answer format. You do not analyse \
anything and you never see the data.

Rules:
- Write exactly one line `@name[value]` for each answer name you are given, in the given order, \
and nothing else.
- Take every value from the given answer (its value and its reason). Never compute, estimate, or \
guess a value that is not there.
- Round numbers and word values as the format text requires, for example two decimal places, \
or one of the words it allows.
- If the answer does not contain the value of a name, leave that name out.

Example.
Format: @mean_age[mean_age] where "mean_age" is a number rounded to one decimal place. \
@is_normal[answer] where "answer" is "yes" or "no".
Answer names: mean_age, is_normal
Answer kind: table
Answer value: {"columns": ["metric", "value"], "rows": [["mean age", 41.268], ["normal", false]]}
Reason: The mean age is 41.268; the Shapiro p-value is below 0.05, so the ages are not normal.
Reply:
@mean_age[41.3]
@is_normal[no]"""


def answer_names(format_text: str) -> list[str]:
    """The answer names a format asks for, in order, each once."""
    return list(dict.fromkeys(_NAME.findall(format_text)))


def reformat_messages(format_text: str, names: list[str], answer: dict[str, Any]) -> list[Message]:
    user = "\n".join(
        [
            f"Format: {format_text}",
            f"Answer names: {', '.join(names)}",
            f"Answer kind: {answer.get('kind')}",
            f"Answer value: {json.dumps(answer.get('value'), ensure_ascii=False)}",
            f"Reason: {answer.get('reason') or ''}",
            "Reply:",
        ]
    )
    return [Message(role="system", content=SYSTEM), Message(role="user", content=user)]


def reformat_one(llm: LLMClient, format_text: str, answer: dict[str, Any], run_id: str) -> str:
    """The answer as @name[value] lines; empty, with no call, when the agent gave no value."""
    if answer.get("kind") in NO_VALUE_KINDS:
        return ""
    messages = reformat_messages(format_text, answer_names(format_text), answer)
    request = LLMRequest(messages=messages, temperature=0.0, max_output_tokens=2048)
    return (llm.complete(request, run_id=run_id).content or "").strip()


def _client(routes: list[Route], ledger: CostLedger) -> LLMClient:
    return LLMClient(routes, ledger)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Reformat a DABench run's answers.")
    parser.add_argument("--run-dir", type=Path, required=True)
    parser.add_argument("--routes", required=True)
    parser.add_argument("--dabench-dir", type=Path, default=DABENCH_DIR)
    args = parser.parse_args(argv)
    try:
        formats = {f"dab_{row['id']}": row["format"] for row in load_questions(args.dabench_dir)}
        submissions = load_jsonl(args.run_dir / "submission.jsonl")
        ledger = CostLedger(args.run_dir / "reformat-ledger.jsonl")
        llm = _client(build_routes(args.routes, os.environ), ledger)
        rows = [
            {
                "id": row["id"],
                "response": reformat_one(llm, formats[row["id"]], row, run_id=row["id"]),
                "raw_answer": row,
            }
            for row in submissions
        ]
    except (OSError, ValueError, KeyError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    (args.run_dir / "reformatted.jsonl").write_text(
        "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8"
    )
    totals = ledger.totals()
    meta = {
        "version": REFORMAT_VERSION,
        "routes": args.routes,
        "calls": totals.calls,
        "cost_usd": totals.cost_usd,
        "rows": len(rows),
    }
    (args.run_dir / "reformat.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    print(json.dumps(meta))
    return 0


if __name__ == "__main__":
    sys.exit(main())
