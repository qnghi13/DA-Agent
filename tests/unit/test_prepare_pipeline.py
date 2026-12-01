"""prepare_dataset: ingest, propose, build, and parse-rate feedback, with a fake Runner."""

import json
from pathlib import Path

from da_agent.ingestion.build import BuildReport, ColumnBuild, TableBuild
from da_agent.ingestion.pipeline import parse_problems, prepare_dataset, rebuild_dataset
from da_agent.ingestion.report import (
    ColumnProfile,
    ColumnReport,
    FamilyFinding,
    IngestReport,
    TableReport,
)
from da_agent.ingestion.spec import ColumnSpec, DatasetSpec, InsightRoles, MeasureRole, TableSpec
from da_agent.llm.client import CostLedger, LLMClient, Route
from da_agent.llm.types import LLMRequest, LLMResponse, PermanentLLMError, Usage
from da_agent.runner.runner import BuildResult, BuildRun, IngestResult, IngestRun

REPORT = IngestReport(
    tables=[
        TableReport(
            name="don",
            sources=[],
            row_count=2,
            columns=[ColumnReport(name="Tổng", profile=ColumnProfile(non_null=2))],
        )
    ],
    documents=[{"path": "README.md", "text": "notes"}],
)
GOOD = json.dumps(
    {"tables": [{"source": "don", "name": "orders", "columns": [
        {"source": "Tổng", "name": "total", "type": "money"}]}]}
)  # fmt: skip


def build_report(parsed: int) -> BuildReport:
    column = ColumnBuild(name="total", source="Tổng", type="money", non_blank=100, parsed=parsed)
    return BuildReport(tables=[TableBuild(name="orders", source="don", columns=[column])])


class FakeRunner:
    def __init__(self, tmp_path: Path, builds: list[BuildReport], ingest_ok: bool = True) -> None:
        self.tmp_path = tmp_path
        self.builds = list(builds)
        self.ingest_ok = ingest_ok
        self.specs: list = []

    def ingest(self, request: IngestRun) -> IngestResult:
        out = self.tmp_path / "ing"
        out.mkdir(exist_ok=True)
        if not self.ingest_ok:
            return IngestResult(status="error", exit_code=1, stderr="boom", report=None,
                                output_dir=None, duration_seconds=1)  # fmt: skip
        return IngestResult(status="ok", exit_code=0, stderr="", report=REPORT, output_dir=out,
                            duration_seconds=1)  # fmt: skip

    def build(self, request: BuildRun) -> BuildResult:
        self.specs.append(request.spec)
        out = self.tmp_path / f"build{len(self.specs)}"
        out.mkdir()
        return BuildResult(status="ok", exit_code=0, stderr="", report=self.builds.pop(0),
                           output_dir=out, duration_seconds=1)  # fmt: skip


class Scripted:
    provider = "fake"

    def __init__(self, script: list) -> None:
        self.script = list(script)
        self.requests: list[LLMRequest] = []

    def complete(self, request: LLMRequest, model: str) -> LLMResponse:
        self.requests.append(request)
        step = self.script.pop(0)
        if isinstance(step, Exception):
            raise step
        return LLMResponse(content=step, usage=Usage(input_tokens=10, output_tokens=5))


def llm(script: list) -> tuple[LLMClient, Scripted]:
    adapter = Scripted(script)
    return LLMClient(
        [Route(adapter, "m")], CostLedger(), sleep=lambda _: None, max_retries=0
    ), adapter


def test_a_good_spec_is_built_once(tmp_path: Path) -> None:
    runner = FakeRunner(tmp_path, [build_report(parsed=100)])
    client, _ = llm([GOOD])

    prepared = prepare_dataset("up", runner, client, run_id="r")  # type: ignore[arg-type]

    assert prepared.status == "ok"
    assert prepared.proposal is not None and prepared.proposal.attempts == 1
    assert prepared.build is not None and prepared.build.output_dir == tmp_path / "build1"


