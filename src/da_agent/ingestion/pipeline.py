"""Turn one upload into a clean dataset: ingest, propose a spec, build, and repair.

Runs in the Worker. Parsing and building happen in sandboxes through the Runner, and the model only
proposes declarative specs. Spec approval by a user comes later; evals accept the result.
"""

import shutil
from dataclasses import dataclass, field
from typing import Literal

from da_agent.ingestion.build import BuildReport, ExcludedRule
from da_agent.ingestion.insight_roles import (
    InsightRolesResult,
    propose_insight_roles,
    roles_fit,
)
from da_agent.ingestion.layout_spec import LayoutSpec
from da_agent.ingestion.propose import ProposalResult, propose_spec
from da_agent.ingestion.propose_layout import LayoutResult, propose_layout
from da_agent.ingestion.report import IngestReport
from da_agent.ingestion.spec import DatasetSpec, TableSpec, keep_source_names
from da_agent.ingestion.status_groups import (
    StatusGroupsResult,
    propose_status_groups,
    with_status_groups,
)
from da_agent.llm.client import LLMClient, RunBudget
from da_agent.runner.runner import (
    BuildResult,
    BuildRun,
    IngestResult,
    IngestRun,
    SandboxRunner,
)

MIN_PARSE_RATE = 0.98
# Subtotal and note rows in the dev shops are at most 2% of a table. A rule that removes far more
# is probably removing records.
MAX_EXCLUDED_SHARE = 0.10

PrepareStatus = Literal["ok", "problems", "fallback", "ingest_failed", "build_failed"]


@dataclass
class PreparedDataset:
    status: PrepareStatus
    ingest: IngestResult
    proposal: ProposalResult | None = None
    build: BuildResult | None = None
    # The spec that was built, which can differ from the proposal when rules were dropped.
    spec: DatasetSpec | None = None
    dropped_rules: list[str] = field(default_factory=list)
    # Tables whose exact repeats were removed because a key proved them double entries.
    deduplicated: list[str] = field(default_factory=list)
    layout: LayoutResult | None = None
    # The status step after the build (docs/design/2026-11-29-status-groups.md), when it ran.
    status_groups: StatusGroupsResult | None = None
    # The roles step for insight cards (docs/design/2026-12-01-insight-cards.md), when it ran.
    insight_roles: InsightRolesResult | None = None


def _record_problems(
    table: str, raw_rows: int, rule: ExcludedRule, max_excluded_share: float
) -> list[str]:
    """Signs that an exclude rule removes records rather than summary or note rows."""
    problems = []
    if rule.full_rows > rule.rows / 2:
        problems.append(
            f"{table}: exclude rule {rule.reason!r} removes {rule.full_rows} rows filled like "
            "ordinary records; exclude only summary or note rows, and keep records even when a "
            "column such as a note is filled"
        )
    if rule.with_identifier > rule.rows / 2:
        problems.append(
            f"{table}: exclude rule {rule.reason!r} removes {rule.with_identifier} rows that "
            f"have their own {rule.identifier!r}, so they look like records; exclude only summary "
            "or note rows, and keep records with missing fields"
        )
    # Rows of a shape that looks like subtotals are not records, so they do not count (ADR 0054).
    if raw_rows and (rule.rows - rule.subtotal_rows) / raw_rows > max_excluded_share:
        problems.append(
            f"{table}: exclude rule {rule.reason!r} removed {rule.rows} of {raw_rows} rows "
            f"({rule.rows / raw_rows:.0%}); exclude only summary or note rows"
        )
    return problems


