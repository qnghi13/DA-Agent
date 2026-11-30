# 0059: Column facts in the schema, and code guards for timestamp bounds and answer kinds

**Status:** Accepted, 2026-11-30. Design:
[schema facts and guards](../design/2026-11-30-schema-facts-and-guards.md).

**Context:** Of the 42 questions the +76 `regression` run did not get right, about 8 failed in ways
code can see on any dataset. The agent counted order lines as orders, even though the table
description said "transaction line". It ranked the walk-in customer "Khách lẻ" first. A
`timestamp <= 'day'` bound left out the rest of that day. And it gave right values with the wrong
answer kind. The build report already holds each column's distinct count and five most frequent
values (ADR 0034), but the agent's schema did not show them.

**Decision:**
- **Distinct counts:** `describe_dataset` marks a text column that has no listed values with
  `unique`, or with its distinct count (`order_id:VARCHAR 14992 distinct`).
- **Frequent values:** the table also lists as `frequent` each of a column's five most frequent
  values that has at least 15 times the rows of the fifth and at least 5% of the table.
- **Guide only when needed:** a short guide in the system prompt says to count repeated values
  with `COUNT(DISTINCT ...)`, and to check the documents before ranking or counting a frequent
  value, treating it as a real value when they say nothing. It appears only for datasets whose
  schema shows these facts.
- **Timestamp note:** after `run_sql`, code reads the SQL with sqlglot. A bare `TIMESTAMP` column
  bounded above by a date with no time part (`<=`, `=`, the upper end of `BETWEEN`) gets a note
  next to value hints, naming the bound that keeps the day.
- **Timestamp verify:** an answer whose evidence query still has such a bound is sent back once.
- **Date answers:** a `text` answer shaped `YYYY-MM-DD`, `YYYY-MM`, or `M/YYYY` becomes `date`.
- **Percent answers:** a `number` answer to a question with `%` or "phần trăm" is sent back once.
- **The agent decides:** the two send-backs fire at most once per run, and only while a repair
  and two turns are left, so the model can always keep its answer; a guard never turns an answer
  into an abstention. A send-back uses one of the run's repairs. Code never rewrites SQL.
- **Scope:** a timestamp column is resolved in the comparison's own SELECT, so a CTE or subquery
  that casts it to a date under the same name is not flagged.

**Consequences:**
- **Frequent values, dev:** the 24 dev shops flag walk-in customers in all 12 shops that have
  them, written one way in 8 and three ways ("Khách lẻ", "kl", "lẻ") in 4, and nothing else.
- **Frequent values, v2:** public test v2 flags "vãng lai", "k.lẻ", and "khách vãng lai" in its
  2 shops that have them, and nothing else.
- **Rule chosen on both sets:** the first rule (10 times the second value) found 8 of 12 dev shops
  and none on v2, so the rule was changed after seeing v2. v2 is no longer unseen for it.
- **Margin:** the lowest placeholder is 19.7 times the fifth value ("lẻ" in biz_117). The highest
  real value is 10 times (the first purchase order); a unit such as "gói" is about 7 times.
- **Prompt size:** the schema text grows by about 6% on dev and 5% on v2, plus the guide. Datasets
  without a profile send the same bytes as before.
- **Replay of the +76 run ($0):** the timestamp check flags 13 of 385 saved queries, in 3
  questions, all three among the misses. The kind checks catch the 3 wrong-kind misses. Neither
  touches a correct answer.
- **Known gaps:** the percent guard reads only "%" and "phần trăm". The equality advice
  `CAST(col AS DATE)` does not fit SQLite, which only the trusted eval baseline uses.
- **Not yet measured:** whether the agent now counts orders and leaves walk-ins out takes an agent
  run.

**Rejected:**
- **Rewriting a bound in the SQL:** the agent would not know its query changed.
- **A `<column>_date` column:** a schema change, and more tokens on every run.
- **A model step that labels placeholders:** it would also catch rare ones such as "N/A", but it
  costs a call. Revisit if code flags miss them on new uploads.
- **A check on `SUM(CASE ... THEN 1)`:** too narrow.
- **Switching `number` to `percent` by code:** 0.0116 may be a fraction, not percent points.
- **Reading `1/2/2025` as a date:** day and month order is unknown.
