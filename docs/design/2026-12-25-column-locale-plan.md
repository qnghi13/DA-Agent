# Column Locale Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Ingestion reads each number column with the decimal mark its values prove, and each
date column with the formats its values prove. Vietnamese data reads exactly as before. The
change is measured with $0 rebuilds, then one DABench dev run and one test run.

**Architecture:**
- A new pure module, `src/da_agent/ingestion/locale.py`, holds the evidence types and the
  decision rules.
- `build.py` counts the evidence in SQL. It decides number marks for the whole dataset before
  the table loop, decides date order and unix time per column, and passes a `reading` into
  `parse_expression` and `_check_column`.
- `number_sql` gains a `decimal_mark` argument.
- No spec, profile, or prompt change.

**Tech Stack:** Python 3.12, DuckDB SQL, Pydantic, pytest, ruff, pyright.

**Spec:** [2026-12-25-column-locale.md](2026-12-25-column-locale.md)

## Global Constraints

- **No change to the profile, spec schema, or any prompt.** Stored specs rebuild with
  `prepare --reuse-specs`.
- **An undecided number column reads with today's `number_sql` expression, unchanged.**
- **Number evidence**, over every non-blank value, after trim, with an optional leading `-`:
  - `.` evidence: `^\d+\.(\d{1,2}|\d{4,})$`, `^\d{1,3}(,\d{3})+\.\d+$`, `^\d{1,3}(,\d{3}){2,}$`.
  - `,` evidence: `^\d+,(\d{1,2}|\d{4,})$`, `^\d{1,3}(\.\d{3})+,\d+$`, `^\d{1,3}(\.\d{3}){2,}$`.
  - Round thousands: `^\d{1,3}[.,]000$`.
- **Number decision.**
  - Only `.` evidence gives `.`; only `,` evidence gives `,`, each with source `column`.
  - Undecided columns with no evidence at all take the dataset's mark (source `dataset`) when
    every decided column agrees.
  - Everything else is `None` (source `default`). A conflict or any round thousands never
    borrows.
- **Date order.** A three-part numeric date with the year last (`^(\d{1,2})[/.-](\d{1,2})[/.-]\d{2,4}`)
  counts as follows:
  - a first part over 12 proves `dmy`, and a second part over 12 proves `mdy`;
  - one-sided proof replaces the spec's `dmy`/`mdy`, or adds that order when the spec chose
    neither;
  - conflicting proof or no proof keeps the spec's choice.
- **Unix time.** In a `date` or `datetime` column, every non-blank, non-dash value is 10 digits
  between 631152000 and 4102444800 (seconds), or 13 digits in the same range ×1000. The values
  are read as UTC.
- **Always-accepted date forms (new).** Whitespace inside a value is collapsed first. Accepted:
  - ISO with `T`, fractional seconds, `Z`, or a `±hh:mm` offset, converted to UTC as a naive
    timestamp;
  - English month names, abbreviated and full: `Mar 05, 2016`, `March 5, 2016`, `05-Mar-2016`,
    `1-Apr-17`, `1 Apr 2017`, `Apr 1 2017`, each with optional `HH:MM[:SS]` and optional `AM`/`PM`;
  - `YYYY-MM` and `YYYY/MM` as the first day of the month.

  Not accepted: `MM/YYYY`, `..._TAI`, `A.D. ...`.
- **No DABench names in `src/`.** Test values are made up.
- **Real-model steps** (Task 6) wait for the user's approval of their estimate. Report the cost
  of every run.
- **Data rules.**
  - DABench test-file results leave tools only as aggregates.
  - Never read holdout shops.
  - `train/` is read-only.
- **Commit only when the user asks.**

## Review Focus

- **A Vietnamese column of round amounts next to a decimal-mark dataset.** Example: `22.000`
  and `35.000` in a file whose other columns prove `.`. The column must stay 22000 and 35000.
  Test in Task 2.
- **A two-table upload where the tables disagree.** One table proves `.` and the other `,`.
  Nothing borrows. Test in Task 2.
