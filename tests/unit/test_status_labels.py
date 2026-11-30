"""The status labels scorer: runs of the status step against hand labels."""

import json
from pathlib import Path

from da_agent.ingestion.build import BuildReport, ColumnBuild, TableBuild
from eval.ingestion.status_labels import predictions, score, template

LABELS = {
    "shop_a": {
        "orders.status": {"Xong": "completed", "Huỷ": "cancelled", "Mới": "in_progress"},
        "orders.payment": None,
    }
}


def write_build(root: Path, shop: str, columns: list[ColumnBuild]) -> None:
    day = ColumnBuild(name="day", source="Ngày", type="date")
    report = BuildReport(tables=[TableBuild(name="orders", source="don", columns=[day, *columns])])
    (root / "datasets" / shop).mkdir(parents=True)
    (root / "datasets" / shop / "build_report.json").write_text(report.model_dump_json())


def status(groups: dict[str, str]) -> ColumnBuild:
    values = ["Xong", "Huỷ", "Mới"]
    return ColumnBuild(name="status", source="TT", type="text", values=values, status_groups=groups)


def payment(groups: dict[str, str]) -> ColumnBuild:
    return ColumnBuild(
        name="payment", source="PT", type="text", values=["Tiền mặt", "Nợ"], status_groups=groups
    )


def test_the_template_lists_every_candidate_with_its_values(tmp_path: Path) -> None:
    write_build(tmp_path, "shop_a", [status({}), payment({})])

    assert template(tmp_path / "datasets") == {
        "shop_a": {
            "orders.status": {"Xong": "", "Huỷ": "", "Mới": ""},
            "orders.payment": {"Tiền mặt": "", "Nợ": ""},
        }
    }


def test_a_run_is_scored_by_values_columns_found_and_false_columns(tmp_path: Path) -> None:
    wrong_new = {"Xong": "completed", "Huỷ": "cancelled", "Mới": "other"}
    write_build(tmp_path, "shop_a", [status(wrong_new), payment({"Tiền mặt": "completed"})])

    [result] = score(LABELS, [predictions(tmp_path / "datasets")])

    assert result == {
        "values": 3, "values_right": 2, "status_columns": 1, "found": 1, "missed": 0,
        "false_columns": 1,
    }  # fmt: skip


def test_a_missed_column_counts_its_values_as_wrong(tmp_path: Path) -> None:
    write_build(tmp_path, "shop_a", [status({}), payment({})])

    [result] = score(LABELS, [predictions(tmp_path / "datasets")])

    assert (result["values_right"], result["found"], result["missed"]) == (0, 0, 1)


def test_agreement_counts_status_columns_equal_in_two_of_three_runs(tmp_path: Path) -> None:
    good = LABELS["shop_a"]["orders.status"]
    runs = []
    for index, groups in enumerate([good, good, {**good, "Mới": "other"}]):
        root = tmp_path / f"run{index}"
        write_build(root, "shop_a", [status(groups), payment({})])
        runs.append(predictions(root / "datasets"))

    results = score(LABELS, runs)

    assert [r["values_right"] for r in results] == [3, 3, 2]
    assert json.loads(json.dumps(results[-1]))["agreement"] == {"agreed": 1, "status_columns": 1}


def test_the_template_offers_blank_cells_when_a_column_has_them(tmp_path: Path) -> None:
    notes = ColumnBuild(name="note", source="GC", type="text", values=["Huỷ", "Mới"], non_blank=1)
    day = ColumnBuild(name="day", source="Ngày", type="date")
    report = BuildReport(
        tables=[TableBuild(name="orders", source="don", rows=5, columns=[day, notes])]
    )
    (tmp_path / "datasets" / "shop_b").mkdir(parents=True)
    (tmp_path / "datasets" / "shop_b" / "build_report.json").write_text(report.model_dump_json())

    assert template(tmp_path / "datasets") == {
        "shop_b": {"orders.note": {"Huỷ": "", "Mới": "", "": ""}}
    }
