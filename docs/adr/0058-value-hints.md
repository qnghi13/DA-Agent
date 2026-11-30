# 0058: run_sql adds the closest values when a text filter matches nothing

**Status:** Accepted, 2026-11-30. Design: [value hints](../design/2026-11-30-value-hints.md).
Layer 2 of [ADR 0056](0056-spelling-merges.md), which merges only the spellings code is sure of.

**Context:** In the +67 `regression` run, 57 of 407 queries returned nothing (no row, or only NULL
and 0) while filtering on a text literal: a value written with other case or accents, a product
searched in the customer column, a name typed as `\uXXXX` escapes. The agent then guessed,
searched again, or ran out of turns.

**Decision:**
- After a successful `run_sql` on a DuckDB dataset whose result looks empty, code reads the
  query's filters with sqlglot (`=`, `IN`, `LIKE`, `ILIKE` on a text column of a base table, also
  inside a function such as `lower`), at most three.
- For each, one query through the dataset finds whether the agent's own predicate matches any
  value, and scores the values ignoring case and accents: equal text first, then values that
  contain the literal, then Jaro-Winkler similarity of at least 0.8 for `=` only; a `LIKE`
  fragment is found only inside values. When some value is equal but for case and accents, only
  those are listed. Up to five values, with their rows.
- When the column has no close value, the other text columns of the table are tried and the hint
  names where close values are. `\uXXXX` escapes in a literal are read as letters for the search.
- The hint is a `note` in the result. Code never rewrites the SQL. Results that are not empty, and
  filters whose value exists, add nothing, so other runs send the same bytes. A hint query that
  fails is skipped.

**Consequences:**
- Rerunning the 57 queries on the dev builds ($0): 38 get a note. 24 name the value the question
  needed (a product found in the product column for a customer filter, 'Vinataba' for 'vinataba',
  an escaped name read back, an unaccented size equal to one value only), and 14 say no close
  value exists, which was true (a misread word, a typo in the question). None suggested a wrong
  value. 19 got no note because their filtered value exists and something else emptied them.
- Up to three extra sandbox queries on an empty result. No model call.
- A value in another table is not found (a price list holding the product a units table lacks).
  Two-character fragments are not looked for inside values.
- No agent eval has run with the hints.

**Rejected:**
- Retrieving values for the question's words before the agent writes SQL (as CHESS does): helps
  more, but adds to every prompt and needs phrase extraction.
- Rewriting the literal in the SQL: code would pick a close value silently, such as another size.
- Jaro-Winkler for `LIKE` fragments: a short fragment looks like unrelated names ("da mi" scored
  high against a customer name while the product "Đá mi bụi" holds it).
