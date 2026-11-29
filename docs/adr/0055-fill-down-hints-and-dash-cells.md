# 0055: Code shows fill-down groups to the spec model, and a dash cell is no value

**Status:** Accepted, 2026-11-29. Results: [layout eval](../eval/layout.md), build on the v2 shops.

**Context:** Two school shops in public test v2 built badly. In one, a grade book and an
attendance sheet write a student's id, name, and class only on the first of the student's rows.
The spec model (`gpt-oss-20b`) proposed no `fill_down`, so about 94% of the rows had no student,
and the attendance rows looked like 45,793 repeats. The profile showed only per-column counts
(the id filled on 276 of 4,360 rows); the model never saw which rows sit next to which. In the
other, "-" means "no score yet", as the shop's description says, and two score columns parsed at
76% and 84%: each dash counted as a failed number.

**Decision:**
- **Blank groups.** The raw profile lists `blank_groups`: two or more columns blank on exactly
  the same rows, on at least 20% of them, with three consecutive example rows. Code lists a group
  only when it looks written once per group:
  - filled on the first row of every source;
  - one of its columns, filled down, gives each value one block of rows, and a filled row after
    a blank one always brings a new value (an order or student id), which also holds when a
    sheet row became several records in a layout;
  - at least half of those blocks hold a blank row;
  - its blank rows are mostly not rows of a shape that looks like subtotals, which close a group
    instead of continuing it.
- The spec model still decides `fill_down`; the prompt tells it to fill these columns when the
  blank rows continue the record above. Code does not fill on its own, because from blank
  patterns alone it cannot tell a group's id from an optional column.
- **Dashes.** In a typed column (number, money, date, and the like), a cell of only dashes
  (hyphen, en dash, em dash) is no value: blank in the clean table and not counted as a failed
  parse. Text columns keep the dash.

**Consequences:**
- On the school shop, one real run filled the id, name, and class in both tables: every row has
  a student, attendance has one row per student, month, and day, and grades join the student
  list. The score columns of the other shop parse at 100%.
- Before release the hint was checked on raw ingests with no model call: the 24 DataMate dev
  shops (three order tables, whose saved specs already fill the same columns), the 7 private dev
  shops with and without their layouts, and the 8 new v2 shops. Only the true groups are listed.
  The first version of the rules also listed a table beside a short one, optional container
  columns, prices missing on some items, and the columns left blank on daily totals; each rule
  above removes one of them.
- The share of blocks with a blank row separated true groups (0.55 to 1.0) from a short table
  beside a long one (0.34) on this data only; the margin is small.
- A "-" that meant zero (some accounting exports) becomes blank: sums are the same, counts and
  averages of that column skip it.

**Rejected:**
- Code filling down on its own: a wrong fill assigns values to records silently.
- More columns of sample values in the profile: costs tokens on every table and still does not
  show adjacency.
- Treating "x", "N/A", or Excel errors as no value: "x" means "paid the rest" in the same shop,
  so such tokens carry meaning that only the description gives.
