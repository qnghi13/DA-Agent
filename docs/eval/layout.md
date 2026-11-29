# Layout layer evaluation

Aggregates only. The private shops, their targets, and raw runs are not in the repository. Design:
[layout layer](../design/2026-11-27-layout-layer.md).

## Setup

- **Data:** 14 private shops with layouts that are not "one header row, then records". Split 7/7
  into dev and held-out (`private_test/splits.json`, not committed).
- **Targets:** one hand-written target per sheet family of each dev shop, clean ones included:
  the expected row count from that source and three sample rows (first, middle, last record),
  each a set of cell texts that must sit in one output row. Context values (class, subject,
  month, sheet name) are part of the samples when the tidy row needs them. Scorer:
  `eval/ingestion/layout_targets.py`, on the raw tables (`raw.duckdb`).
- **Raw-stage rule:** a family the layer leaves on the fast path (one header row, then records)
  keeps a trailing total row in its raw table, as today, because build excludes it later and the
  exclusion eval scores that. A family the layer reshapes drops totals, page footers, and
  repeated headers itself.

## Results

| Run | Date | Targets passed | Cost |
|---|---|---|---|
| Code-only raw ingest (`eval/ingestion/raw_only.py`), the baseline | 2026-11-27 | 30 / 49 | $0 |
| Hand-written layouts (`--layouts`), the ceiling of the operators | 2026-11-27 | 48 / 49 | $0 |
| Groq `gpt-oss-120b` proposes, run 1 (coverage only) | 2026-11-27 | 41 / 49 | $0.018 |
| run 2: code checks the output's shape and says what is not tidy | 2026-11-27 | 45 / 49 | $0.019 |
| run 3: every flagged family counts in the score; group labels always spread | 2026-11-27 | 47 / 49 | $0.016 |
| run 4: repeated keys inside a record reported | 2026-11-27 | 45 / 49 | $0.018 |
| run 5: groups on the column-name layer refused; keys found listed | 2026-11-27 | 44 / 49 | $0.017 |
| runs 6 and 7: page footers always dropped; "Label \| value" titles in the prompt | 2026-11-27 | 48 / 49, 48 / 49 | $0.018, $0.017 |

Per shop (baseline): 4/7, 6/8, 6/7, 0/8, 5/7, 5/7, 4/5. What fails: context outside the table
(class, subject, term, month, sheet name) is lost, two- and three-row headers, day columns,
side-by-side tables, `key: value` lines, title rows taken as the header, and page totals and
repeated headers inside the table.

Hand-written layouts reach every target but one, with coverage 1.0 in every family: the operators
can express the dev layouts. The miss is a payment statement's per-period summary line, which has
no total label and does not sum the rows above it. In the 24 older dev shops no family is flagged,
so their raw tables are unchanged (checked against `main`: same tables, columns, and row counts).

Runs with the model (`raw_only --layout-routes`, two candidates, up to three rounds, 14 to 17
calls and about 70,000 tokens for the seven shops): dev spend $0.123 over seven runs. Run-to-run
variance is large (runs 3 to 5 moved by three targets with small code changes), so the last code
was measured twice. Coverage alone could not tell a tidy table from a wide one: the label cell
taken as context, day columns left wide, and a failed reshape all scored full coverage. The fixes
that mattered were code checks on the output's shape, fed back to the model and counted in the
score, and operators that refuse or report what they cannot do instead of passing rows through.

## Held-out (run once, 2026-11-27)

Targets for the seven held-out shops were written before any held-out run, with the same rules
as dev: 47 targets. Nothing was changed after this run.

| Run | Targets passed | Cost |
|---|---|---|
| Code-only raw ingest | 33 / 47 | $0 |
| Groq `gpt-oss-120b` proposes (code of dev runs 6 and 7) | 38 / 47 | $0.026 (16 calls, 108,000 tokens) |

The gap from dev (48 of 49) is the generality the held-out side was kept for. The nine misses, by
cause:

