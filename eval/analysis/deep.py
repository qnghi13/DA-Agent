"""Ask open questions of the synthetic shop in deep mode (ADR 0062). Real model calls: ask first.

    uv run --env-file .env python -m eval.analysis.deep --routes groq:openai/gpt-oss-20b \\
        --output-dir eval/reports/deep-1

Builds the shop as eval.analysis.run does (no model call), then runs each question below through
run_deep with a cassette, and writes deep.jsonl: the plan, each part's outcome, the report, and the
cost. The reports are graded by hand against `expect`, written before the first run.
"""

import argparse
import json
import os
import time
from pathlib import Path
from typing import Any

from da_agent.agent.answer import result_to_json
from da_agent.agent.deep import run_deep
from da_agent.agent.loop_types import AgentLimits, Document
from da_agent.ingestion.spec import DatasetSpec
from da_agent.llm.client import CostLedger, RunBudget
from da_agent.llm.replay import replay_scope
from eval.analysis.generate import AS_OF, DOCUMENT
from eval.analysis.run import SPEC, build
from eval.datamate.run import eval_client, eval_routes

# Written before the first run (2026-12-01), from the planted effects in generate.py.
QUESTIONS: list[dict[str, Any]] = [
    {
        "id": "deep-overview",
        "question": "Tình hình kinh doanh của quán mấy tháng gần đây thế nào?",
        "expect": "a fall in October and in November so far; drinks growing",
    },
    {
        "id": "deep-october",
        "question": "Vì sao doanh thu tháng 10 giảm so với tháng 9?",
        "expect": "branch Q1 carries the drop, food the most",
    },
    {
        "id": "deep-november",
        "question": "Tháng 11 đến nay có gì khác so với cùng kỳ tháng 10?",
        "expect": "revenue down, led by GrabFood",
    },
    {
        "id": "deep-categories",
        "question": "Nhóm hàng nào đang tăng trưởng, nhóm nào đang yếu đi?",
        "expect": "drinks growing month after month",
    },
    {
        "id": "deep-branch",
        "question": "Chi nhánh nào tôi nên lo lắng nhất, và vì sao?",
        "expect": "Q1, for its October drop",
    },
]


def main() -> int:
    parser = argparse.ArgumentParser(description="Deep analysis on the synthetic shop.")
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--routes", required=True, help="groq:MODEL, in fallback order")
    parser.add_argument("--ids", nargs="*", help="only these question ids")
    parser.add_argument("--max-cost", type=float, default=0.30, help="stop after this spend")
    parser.add_argument("--image", default="da-agent-sandbox:dev")
    args = parser.parse_args()

    args.output_dir.mkdir(parents=True, exist_ok=True)
    ledger = CostLedger(args.output_dir / "ledger.jsonl")
    dataset, _ = build(args.output_dir, args.image, ledger)
    roles = DatasetSpec.model_validate_json(SPEC.read_text(encoding="utf-8")).insight_roles
    routes, _ = eval_routes(
        args.routes, os.environ, args.output_dir, record=True, replay_dir=None, replay_miss="stop"
    )
    llm = eval_client(routes, ledger, os.environ, record_content=False, replaying=False)
    limits = AgentLimits(budget=RunBudget(max_total_tokens=480_000, max_cost_usd=1.0))
    questions = [q for q in QUESTIONS if not args.ids or q["id"] in args.ids]
    with (args.output_dir / "deep.jsonl").open("w", encoding="utf-8") as out:
        for question in questions:
            if ledger.totals().cost_usd >= args.max_cost:
                print("stopped: the spend limit is reached", flush=True)
                break
            started = time.monotonic()
            with replay_scope(question["id"]):
                result = run_deep(
                    question["question"], as_of=AS_OF.isoformat(), dataset=dataset,
                    documents=[Document("rules", DOCUMENT)], llm=llm, run_id=question["id"],
                    limits=limits, roles=roles,
                )  # fmt: skip
            totals = ledger.totals(question["id"])
            deep = result.deep or {}
            row = {
                **question,
                "stop_reason": result.stop_reason,
                "parts": [
                    (p["question"], p["analysis"], p["stop_reason"]) for p in deep.get("parts", [])
                ],
                "fallback": deep.get("fallback"),
                "plan_problems": deep.get("plan_problems"),
                "report_problems": deep.get("problems"),
                "report": result.answer.value if result.answer else None,
                "seconds": round(time.monotonic() - started, 1),
                "cost_usd": round(totals.cost_usd, 6),
                "tokens": totals.total_tokens,
            }
            out.write(json.dumps({**row, "result": result_to_json(result)}, ensure_ascii=False,
                                 default=str) + "\n")  # fmt: skip
            out.flush()
            print(json.dumps(row, ensure_ascii=False, indent=1), flush=True)
    print(f"total cost ${ledger.totals().cost_usd:.4f}, tokens {ledger.totals().total_tokens}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
