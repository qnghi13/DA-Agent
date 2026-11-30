# Schema facts and answer guards: grain, timestamp bounds, placeholders, answer kinds

**Status:** approved (2026-11-30) and built; [ADR 0059](../adr/0059-schema-facts-and-guards.md). The
frequent-value rule changed during the build (below). Plan in
[2026-11-30-schema-facts-and-guards-plan.md](2026-11-30-schema-facts-and-guards-plan.md).

## Why

The audit of the +76 `regression` run (2026-11-30, 42 not correct) found four groups that code
can catch on any dataset, about 8 questions in all:

- **Grain (2):** the cancel rate counted cancelled order lines, not orders, about twice the right
  rate. The table description already says "Sales transaction line"; the agent still counted lines. In
  biz_117 `sales`, `order_id` has 14,992 distinct values in 33,332 rows.
- **Timestamp bounds (1 confirmed):** `payments.timestamp <= '2026-08-14'` stops at midnight and
  drops the rest of that day, 68 rows in biz_129. 14 `datetime` columns in 10 dev shops.
- **Placeholder values (2):** "Khách lẻ" (walk-in) ranked first among the top 5 customers. The
  approved rule, at least 10 times the next value and 10% of rows, found 8 of the 12 dev shops with
  walk-ins and 0 of the 2 on public test v2: 4 dev shops write it "Khách lẻ", "kl", "lẻ", and the
  v2 shops "vãng lai", "k.lẻ", "khách vãng lai", each a share of rows near the others. Built rule:
  each of the five most frequent values with at least 15 times the rows of the fifth and 5% of the
  table. It flags 12 of 12 and 2 of 2, nothing else (placeholders 19.7 to 126 times the fifth;
  "gói" about 7, the first purchase order 8 to 10). v2 is no longer unseen for this rule.
- **Answer kinds (3):** right values with the wrong kind: `number` for a question that asks for a
  percent, `text` for a date ("2025-01-30", "7/2025").

The build report already holds `distinct` and `top_values` for every column (ADR 0034); the agent's
schema does not read them yet. No new build work and no model call.

## Goals and non-goals

- The agent sees code-computed facts about keys and dominant values, and code catches two
  mechanical mistakes, while the agent keeps every decision about meaning.
- Not: rewriting SQL, a model step that labels placeholders (it would catch "N/A" or "Không rõ"
  too, but costs a call; later if needed), a check that counts lines against orders, answer
  conventions of one benchmark in core code.

## Approaches

| Item | Chosen | Rejected |
|---|---|---|
| Grain | `describe_dataset` marks text columns with many values: `unique`, or the distinct count; a guide line says repeated values are counted with `COUNT(DISTINCT ...)` | a check on `SUM(CASE ... 1)`: too narrow |
| Timestamp bounds | a note on the `run_sql` result, like value hints; verify sends the answer back once when an evidence query still has the bound | code rewrites the SQL: silent; a `_date` column: schema change and tokens |
| Placeholders | code flags a dominant value in `describe_dataset`; the agent decides with the documents | model labels (above) |
| Answer kinds | code turns `text` that is a date or month into `date`; verify sends a `number` answer back once when the question has "%" or "phần trăm" | code switches `number` to `percent`: 0.0116 may be a fraction |

## Design

**Column facts.** `Column` gets `distinct: int | None` and `frequent: tuple[tuple[str, int], ...]`.
`SandboxDataset` fills them from the build report: `distinct` as is; `frequent` holds the top
values of a text column with no listed values whose rows are at least 15 times the fifth top
value's and at least 5% of the table's rows. Datasets built before ADR 0034 have
no profile and get neither. `SqliteDataset` (the trusted baseline) gets neither.

**Describe.** For a text column with no `values` list and a known `distinct`: `order_id:VARCHAR
unique` when distinct equals the table's rows, else `order_id:VARCHAR 14992 distinct`. A table with
frequent values gets `"frequent": {"TenKH": [["Khách lẻ", 6832], ["kl", 3326], ["lẻ", 3110]]}`. Agent prompt guide,
only when a dataset has these facts: values that repeat are counted with `COUNT(DISTINCT col)`,
also for a conditional count; a frequent value may stand for no particular entity (a walk-in
customer, unknown), so check the documents before ranking or counting it.

**Timestamp note.** After `run_sql`, code reads the SQL with sqlglot. A `TIMESTAMP` column compared
with a date-only literal through `<=`, `=`, or the upper end of `BETWEEN` gets a note: the bound is
midnight, so the rest of that day is left out; use `< 'next day'`. Joined to value hints in the
same `note` field. Column types come from `describe()`, matched by lower-case name; a name that is a
timestamp in one table and a date in another is checked against the tables the query reads.
Verify: if an evidence query still has such a bound, problem kind `timestamp`, sent back once per
run (a run whose `verify_log` already has `timestamp` passes it).

**Answer kinds.** In `parse_answer`: kind `text` whose value is `YYYY-MM-DD`, `YYYY-MM`, or
`M/YYYY` / `MM/YYYY` becomes kind `date` with the ISO form. Verify: kind `number` and the question
contains `%` or "phần trăm" (accents and case ignored): problem kind `kind`, asking to submit kind
`percent` if the value is a percentage; sent back once per run.

**Measured.** $0 first: unit tests; the describe text of the 24 dev shops; replay of the timestamp
note and kind checks on the saved SQL and answers of the +76 run. Then one `regression` run (about
$0.31, asked first), compared with +76 question by question. ADR 0059 and learning note 32.

## Left to the builder

Exact wording of the guide, note, and problem messages; where the new checks sit in `verify.py`
or a small module; test fakes.
