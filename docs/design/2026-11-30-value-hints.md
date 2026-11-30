# Value hints: "did you mean" when a text filter matches nothing

**Status:** approved (2026-11-30) and built; [ADR 0058](../adr/0058-value-hints.md), plan in
[2026-11-30-value-hints-plan.md](2026-11-30-value-hints-plan.md).

## Why

Layer 2 of the spelling work ([ADR 0056](../adr/0056-spelling-merges.md)): code merges only the
spellings it is sure of, so a filter can still name a value the data writes differently, or look
for it in the wrong column. In the +67 `regression` run, 57 of 407 queries returned nothing (no
row, or only NULL and 0) while filtering on a text literal: `'vinataba'` for a value written with
a capital, `'ibuprofen'`, `LIKE '%Cà phê%'`, a product name searched in the customer column.

## Goals and non-goals

- When a query's result looks empty and one of its text filters names a value the column does not
  hold, the tool result says so and lists the closest values, with their rows. The agent decides.
- Nothing changes when the result is not empty or every filtered value exists, so other runs send
  the same bytes.
- Not: rewriting SQL (code could pick size M for L silently), retrieving values before the agent
  writes SQL (adds to every prompt), SQLite datasets, `analyze` and `make_chart`.

## Approaches

1. **Hint on an empty result (chosen):** cheap, only when needed, the agent keeps the decision.
2. Value retrieval before SQL, as CHESS does: helps more, but changes every prompt and needs
   phrase extraction. Rejected for now.
3. Code corrects literals: silent wrong choices. Rejected.

## Design

- `src/da_agent/agent/value_hints.py`, called by `run_sql` after a successful query.
- **Empty:** no row, or every cell NULL or 0.
- **Filters:** sqlglot finds `col = 'x'`, `col IN ('x', ...)`, `col LIKE/ILIKE '...'`, also with
  the column inside a function such as `lower(col)`, where the column is a text column of a base
  table of the query. At most 3 filters per query.
- **Missing:** one query per filter, through the dataset like any query: the column's values with
  their rows, whether any value satisfies the agent's own predicate, and a score for each value:
  1 when its normalised text (lower case, no accents, đ as d) contains the normalised literal, or
  else Jaro-Winkler similarity. A filter whose predicate matches some value gives no hint.
- **Closest:** up to 5 values scoring at least 0.8. When none does, the other text columns of the
  same table are tried, and the hint names the column where close values were found.
- **Output:** a `note` in the `run_sql` result, such as: "No row matched. order_line.product_name
  has no value equal to 'vinataba'; closest: 'Vinataba' (230 rows)." Cell values are data in a JSON
  tool result, as query rows already are.
- Hint queries that fail are skipped: a hint is help, never a gate.

## Measuring ($0)

Rerun the 57 empty queries above on the dev builds with the hints: how many get a hint, how many
hints hold the value the question needed, and how many hints appear where the filter was not the
cause (wrong period, value present).

## Left to the builder

Function names, the hint wording, the cap on other columns tried (about 10), test layout.

## Decisions made while building

- A `LIKE` fragment is scored only by being contained in a value: Jaro-Winkler on a fragment
  suggested an unrelated customer name.
- When a value equals the literal but for case and accents, only such values are listed, so
  'da 1x2' gives 'Đá 1x2' without 'Đá 4x6'.
- `\uXXXX` escapes in a literal are read as letters for the search (an open issue of the agent).
