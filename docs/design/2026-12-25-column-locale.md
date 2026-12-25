# Number and date reading inferred per column

**Status:** Draft, 2026-12-25. Follows [ADR 0063](../adr/0063-dabench-second-benchmark.md) and
the DABench dev audit in the [eval README](../eval/README.md).

## Intent

DA-Agent claims to analyse any uploaded file, but ingestion reads numbers and dates the way a
Vietnamese shop writes them. The first InfiAgent-DABench run (2026-12-23) showed what that costs
a user who uploads an English CSV:

- **Numbers.** `number_sql` (`src/da_agent/ingestion/sqltext.py`) decides one cell at a time,
  and a group of three digits always means thousands. In one column, `12.345` becomes 12345 while
  `12.34` stays 12.34. That rule was written so that `22,000` never becomes 22. All 66 numeric
  columns holding such values, in 21 of 52 files, were misread. On dev, files with a misread
  column scored 30% (17/56), and the other files 52% (32/62).
- **Dates.** ISO dates, Excel serial numbers, and `1 thg 1 2025` are always accepted. The spec
  model may add `dmy`, `mdy`, `ymd`, or `dm`. English month names, year-month, ISO with `Z`, and
  unix seconds have no format, so 11 of 52 files kept a date column NULL. On one dev file the
  model chose `dmy` for month-first dates: 39% of the values parsed, and those were wrong (day and
  month swapped). The dates were silently wrong, not missing.

The user chose (2026-12-25) to fix both in one project, with **code inferring the reading per
column from all of its values**. The spec, the spec prompt, and the profile stay as they are.

## Goals

- A number column is read with the decimal mark its own values prove, and a date column with the
  formats its own values prove.
- Vietnamese data reads exactly as before.
- A measured before and after: $0 rebuilds first, then one paid run on DABench dev, then one run
  on DABench test.

## Non-goals

- Exact-duplicate row removal (`dedupe`), which also moved a statistic. That is a separate
  decision.
- Exotic timestamp forms with no general convention, such as a trailing time-scale tag
  (`..._TAI`) or an era prefix (`A.D. 2003-May-09`). They stay reported parse problems.
- Time zones. An ISO value with `Z` or an offset becomes a naive timestamp in UTC.
- Changing the profile, the spec schema, or any prompt. Stored specs keep working, and no
  proposal is re-run.
- A model choice of the decimal mark (approach 2), or a model override for ambiguous columns
  (approach 3).

## Anti-goals

- **Any change to a Vietnamese value.** A rebuild of the DataMate dev shops from their saved specs
  must give the same typed values in every column. A changed value stops the project until it is
  understood.
- **A wrong value instead of a missing one.** When the evidence conflicts, the reading falls back
  to today's rule, or the value stays NULL and is reported. A confident guess is not allowed.
- **Benchmark-specific code or formats.** The date formats come from general conventions and from
  dev files only. No DABench name appears in `src/`.

## Constraints

- **Ingestion rules** (agent-architecture skill):
  - Parsing stays in SQL on DuckDB inside the build.
  - Every inferred reading is recorded in the build report, so a user and the audit can see why
    a column was read that way.
  - Parse problems keep flowing to the existing `remaining_problems` path.
- **Test-split honesty.**
  - The run-1 harness summary listed date shapes from test files. Reading those was allowed as a
    harness failure (ADR 0063), but they must not shape the rules.
  - The design below uses only dev shapes and general formats. The test re-run says so.
- **Spend.**
  - The $0 checks come first. Each paid run waits for the user's approval of its estimate.
  - Estimates: dev, 118 questions, about $0.16; test, 139 questions, about $0.19, plus a reformat
    of under $0.02 each.
  - No DataMate agent run is needed if the Vietnamese rebuild is identical.

## Approaches (decided)

1. **Code infers per column from all values (picked, user 2026-12-25).** Deterministic, no prompt
   change. It can be measured at $0 on stored specs, for both Vietnamese and DABench data. It
   cannot use hints in column names, such as "Giá (VNĐ)".
2. **The model declares a decimal mark and more date formats in the spec.** It sees names, but
   only 5 samples per column. It needs a prompt change and new proposals for every dataset, so
   the results vary per run and a $0 comparison is lost.
3. **Code infers, and the model decides only ambiguous columns.** More flexible, but it adds a
   second path for a case that DABench may not even contain. It can come later if the data asks
   for it.

## Design

### Numbers: one decimal mark per column

Before the typed select, the build counts evidence over **every non-blank value** of each
`number`, `integer`, `money`, and `quantity` column in the staged table. Values with a unit
suffix (`k`, `tr`, `đ`, and the others `number_sql` knows) are not evidence: their reading is
already fixed.

| Evidence | Shape (after trim, optional leading `-`) | Says |
|---|---|---|
| dot decimal | one `.` followed by 1–2 or 4+ digits (`18.27`, `0.5`, `3.14159`) | `.` is the decimal mark |
| dot decimal | comma groups, then `.` and digits (`1,234.5`) | `.` is the decimal mark |
| comma thousands | two or more comma groups (`1,234,567`) | `.` is the decimal mark |
| comma decimal | one `,` followed by 1–2 or 4+ digits (`2,5`) | `,` is the decimal mark |
| comma decimal | dot groups, then `,` and digits (`1.234,5`) | `,` is the decimal mark |
| dot thousands | two or more dot groups (`1.350.000`) | `,` is the decimal mark |
| round thousands | one separator followed by `000` (`22.000`, `22,000`) | thousands, as today |

