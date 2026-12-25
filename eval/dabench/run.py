"""Run the agent over InfiAgent-DABench questions. Example, from the repo root:

uv run --env-file .env python -m eval.dabench.run --set dev --agent graph --analysis \\
    --routes groq:openai/gpt-oss-20b --datasets-dir eval/reports/dabench/prepare/datasets \\
    --output-dir eval/reports/dabench/run-1 --max-total-tokens 20000000 --workers 2 --record

The datasets come from eval.ingestion.prepare over the uploads eval.dabench.adapter makes. The
run writes the DataMate runner's files, with each submission line holding the agent's kind,
value, and reason for eval.dabench.reformat. It never reads the labels, and it runs test
questions only with --include-test (docs/design/2026-12-23-dabench-eval.md).
"""

import argparse
import json
import os
import sys
from pathlib import Path

from da_agent.llm.client import CostLedger
from da_agent.runner.runner import Runner, RunnerConfig
from eval.dabench.adapter import dabench_submission, prepared_opener, runner_rows
from eval.dabench.download import DABENCH_DIR, SOURCE_SHA
from eval.dabench.splits import SPLITS_PATH, load_questions, load_split, split_ids
from eval.datamate.run import RunConfig, eval_client, eval_manifest, eval_routes, run_questions

BENCHMARK = "infiagent-dabench"


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Run the agent over InfiAgent-DABench.")
    parser.add_argument("--set", dest="split", choices=["dev", "test", "all"], required=True)
    parser.add_argument(
        "--include-test", action="store_true", help="allow test questions: read only as totals"
    )
    parser.add_argument("--dabench-dir", type=Path, default=DABENCH_DIR)
    parser.add_argument("--splits", type=Path, default=SPLITS_PATH)
    parser.add_argument("--datasets-dir", type=Path, required=True)
    parser.add_argument(
        "--routes", required=True, help="groq:MODEL,gemini:MODEL, in fallback order"
    )
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--max-iterations", type=int, default=10)
    parser.add_argument("--max-seconds", type=float, default=300.0, help="wall time per question")
    parser.add_argument("--max-tokens-per-question", type=int, default=60_000)
    parser.add_argument("--max-total-tokens", type=int, required=True)
    parser.add_argument("--workers", type=int, default=1)
    parser.add_argument("--image", default="da-agent-sandbox:dev")
    parser.add_argument("--agent", choices=["loop", "graph", "oneshot"], default="graph")
    parser.add_argument("--analysis", action="store_true", help="offer analyze, as the app does")
    parser.add_argument("--record", action="store_true", help="write cassette.jsonl")
    parser.add_argument("--record-content", action="store_true", help="store prompts in traces")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    # Read by eval_manifest, which the DataMate runner shares.
    args.report, args.metrics_file, args.question_text = False, None, None
    if args.split != "dev" and not args.include_test:
        print("error: --set test and --set all touch test questions: pass --include-test",
              file=sys.stderr)  # fmt: skip
        return 1
    if args.analysis and args.agent != "graph":
        parser.error("--analysis needs --agent graph")
    try:
        ids = split_ids(load_split(args.splits), args.split)
        questions = runner_rows(load_questions(args.dabench_dir), ids)
        if args.split != "dev":
            print(f"running {args.split}: includes test questions, read them only as totals")
        args.output_dir.mkdir(parents=True, exist_ok=True)
        ledger = CostLedger(args.output_dir / "ledger.jsonl")
        routes, _ = eval_routes(
            args.routes, os.environ, args.output_dir, record=args.record, replay_dir=None,
            replay_miss="stop",
        )  # fmt: skip
        llm = eval_client(
            routes, ledger, os.environ, record_content=args.record_content, replaying=False
        )
        manifest = eval_manifest(args, routes)
        print(f"agent {manifest['version']}", flush=True)
        datasets = args.datasets_dir.resolve()
        runner = Runner(RunnerConfig(image=args.image, datasets_root=datasets))
        config = RunConfig(
            output_dir=args.output_dir,
            max_iterations=args.max_iterations,
            max_seconds=args.max_seconds,
            max_tokens_per_question=args.max_tokens_per_question,
            max_total_tokens=args.max_total_tokens,
            agent=args.agent,
            analysis=args.analysis,
            workers=args.workers,
            manifest=manifest,
        )
        metrics = run_questions(
            questions, args.dabench_dir, llm, ledger, config,
            open_shop_fn=prepared_opener(datasets, runner), submission_fn=dabench_submission,
        )  # fmt: skip
    except (OSError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    metrics |= {"benchmark": BENCHMARK, "source_sha": SOURCE_SHA, "set": args.split}
    (args.output_dir / "metrics.json").write_text(
        json.dumps(metrics, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    print(json.dumps({k: metrics.get(k) for k in ("attempted", "cost_usd", "set")}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