def test_low_parse_rates_go_back_to_the_model_and_old_builds_are_removed(tmp_path: Path) -> None:
    runner = FakeRunner(tmp_path, [build_report(parsed=60), build_report(parsed=100)])
    client, adapter = llm([GOOD, GOOD])

    prepared = prepare_dataset("up", runner, client, run_id="r")  # type: ignore[arg-type]

    assert prepared.proposal is not None and prepared.proposal.attempts == 2
    assert "parsed 60%" in (adapter.requests[-1].messages[-1].content or "")
    assert prepared.build is not None and prepared.build.output_dir == tmp_path / "build2"
    assert not (tmp_path / "build1").exists()


def test_a_failed_ingest_stops_early(tmp_path: Path) -> None:
    client, adapter = llm([])

    prepared = prepare_dataset("up", FakeRunner(tmp_path, [], ingest_ok=False), client, run_id="r")  # type: ignore[arg-type]

    assert prepared.status == "ingest_failed"
    assert adapter.requests == []


def test_a_model_failure_falls_back_to_text_columns(tmp_path: Path) -> None:
    runner = FakeRunner(tmp_path, [build_report(parsed=100)])
    client, _ = llm([PermanentLLMError("bad key")])

    prepared = prepare_dataset("up", runner, client, run_id="r")  # type: ignore[arg-type]

    assert prepared.status == "fallback"
    assert runner.specs[-1].tables == []


def test_parse_problems_name_the_column_rate_and_failing_values() -> None:
    report = build_report(parsed=90)
    report.tables[0].columns[0].failed_samples = ["abc"]

    problems = parse_problems(report, min_parse_rate=0.98)

    assert problems == ["orders.total (money): parsed 90% of 100 values; failing values: ['abc']"]


def test_a_rule_that_excludes_too_many_rows_is_a_problem() -> None:
    from da_agent.ingestion.build import ExcludedRule

    report = build_report(parsed=100)
    table = report.tables[0]
    table.raw_rows = 1000
    table.excluded = [ExcludedRule(reason="subtotal", rows=20), ExcludedRule(reason="x", rows=300)]

    problems = parse_problems(report, max_excluded_share=0.1)

    assert problems == [
        "orders: exclude rule 'x' removed 300 of 1000 rows (30%); exclude only summary or note rows"
    ]


def test_rows_of_a_subtotal_shape_do_not_count_toward_the_share() -> None:
    """A book with few entries a day has a total for every few records (ADR 0054)."""
    from da_agent.ingestion.build import ExcludedRule

    report = build_report(parsed=100)
    table = report.tables[0]
    table.raw_rows = 1000
    table.excluded = [
        ExcludedRule(reason="daily totals", rows=300, subtotal_rows=300),
        ExcludedRule(reason="x", rows=300, subtotal_rows=100),
    ]

    problems = parse_problems(report, max_excluded_share=0.1)

    assert problems == [
        "orders: exclude rule 'x' removed 300 of 1000 rows (30%); exclude only summary or note rows"
    ]


def test_kept_subtotals_and_rules_on_full_rows_are_problems() -> None:
    from da_agent.ingestion.build import ExcludedRule, SubtotalCheck

    report = build_report(parsed=100)
    table = report.tables[0]
    table.raw_rows = 1000
    table.subtotal_checks = [
        SubtotalCheck(columns=["Tên", "Tổng"], rows=30, sums_above=28, kept=30),
        SubtotalCheck(columns=["Ghi chú"], rows=5, sums_above=5, kept=0),
    ]
    table.excluded = [ExcludedRule(reason="notes", rows=60, full_rows=60)]

    problems = parse_problems(report)

    assert len(problems) == 2
    assert "30 rows" in problems[0] and "['Tên', 'Tổng']" in problems[0]
    assert "'notes'" in problems[1] and "60" in problems[1]


def test_a_rule_that_removes_rows_with_an_identifier_is_a_problem() -> None:
    from da_agent.ingestion.build import ExcludedRule

    report = build_report(parsed=100)
    report.tables[0].raw_rows = 1000
    report.tables[0].excluded = [
        ExcludedRule(reason="no customer", rows=12, with_identifier=12, identifier="Mã đơn")
    ]

    [problem] = parse_problems(report)

    assert "'no customer'" in problem and "'Mã đơn'" in problem