- **A spec column whose source is hidden as sensitive, or missing from the raw table.** It is
  never counted and never crashes the evidence pass. Test in Task 2.
- **A 10-digit id in an `integer` column, and a 10-digit value in a date column next to ISO
  dates.** Neither reads as unix time. Test in Task 4.
- **`dmy` proof with the spec choosing `ymd` only.** `dmy` is added and `ymd` kept. Test in
  Task 4.

---

### Task 1: Decision rules and `number_sql` with a mark

**Files:**
- Create: `src/da_agent/ingestion/locale.py`
- Modify: `src/da_agent/ingestion/sqltext.py`
- Test: `tests/unit/test_column_locale.py`

**Interfaces:**
- Produces, in `locale.py`:
  - `Mark = Literal[".", ","]`
  - `NumberEvidence(BaseModel)` with `dot: int = 0`, `comma: int = 0`, `round_thousands: int = 0`
  - `NumberReading(BaseModel)` with `decimal_mark: Mark | None = None` and
    `source: Literal["column", "dataset", "default"] = "default"`
  - `column_mark(evidence: NumberEvidence) -> Mark | None`
  - `dataset_readings(evidence: dict[K, NumberEvidence]) -> dict[K, NumberReading]`, generic in
    the key
  - `NUMBER_EVIDENCE_SQL: dict[str, str]`: the field name to a SQL regex from Global Constraints
- Produces, in `sqltext.py`: `number_sql(text: str, decimal_mark: Mark | None = None) -> str`

- [ ] **Step 1: Write the failing tests**

```python
def test_column_mark_from_one_sided_evidence():
    assert column_mark(NumberEvidence(dot=3)) == "."
    assert column_mark(NumberEvidence(comma=1)) == ","
    assert column_mark(NumberEvidence()) is None
    assert column_mark(NumberEvidence(dot=2, comma=1)) is None
    assert column_mark(NumberEvidence(dot=5, round_thousands=1)) is None

def test_undecided_columns_borrow_only_with_no_evidence_and_agreement():
    readings = dataset_readings({
        "a": NumberEvidence(dot=4), "b": NumberEvidence(),
        "c": NumberEvidence(round_thousands=2), "d": NumberEvidence(dot=1, comma=1),
    })
    assert readings["a"] == NumberReading(decimal_mark=".", source="column")
    assert readings["b"] == NumberReading(decimal_mark=".", source="dataset")
    assert readings["c"] == NumberReading()
    assert readings["d"] == NumberReading()

def test_no_borrowing_when_decided_columns_disagree():
    readings = dataset_readings({"a": NumberEvidence(dot=1), "b": NumberEvidence(comma=1),
                                 "c": NumberEvidence()})
    assert readings["c"] == NumberReading()

def test_evidence_patterns():  # each pattern against made-up values, via re.fullmatch
    # "." : 18.27, 0.5, 3.14159, -1,234.5, 1,234,567 ; not: 12.345, 22,000, 1.5tr
    # ",": 2,5, 1.234,5, 1.350.000 ; round thousands: 22.000, 22,000 ; not: 1.500
```

The last test lists the positives and negatives in its body: each listed value matches its
pattern and no other.

`number_sql` with a mark is tested through the build in Task 2. Here, add one DuckDB test:

```python
def test_number_sql_with_a_mark():
    con = duckdb.connect()
    read = lambda v, m: con.execute(f"SELECT {number_sql(lit(v), m)}").fetchone()[0]
    assert read("12.345", ".") == 12.345 and read("1,234.5", ".") == 1234.5
    assert read("12,345", ",") == 12.345 and read("1.234,5", ",") == 1234.5
    assert read("1.5tr", ".") == 1_500_000 and read("25000k", ",") == 25_000_000
    assert read("12.345", None) == 12345  # today's rule
```

- [ ] **Step 2:** Run `uv run pytest tests/unit/test_column_locale.py -q`. Expected: FAIL with
  ImportError.