| Layout | What went wrong | Where |
|---|---|---|
| Time in and out rows per person and month, days as columns | Code split the sheet into five regions, one per department: a department row fills only column A, and the "Out" row above it leaves column A blank, so the two do not touch. The blocks are not joined again because code takes a data row of times as each lower block's header (times such as `07:10` read as text). The model then used neither `pair_rows` nor `unpivot` | region finding, row roles, model |
| A calendar whose cells hold several `key: value` lines (two sheets) | The model used `record_blocks`, not `split_cell`; the feedback named no keys, because it reads only the first line of a record | feedback |
| Purchase slips (two sheets) | Five and thirteen records taken as non-records by the row roles | row roles |
| A list of abbreviations, most rows a single cell | Single-cell records taken as section rows | row roles |
| A monthly total written as `128tr450` (two sheets) | Not read as a number, so not a total | number reading |
| A daily sales book | The layer dropped a monthly total the target keeps at raw | the target's rule |

`pair_rows` and `split_cell`, the two operators no dev shop needed, were only exercised by unit
tests before this run, and neither was used successfully.

## Synthetic layouts after held-out (2026-11-28)

Two held-out misses were fixed on a synthetic upload made for them (`eval/ingestion/layout_synthetic.py`,
seeded, committed): a timesheet with In and Out rows per person and month, department rows, and
days as columns; and a monthly calendar whose cells hold several `key: value` records. Held-out was
not run again: 38 of 47 stands.

| Run | Targets passed | Cost |
|---|---|---|
| Code-only raw ingest | 0 / 3 | $0 |
| Hand-written layouts | 3 / 3 | $0 |
| `gpt-oss-120b`, first run | 2 / 3 | $0.005 |
| after the fixes below | 3 / 3 | $0.003 |
| two more cases added (6 targets): code only | 1 / 6 | $0 |
| `gpt-oss-120b` after the second fixes | 6 / 6 | $0.005 |

What the synthetic runs found, all in code:
- A data row of clock times read as a header, so blocks split at department rows were not joined
  (the earlier diagnosis, blocks of different widths, was wrong: they were the same width).
- `check_layout` split a header name such as `In/Out` on its slash and dropped every `pair_rows`
  entry the model wrote. The model had proposed the right operator three times.
- After `pair_rows`, the shape check advised `split_groups` for `1 / In, 1 / Out, ...` instead of
  unpivoting the days; and a section filled down was split into an In and an Out column.
- A record key the lines lack was answered with no keys, because only the first cell was read.

Dev after these fixes: 48 / 49 ($0.017), and no older shop is flagged.

Second fixes, for the two other held-out misses, on two more synthetic sheets (a two-column list
of abbreviations where many rows fill one cell, and a monthly sales book ending in `128tr450`):
- A one-cell row is a section only under a header of three or more columns. In a two-column table
  it is a record with one value missing.
- Compact millions (`13tr2`, `128tr450`) are numbers in row roles, and a table's last row that
  holds only a few numbers under blank leading cells is its total, even when the sum cannot be
  checked.

Dev after these fixes: 48 / 49 ($0.017), and no older shop is flagged.

## Public test v2, new shops (run once, 2026-11-28)

The organisers' second public set has 17 shops. Nine reuse v1 ids with the same files and sheets
and regenerated rows; they were read closely during dev or after held-out, so they are left out.
The eight new shops (a family budget, two school offices, a bakery, an online clothes shop, a
payroll, a boarding house, a flower shop) got 17 targets, written with the rules above before
any model run (`private_test_v2/layout_targets/`, not committed). The flower shop's monthly book
is close to a v1 held-out family; the others are layouts not seen before. Nothing was changed in
code for this run.

