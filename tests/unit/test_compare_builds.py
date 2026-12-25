"""Comparing two builds of the same datasets value by value."""

import json
from pathlib import Path

import duckdb

from eval.ingestion.compare_builds import compare_builds, main


def make_build(root: Path, name: str, values: list[float | None]) -> None:
    folder = root / name
    folder.mkdir(parents=True)
    with duckdb.connect(str(folder / "dataset.duckdb")) as connection:
        connection.execute("CREATE TABLE sales (amount DOUBLE, _source VARCHAR, _row BIGINT)")
        connection.execute("CREATE TABLE _quarantine (raw_value VARCHAR)")
        for row, value in enumerate(values):
            connection.execute("INSERT INTO sales VALUES (?, 'f.csv', ?)", [value, row])


def test_identical_builds_report_no_change(tmp_path: Path) -> None:
    make_build(tmp_path / "old", "shop", [1.5, 22000, None])
    make_build(tmp_path / "new", "shop", [1.5, 22000, None])

    result = compare_builds(tmp_path / "old", tmp_path / "new")

    assert result == {
        "shop": {"sales": {"amount": {"rows_old": 3, "rows_new": 3, "changed": 0, "examples": []}}}
    }


def test_a_changed_value_is_counted_with_an_example(tmp_path: Path) -> None:
    make_build(tmp_path / "old", "shop", [12345, 2.5])
    make_build(tmp_path / "new", "shop", [12.345, 2.5])

    column = compare_builds(tmp_path / "old", tmp_path / "new")["shop"]["sales"]["amount"]

    assert column["changed"] == 1
    assert column["examples"] == [["12345.0", "12.345"]]


def test_a_column_missing_from_the_new_build_is_reported(tmp_path: Path) -> None:
    make_build(tmp_path / "old", "shop", [1.0])
    (tmp_path / "new" / "shop").mkdir(parents=True)
    with duckdb.connect(str(tmp_path / "new" / "shop" / "dataset.duckdb")) as connection:
        connection.execute("CREATE TABLE sales (_source VARCHAR, _row BIGINT)")

    column = compare_builds(tmp_path / "old", tmp_path / "new")["shop"]["sales"]["amount"]

    assert column == {"missing": True}


def test_aggregate_only_datasets_have_no_detail(tmp_path: Path) -> None:
    make_build(tmp_path / "old", "dev_shop", [1.0])
    make_build(tmp_path / "new", "dev_shop", [1.0])
    make_build(tmp_path / "old", "test_shop", [12345])
    make_build(tmp_path / "new", "test_shop", [12.345])
    names = tmp_path / "aggregate.txt"
    names.write_text("test_shop\n", encoding="utf-8")
    output = tmp_path / "out.json"

    assert (
        main(
            [
                str(tmp_path / "old"),
                str(tmp_path / "new"),
                "--aggregate-only",
                str(names),
                "--output",
                str(output),
            ]
        )
        == 0
    )

    report = json.loads(output.read_text(encoding="utf-8"))
    assert list(report["datasets"]) == ["dev_shop"]
    assert report["totals"] == {
        "datasets": 2,
        "columns": 2,
        "changed_columns": 1,
        "changed_values": 1,
        "missing": 0,
    }
    assert report["aggregate_only"] == {
        "datasets": 1,
        "columns": 1,
        "changed_columns": 1,
        "changed_values": 1,
        "missing": 0,
    }
    assert "12345" not in output.read_text(encoding="utf-8")