def _without_record_rules(spec: DatasetSpec, report: BuildReport) -> tuple[DatasetSpec, list[str]]:
    """Drop exclude rules that still remove records. Keeping a subtotal is safer than losing
    records, and both the spec and `_excluded` stay open to review."""
    bad = {
        (table.name, rule.position): rule.reason
        for table in report.tables
        for rule in table.excluded
        if _record_problems(table.name, table.raw_rows, rule, MAX_EXCLUDED_SHARE)
    }
    if not bad:
        return spec, []
    tables, dropped = [], []
    for table in spec.tables:
        kept = []
        for position, rule in enumerate(table.exclude_rows, start=1):
            if (table.name, position) in bad:
                dropped.append(f"{table.name}: {bad[table.name, position]!r}")
            else:
                kept.append(rule)
        tables.append(table.model_copy(update={"exclude_rows": kept}))
    if not dropped:
        return spec, []
    return spec.model_copy(update={"tables": tables}), dropped


def _with_dedupe(spec: DatasetSpec, report: BuildReport) -> tuple[DatasetSpec, list[str]]:
    """Turn on exact dedupe for tables whose repeated rows a key proves to be double entries, such
    as two identical rows with the same order id and line number. Code decides this, not the
    model: identical rows cannot be separate records when a key tells all distinct rows apart."""
    proven = {
        table.name: table.source
        for table in report.tables
        if table.duplicate_rows and table.duplicate_key
    }
    tables, changed = [], []
    for table in spec.tables:
        if table.name in proven and table.dedupe == "none":
            table = table.model_copy(update={"dedupe": "exact"})
            changed.append(table.name)
        tables.append(table)
    listed = {table.name for table in spec.tables}
    for name, source in proven.items():
        if name not in listed:
            tables.append(TableSpec(source=source, name=name, dedupe="exact"))
            changed.append(name)
    if not changed:
        return spec, []
    return spec.model_copy(update={"tables": tables}), changed


def parse_problems(
    report: BuildReport,
    min_parse_rate: float = MIN_PARSE_RATE,
    max_excluded_share: float = MAX_EXCLUDED_SHARE,
) -> list[str]:
    """Build problems a model can fix: failed tables, low parse rates, subtotals still in a table,
    and exclude rules that remove records."""
    problems = []
    for table in report.tables:
        if table.error:
            problems.append(f"{table.name}: build failed: {table.error}")
        for check in table.subtotal_checks:
            if check.kept:
                problems.append(
                    f"{table.name}: {check.kept} rows with only {check.columns} filled are still "
                    f"in the table, and {check.sums_above} of the {check.rows} rows of that shape "
                    "equal the sum of the rows above them, so they look like subtotals or "
                    "totals; exclude them with exclude_rows unless they are records"
                )
        for rule in table.excluded:
            problems += _record_problems(table.name, table.raw_rows, rule, max_excluded_share)
        for column in table.columns:
            if column.non_blank and column.parse_rate < min_parse_rate:
                problems.append(
                    f"{table.name}.{column.name} ({column.type}): parsed "
                    f"{column.parse_rate:.0%} of {column.non_blank} values; "
                    f"failing values: {column.failed_samples}"
                )
    return problems


def prepare_dataset(
    upload_id: str,
    runner: SandboxRunner,
    llm: LLMClient,
    *,
    run_id: str,
    description: str = "",
    max_attempts: int = 3,
    min_parse_rate: float = MIN_PARSE_RATE,
    budget: RunBudget | None = None,
    layout_llm: LLMClient | None = None,
    layout_candidates: int = 2,
    layout_rounds: int = 3,
) -> PreparedDataset:
    """`layout_llm` (the ingest model) proposes layouts for flagged sheet families; `llm`
    proposes the DatasetSpec. Without `layout_llm` every sheet takes the fast path."""
    ingested = runner.ingest(IngestRun(upload_id=upload_id))
    if ingested.status != "ok" or ingested.report is None or ingested.output_dir is None:
        return PreparedDataset(status="ingest_failed", ingest=ingested)
    layout: LayoutResult | None = None
    if layout_llm is not None and ingested.report.layout:
        ingested, layout = _choose_layout(
            upload_id, ingested, runner, layout_llm, run_id=run_id, budget=budget,
            candidates=layout_candidates, rounds=layout_rounds,
        )  # fmt: skip
    report = ingested.report
    if report is None or ingested.output_dir is None:  # a layout ingest always has both
        return PreparedDataset(status="ingest_failed", ingest=ingested)
    builds: list[tuple[DatasetSpec, BuildResult]] = []
    try:
        prepared = _prepare(
            ingested, report, ingested.output_dir.name, builds, runner, llm, run_id=run_id,
            description=description, max_attempts=max_attempts,
            min_parse_rate=min_parse_rate, budget=budget,
        )  # fmt: skip
    except BaseException:
        # Nothing was returned, so no handler knows these folders: remove them here.
        _remove_outputs(ingested, [built for _, built in builds])
        raise
    prepared.layout = layout
    if prepared.spec is not None:
        # Only the layout stage sets the layout: never one a spec reply carried.
        chosen = layout.spec if layout is not None else None
        prepared.spec = prepared.spec.model_copy(update={"layout": chosen})
    return prepared


