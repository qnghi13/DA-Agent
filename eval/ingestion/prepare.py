"""Prepare clean datasets for a directory of uploads: ingest, propose a spec, build, in sandboxes.

Each subdirectory of --uploads is one upload. Build the sandbox image first, then run from the repo
root:

uv run --env-file .env python -m eval.ingestion.prepare --uploads eval/reports/synthetic/uploads \\
    --routes groq:openai/gpt-oss-20b --output-dir eval/reports/synthetic --max-cost 0.05

Files are copied into the output's uploads directory, because Runner mounts must sit under its
roots.
"""

import argparse
import json
import os
import shutil
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from da_agent.ingestion.pipeline import parse_problems, prepare_dataset, rebuild_dataset
from da_agent.ingestion.spec import DatasetSpec
from da_agent.llm.client import CostLedger, LLMClient, RunBudget
from da_agent.llm.factory import build_routes
from da_agent.runner.runner import Runner, RunnerConfig


def copy_upload(source: Path, target: Path, extra_files: list[Path] | None = None) -> None:
    """Copy an upload and any extra files into it, readable by the sandbox user."""
    shutil.rmtree(target, ignore_errors=True)
    # Windows writes a "<file>:Zone.Identifier" marker next to downloaded files; it is not data.
    ignore = shutil.ignore_patterns("*:Zone.Identifier")
    shutil.copytree(source, target, symlinks=False, ignore=ignore)
    for extra in extra_files or []:
        shutil.copyfile(extra, target / extra.name)
    for path in [target, *target.rglob("*")]:
        path.chmod(0o755 if path.is_dir() else 0o644)


def make_runner(root: Path, image: str) -> Runner:
    for name in ("uploads", "staging", "datasets"):
        (root / name).mkdir(parents=True, exist_ok=True)
    return Runner(
        RunnerConfig(
            image=image,
            datasets_root=root / "datasets",
            uploads_root=root / "uploads",
            staging_root=root / "staging",
        )
    )


def prepare_uploads(
    sources: dict[str, Path],
    output_dir: Path,
    runner: Runner,
    llm: LLMClient | None,
    ledger: CostLedger,
    *,
    description: str,
    max_cost: float,
    max_tokens_per_upload: int,
    extra_files: list[Path] | None = None,
    specs: dict[str, DatasetSpec] | None = None,
    workers: int = 1,
    layout_llm: LLMClient | None = None,
    status_groups: bool = False,
) -> list[dict[str, Any]]:
    """Prepare each named upload into output_dir/datasets/<name>, and summarise each run.

    Uploads with a saved spec in `specs` are rebuilt with it and no model call. With workers above
    one, that many uploads are prepared at the same time, for a local model server; the money
    limit is checked as each upload starts, so uploads already running may pass it. The summary
    keeps the order of `sources`. With `status_groups`, a saved spec without status groups gets
    them from `llm` (docs/design/2026-11-29-status-groups.md)."""
    uploads = runner.config.uploads_root
    if uploads is None:
        raise ValueError("the runner needs an uploads root")
    for name, source in sources.items():
        if source.resolve() != (uploads / name).resolve():
            copy_upload(source, uploads / name, extra_files)

    def prepare_one(name: str) -> dict[str, Any]:
        return _prepare_one(
            name, output_dir, runner, llm, ledger, description=description, max_cost=max_cost,
            max_tokens_per_upload=max_tokens_per_upload, specs=specs, layout_llm=layout_llm,
            status_groups=status_groups,
        )  # fmt: skip

    if workers == 1:
        return [prepare_one(name) for name in sources]
    with ThreadPoolExecutor(max_workers=workers) as pool:
        return list(pool.map(prepare_one, sources))


