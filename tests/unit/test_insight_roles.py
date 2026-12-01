"""Insight roles: a model names the measure, date, and dimensions once (design 2026-12-01)."""

import json
from typing import Any

import pytest

from da_agent.ingestion.build import BuildReport, ColumnBuild, TableBuild
from da_agent.ingestion.insight_roles import (
    check_roles,
    propose_insight_roles,
    roles_candidates,
    roles_fit,
)
from da_agent.ingestion.spec import DatasetSpec, InsightRoles, MeasureRole
from da_agent.llm.client import CostLedger, LLMClient, Route
from da_agent.llm.types import LLMRequest, LLMResponse, PermanentLLMError, Usage


def column(name: str, kind: str, **fields: Any) -> ColumnBuild:
    return ColumnBuild(name=name, source=fields.pop("source", name), type=kind, **fields)


ORDERS = TableBuild(
    name="orders",
    source="don_hang",
    description="one order",
    rows=500,
    columns=[
        column("order_date", "date", min_value="2025-01-01", max_value="2025-12-31"),
        column("branch", "text", values=["Q1", "Q3"]),
        column("product", "text", distinct=80),
        column("unit_price", "money", number_mean=30000.0),
        column("amount", "money", number_mean=90000.0),
        column("status", "text", values=["Xong", "Huỷ"], status_groups={"Xong": "completed",
                                                                     "Huỷ": "cancelled"}),
        column("status_group", "text", values=["completed", "cancelled"], source="status"),
    ],
)  # fmt: skip
PRODUCTS = TableBuild(
    name="products", source="sp", rows=80,
    columns=[column("name", "text", distinct=80), column("price", "money")],
)  # fmt: skip
SMALL = TableBuild(
    name="tiny", source="t", rows=10,
    columns=[column("day", "date"), column("total", "money")],
)  # fmt: skip
REPORT = BuildReport(tables=[ORDERS, PRODUCTS, SMALL])

GOOD = {
    "table": "orders",
    "date": "order_date",
    "measure": {"column": "amount", "label": "doanh thu"},
    "dimensions": ["branch", "product"],
    "counted": ["completed"],
}


def test_tables_with_a_date_and_a_number_are_candidates() -> None:
    assert [c.table for c in roles_candidates(REPORT)] == ["orders"]


def test_a_good_reply_becomes_roles() -> None:
    roles, problems = check_roles(GOOD, REPORT)

    assert problems == []
    assert roles == InsightRoles(
        table="orders", date="order_date", measure=MeasureRole(column="amount", label="doanh thu"),
        dimensions=["branch", "product"], counted=["completed"], group_column="status_group",
    )  # fmt: skip


@pytest.mark.parametrize(
    ("change", "fragment"),
    [
        ({"table": "products"}, "table"),
        ({"date": "branch"}, "date"),
        ({"measure": {"column": "branch", "label": "x"}}, "measure"),
        ({"measure": {"column": "amount", "label": ""}}, "label"),
        ({"measure": {"column": "amount", "label": "x" * 41}}, "label"),
        ({"dimensions": ["unit_price"]}, "dimension"),
        ({"dimensions": ["branch", "product", "status", "branch", "product"]}, "dimension"),
        ({"dimensions": ["amount"]}, "dimension"),
        ({"dimensions": ["status_group"]}, "dimension"),
        ({"counted": ["paid"]}, "counted"),
    ],
)
def test_bad_roles_are_problems(change: dict[str, Any], fragment: str) -> None:
    roles, problems = check_roles(GOOD | change, REPORT)

    assert roles is None
    assert any(fragment in problem for problem in problems)


def test_counted_needs_a_group_column() -> None:
    plain = ORDERS.model_copy(
        update={"columns": [c for c in ORDERS.columns if c.name != "status_group"]}
    )
    roles, problems = check_roles(GOOD, BuildReport(tables=[plain]))

    assert roles is None and any("counted" in p for p in problems)
    roles, problems = check_roles(GOOD | {"counted": []}, BuildReport(tables=[plain]))
    assert roles is not None and problems == []