def _choose_layout(
    upload_id: str,
    fast: IngestResult,
    runner: SandboxRunner,
    llm: LLMClient,
    *,
    run_id: str,
    budget: RunBudget | None,
    candidates: int,
    rounds: int,
) -> tuple[IngestResult, LayoutResult]:
    """Try layouts by real ingests; keep the winner's output and remove every other one. When no
    layout wins, the fast-path ingest stays, with a warning."""
    tried: list[tuple[LayoutSpec, IngestResult]] = []

    def try_layout(spec: LayoutSpec) -> IngestReport | None:
        result = runner.ingest(IngestRun(upload_id=upload_id, layout=spec))
        tried.append((spec, result))
        return result.report if result.status == "ok" else None

    found = fast.report or IngestReport()
    try:
        layout = propose_layout(
            found, found.documents, llm, run_id=run_id, try_layout=try_layout,
            candidates=candidates, max_rounds=rounds, budget=budget,
        )  # fmt: skip
    except BaseException:
        # Nothing was returned, so no handler knows any of these folders, the fast one included.
        for _, result in tried:
            _remove_outputs(result, [])
        _remove_outputs(fast, [])
        raise
    chosen = next(
        (r for s, r in reversed(tried) if layout.spec is not None and s == layout.spec), None
    )
    for _, result in tried:
        if result is not chosen:
            _remove_outputs(result, [])
    if chosen is None or chosen.report is None:
        reason = layout.error or "; ".join(layout.problems[:3]) or "no layout covered the sheets"
        found.warnings.append(f"layout stage kept the fast path: {reason}")
        layout.spec = None
        return fast, layout
    _remove_outputs(fast, [])
    return chosen, layout


def _remove_outputs(ingested: IngestResult, builds: list[BuildResult]) -> None:
    for output in [ingested.output_dir, *(built.output_dir for built in builds)]:
        if output is not None:
            shutil.rmtree(output, ignore_errors=True)


