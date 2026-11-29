# 0053: Code decides which columns are personal data; a model proposal cannot hide more

**Status:** Accepted, 2026-11-28. Narrows the rule in [architecture](../architecture.md) that "the
spec can hide more, never fewer". Results: [layout eval](../eval/layout.md), build on the v2
shops.

**Context:** A column is hidden from the built tables when the raw profile flags it (phone, 12-digit
citizen id, email, or a column name such as address, birth date, tax code) or when the spec marks
it `sensitive`. The spec model was asked to mark "personal data such as ID numbers, phones,
emails, addresses, birth dates". On the eight new shops of public test v2, `gpt-oss-20b` marked
the student id as personal data in both school shops, so it was hidden from every table: no
per-student question and no join between grades, attendance, and tuition was possible, and the
attendance rows looked like 45,793 repeats. It also hid the names of a family member who paid, a
tenant, and a buyer, but kept a payroll's staff ids and names. The model's choice was neither
needed nor consistent.

**Decision:**
- Only code decides what is personal data. `sanitize_spec`, which every model proposal passes
  (new datasets and new tables of a version), sets each column's `sensitive` from the raw profile
  and ignores what the model wrote. It is not a problem sent back for repair.
- The proposal prompt no longer offers `sensitive`.
- The user can still hide any column on the approval screen. An approved spec keeps the user's
  choice, and specs approved before this change keep their hidden columns.

**Consequences:**
- Names of people and internal codes (student, staff, customer ids) are visible unless the user
  hides them. Their values reach the model in samples, tool results, and traces, as any other
  column. Phones, citizen ids, emails, and columns named as addresses, birth dates, or tax codes
  stay hidden and masked as before.
- A personal column that code does not recognise (an address under an unusual name) is no longer
  caught by the model. The user's approval is the remaining check.
- Not measured with a real model yet: the change can only show more columns, and the 24 dev
  shops are rebuilt from saved specs with no proposal.

**Rejected:**
- Letting the model hide personal data but not keys: the model would have to tell a key from an
  id number, which is the judgment it got wrong, and the result would still vary run to run.
- Hiding names by code: a name column cannot be told from a product or place column by its values,
  and most questions on small shops ask about customers or staff by name.