One target rule was missed in the first reading and added after the code-only baseline, before
the model run: a header printed again inside the table is not a record, and a family with one
is a layout family whose totals are not records either (as v1's invoice list). The first reading
looked only for sparse rows, and reprinted headers are full width. Four targets changed; with
the first version the code-only baseline scored 16 / 17, four of them false passes.

| Run | Targets passed | Cost |
|---|---|---|
| Code-only raw ingest | 12 / 17 | $0 |
| Groq `gpt-oss-120b` proposes (code of `main`, 9ce48aa) | 17 / 17 | $0.020 (12 calls, 116,000 tokens) |

Code flagged five families and no others: attendance with days 1–31 as columns (`unpivot`), two
sheets with the header reprinted every page and daily totals in between, a payroll with
reprinted headers, and a boarding-house book with a title and a price line over the header. The
three shops whose sheets are one header row, then records, stayed on the fast path with no call.

What this does and does not show:
- The common shapes generalise: titles over the header, reprinted headers, interleaved totals,
  and days as columns, on data from shops never seen.
- The set is easier than the v1 held-out: only one family needed a reshape. There are no
  paired rows, records packed in cells, side-by-side tables, or multi-row headers, so it says
  nothing new about the operators that failed there.
- Noted, not fixed: the boarding-house book lost two rounds to schema limits (the model took the
  reprinted header mid-table as a second header row, then repeated an `exclude` kind), and the
  feedback fixed it on the third. The model also adds constant cells (title, the first legend
  cell, a price line) as context columns that never change.
- Not checked here: on the fast path, the budget's daily subtotals and the flower shop's month
  totals and note lines stay at raw by design. Whether build excludes them is for the
  exclusion eval, which has not run on these shops.

### Build on the v2 shops (2026-11-28)

The eight new shops were prepared end to end in sandboxes (`eval.ingestion.prepare`: layouts by
`gpt-oss-120b`, specs by `gpt-oss-20b`), $0.035 (25 calls: $0.017 layouts, $0.018 specs). The
layout targets were scored again on this run's raw tables: 17 / 17 again.

Exclusion labels were written before the run by the method of `eval/ingestion/labels/README.md`
(rare row shapes and total or note words, every group reviewed by hand): 1,564 rows that are not
records. 610 of them sit in the four families this run reshaped, where the layout drops them at
raw, so they do not apply; any build exclusion there counts as wrong.

| Shop | Labelled rows | Excluded correctly | Missed | Wrong |
|---|---|---|---|---|
| Family budget (daily subtotals) | 921 | 0 | 921 | 0 |
| Flower shop (month totals, note lines) | 33 | 33 | 0 | 0 |
| The other six | 0 | 0 | 0 | 0 |
| Total | 954 | 33 | 921 | 0 |

Precision 100%, recall 3.5%. Cause of the misses: the subtotal rows are 30% of the table, and
row shapes are reported as possible subtotals only under 5% (`RARE_SHAPE_SHARE`). So the spec
model saw no hint and wrote no rule, and the code proof (ADR 0029) never ran: on that shape it
would prove 715 of the 921 (the rest close days with a single record, which ADR 0029 does not
prove). A budget with few entries a day has many subtotals; the 5% share assumed busy shops.

Found on the way, not exclusion:
- **Identifiers hidden as personal data.** The spec model marked the student id `sensitive` in
  both school shops (raw profiling did not), so it is hidden from every table: no per-student
  question or join is possible, and the attendance rows look like 45,793 repeats. It also hid
  names of a payer, a tenant, and a buyer, but kept the payroll's staff ids and names.
- No `fill_down` was proposed for the grade book or attendance, whose student cells are filled
  only on a student's first row.
- A `-` meaning "no score yet" (stated in the shop's description) is not read as blank: two
  score columns parse at 76% and 84%.
- One relationship was dropped for a column name with Vietnamese letters.

After ADR 0054 (frequent sparse shapes that look like subtotals are reported), with no model
call: raw ingests of the 24 DataMate dev shops, the 7 private dev shops, and the other seven v2
shops report no new shape. The family budget rebuilt from its saved spec (which has no rule)
excludes 715 of its 921 daily totals by the code proof, precision 100%, recall 78% (all labelled
rows: 748 of 954). The 206 left close days with a single entry; they are now sent to the spec
model as kept subtotals, which a real run has not checked yet. The total over all rows is 6%
above the true one instead of 100%.

The spec model then wrote a correct rule for all 921 totals, but the check that a rule removes at
most 10% of a table dropped it as a rule that removes records. With that check fixed too (it no
longer counts rows of a shape that looks like subtotals), one real run (`gpt-oss-20b`, 2 calls,
$0.001) excluded 921 of 921, precision 100%, and the table sums to the true total.

Two more fixes after these runs (ADR 0055), measured on the two school shops with one real run
($0.016): a cell of only dashes is no value in a typed column, so the score columns parse at 100%
(were 76% and 84%); and the profile lists columns blank together and written once per group
(`blank_groups`), with consecutive rows, so the spec model filled the student id, name, and
class in the grade book and the attendance table. Every row has a student, attendance has one
row per student, month, and day (was 45,793 repeats), and grades join the student list. Raw
ingests with no model call list blank groups only on those two tables and on three DataMate dev
order tables whose saved specs already fill the same columns. Open: "x" in the tuition columns
means "paid the rest" (from the description), which no parse rule covers.