def _prepare(
    ingested: IngestResult,
    report: IngestReport,
    ingest_id: str,
    builds: list[tuple[DatasetSpec, BuildResult]],
    runner: SandboxRunner,
    llm: LLMClient,
    *,
    run_id: str,
    description: str,
    max_attempts: int,
    min_parse_rate: float,
    budget: RunBudget | None,
) -> PreparedDataset:
    documents = list(report.documents)
    if description:
        documents.append({"path": "user description", "text": description})

    def validate(spec: DatasetSpec) -> list[str]:
        built = runner.build(BuildRun(ingest_id=ingest_id, spec=spec))
        builds.append((spec, built))
        if built.status != "ok" or built.report is None:
            return [f"building the spec failed: {built.stderr[-500:]}"]
        return parse_problems(built.report, min_parse_rate)

    proposal = propose_spec(
        report, documents, llm, run_id=run_id, validate=validate,
        max_attempts=max_attempts, budget=budget,
    )  # fmt: skip

    spec = proposal.spec
    chosen = next((b for s, b in reversed(builds) if s == spec), None)
    status: PrepareStatus = "ok" if not proposal.problems and not proposal.error else "problems"
    dropped: list[str] = []
    deduplicated: list[str] = []
    if chosen is not None and chosen.status == "ok" and chosen.report is not None:
        safer, dropped = _without_record_rules(spec, chosen.report)
        safer, deduplicated = _with_dedupe(safer, chosen.report)
        if dropped or deduplicated:
            rebuilt = runner.build(BuildRun(ingest_id=ingest_id, spec=safer))
            builds.append((safer, rebuilt))
            if rebuilt.status == "ok":
                spec, chosen = safer, rebuilt
    if chosen is None or chosen.status != "ok":
        # The model failed, or its spec never built: keep every column as text rather than nothing.
        spec = DatasetSpec(tables=[])
        chosen = runner.build(BuildRun(ingest_id=ingest_id, spec=spec))
        builds.append((spec, chosen))
        status = "fallback"
    grouped: StatusGroupsResult | None = None
    if status != "fallback" and chosen.status == "ok":
        made: list[BuildResult] = []
        spec, chosen, grouped = _add_status_groups(
            ingest_id, spec, chosen, runner, llm, documents=documents, run_id=run_id,
            budget=budget, made=made,
        )  # fmt: skip
        builds.extend((spec, built) for built in made)
    roles: InsightRolesResult | None = None
    if status != "fallback" and chosen.status == "ok":
        spec, roles = _add_insight_roles(
            spec, chosen, llm, documents=documents, run_id=run_id, budget=budget
        )
    for _, built in builds:
        if built is not chosen and built.output_dir is not None:
            shutil.rmtree(built.output_dir, ignore_errors=True)
    if chosen.status != "ok":
        status = "build_failed"
    return PreparedDataset(
        status=status,
        ingest=ingested,
        proposal=proposal,
        build=chosen,
        spec=spec,
        dropped_rules=dropped,
        deduplicated=deduplicated,
        status_groups=grouped,
        insight_roles=roles,
    )


def _add_insight_roles(
    spec: DatasetSpec,
    built: BuildResult,
    llm: LLMClient,
    *,
    documents: list[dict[str, str]],
    run_id: str,
    budget: RunBudget | None,
) -> tuple[DatasetSpec, InsightRolesResult | None]:
    """Name the roles insight cards use, once per spec. They do not change the build, so nothing
    is built again. Any failure keeps the spec without roles."""
    if built.report is None or spec.insight_roles is not None:
        return spec, None
    result = propose_insight_roles(built.report, documents, llm, run_id=run_id, budget=budget)
    if result.roles is None:
        return spec, result
    return spec.model_copy(update={"insight_roles": result.roles}), result


def _fitting_roles(spec: DatasetSpec, built: BuildResult | None) -> DatasetSpec:
    """Roles that no longer name columns of the build are dropped, so cards never read them."""
    if spec.insight_roles is None or built is None or built.report is None:
        return spec
    if roles_fit(spec.insight_roles, built.report):
        return spec
    return spec.model_copy(update={"insight_roles": None})


def _has_status_groups(spec: DatasetSpec) -> bool:
    return any(c.status_groups for t in spec.tables for c in t.columns)


def _add_status_groups(
    ingest_id: str,
    spec: DatasetSpec,
    chosen: BuildResult,
    runner: SandboxRunner,
    llm: LLMClient,
    *,
    documents: list[dict[str, str]],
    run_id: str,
    budget: RunBudget | None,
    made: list[BuildResult],
) -> tuple[DatasetSpec, BuildResult, StatusGroupsResult | None]:
    """Label the status columns of a good build and build once more with the labels. Any failure
    keeps the build as it was. A rebuild with labels appends to `made`, so the caller removes the
    build it does not keep."""
    if chosen.report is None or _has_status_groups(spec):
        return spec, chosen, None
    result = propose_status_groups(chosen.report, documents, llm, run_id=run_id, budget=budget)
    if not result.groups:
        return spec, chosen, result
    grouped = with_status_groups(spec, result.groups, chosen.report)
    rebuilt = runner.build(BuildRun(ingest_id=ingest_id, spec=grouped))
    made.append(rebuilt)
    if rebuilt.status == "ok" and rebuilt.report is not None:
        return grouped, rebuilt, result
    result.problems.append("the build with status groups failed; the build without them is kept")
    return spec, chosen, result