def _prepare_one(
    name: str,
    output_dir: Path,
    runner: Runner,
    llm: LLMClient | None,
    ledger: CostLedger,
    *,
    description: str,
    max_cost: float,
    max_tokens_per_upload: int,
    specs: dict[str, DatasetSpec] | None,
    layout_llm: LLMClient | None = None,
    status_groups: bool = False,
) -> dict[str, Any]:
    if specs is not None and name in specs:
        affordable = ledger.totals().cost_usd < max_cost
        status_llm = llm if status_groups and affordable else None
        documents = [{"path": "user description", "text": description}] if description else []
        prepared = rebuild_dataset(
            name, runner, specs[name], status_llm=status_llm, documents=documents, run_id=name,
            budget=RunBudget(max_total_tokens=max_tokens_per_upload),
        )  # fmt: skip
    elif llm is None:
        return {"shop": name, "status": "skipped_no_spec"}
    elif ledger.totals().cost_usd >= max_cost:
        return {"shop": name, "status": "skipped_cost_limit"}
    else:
        prepared = prepare_dataset(
            name,
            runner,
            llm,
            run_id=name,
            description=description,
            budget=RunBudget(max_total_tokens=max_tokens_per_upload),
            layout_llm=layout_llm,
        )
    totals = ledger.totals(name)
    row: dict[str, Any] = {
        "shop": name,
        "status": prepared.status,
        "llm_calls": totals.calls,
        "tokens": totals.total_tokens,
        "cost_usd": round(totals.cost_usd, 5),
        "ingest_seconds": round(prepared.ingest.duration_seconds, 1),
    }
    if prepared.layout is not None:
        row["layout_rounds"] = prepared.layout.rounds
        row["layout_scores"] = prepared.layout.scores
        row["layout_kept"] = prepared.spec is not None and prepared.spec.layout is not None
    raw_dir = prepared.ingest.output_dir
    if raw_dir is not None and (raw_dir / "raw.duckdb").exists():
        # Layout targets score the raw tables, so keep them next to the dataset.
        kept = output_dir / "ingests" / name
        kept.mkdir(parents=True, exist_ok=True)
        for file_name in ("raw.duckdb", "report.json"):
            if (raw_dir / file_name).exists():
                shutil.copyfile(raw_dir / file_name, kept / file_name)
    if prepared.status_groups is not None:
        found = prepared.status_groups
        row["status_groups"] = {t: sorted(columns) for t, columns in found.groups.items()}
        row["status_group_problems"] = found.problems
        row["status_group_error"] = found.error
    if prepared.proposal is not None:
        row["attempts"] = prepared.proposal.attempts
        row["problems"] = prepared.proposal.problems
        row["error"] = prepared.proposal.error
    build = prepared.build
    if build is not None and build.report is not None and build.output_dir is not None:
        target = output_dir / "datasets" / name
        shutil.rmtree(target, ignore_errors=True)
        shutil.move(str(build.output_dir), target)
        if prepared.spec is not None:
            (target / "spec.json").write_text(
                prepared.spec.model_dump_json(indent=1), encoding="utf-8"
            )
        columns = [c for t in build.report.tables for c in t.columns]
        typed = [c for c in columns if c.type != "text"]
        row["tables"] = len(build.report.tables)
        row["typed_columns"] = len(typed)
        row["min_parse_rate"] = round(min((c.parse_rate for c in typed), default=1.0), 4)
        row["remaining_problems"] = parse_problems(build.report)
        row["hidden_columns"] = sum(len(t.hidden) for t in build.report.tables)
        row["excluded_rows"] = sum(e.rows for t in build.report.tables for e in t.excluded)
        row["proven_subtotals"] = {
            t.name: t.proven_subtotals for t in build.report.tables if t.proven_subtotals
        }
        row["dropped_rules"] = prepared.dropped_rules
        row["deduplicated"] = prepared.deduplicated
        row["unproven_repeats"] = {
            t.name: t.duplicate_rows for t in build.report.tables if t.duplicate_rows
        }
    print(json.dumps(row, ensure_ascii=False), flush=True)
    return row


def write_summary(root: Path, summary: list[dict[str, Any]], ledger: CostLedger) -> None:
    (root / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    totals = ledger.totals()
    print(f"total: {totals.calls} calls, {totals.total_tokens} tokens, ${totals.cost_usd:.4f}")


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Prepare clean datasets for a directory of uploads."
    )
    parser.add_argument("--uploads", type=Path, required=True)
    parser.add_argument("--routes", required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--description", default="")
    parser.add_argument("--image", default="da-agent-sandbox:dev")
    parser.add_argument("--max-cost", type=float, required=True)
    parser.add_argument("--max-tokens-per-upload", type=int, default=150_000)
    parser.add_argument(
        "--layout-routes", help="routes that propose sheet layouts; none: fast path only"
    )
    parser.add_argument(
        "--reuse-specs", type=Path,
        help="rebuild uploads that have <dir>/<name>/spec.json with that spec, no proposal",
    )  # fmt: skip
    parser.add_argument(
        "--status-groups", action="store_true",
        help="label status columns of reused specs that have none, with --routes",
    )  # fmt: skip
    args = parser.parse_args()

    root = args.output_dir.resolve()
    sources = {p.name: p for p in sorted(args.uploads.iterdir()) if p.is_dir()}
    runner = make_runner(root, args.image)
    ledger = CostLedger(root / "ledger.jsonl")
    llm = LLMClient(build_routes(args.routes, os.environ), ledger)
    layout_llm = None
    if args.layout_routes:
        layout_llm = LLMClient(build_routes(args.layout_routes, os.environ), ledger)
    specs = None
    if args.reuse_specs:
        specs = {
            name: DatasetSpec.model_validate_json(path.read_text(encoding="utf-8"))
            for name in sources
            if (path := args.reuse_specs / name / "spec.json").is_file()
        }
    summary = prepare_uploads(
        sources, root, runner, llm, ledger,
        description=args.description, max_cost=args.max_cost,
        max_tokens_per_upload=args.max_tokens_per_upload, layout_llm=layout_llm, specs=specs,
        status_groups=args.status_groups,
    )  # fmt: skip
    write_summary(root, summary, ledger)
    return 0


if __name__ == "__main__":
    sys.exit(main())
