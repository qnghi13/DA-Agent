# Progress

Loaded into every session; keep it under 60 lines and replace stale content. **Last updated:** 2026-12-26 (statistical tests)
**Phase:** measuring generality (user, 2026-12-23): a public benchmark in other domains, then fix
what it finds. Built before: B fixed analyses, C insight cards, D deep analysis. The Zalo
challenge ended 2026-11-25: its limits no longer apply; its data stays private.
## Next step
- **Statistical tests** (ADR 0065, note 38, design + plan 2026-12-26), branch `statistical-tests`:
  `analyze` gains `compare_groups` and `distribution`. Analysis eval run 1 ($0.048): right kind 13,
  12, 11 of 14; correct 11, 9, 9 (bar 10): not passed. Prompt fixed; new questions 11/12 ($0.019).
  DABench dev ($0.144): 7 of 13 reachable (bar 8: **not passed**, test split not run), total 69 ->
  73/118 (noise). In 5 of 6 misses the test was right and the answer was lost afterwards.
- **Next: answers with several parts** (3 dropped the conclusion, 1 refused 7 times for its format;
  `answer_format` is the top tool error, 75). Then a dev rerun, the test split, v0.2.0.
  Proposed after: public demo, DABench ablation, case study. README has DABench (2026-12-26).
- **Column locale** (ADR 0064, note 37, design + plan 2026-12-25): final review done, its 4 fixes
  in. Code infers each column's decimal mark and date order from all values; English dates, ISO
  `Z`, unix time. $0 rebuilds: DataMate dev 0/1,180 columns changed; DABench misread columns
  66 -> 10, unparsed date files 10 -> 2. DABench re-run (reformat v2): dev 53 -> 69/118 (~67
  under final code), test 54 -> 77/139, all **56.8%** (146/257, 50.7–62.7%), $0.330. Sandbox
  images `:locale`, `:locale-base` are local. Open: review finding #5 (rebuild flags reading
  changes) as its own task.
- **InfiAgent-DABench** (ADR 0063, note 36): `eval/dabench/`, split by file (dev 118 / test 139,
  test aggregates only). Run 1: 38.9% (100/257), $0.442; official script agrees (parity).
- VietNorm normalization: measured, dropped; `--question-text` stays.
- **Deep analysis** (ADR 0062, note 35) on `main`: plan 1-6 parts, each a checked
  run, then a report whose numbers code traces to the parts. Run 2 found 2/5 planted effects.
- On `main`: insight cards (0061; no real roles run, ~$0.10 open), balance analysis (0060; no
  eval run, ~$0.12 open), schema facts and guards (0059), spelling merges (0056), value hints
  (0058), status groups (0057): `regression` +67 -> **+76** (2026-11-30, $0.31).
- **Analysis tools B** (ADR 0051, note 28) on `main`: `analyze` kinds; eval right kind 8/10,
  correct 6-8/10. `smoke` +17 off vs +14 on (one run each: noise). The model misses branch.
- On `main`: garbled tool calls (ADR 0049, +61 -> +67), dataset deletion (0050), Vietnamese UI
  (0046), answer language by code (0047), add files (0045).
0. Metric definitions (ADR 0036, note 16): eval +1 -> +7; other readings removed (ADR 0037).
   Harness track done (ADRs 0038–0044, notes 17–23): manifest, record/replay, pass^k (one-run
   gains under ~9 points are noise), breaker, cancel, feedback, SLOs; later, an LLM judge.
1. v0.1.0 released (ADR 0028); holdout ran once (+44, never rerun). Open: an absent `product_id`
   guessed (run 97d7bc1f; a UI guardrail); `\uXXXX` escapes in SQL text (2 runs in all reports).
## Baselines (Groq `gpt-oss-20b`, before 559f88a): `regression` +53 (93/40/17), holdout +44.
## Done
- ADRs 0001–0065, notes 01–38. Scorer 3000/3000; splits in `eval/splits/splits.json`.
- Agent, sandbox (escape tests pass), backend over HTTP, reports; RAG cut (note 05).
  `datasets-dev/`: 24/24 ok, parse 99.98%+, exclusion precision and recall 100%.
## Not verified
- Pyright: 0 errors in src, eval, sandbox, scripts, and in CI (2026-11-23); tests not checked
  (184 errors, mostly fakes). No real call: Gemini, `openrouter`, `vllm` (serve.sh untested on a
  GPU). Postgres tests: `DA_AGENT_TEST_POSTGRES_URL` to a test Postgres on 5433; a throwaway
  `postgres:17-alpine` container works (2026-12-01: integration + security 694 passed).
## Waiting on the user
- No rows, questions, rulebook, or answers in any commit or image (organiser rules). When the
  challenge ends: delete `train/`, `eval/reports/`, and Docker volumes with eval data.
## Spend so far: about $5.94 (statistical tests $0.07, agent runs $3.86, DABench $0.91, spec proposals $0.61, layouts $0.26, demos $0.08, deep $0.08, status groups $0.06).
- Open: Vietnamese chart requests drew a chart in 1 of 3 Groq runs (`make_chart` text is English).
## Watch out
- 30 questions on Groq cost about $0.05–0.10, and results vary run to run: compare totals.
  Scorer: a wrong `type` is wrong; table columns match by name only if all names match.
- Do not regenerate `splits.json`, and never read data from its holdout shops: the one
  holdout run is done. `eval/reports/` is gitignored, so publish only aggregates in `docs/eval/`.