def rebuild_dataset(
    upload_id: str,
    runner: SandboxRunner,
    spec: DatasetSpec,
    *,
    min_parse_rate: float = MIN_PARSE_RATE,
    status_llm: LLMClient | None = None,
    documents: list[dict[str, str]] | None = None,
    run_id: str = "",
    budget: RunBudget | None = None,
) -> PreparedDataset:
    """Ingest an upload and build it with an approved spec, without the model. Used when files
    change under a spec the user already approved. With `status_llm`, a spec without status
    groups gets them (evals of saved specs); the Worker never passes it."""
    spec = keep_source_names(spec)
    ingested = runner.ingest(IngestRun(upload_id=upload_id, layout=spec.layout))
    if ingested.status != "ok" or ingested.report is None or ingested.output_dir is None:
        return PreparedDataset(status="ingest_failed", ingest=ingested)
    made: list[BuildResult] = []
    try:
        prepared = _rebuild(ingested, ingested.output_dir.name, runner, spec, min_parse_rate, made)
        if prepared.spec is not None:
            prepared.spec = _fitting_roles(prepared.spec, prepared.build)
        if status_llm is None or prepared.build is None or prepared.spec is None:
            return prepared
        if prepared.build.status != "ok":
            return prepared
        context = [*ingested.report.documents, *(documents or [])]
        spec, built, grouped = _add_status_groups(
            ingested.output_dir.name, prepared.spec, prepared.build, runner, status_llm,
            documents=context, run_id=run_id, budget=budget, made=made,
        )  # fmt: skip
        spec, roles = _add_insight_roles(
            spec, built, status_llm, documents=context, run_id=run_id, budget=budget
        )
    except BaseException:
        _remove_outputs(ingested, made)
        raise
    for other in made:
        if other is not built and other.output_dir is not None:
            shutil.rmtree(other.output_dir, ignore_errors=True)
    prepared.spec, prepared.build, prepared.status_groups = spec, built, grouped
    prepared.insight_roles = roles
    return prepared


def _rebuild(
    ingested: IngestResult,
    ingest_id: str,
    runner: SandboxRunner,
    spec: DatasetSpec,
    min_parse_rate: float,
    made: list[BuildResult],
) -> PreparedDataset:
    built = runner.build(BuildRun(ingest_id=ingest_id, spec=spec))
    made.append(built)
    if built.status != "ok" or built.report is None:
        return PreparedDataset(status="build_failed", ingest=ingested, build=built, spec=spec)
    report = built.report
    deduped, deduplicated = _with_dedupe(spec, report)
    if deduplicated:
        rebuilt = runner.build(BuildRun(ingest_id=ingest_id, spec=deduped))
        made.append(rebuilt)
        if rebuilt.status == "ok" and rebuilt.report is not None:
            if built.output_dir is not None:
                shutil.rmtree(built.output_dir, ignore_errors=True)
            spec, built, report = deduped, rebuilt, rebuilt.report
        else:
            if rebuilt.output_dir is not None:
                shutil.rmtree(rebuilt.output_dir, ignore_errors=True)
            deduplicated = []
    problems = parse_problems(report, min_parse_rate)
    status: PrepareStatus = "problems" if problems else "ok"
    return PreparedDataset(
        status=status, ingest=ingested, build=built, spec=spec, deduplicated=deduplicated
    )
