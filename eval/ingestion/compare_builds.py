# ruff: noqa: S608 - SQL over table and column names read from our own build files, quoted by q().
"""Compare two builds of the same datasets value by value.

A change to ingestion that should leave some data alone, such as Vietnamese shops when the reading
of English numbers changes, is checked by rebuilding from the saved specs ($0, prepare
--reuse-specs) and comparing every value of every column, matched on (_source, _row).

    uv run python -m eval.ingestion.compare_builds OLD NEW --output FILE
        [--aggregate-only NAMES_FILE]

Datasets named in NAMES_FILE, one per line, count only in totals: no per-column detail and no
example values leave this tool for them (a benchmark's test split).
"""

import argparse
import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import duckdb

from da_agent.ingestion.sqltext import lit, q

DATABASE = "dataset.duckdb"
EXAMPLES = 3
KEY_COLUMNS = ("_source", "_row")


def _columns(connection: duckdb.DuckDBPyConnection, database: str) -> dict[str, list[str]]:
    rows = connection.execute(
        "SELECT table_name, column_name FROM duckdb_columns() "
        f"WHERE database_name = {lit(database)} ORDER BY table_name, column_index"
    ).fetchall()
    tables: dict[str, list[str]] = {}
    for table, column in rows:
        if not table.startswith("_"):
            tables.setdefault(table, []).append(column)
    return tables


def _compare_column(
    connection: duckdb.DuckDBPyConnection, table: str, column: str
) -> dict[str, Any]:
    old, new = f"o.{q(table)}", f"n.{q(table)}"
    rows_old = connection.execute(f"SELECT count(*) FROM {old}").fetchone()
    rows_new = connection.execute(f"SELECT count(*) FROM {new}").fetchone()
    joined = (
        f"FROM {old} AS a FULL JOIN {new} AS b USING ({', '.join(q(k) for k in KEY_COLUMNS)}) "
        f"WHERE CAST(a.{q(column)} AS VARCHAR) IS DISTINCT FROM CAST(b.{q(column)} AS VARCHAR)"
    )
    changed = connection.execute(f"SELECT count(*) {joined}").fetchone()
    examples = connection.execute(
        f"SELECT CAST(a.{q(column)} AS VARCHAR), CAST(b.{q(column)} AS VARCHAR) {joined} "
        f"ORDER BY {', '.join(q(k) for k in KEY_COLUMNS)} LIMIT {EXAMPLES}"
    ).fetchall()
    return {
        "rows_old": rows_old[0] if rows_old else 0,
        "rows_new": rows_new[0] if rows_new else 0,
        "changed": changed[0] if changed else 0,
        "examples": [list(pair) for pair in examples],
    }


def compare_dataset(old: Path, new: Path) -> dict[str, dict[str, dict[str, Any]]]:
    """Per table and column of the old build: rows on each side and values that differ."""
    with duckdb.connect() as connection:
        connection.execute(f"ATTACH {lit(str(old))} AS o (READ_ONLY)")
        connection.execute(f"ATTACH {lit(str(new))} AS n (READ_ONLY)")
        old_tables, new_tables = _columns(connection, "o"), _columns(connection, "n")
        result: dict[str, dict[str, dict[str, Any]]] = {}
        for table, columns in old_tables.items():
            result[table] = {}
            for column in columns:
                if column in KEY_COLUMNS or column.startswith("_"):
                    continue
                if column not in new_tables.get(table, []):
                    result[table][column] = {"missing": True}
                    continue
                result[table][column] = _compare_column(connection, table, column)
        return result


def compare_builds(old_root: Path, new_root: Path) -> dict[str, Any]:
    """compare_dataset for every dataset folder of old_root. A dataset missing from new_root is
    reported as {"missing": True}."""
    result: dict[str, Any] = {}
    for folder in sorted(p for p in old_root.iterdir() if (p / DATABASE).is_file()):
        new = new_root / folder.name / DATABASE
        if not new.is_file():
            result[folder.name] = {"missing": True}
            continue
        result[folder.name] = compare_dataset(folder / DATABASE, new)
    return result


def _totals(datasets: dict[str, Any]) -> dict[str, int]:
    totals = {"datasets": 0, "columns": 0, "changed_columns": 0, "changed_values": 0, "missing": 0}
    for tables in datasets.values():
        totals["datasets"] += 1
        if tables.get("missing") is True:
            totals["missing"] += 1
            continue
        for columns in tables.values():
            for column in columns.values():
                totals["columns"] += 1
                if column.get("missing"):
                    totals["missing"] += 1
                elif column["changed"]:
                    totals["changed_columns"] += 1
                    totals["changed_values"] += column["changed"]
    return totals


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Compare two builds value by value.")
    parser.add_argument("old", type=Path)
    parser.add_argument("new", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--aggregate-only", type=Path, help="dataset names, one per line")
    args = parser.parse_args(argv)
    hidden: set[str] = set()
    if args.aggregate_only:
        lines = args.aggregate_only.read_text(encoding="utf-8").splitlines()
        hidden = {line.strip() for line in lines if line.strip()}
    result = compare_builds(args.old, args.new)
    shown = {name: detail for name, detail in result.items() if name not in hidden}
    report = {
        "totals": _totals(result),
        "aggregate_only": _totals({n: d for n, d in result.items() if n in hidden}),
        "datasets": shown,
    }
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({"totals": report["totals"], "aggregate_only": report["aggregate_only"]}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
