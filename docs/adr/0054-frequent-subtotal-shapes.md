# 0054: A frequent sparse row shape is reported when it looks like subtotals

**Status:** Accepted, 2026-11-28. Amends ADR 0010 (rare shapes under 5%) and the input of ADR
0029. Results: [layout eval](../eval/layout.md), build on the v2 shops.

**Context:** The raw profile reports row shapes under 5% of a table that are sparser than the
common one. Both defences against subtotal rows depend on that list: the spec model sees the
shapes as hints, and the build proves and excludes a shape's subtotals (ADR 0029). On a family
budget in public test v2, with a few entries a day and a total row after each day, the
totals were 921 of 3,097 rows (30%). No shape was reported, the model wrote no rule, and the code
proof never ran. Every total that was not filtered by date doubled (1,867 million instead of
934), the blank-group rows formed the largest "group", and entries were overcounted by 42%. The
5% assumed busy shops, while small hand-kept books, the product's first users, can have a total
for every few records.

**Decision:**
- A sparse shape of 5% or more is reported too when it looks like subtotals: at least two of its
  rows, and at least half, equal the sum of the record rows above them (the test build already
  used to pick the shapes it proves, now `RowShape.looks_like_subtotals`). Shapes under 5% are
  reported as before.
- The check that a rule removes at most 10% of a table (`MAX_EXCLUDED_SHARE`) no longer counts
  removed rows of a shape that looks like subtotals (`ExcludedRule.subtotal_rows`). It made the
  same assumption: the model wrote a correct rule for all 921 totals, the check called it a rule
  that removes records, and the rule was dropped after three attempts.
- Nothing else changes: the proof still needs a sum over at least two record values, and the
  shapes are listed most frequent first within the same limit of five.

**Consequences:**
- The budget: code alone now excludes 715 of the 921 totals with the saved spec and no model call
  (precision 100%, recall 78%). The other 206 close days with a single entry, which ADR 0029 does
  not prove. With the share check fixed, a real run (`gpt-oss-20b`, 2 calls, $0.001) excluded all
  921 by a rule, precision 100%; the table sums to the true total.
- The model's rule there was "payer is blank". It is right on this data but would also drop a
  real entry whose payer was not written; the full-row check does not catch a record missing a
  cell. Narrow rules stay the model's job (ADR 0010).
- No other shop changes: raw ingests of the 24 DataMate dev shops, the 7 private dev shops, and
  the other 7 new v2 shops report no new shape, so their prompts and builds are the same.
- Risk: a frequent sparse shape of real records whose amounts often equal the sum above them,
  such as an order header row carrying the order total over its lines. Such rows are totals of
  a sort, and the proof still needs two records per group.

**Rejected:**
- Raising the 5% share: every frequent sparse shape of ordinary records (a missing note or phone)
  would reach the prompt as a possible non-record, inviting rules that drop records.
- Proving totals over a single record: rejected in ADR 0029, since a sale often repeats the
  amount of the sale before it.