def test_rules_still_removing_records_after_the_last_attempt_are_dropped(tmp_path: Path) -> None:
    from da_agent.ingestion.build import ExcludedRule

    greedy = json.dumps(
        {"tables": [{"source": "don", "name": "orders", "exclude_rows": [
            {"when": [{"column": "Tổng", "op": "not_blank"}], "reason": "totals"}]}]}
    )  # fmt: skip
    bad = build_report(parsed=100)
    bad.tables[0].raw_rows = 100
    bad.tables[0].excluded = [ExcludedRule(reason="totals", position=1, rows=50, full_rows=50)]
    runner = FakeRunner(tmp_path, [bad, build_report(parsed=100)])
    client, _ = llm([greedy])

    prepared = prepare_dataset("up", runner, client, run_id="r", max_attempts=1)  # type: ignore[arg-type]

    assert prepared.status == "problems"
    assert runner.specs[-1].tables[0].exclude_rows == []
    assert prepared.spec == runner.specs[-1]
    assert prepared.dropped_rules == ["orders: 'totals'"]
    assert prepared.build is not None and prepared.build.output_dir == tmp_path / "build2"
    assert not (tmp_path / "build1").exists()


def test_a_spec_without_record_removing_rules_is_kept_as_proposed(tmp_path: Path) -> None:
    runner = FakeRunner(tmp_path, [build_report(parsed=100)])
    client, _ = llm([GOOD])

    prepared = prepare_dataset("up", runner, client, run_id="r")  # type: ignore[arg-type]

    assert prepared.dropped_rules == []
    assert prepared.proposal is not None and prepared.spec == prepared.proposal.spec


def test_only_rules_actually_removed_are_reported_as_dropped() -> None:
    from da_agent.ingestion.build import ExcludedRule
    from da_agent.ingestion.pipeline import _without_record_rules
    from da_agent.ingestion.spec import DatasetSpec

    spec = DatasetSpec.model_validate_json(GOOD)
    report = build_report(parsed=100)
    report.tables[0].raw_rows = 100
    report.tables[0].excluded = [ExcludedRule(reason="x", position=3, rows=50, full_rows=50)]

    safer, dropped = _without_record_rules(spec, report)

    assert (safer, dropped) == (spec, [])


def test_a_saved_spec_is_rebuilt_without_the_model(tmp_path: Path) -> None:
    from da_agent.ingestion.pipeline import rebuild_dataset
    from da_agent.ingestion.spec import DatasetSpec

    spec = DatasetSpec.model_validate_json(GOOD)
    runner = FakeRunner(tmp_path, [build_report(parsed=100)])

    prepared = rebuild_dataset("up", runner, spec)  # type: ignore[arg-type]

    assert prepared.status == "ok"
    assert runner.specs == [spec] and prepared.spec == spec
    assert prepared.proposal is None


def test_a_rebuild_reports_problems_but_keeps_the_build(tmp_path: Path) -> None:
    from da_agent.ingestion.pipeline import rebuild_dataset
    from da_agent.ingestion.spec import DatasetSpec

    runner = FakeRunner(tmp_path, [build_report(parsed=50)])

    prepared = rebuild_dataset("up", runner, DatasetSpec.model_validate_json(GOOD))  # type: ignore[arg-type]

    assert prepared.status == "problems"
    assert prepared.build is not None and prepared.build.output_dir == tmp_path / "build1"


def test_a_rebuild_keeps_source_names_that_are_identifiers(tmp_path: Path) -> None:
    from da_agent.ingestion.pipeline import rebuild_dataset
    from da_agent.ingestion.spec import DatasetSpec

    spec = DatasetSpec.model_validate_json(
        '{"tables": [{"source": "don", "name": "orders", "columns": '
        '[{"source": "TriGia", "name": "tri_gia", "type": "money"}]}]}'
    )
    runner = FakeRunner(tmp_path, [build_report(parsed=100)])

    prepared = rebuild_dataset("up", runner, spec)  # type: ignore[arg-type]

    assert [c.name for c in runner.specs[0].tables[0].columns] == ["TriGia"]
    assert prepared.spec == runner.specs[0]