The `.000` row exists because Vietnamese data writes round amounts that way. Floats written by
programs drop trailing zeros. In a column with `.` decimal evidence, a `22.000` is a conflict.

**Decision per column:**
- Evidence for `.` only gives the mark `.`.
- Evidence for `,` only gives the mark `,`.
- Anything else (no evidence, or a conflict, including round thousands next to decimal evidence)
  is **undecided**.

**Undecided columns borrow the dataset's mark.** If every decided number column in the same
build has the same mark, an undecided column with no evidence at all takes it. One upload is
usually written in one convention, and this covers a column whose values all look like `12.345`.
A column never borrows when it has a conflict, or round thousands of any kind. `22.000` read with
`.` is 22, and `22,000` read with `,` is 22, so both keep today's rule.

**Otherwise, today's rule.** `number_sql` keeps its current behaviour for an undecided column, so
Vietnamese data that shows no evidence, or mixed evidence, reads as before.

`number_sql(text, decimal_mark=None)` takes the mark:
- With `.`: commas are thousands separators and are removed, and `.` is the decimal point.
- With `,`: dots are removed, and `,` becomes the decimal point.
- With `None`: today's expression, unchanged.

Suffixed values and shorthand (`1tr270`, `25000k`) read as today whatever the mark.

### Dates: unambiguous formats always, and day or month order from evidence

**Always accepted, as ISO is today.** These forms cannot be read two ways:
- ISO with `T`, fractional seconds, `Z`, or a `±hh:mm` offset (converted to UTC).
- English month names, abbreviated or full, case-insensitive:
  - `Mar 05, 2016`, `March 5, 2016`;
  - `05-Mar-2016`, `1-Apr-17` (day, month, two-digit year);
  - `1 Apr 2017`;
  - each with an optional `HH:MM[:SS]` and an optional `AM`/`PM`.
- Year and month alone, `1998-06` and `1998/06`, read as the first day of that month. `06/1998`
  stays unaccepted, because it can be confused with a day and month.
- Runs of whitespace inside a value are collapsed before matching.

**Day or month order from the column's own values.** For slash, dash, or dot dates with three
numeric parts and the year last:
- a first part over 12 proves `dmy`, and a second part over 12 proves `mdy`;
- one-sided proof overrides the spec's choice, and the override is recorded;
- conflicting proof, or none, keeps the spec's choice, as today.

This fixes the silent swap: a column with `11/14/2015` cannot be read day-first.

**Unix time.** In a column the spec typed `date` or `datetime`, every non-blank value is checked:
- 10 digits are seconds and 13 digits are milliseconds, when the result falls between 1990 and
  2100;
- then the column reads as unix time (UTC);
- otherwise these values stay failures.

A 10-digit id in a text or integer column is never touched, because only date-typed columns are
checked.

### Build report

Each typed column in `TableBuild` gains `reading`:
- for numbers, `{"decimal_mark": "." | "," | null, "source": "column" | "dataset" | "default"}`;
- for dates, `{"order": "dmy" | "mdy" | null, "source": "values" | "spec", "unix": bool}`.

Problems and parse rates are unchanged.

## Measurement

1. **Unit tests (TDD)** for each evidence shape, conflict, borrowing, today's Vietnamese cases
   (`22,000`, `1.350.000`, `2,5`, `578.000đ`, `1.5tr`, `151,036tr`), each date form, the day or
   month override, unix bounds, and a 10-digit id in an integer column.
2. **Vietnamese rebuild, $0.**
   - Rebuild the DataMate dev shops from the saved specs the +76 run used, with `prepare
     --reuse-specs`.
   - Compare every typed column with the old build. Expected: 0 changed values, and every
     column's reading `default` or a mark that changes nothing.
   - Rebuild the 5 synthetic uploads the same way.
3. **DABench rebuild, $0.**
   - Rebuild all 52 files from stored specs.
   - Report as aggregates: misread x.yyy columns (66 before), date columns below a 100% parse
     rate (11 files before), and columns whose day or month order changed.
   - Per-file detail for dev files only.
4. **DABench dev run** (graph, `--analysis`, the same settings as run 1), with reformat version 2:
   the output cap raised, scored on dev only. Compared with run 1's dev 41.5% (49/118).
   - The reformat change counts separately: rescoring run 1's dev answers with v2 gives the
     reformat's own effect.
   - One run moves several points by noise. The report says so.
5. **DABench test, once**, after dev, labelled a re-run because the reformat version changed.
   Aggregates only.

## Left to the builder

- Where in `build.py` the evidence is counted (one SQL pass per table is enough), and the exact
  regexes.
- How `parse_expression` and the quarantine check receive the column's reading.
- The DuckDB `strptime` patterns for the date forms. Test that `%d` accepts `1`, and that `%b`
  matches regardless of case.
- Whether raw profiling (`sums_above_sql`, the identifier check) also uses the mark. Its result
  only decides subtotal rows, which are a Vietnamese pattern. Today's rule is acceptable there.
- An ADR (0064) and a learning note (37), written after the measurements.
