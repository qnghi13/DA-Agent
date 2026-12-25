# 0064: Code infers how each column reads numbers and dates from all of its values

**Status:** Accepted, 2026-12-26. Follows [0063](0063-dabench-second-benchmark.md). Design:
[column locale](../design/2026-12-25-column-locale.md); plan:
[column locale plan](../design/2026-12-25-column-locale-plan.md).

**Context:** Ingestion read numbers and dates the way a Vietnamese shop writes them. In 21 of 52
DABench files, `number_sql` read `12.345` as 12345 value by value, while `12.34` in the same
column stayed 12.34. Date columns with English month names, ISO with `Z`, year-month, or unix
seconds stayed NULL in 10 files. Where the spec model chose day-first for month-first dates, dates
with a day of 12 or less were silently swapped.

Prior art either asks for the locale (pandas `decimal=`, readr `locale()`, Power Query "using
locale") or infers it from the data (DuckDB's CSV sniffer tries candidate date formats per
column). The project has no user to ask at upload time, and prefers code checks to model judgment.

**Decision:**
- **Numbers.** `src/da_agent/ingestion/locale.py` holds the rules, and the build counts evidence
  over every raw value of each visible number, integer, money, and quantity column.
  - **`.` is proven by** `18.27`, `3.14159`, `1,234.5`, `1,234,567`, and `0.125`.
  - **`,` is proven by** `2,5`, `1.234,5`, `1.350.000`, and `0,125`.
  - **Local prices are counted separately.** These are values with a group of three ending in
    zero, such as `22.000` or `49.900`, and values with a local suffix, such as `49.900đ` or
    `25k`.
  - **One-sided proof decides the column.** A column with no evidence at all borrows the mark
    every decided column of the dataset agrees on.
  - **A conflict, or any local price, keeps the old rule.** In that rule, a group of three digits
    is thousands.
  - **`number_sql(text, decimal_mark)`.** With a mark, only values of a valid shape for that mark
    are rewritten. A currency suffix always uses the old rule. With no mark, the SQL text is the
    same as before.
  - **A quantity's evidence is its leading number,** the one the parse reads: `2.5` in `2.5 kg`.
- **Dates.**
  - **Accepted in every date column, after the old forms:**
    - English month names, abbreviated or full, with an optional time and AM/PM;
    - ISO with fractions, `Z`, or an offset (stored as UTC);
    - `YYYY-MM` and `YYYY/MM`.
  - **Only four-digit years are kept,** because `%Y` also accepts `2` in `2/1`. The check runs on
    a one-element list, because a repeated `CASE` expression parsed every value twice and made
    date columns 10–60x slower.
  - **Order.** A three-part date with a first part between 13 and 31 proves day-first, and one
    with a second part in that range proves month-first. One-sided proof replaces the spec's
    `dmy`/`mdy`, or adds it.
  - **Unix time.** A `date` or `datetime` column whose every value is unix seconds or
    milliseconds between 1990 and 2100 reads as unix time.
- **The build report records each column's `reading`:** the mark or order, and whether the
  column, the dataset, the values, or the spec decided it.
- **No change to the spec schema, the profile, or any prompt.** Stored specs rebuild unchanged.

**Consequences:**
- **$0 rebuilds from the saved specs, old code against new code**
  (`eval/ingestion/compare_builds.py`):
  - **DataMate dev shops: 0 of 1,180 columns changed.** 52 Vietnamese columns now read with
    `.`, from exports such as `12,500.0000`, and none of their values moved.
  - **DABench:** misread x.yyy columns fell from 66 to 10 (test 28 to 0). Files with an unparsed
    date column fell from 10 to 2 (test 2 to 0).
- **DABench agent runs.** These used the same agent and prompt, with reformat v2 (output cap 2048
  instead of 256).
  - **Dev:** 53 to 69 of 118, after reformat v2 alone took run 1 from 49 to 53.
  - **Test, run once:** 54 to 77 of 139.
  - **All 257:** 41.6% to 56.8% (95% interval 50.7–62.7%).
  - **On dev, every changed question was on a file the fix touched** (+20 / −4). The other 38
    questions did not change.
  - **Cost:** $0.330.
  - **The runs used the build from before the final review's fixes.** Under the final code the
    test data is unchanged. On dev, 4 columns of one file revert, so dev would likely be 67, not
    69.
- **Known gaps.**
  - A column of `12.345`-like values that also holds a value ending in zero (`14.000`, `27.450`)
    stays on the old rule. This covers fixed three-decimal exports (9 columns in one dev file).
  - **Adding a file can change old values.** A new file with conflicting values turns a decided
    column undecided, and the version review does not say so yet.
  - Unix seconds before 2001 (9 digits) are not read.
  - `yy/mm/dd` dates count as day-first proof.
  - A Vietnamese `0.500` meaning 500 would read as 0.5. None appears in the dev shops.
  - Time zones collapse to UTC.
  - `_TAI` timestamps and an `A.D.` prefix stay unparsed.
  - A column the spec types `money` still rounds decimals, which is wrong for currencies with
    cents.
- **Raw profiling stays on the old rule** (`sums_above_sql`, the identifier check). It only finds
  subtotal rows, which are a Vietnamese pattern.

**Rejected:**
- **The spec model declares a decimal mark.** It sees 5 samples per column and needs a prompt
  change. Every dataset would need a new proposal, and the $0 comparison would be lost.
- **Code infers, and the model decides only ambiguous columns.** This adds a second path, for a
  case that is rare in both benchmarks. It can come later if real uploads need it.
- **A majority vote when evidence conflicts** (not measured). It would likely fix the fixed
  three-decimal columns, but a Vietnamese column of `22.000` amounts with a few stray decimals
  would become 22. A missing value is better than a wrong one.