def repeated_report(key: list[str]) -> BuildReport:
    report = build_report(parsed=100)
    report.tables[0].duplicate_rows = 3
    report.tables[0].duplicate_key = key
    return report


def test_proven_double_entries_are_removed_by_a_rebuild(tmp_path: Path) -> None:
    runner = FakeRunner(tmp_path, [repeated_report(["total"]), build_report(parsed=100)])
    client, _ = llm([GOOD])

    prepared = prepare_dataset("up", runner, client, run_id="r")  # type: ignore[arg-type]

    assert runner.specs[-1].tables[0].dedupe == "exact"
    assert prepared.spec == runner.specs[-1]
    assert prepared.deduplicated == ["orders"]
    assert prepared.build is not None and prepared.build.output_dir == tmp_path / "build2"
    assert not (tmp_path / "build1").exists()


def test_repeats_without_a_key_stay(tmp_path: Path) -> None:
    runner = FakeRunner(tmp_path, [repeated_report([])])
    client, _ = llm([GOOD])

    prepared = prepare_dataset("up", runner, client, run_id="r")  # type: ignore[arg-type]

    assert len(runner.specs) == 1
    assert prepared.deduplicated == []


def test_a_rebuild_also_removes_proven_double_entries(tmp_path: Path) -> None:
    from da_agent.ingestion.pipeline import rebuild_dataset
    from da_agent.ingestion.spec import DatasetSpec

    runner = FakeRunner(tmp_path, [repeated_report(["total"]), build_report(parsed=100)])

    prepared = rebuild_dataset("up", runner, DatasetSpec.model_validate_json(GOOD))  # type: ignore[arg-type]

    assert prepared.status == "ok"
    assert runner.specs[-1].tables[0].dedupe == "exact"
    assert prepared.deduplicated == ["orders"]
    assert not (tmp_path / "build1").exists()


def test_tables_missing_from_the_spec_are_deduplicated_too(tmp_path: Path) -> None:
    from da_agent.ingestion.pipeline import rebuild_dataset
    from da_agent.ingestion.spec import DatasetSpec

    runner = FakeRunner(tmp_path, [repeated_report(["total"]), build_report(parsed=100)])

    prepared = rebuild_dataset("up", runner, DatasetSpec(tables=[]))  # type: ignore[arg-type]

    [table] = runner.specs[-1].tables
    assert (table.source, table.name, table.dedupe) == ("don", "orders", "exact")
    assert prepared.deduplicated == ["orders"]


def test_a_failure_after_ingest_leaves_no_folder_in_staging(tmp_path: Path) -> None:
    import pytest

    class Exploding(FakeRunner):
        def build(self, request: BuildRun) -> BuildResult:
            if self.specs:
                raise RuntimeError("worker lost")
            return super().build(request)

    runner = Exploding(tmp_path, [build_report(parsed=60)])
    client, _ = llm([GOOD, GOOD])

    with pytest.raises(RuntimeError):
        prepare_dataset("up", runner, client, run_id="r")  # type: ignore[arg-type]

    assert list(tmp_path.iterdir()) == []


def test_a_failed_rebuild_leaves_no_folder_in_staging(tmp_path: Path) -> None:
    import pytest

    from da_agent.ingestion.pipeline import rebuild_dataset
    from da_agent.ingestion.spec import DatasetSpec

    class Exploding(FakeRunner):
        def build(self, request: BuildRun) -> BuildResult:
            raise RuntimeError("worker lost")

    with pytest.raises(RuntimeError):
        rebuild_dataset("up", Exploding(tmp_path, []), DatasetSpec(tables=[]))  # type: ignore[arg-type]

    assert list(tmp_path.iterdir()) == []


FLAGGED = REPORT.model_copy(
    update={
        "layout": [
            FamilyFinding(
                family="f1", sources=["book.xlsx#S"], flags=["header_rows"], regions=1,
                region_bounds=["A1:C9"], columns=["No"], preview="A1: No",
            )
        ]
    }
)  # fmt: skip
LAYOUT_REPLY = json.dumps({"families": [{"family": "f1", "header": [{"row": 2}]}]})


