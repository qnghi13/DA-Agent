# 0057: A model step after the build labels status values with fixed groups

**Status:** Accepted, 2026-11-29. Design: [status groups](../design/2026-11-29-status-groups.md).

**Context:** The audit of the 48 misses of the +67 `regression` run found 15 wrong answers where
the agent chose the wrong status values: one state is written two or three ways in about half of
the dev shops, and a failed delivery is a cancellation in the shop's rules. The agent already
sees every value and the prompt tells it to decide what each means, yet it misses one, and it
decides again on every question.

**Decision:**
- After a good build, code lists candidate columns (visible text columns with 2 to 12 listed
  values, in tables with a date). One model call, on the spec route, labels the values of the
  columns it judges to be transaction states with `completed`, `in_progress`, `cancelled`,
  `returned`, or `other`. Code keeps a column only when every value has exactly one label from
  the set and at least two labels other than `other` are used; problems go back as feedback,
  and an empty reply (about 1 call in 5 on one v2 shop) is asked again as it was, up to three
  attempts. A column with blank cells offers "(blank)" with the count, so a note column written
  only for cancelled or late orders can label its blank cells, usually `completed`.
- The mapping goes into `ColumnSpec.status_groups`, which only this step and the user set; the
  key `""` holds the label of blank cells. The spec is built again: the clean table gets
  `<column>_group` (the label, `other` for an unknown value, and for a blank cell the label of
  `""` or NULL), and the build report lists values the mapping does not know.
- The agent sees the mapping in `describe_dataset` and, only for datasets with groups, a guide to
  filter on the group column and let the documents decide which groups count.
- Any failure of the step keeps the build without groups. Rebuilds of an approved spec make no
  call; new values become `other` and show in the review.

**Consequences:**
- Measured on the 24 dev shops (saved specs, spelling merges on), against hand labels written
  before any model run: 106 candidate columns, of which 24 are order states (115 values) and 82
  are not. Three runs of `gpt-oss-20b`: 115 of 115 values right, 24 of 24 status columns found,
  no other column grouped, the same mapping for every column in all three runs, one call per
  shop and no repair round; $0.0038 a run. The label definitions were written knowing these
  shops, so this is the ceiling on familiar data; new uploads are the real test.
- In a shop whose cancellations are written three ways and completions three ways, filtering on
  `status_group = 'completed'` gives the expected count of a question the agent got wrong (137,
  where it answered 51). No agent eval has run yet.
- On the eight new shops of public test v2, not used for the design, with labels written before
  any run: 21 candidates, 3 of them states, two of which are note columns that name only
  cancelled, returned, or late orders (their README says so). Before the blank and empty-reply
  changes, a run once got two empty replies in a row and lost a shop's columns, and grouping
  left 25,021 usual orders of one shop with no group, so `status_group = 'completed'` would have
  found none. After them, three runs: 17, 16, and 17 of 17 values right, 3 of 3 columns, no other
  column grouped; the miss left one shop's blank cells unlabelled (NULL), not mislabelled. The
  dev runs after the change stay at 115 of 115 ($0.0056 a run; v2 $0.0015).
- One value is ambiguous: "bom hàng" (a cash-on-delivery customer refuses the parcel) was
  `returned` in 2 of 6 runs before the change, `cancelled` in the others. The definitions were
  not tuned on v2, so it stays a case for the user's review.
- One more model call and one more build per new dataset with candidates.
- Which groups count (revenue with orders in progress, debt with returns) stays with the
  documents and metric definitions; a wrong label is visible to the agent and the user, and the
  raw column is kept.
- Datasets prepared before this have no groups until prepared again.

**Rejected:**
- Labelling inside the spec proposal: a longer prompt for `gpt-oss-20b` that already does types,
  rules, and relationships, and every shop's proposal would need measuring again.
- Letting the agent group values when it answers: it already fails at that, run to run.
- Free group names chosen by the model: code could not check them, and runs would differ.