def test_roles_fit_a_build_only_while_their_columns_exist() -> None:
    roles, _ = check_roles(GOOD, REPORT)
    assert roles is not None and roles_fit(roles, REPORT)

    renamed = ORDERS.model_copy(
        update={"columns": [c for c in ORDERS.columns if c.name != "amount"]}
    )
    assert not roles_fit(roles, BuildReport(tables=[renamed]))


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


def client(script: list) -> tuple[LLMClient, Scripted]:
    adapter = Scripted(script)
    return LLMClient(
        [Route(adapter, "m")], CostLedger(), sleep=lambda _: None, max_retries=0
    ), adapter


DOCS = [{"path": "rules.md", "text": "Revenue is <b>amount</b> of completed orders."}]


def test_no_candidate_means_no_call() -> None:
    llm, adapter = client([])

    result = propose_insight_roles(BuildReport(tables=[PRODUCTS]), [], llm, run_id="r")

    assert result.roles is None and adapter.requests == []


def test_a_good_reply_is_kept_in_one_call() -> None:
    llm, adapter = client([json.dumps(GOOD)])

    result = propose_insight_roles(REPORT, DOCS, llm, run_id="r")

    assert result.roles is not None and result.roles.measure.column == "amount"
    assert result.attempts == 1 and len(adapter.requests) == 1


def test_none_is_a_reply() -> None:
    llm, _ = client([json.dumps({"none": "no sales table"})])

    result = propose_insight_roles(REPORT, [], llm, run_id="r")

    assert result.roles is None and result.none_reason == "no sales table"


def test_problems_go_back_once_and_the_fixed_reply_is_kept() -> None:
    llm, adapter = client([json.dumps(GOOD | {"date": "branch"}), json.dumps(GOOD)])

    result = propose_insight_roles(REPORT, [], llm, run_id="r")

    assert result.roles is not None and result.attempts == 2
    assert "date" in (adapter.requests[1].messages[-1].content or "")


def test_an_empty_reply_is_asked_again() -> None:
    llm, _ = client(["", json.dumps(GOOD)])

    assert propose_insight_roles(REPORT, [], llm, run_id="r").roles is not None


def test_a_model_error_gives_no_roles() -> None:
    llm, _ = client([PermanentLLMError("down")])

    result = propose_insight_roles(REPORT, [], llm, run_id="r")

    assert result.roles is None and result.error


def test_cell_values_and_documents_are_framed_as_data() -> None:
    llm, adapter = client([json.dumps(GOOD)])

    propose_insight_roles(REPORT, DOCS, llm, run_id="r")

    user = adapter.requests[0].messages[1].content or ""
    assert '<document name="rules.md">' in user and "Q1" in user
    assert "</document>" in user and user.count("<document") == 1


def test_spec_keeps_roles() -> None:
    roles, _ = check_roles(GOOD, REPORT)
    spec = DatasetSpec(tables=[], insight_roles=roles)

    assert DatasetSpec.model_validate(spec.model_dump(mode="json")).insight_roles == roles


TWO_GROUPS = ORDERS.model_copy(
    update={
        "columns": [
            column("paid", "text", values=["Đã trả", "Chưa"], status_groups={"Đã trả": "completed",
                                                                         "Chưa": "in_progress"}),
            column("paid_group", "text", values=["completed", "in_progress"], source="paid"),
            *ORDERS.columns,
        ]
    }
)  # fmt: skip


def test_with_two_group_columns_counted_needs_its_column() -> None:
    report = BuildReport(tables=[TWO_GROUPS])

    roles, problems = check_roles(GOOD, report)
    assert roles is None and any("group_column" in p for p in problems)

    roles, problems = check_roles(GOOD | {"group_column": "status_group"}, report)
    assert problems == [] and roles is not None and roles.group_column == "status_group"


def test_with_one_group_column_counted_uses_it() -> None:
    roles, _ = check_roles(GOOD, REPORT)

    assert roles is not None and roles.group_column == "status_group"


def test_a_group_column_that_is_not_one_is_refused() -> None:
    roles, problems = check_roles(GOOD | {"group_column": "branch"}, REPORT)

    assert roles is None and any("group_column" in p for p in problems)


def test_null_lists_read_as_empty() -> None:
    roles, problems = check_roles(GOOD | {"dimensions": None, "counted": None}, REPORT)

    assert problems == [] and roles is not None
    assert (roles.dimensions, roles.counted, roles.group_column) == ([], [], None)