class LayoutRunner(FakeRunner):
    """Ingest without a layout reports a flagged family; with one, coverage `coverage`."""

    def __init__(self, tmp_path: Path, builds: list[BuildReport], coverage: float | None) -> None:
        super().__init__(tmp_path, builds)
        self.coverage = coverage
        self.ingests: list[IngestRun] = []

    def ingest(self, request: IngestRun) -> IngestResult:
        self.ingests.append(request)
        out = self.tmp_path / f"ing{len(self.ingests)}"
        out.mkdir()
        report = FLAGGED
        if request.layout is not None:
            if self.coverage is None:
                return IngestResult(status="error", exit_code=1, stderr="boom", report=None,
                                    output_dir=out, duration_seconds=1)  # fmt: skip
            found = FLAGGED.layout[0].model_copy(update={"coverage": self.coverage})
            report = FLAGGED.model_copy(update={"layout": [found]})
        return IngestResult(status="ok", exit_code=0, stderr="", report=report, output_dir=out,
                            duration_seconds=1)  # fmt: skip


def test_the_ingest_model_proposes_layouts_and_the_spec_model_proposes_the_spec(
    tmp_path: Path,
) -> None:
    runner = LayoutRunner(tmp_path, [build_report(parsed=100)], coverage=1.0)
    spec_client, spec_adapter = llm([GOOD])
    layout_client, layout_adapter = llm([LAYOUT_REPLY])

    prepared = prepare_dataset(
        "up", runner, spec_client, run_id="r", layout_llm=layout_client, layout_candidates=1
    )  # type: ignore[arg-type]

    assert prepared.status == "ok"
    assert len(layout_adapter.requests) == 1 and len(spec_adapter.requests) == 1
    assert prepared.spec is not None and prepared.spec.layout is not None
    assert prepared.spec.layout.families[0].header[0].row == 2
    assert prepared.ingest.output_dir == tmp_path / "ing2"
    assert not (tmp_path / "ing1").exists()


def test_when_every_layout_fails_the_fast_path_report_is_kept_with_a_warning(
    tmp_path: Path,
) -> None:
    runner = LayoutRunner(tmp_path, [build_report(parsed=100)], coverage=None)
    spec_client, _ = llm([GOOD])
    layout_client, _ = llm([LAYOUT_REPLY])

    prepared = prepare_dataset(
        "up",
        runner,
        spec_client,
        run_id="r",
        layout_llm=layout_client,
        layout_candidates=1,
        layout_rounds=1,
    )  # type: ignore[arg-type]

    assert prepared.status == "ok"
    assert prepared.ingest.output_dir == tmp_path / "ing1"
    assert not (tmp_path / "ing2").exists()
    assert prepared.spec is not None and prepared.spec.layout is None
    assert any("layout" in w for w in prepared.ingest.report.warnings)


def test_a_layout_model_error_keeps_the_fast_path(tmp_path: Path) -> None:
    runner = LayoutRunner(tmp_path, [build_report(parsed=100)], coverage=1.0)
    spec_client, _ = llm([GOOD])
    layout_client, _ = llm([PermanentLLMError("no quota")])

    prepared = prepare_dataset("up", runner, spec_client, run_id="r", layout_llm=layout_client)  # type: ignore[arg-type]

    assert prepared.status == "ok"
    assert len(runner.ingests) == 1
    assert any("no quota" in w for w in prepared.ingest.report.warnings)


def test_a_rebuild_ingests_with_the_approved_layout(tmp_path: Path) -> None:
    from da_agent.ingestion.layout_spec import LayoutSpec
    from da_agent.ingestion.pipeline import rebuild_dataset
    from da_agent.ingestion.spec import ColumnSpec, DatasetSpec, TableSpec

    runner = LayoutRunner(tmp_path, [build_report(parsed=100)], coverage=1.0)
    layout = LayoutSpec.model_validate(json.loads(LAYOUT_REPLY))
    spec = DatasetSpec(
        tables=[
            TableSpec(
                source="don",
                name="orders",
                columns=[ColumnSpec(source="Tổng", name="total", type="money")],
            )
        ],
        layout=layout,
    )

    rebuild_dataset("up", runner, spec)  # type: ignore[arg-type]

    assert runner.ingests[0].layout == layout


