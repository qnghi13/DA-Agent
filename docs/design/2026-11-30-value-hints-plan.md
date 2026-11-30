# Value hints Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `run_sql` adds a `note` with the closest values when an empty result filters on a text
value the column does not hold.

**Architecture:** a pure module reads filters with sqlglot (reusing the source and owner helpers
of `data_checks`), runs one scoring query per filter through the dataset, and returns hint
sentences; `_run_sql_on` adds them to the payload.

**Tech Stack:** Python 3.12, sqlglot, DuckDB (`jaro_winkler_similarity`, `strip_accents`).

**Spec:** [2026-11-30-value-hints.md](2026-11-30-value-hints.md)

## Global Constraints

- Only when the result is empty (no row, or every cell NULL or 0) and `dataset.dialect == "DuckDB"`.
- At most 3 filters per query, at most 5 values per hint, score at least 0.8, other columns of the
  table tried only when the filtered column has no close value (at most 10 columns).
- A filter whose own predicate matches a value gives no hint. Hint queries that fail are skipped.
- No `note` key otherwise: the payload of every other query is unchanged.

## Review Focus

- A literal with a quote (`'Kẹo O''Star'`): the scoring query must escape it.
- A filter on a CTE or subquery column: no base table, so no hint and no crash.
- An `IN` list where one value exists and another does not: hint only for the missing one.
- A numeric or date filter (`total = 100`, `day = '2025-01-01'` on a DATE column): no hint.
- A failing hint query (timeout in the sandbox): the original result is returned unchanged.

---

### Task 1: Filters and hints

**Files:**
- Create: `src/da_agent/agent/value_hints.py`
- Test: `tests/unit/test_value_hints.py` (a small DuckDB-backed `Dataset` fake with `dialect = "DuckDB"`)

**Interfaces:**
- Produces: `TextFilter(table: str, column: str, value: str, predicate: str)` (predicate: the
  agent's condition as SQL on `value_col`, e.g. `= 'x'`, `LIKE '%x%'`); `looks_empty(rows: list[list]) -> bool`;
  `text_filters(sql: str, dataset: Dataset) -> list[TextFilter]`; `value_hints(sql: str, rows: list[list], dataset: Dataset) -> list[str]`.

- [ ] Tests: `test_equals_in_and_like_filters_on_text_columns_are_found` (incl. `lower(col) = 'x'`,
  aliases, a join; numbers, dates, CTE columns ignored); `test_a_missing_value_gets_its_closest_values`
  (`'vinataba'` -> `'Vinataba' (3 rows)`); `test_a_contains_filter_matches_without_accents`
  (`LIKE '%ca phe%'` -> `'Cà phê sữa'`); `test_a_value_found_in_another_column_names_that_column`;
  `test_no_hint_when_the_value_exists_or_the_result_has_rows`; `test_an_in_list_hints_only_the_missing_value`;
  `test_a_quote_in_the_literal_is_escaped`; `test_a_failing_hint_query_is_skipped`; `test_sqlite_datasets_get_no_hint`.

### Task 2: `run_sql` note, docs, measuring

**Files:**
- Modify: `src/da_agent/agent/tools.py` (`_run_sql_on`: `payload["note"] = " ".join(hints)` when any)
- Test: `tests/unit/test_value_hints.py` (`test_run_sql_adds_a_note_only_with_hints`)
- Docs: ADR 0058, architecture (Tools), progress; the request-hash test must stay green.

- [ ] Measure on the 57 empty queries of the +67 run ($0, a local DuckDB dataset): hinted,
  hints holding the needed value (read by hand), hints where the filter was not the cause.
