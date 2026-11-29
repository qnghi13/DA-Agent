# 0056: Code merges spellings of one value in text columns, without a dictionary

**Status:** Accepted, 2026-11-29. Amends the build of [ADR 0012](0012-schema-names-values-and-double-entries.md):
dedupe now sees merged values. Examples below are made up; the counts are from the dev shops.

**Context:** An audit of the 48 misses of the latest `regression` run (+67, 2026-11-24) found
three wrong answers whose SQL was right but whose filter matched only one spelling of a product.
The same product also appeared capitalised differently or typed with no accents ("Ống nhựa phi 21"
and "Ong nhua phi 21"), and summing the spellings gave the expected answer each time. In the 24
dev shops, 17 have such variants: about 62,000 cells differ from another spelling only in case or
spaces, and about 20,000 are names typed with no accents. No dev group held two different
accented spellings of one name. Near spellings that differ in letters were checked too: of 425
pairs of names one or two characters apart, 40 differ only by a space before a unit ("500ml",
"500 ml") and the rest are different things: sizes M and L, pipe diameters, two family names one
letter apart.

**Decision:**
- In every text column the user has not marked `keep_spellings`, the build merges spellings of
  one value, comparing values only with others of the same column:
  - **Always:** spellings equal after lower case, removing every space (non-breaking ones too),
    and placing tone marks the same way ("hoà" and "hòa", "huỷ" and "hủy").
  - **Accents:** a spelling with no accent at all joins the accented spelling it matches when
    exactly one accented spelling does, and that one becomes the canonical spelling even when
    rarer. With two accented candidates ("Lê", "Lệ") nothing is merged.
  - **Never:** spellings that differ in letters. There is no fuzzy matching and no dictionary.
- The canonical spelling is the most frequent one with its spaces tidied (one between words, none
  around them), so a value padded with spaces is trimmed even when it has no other spelling.
- Merges run on the stage table after fill-down and before exact dedupe, so rows that differ only
  in spelling are repeats. Exclude rules and overlap checks still read raw cells.
- The build report lists each column's largest merges (20 groups) and the cells rewritten. Only
  the user sets `keep_spellings`; `sanitize_spec` clears it in model proposals, as `sensitive`
  (ADR 0053).

**Consequences:**
- Measured with no model call: the 24 dev shops rebuilt from their saved specs with this code and
  with `HEAD` (each run with its own host and sandbox code). 24 of 24 built in both. 25 columns
  changed, 89,570 cells were rewritten, 1,053 distinct values were removed, and no table changed
  its row count. A hand review of 60 sampled merges found no wrong one.
- Every SQL query of the +67 run (407) was rerun on both builds. With the same SQL, four wrong
  answers become right: the three above, and a shift comparison whose `NOT LIKE '%huỷ%'` filter
  missed a capitalised cancelled status. No right answer changed. The agent may write other SQL
  on the new data, so this is not a score; an eval run measures that.
- On the eight new shops of public test v2 (built earlier, not used for this design), the only
  merges are ids padded with non-breaking spaces: an online shop's 18,453 distinct order ids
  become 16,563, so about 1,900 orders were split in two, and a payroll's 680 staff ids become
  300. No name was merged.
- A filter on a merged-away spelling now finds nothing, because that spelling is no longer in the
  table. The agent copies values from `describe_dataset`, which lists canonical ones, and the
  rulebook names states in words, not cell spellings. A saved metric definition (ADR 0036)
  written before a rebuild could hold a variant; a hint when a text filter matches no row is the
  planned next layer.
- Free text loses doubled spaces and line breaks inside a cell. Two people whose names differ only
  in case or spaces become one; the user can keep a column as written.
- Not shown in the web yet: the review lists no merges, and `keep_spellings` has no control. Both
  are in the build report and the spec.
- Worker and sandbox must run the same version: an older sandbox rejects a spec that carries
  `keep_spellings`. They are released together.

**Rejected:**
- Fuzzy matching by edit distance: most near pairs in the dev shops are different sizes,
  products, or people, so it would merge them silently.
- A dictionary of Vietnamese words: does not cover other languages or shop-specific names, and is
  not needed when values are compared with each other.
- Matching case- and accent-insensitively at query time only: every query would need it, the
  model does not write it reliably, and dedupe and the listed values would still see variants.