def test_a_layout_in_the_spec_reply_is_never_kept(tmp_path: Path) -> None:
    runner = FakeRunner(tmp_path, [build_report(parsed=100)])
    sneaky = json.loads(GOOD) | {"layout": json.loads(LAYOUT_REPLY)}
    client, _ = llm([json.dumps(sneaky)])

    prepared = prepare_dataset("up", runner, client, run_id="r")  # type: ignore[arg-type]

    assert prepared.spec is not None and prepared.spec.layout is None


def test_an_error_in_the_layout_stage_removes_the_fast_path_ingest_too(tmp_path: Path) -> None:
    import pytest

    class Breaking(LayoutRunner):
        def ingest(self, request: IngestRun) -> IngestResult:
            if request.layout is not None:
                raise RuntimeError("runner went away")
            return super().ingest(request)

    runner = Breaking(tmp_path, [], coverage=1.0)
    spec_client, _ = llm([])
    layout_client, _ = llm([LAYOUT_REPLY])

    with pytest.raises(RuntimeError):
        prepare_dataset("up", runner, spec_client, run_id="r", layout_llm=layout_client)  # type: ignore[arg-type]

    assert not (tmp_path / "ing1").exists()


def dated_report(groups: dict[str, str] | None = None) -> BuildReport:
    """An orders table with a date and a status column, as a build reports it."""
    status = ColumnBuild(
        name="status", source="Trạng thái", type="text", values=["Xong", "Huỷ"],
        status_groups=groups or {},
    )  # fmt: skip
    day = ColumnBuild(name="day", source="Ngày", type="date")
    return BuildReport(tables=[TableBuild(name="orders", source="don", columns=[day, status])])


GROUPS_REPLY = json.dumps(
    {"columns": [{"table": "orders", "column": "status",
                  "groups": {"Xong": "completed", "Huỷ": "cancelled"}}]}
)  # fmt: skip


def test_status_groups_are_added_after_the_spec_and_built(tmp_path: Path) -> None:
    runner = FakeRunner(tmp_path, [dated_report(), dated_report({"Xong": "completed"})])
    client, adapter = llm([GOOD, GROUPS_REPLY])

    prepared = prepare_dataset("u1", runner, client, run_id="r1")

    assert prepared.status == "ok"
    assert len(adapter.requests) == 2 and len(runner.specs) == 2
    [orders] = prepared.spec.tables
    status = next(c for c in orders.columns if c.source == "Trạng thái")
    assert status.status_groups == {"Xong": "completed", "Huỷ": "cancelled"}
    assert prepared.build.output_dir == tmp_path / "build2"
    assert not (tmp_path / "build1").exists()
    assert prepared.status_groups is not None and prepared.status_groups.attempts == 1


def test_a_failed_group_step_keeps_the_first_build(tmp_path: Path) -> None:
    runner = FakeRunner(tmp_path, [dated_report()])
    client, _ = llm([GOOD, PermanentLLMError("down")])

    prepared = prepare_dataset("u1", runner, client, run_id="r1")

    assert prepared.status == "ok"
    assert len(runner.specs) == 1
    assert prepared.build.output_dir == tmp_path / "build1"
    assert prepared.status_groups is not None and prepared.status_groups.error


def test_a_rebuild_with_a_status_model_adds_groups(tmp_path: Path) -> None:
    runner = FakeRunner(tmp_path, [dated_report(), dated_report({"Xong": "completed"})])
    client, adapter = llm([GROUPS_REPLY])
    spec = DatasetSpec(tables=[TableSpec(source="don", name="orders")])
    described = [{"path": "user description", "text": "Chờ giao means waiting."}]

    prepared = rebuild_dataset(
        "u1", runner, spec, status_llm=client, documents=described, run_id="r1"
    )

    # The upload's own documents reach the step too, as when a dataset is first prepared.
    prompt = adapter.requests[0].messages[-1].content or ""
    assert "notes" in prompt and "Chờ giao means waiting." in prompt

    assert len(runner.specs) == 2
    assert prepared.spec.tables[0].columns[0].status_groups == {
        "Xong": "completed", "Huỷ": "cancelled"
    }  # fmt: skip
    assert not (tmp_path / "build1").exists()