- [ ] **Step 3:** Implement the rules in `locale.py`. In `number_sql`, a mark changes only the
  `normal` branch: with `.`, remove `,`; with `,`, remove `.` and turn `,` into `.`. The suffix
  and shorthand branches are untouched, and with `None` the SQL text is byte-identical to today's.
- [ ] **Step 4:** Run the same command. Expected: PASS. Then run
  `uv run pytest tests/unit/test_dataset_build.py -q`, which is unchanged. Expected: PASS.

### Task 2: Number readings in the build

**Files:**
- Modify: `src/da_agent/ingestion/build.py`
- Test: `tests/unit/test_dataset_build.py`

**Interfaces:**
- Consumes: Task 1's `NumberEvidence`, `NumberReading`, `dataset_readings`,
  `NUMBER_EVIDENCE_SQL`, `number_sql(text, decimal_mark)`.
- Produces:
  - `ColumnBuild.reading: NumberReading | DateReading | None = None`. `DateReading` comes from
    Task 4: until then the type is `NumberReading | None`, and Task 4 widens it.
  - `parse_expression(column, raw, reading=None)` and
    `_check_column(..., reading=None)`.

- [ ] **Step 1: Write the failing tests** (build through `raw_upload`, as the existing tests do):
  - `test_a_column_with_decimal_evidence_reads_three_decimals_as_decimals`: values
    `17.384, 23.756, 18.27` with type `number` give `[17.384, 23.756, 18.27]`. The reading is
    `NumberReading(decimal_mark=".", source="column")`.
  - `test_a_column_of_only_three_decimals_borrows_the_dataset_mark`: two columns, `a` holding
    `1.5, 2.25` and `b` holding `12.345, 6.789`, give `b == [12.345, 6.789]` with source
    `dataset`.
  - `test_round_amounts_never_borrow_a_decimal_mark`: `a` holding `1.5, 2.25` and `b` holding
    `22.000, 35.000` give `b == [22000, 35000]` with source `default`.
  - `test_two_tables_that_disagree_lend_nothing`: file `x.csv` with `a` holding `1.5`, file
    `y.csv` with `c` holding `2,5` and `d` holding `12.345`. Then `d == [12345]` (today's rule).
  - `test_hidden_and_missing_columns_do_not_break_the_evidence`: a `sensitive=True` number
    column holding `1.5` takes part in no decision, and the build succeeds.
  - Existing tests stay green unchanged, in particular
    `test_grouped_numbers_never_become_decimals`, `test_numbers_in_local_formats`, and
    `test_money_and_integers_are_whole_numbers`.
- [ ] **Step 2:** Run `uv run pytest tests/unit/test_dataset_build.py -q`. Expected: the 5 new
  tests FAIL.
- [ ] **Step 3: Implement.**
  - In `build()`, before the table loop: for every spec table present in the raw data, count
    the evidence with one SQL pass over `raw.<source>`. Count only the columns typed `number`,
    `integer`, `money`, or `quantity` that are present and not hidden.
  - A `duckdb.Error` there gives that table no evidence.
  - Call `dataset_readings` keyed by `(table.source, column.source)`, and pass each table its
    readings.
  - `parse_expression` passes `reading.decimal_mark` to `number_sql` for those four types.
  - `_check_column` passes the reading to `parse_expression`, and sets `report.reading`.
- [ ] **Step 4:** Run `uv run pytest tests/unit/test_dataset_build.py tests/unit/test_column_locale.py -q`.
  Expected: PASS.

### Task 3: Always-accepted date forms

**Files:**
- Modify: `src/da_agent/ingestion/build.py` (`_timestamp`, the date constants)
- Test: `tests/unit/test_dataset_build.py`

**Interfaces:** `_timestamp(text: str, formats: list[str], unix: bool = False) -> str`. The
`unix` argument is added in Task 4. Here the signature stays as today.

- [ ] **Step 1: Write the failing test** `test_english_and_extended_iso_dates_are_always_accepted`.
  The column type is `datetime` with `date_formats=[]`. The values and expected results are:

```python
cases = {
    "Mar 05, 2016": dt.datetime(2016, 3, 5),
    "March 5, 2016": dt.datetime(2016, 3, 5),
    "05-Mar-2016": dt.datetime(2016, 3, 5),
    "7-Sep-18": dt.datetime(2018, 9, 7),
    "5 Mar 2016": dt.datetime(2016, 3, 5),
    "mar 21  2016 10:00:00 AM": dt.datetime(2016, 3, 21, 10),
    "Mar 21 2016 1:05 PM": dt.datetime(2016, 3, 21, 13, 5),
    "2016-02-03T00:20:00Z": dt.datetime(2016, 2, 3, 0, 20),
    "2017-01-01T05:00:00+02:00": dt.datetime(2017, 1, 1, 3, 0),
    "2017-01-01 00:00:00.250": dt.datetime(2017, 1, 1, 0, 0, 0, 250000),
    "1998-06": dt.datetime(1998, 6, 1),
    "1998/07": dt.datetime(1998, 7, 1),
    "06/1998": None,
    "2015.06.11_08:15:00_TAI": None,
}
```

  Also, `test_dates_in_several_formats` and `test_unambiguous_date_forms_are_always_accepted`
  stay unchanged and green.
- [ ] **Step 2:** Run `uv run pytest tests/unit/test_dataset_build.py -q -k english`. Expected:
  FAIL.
- [ ] **Step 3: Implement.**
  - Collapse whitespace in `value` with `regexp_replace(trim(text), '\s+', ' ', 'g')`.
  - Add the English and year-month patterns to the always-accepted list.
  - Read `Z` and offsets with `%z` in a separate `try_strptime` whose result is converted to a
    naive UTC timestamp, so the result type stays `TIMESTAMP`.
  - Check that `%b`/`%B` match regardless of case and that `%d` accepts one digit. Where they do
    not, lowercase or pad in SQL.
- [ ] **Step 4:** Run `uv run pytest tests/unit/test_dataset_build.py -q`. Expected: PASS.

### Task 4: Date order and unix time from the values

**Files:**
- Modify: `src/da_agent/ingestion/locale.py`, `src/da_agent/ingestion/build.py`
- Test: `tests/unit/test_column_locale.py`, `tests/unit/test_dataset_build.py`

**Interfaces:**
- Produces, in `locale.py`:
  - `DateEvidence(BaseModel)` with `day_first: int = 0`, `month_first: int = 0`,
    `unix: int = 0`, and `non_blank: int = 0`
  - `DateReading(BaseModel)` with `order: Literal["dmy", "mdy"] | None = None`,
    `source: Literal["values", "spec"] = "spec"`, and `unix: bool = False`
  - `date_reading(evidence: DateEvidence, spec_formats: list[str]) -> DateReading`
  - `effective_formats(spec_formats: list[str], reading: DateReading) -> list[str]`
- `ColumnBuild.reading` widens to `NumberReading | DateReading | None`.

- [ ] **Step 1: Write the failing tests.**

```python
def test_one_sided_proof_sets_the_order():
    assert date_reading(DateEvidence(day_first=3, non_blank=9), ["mdy"]) == DateReading(
        order="dmy", source="values"
    )
    assert date_reading(DateEvidence(month_first=1, non_blank=9), ["dmy"]) == DateReading(
        order="mdy", source="values"
    )
    assert date_reading(
        DateEvidence(day_first=1, month_first=1, non_blank=9), ["dmy"]
    ) == DateReading(order="dmy")
    assert date_reading(DateEvidence(non_blank=9), []) == DateReading()


def test_effective_formats_replace_or_add_the_order():
    assert effective_formats(
        ["mdy", "excel_serial"], DateReading(order="dmy", source="values")
    ) == ["excel_serial", "dmy"]
    assert effective_formats(["ymd"], DateReading(order="dmy", source="values")) == ["ymd", "dmy"]
    assert effective_formats(["dmy"], DateReading(order="dmy")) == ["dmy"]


def test_unix_only_when_every_value_is_unix():
    assert date_reading(DateEvidence(unix=24, non_blank=24), []).unix
    assert not date_reading(DateEvidence(unix=23, non_blank=24), []).unix
    assert not date_reading(DateEvidence(), []).unix
```

  Build tests in `test_dataset_build.py`:
  - `test_month_first_values_override_a_day_first_spec`: `11/14/2015, 11/03/2015` with
    `date_formats=["dmy"]` give `[2015-11-14, 2015-11-03]`. The reading is `order="mdy"`,
    `source="values"`.
  - `test_unix_seconds_in_a_datetime_column`: `1500000000, 1500003661` give
    `[2017-07-14 02:40:00, 2017-07-14 03:41:01]`.
  - `test_ten_digit_ids_stay_integers`: the same values in an `integer` column stay those
    integers.
  - `test_a_ten_digit_value_among_iso_dates_is_not_unix`: `2017-01-01, 1500000000` gives
    `[2017-01-01, None]`.
- [ ] **Step 2:** Run `uv run pytest tests/unit/test_column_locale.py tests/unit/test_dataset_build.py -q`.
  Expected: the new tests FAIL.
- [ ] **Step 3: Implement.**
  - In `_build_table`, for each `date`/`datetime` column, count `DateEvidence` on the stage table
    in one SQL pass. Blank and dash cells are not counted in `non_blank`.
  - Build the `DateReading`.
  - `parse_expression` uses `effective_formats(...)` and `_timestamp(..., unix=reading.unix)`.
    Unix time uses `to_timestamp` (seconds, or ms / 1000) cast to a naive UTC timestamp.
  - `_check_column` records the reading.
- [ ] **Step 4:** Run `uv run pytest -q > .superpowers/sdd/<plan>/task-4-tests.log; tail -n 3 …`,
  then `uv run ruff check .`, `uv run ruff format --check .`, and
  `uv run pyright src/da_agent/ingestion`. Expected: all pass, and pyright reports 0 errors.

### Task 5: Compare builds, and the $0 rebuilds

**Files:**
- Create: `eval/ingestion/compare_builds.py`
- Test: `tests/unit/test_compare_builds.py`

**Interfaces:**
- Produces `compare_builds(old_root: Path, new_root: Path) -> dict`. It returns, per dataset,
  per table, and per column of the old build, `{"rows_old", "rows_new", "changed", "examples"}`,
  where `changed` counts rows whose value differs, matched on `(_source, _row)`, and `examples`
  holds at most 3 `(old, new)` pairs. A column missing on either side is reported as `missing`.
- Produces a CLI:
  `python -m eval.ingestion.compare_builds OLD NEW [--aggregate-only NAMES_FILE] --output FILE`.
  The datasets named in `NAMES_FILE` appear only in totals, never with per-column detail or
  examples.

- [ ] **Step 1: Write the failing tests.**
  - `test_identical_builds_report_no_change`: two equal synthetic `dataset.duckdb` files give
    `changed == 0` everywhere.
  - `test_a_changed_value_is_counted_with_an_example`.
  - `test_aggregate_only_datasets_have_no_detail`.
- [ ] **Step 2:** Run `uv run pytest tests/unit/test_compare_builds.py -q`. Expected: FAIL.
- [ ] **Step 3:** Implement it by attaching both DuckDB files and joining on `(_source, _row)`.
  Compare with `IS DISTINCT FROM`.
- [ ] **Step 4:** Run the same command. Expected: PASS.
- [ ] **Step 5: Vietnamese rebuild ($0).**
  - Run `uv run python -m eval.ingestion.prepare --uploads eval/reports/eval-dev-1130/uploads
    --reuse-specs eval/reports/eval-dev-1130/datasets --routes groq:openai/gpt-oss-20b
    --max-cost 0 --output-dir eval/reports/locale/vi-rebuild`.
  - Then run `compare_builds` from `eval-dev-1130/datasets`. **Expected: 0 changed values in all
    24 shops.** Any change stops the plan until it is understood. Record it in the ledger, and
    report it to the user if it is not an intended gain.
  - Check `--max-cost 0` first. If prepare refuses it, use the smallest value it accepts and
    confirm that the ledger shows 0 calls.
  - Do the same for the 5 synthetic uploads, if their saved specs exist (`eval/ingestion/synthetic.py`
    tells where).
- [ ] **Step 6: DABench rebuild ($0).**
  - Rebuild the 52 uploads from `eval/reports/dabench/prepare/datasets` into
    `eval/reports/locale/dabench-rebuild`.
  - Then run `compare_builds` with the 26 test datasets passed as aggregate-only.
  - Recount the misread x.yyy columns (66 before) and the date columns with a parse rate below
    100% (11 files before). Use per-file names for dev only.
  - Ledger the numbers.

### Task 6: Reformat v2 and the paid runs (spend gates)

**Files:**
- Modify: `eval/dabench/reformat.py`
- Test: `tests/unit/test_dabench.py`

- [ ] **Step 1: Write the failing test** `test_reformat_v2_allows_room_for_reasoning`: the request
  that `reformat_one` sends has `max_output_tokens == 2048`, and `REFORMAT_VERSION == 2`.
- [ ] **Step 2:** Run `uv run pytest tests/unit/test_dabench.py -q`. Expected: FAIL. Then set
  both values, and run again. Expected: PASS.
- [ ] **Step 3: Ask the user** before the paid steps, with the estimate:
  - a v2 reformat of run 1's dev answers, under $0.01;
  - a dev run of 118 questions with its reformat, about $0.17;
  - a later test run, about $0.20.
- [ ] **Step 4: Separate the reformat's effect.**
  - Reformat run 1 with v2 into `eval/reports/dabench/run-1-v2/`. Copy the run directory, then
    run `python -m eval.dabench.reformat`.
  - Score the result. Use **dev only** in any comparison: the aggregates the scorer prints for
    test stay unread until Step 6.
- [ ] **Step 5: Dev run.**
  - Run `python -m eval.dabench.run --set dev --datasets-dir eval/reports/locale/dabench-rebuild/datasets
    --agent graph --analysis` with run 1's settings, into `eval/reports/dabench/run-2-dev`.
  - Then reformat with v2 and score.
  - Compare with run 1's dev score under v2, from Step 4, so that only ingestion differs.
  - Audit the dev misses that changed.
- [ ] **Step 6: Test run, once**, after the user's go-ahead on the dev result.
  - Use `--set test --include-test` with the same settings, into
    `eval/reports/dabench/run-2-test`. Reformat with v2, and score.
  - The result is aggregates only, labelled a re-run (reformat v2).

### Task 7: Report

**Files:**
- Modify: `docs/eval/README.md`, `docs/progress.md`, `docs/adr/README.md`, `docs/learning/README.md`
- Create: `docs/adr/0064-column-locale.md`, `docs/learning/37-doc-so-va-ngay-theo-cot.md` (Vietnamese)

- [ ] **Step 1:** Add a README section "Numbers and dates read per column (DABench re-run)". It
  covers:
  - the Vietnamese $0 rebuild result;
  - the DABench rebuild counts;
  - dev run 1 against run 2 under v2, and the reformat's own effect;
  - the test re-run against run 1's test, with Wilson intervals and the noise caveat;
  - the cost.
- [ ] **Step 2:** ADR 0064: the decision (per-column evidence, dataset borrowing, today's rule as
  the fallback, always-accepted date forms, order from values, unix time), its consequences, and
  the rejected approaches 2 and 3.
- [ ] **Step 3:** Learning note 37 in Vietnamese: evidence before guessing, why round thousands
  never borrow, why a silent swap is worse than NULL, and $0 rebuilds as a regression test.
- [ ] **Step 4:** `docs/progress.md`: the headline and the spend total, under 60 lines. Then tell
  the user the result and the cost. Commit only when asked.