def test_a_rebuild_of_a_grouped_spec_makes_no_call(tmp_path: Path) -> None:
    runner = FakeRunner(tmp_path, [dated_report({"Xong": "completed", "Huỷ": "cancelled"})])
    client, adapter = llm([])
    grouped = ColumnSpec(
        source="Trạng thái", name="status", status_groups={"Xong": "completed", "Huỷ": "cancelled"}
    )
    spec = DatasetSpec(tables=[TableSpec(source="don", name="orders", columns=[grouped])])

    rebuild_dataset("u1", runner, spec, status_llm=client, run_id="r1")

    assert adapter.requests == [] and len(runner.specs) == 1


def sales_report(amount: bool = True) -> BuildReport:
    """A sales table with a date, a branch, and an amount: an insight roles candidate."""
    columns = [
        ColumnBuild(name="day", source="Ngày", type="date"),
        ColumnBuild(name="branch", source="Chi nhánh", type="text", values=["Q1", "Q3"]),
    ]
    if amount:
        columns.append(ColumnBuild(name="amount", source="Tiền", type="money"))
    else:
        columns.append(ColumnBuild(name="qty", source="SL", type="integer"))
    return BuildReport(tables=[TableBuild(name="orders", source="don", rows=100, columns=columns)])


NO_GROUPS = json.dumps({"columns": []})
ROLES_REPLY = json.dumps(
    {"table": "orders", "date": "day", "measure": {"column": "amount", "label": "doanh thu"},
     "dimensions": ["branch"], "counted": []}
)  # fmt: skip


def test_insight_roles_are_added_after_the_build(tmp_path: Path) -> None:
    runner = FakeRunner(tmp_path, [sales_report()])
    client, _ = llm([GOOD, NO_GROUPS, ROLES_REPLY])

    prepared = prepare_dataset("u1", runner, client, run_id="r1")

    assert prepared.status == "ok" and len(runner.specs) == 1
    assert prepared.spec.insight_roles is not None
    assert prepared.spec.insight_roles.measure.label == "doanh thu"
    assert prepared.insight_roles is not None and prepared.insight_roles.attempts == 1


def test_a_failed_roles_step_keeps_the_dataset(tmp_path: Path) -> None:
    runner = FakeRunner(tmp_path, [sales_report()])
    client, _ = llm([GOOD, NO_GROUPS, PermanentLLMError("down")])

    prepared = prepare_dataset("u1", runner, client, run_id="r1")

    assert prepared.status == "ok" and prepared.spec.insight_roles is None


def roles_spec() -> DatasetSpec:
    roles = InsightRoles(
        table="orders", date="day", measure=MeasureRole(column="amount", label="doanh thu"),
        dimensions=["branch"],
    )  # fmt: skip
    return DatasetSpec(tables=[TableSpec(source="don", name="orders")], insight_roles=roles)


def test_a_rebuild_keeps_roles_that_fit_without_a_call(tmp_path: Path) -> None:
    runner = FakeRunner(tmp_path, [sales_report()])
    client, adapter = llm([NO_GROUPS])

    prepared = rebuild_dataset("u1", runner, roles_spec(), status_llm=client, run_id="r1")

    assert len(adapter.requests) == 1  # the status step only
    assert prepared.spec.insight_roles == roles_spec().insight_roles


def test_a_rebuild_drops_roles_naming_a_missing_column(tmp_path: Path) -> None:
    runner = FakeRunner(tmp_path, [sales_report(amount=False)])

    prepared = rebuild_dataset("u1", runner, roles_spec())

    assert prepared.status == "ok" and prepared.spec.insight_roles is None


def test_a_rebuild_with_a_status_model_adds_roles(tmp_path: Path) -> None:
    runner = FakeRunner(tmp_path, [sales_report()])
    client, _ = llm([NO_GROUPS, ROLES_REPLY])
    spec = DatasetSpec(tables=[TableSpec(source="don", name="orders")])

    prepared = rebuild_dataset("u1", runner, spec, status_llm=client, run_id="r1")

    assert prepared.spec.insight_roles is not None
