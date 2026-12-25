# Does question normalization help? A VietNorm end-to-end eval

Date: 2026-12-23. Status: design, short (a small change).

## Intent

[VietNorm](https://github.com/qnghi13/VietNorm) normalizes Vietnamese shop questions (teencode,
business abbreviations such as `dt`, `bn`, `th7`, missing diacritics) into standard Vietnamese.
Its phase B reached ERR 0.883 on 625 hand-labelled questions, but it never measured the step that
matters here: does the agent answer more questions correctly when it is given the normalized text?
This eval answers that, and only that. If the answer is yes, wiring a normalizer into the chat flow
is a later, separate decision.

## Goals, non-goals

- Goal: one paired comparison on the `regression` split (150 dev questions, `train/`, scored):
  the original question text against the VietNorm text, everything else the same.
- Non-goal: no change to the agent, graph, prompts, tools, or `src/`. No normalizer in the app.
- Non-goal: no repeated runs. One run per arm (user, 2026-12-23).
- Anti-goal: a conclusion the noise cannot support. Single runs vary (`docs/eval/README.md`,
  pass^3 on `smoke`), so the decision rule below has an "inconclusive" band.

## Constraints

- `train/` stays read-only. The normalizer reads only `train/questions.jsonl` question texts of
  `regression` ids, never answers. `regression` has no holdout shop (the loader checks).
- Normalized questions contain question text, so they go only under `eval/reports/` (gitignored).
  `docs/eval/` gets aggregates and made-up examples only.
- The core gets no VietNorm or DataMate code; the only DA-Agent change is in `eval/datamate/`.
- VietNorm models are CC BY-NC-SA 4.0. An eval run is fine; note it if the normalizer ever ships.
- Leakage check: VietNorm's glossary and synthetic training data come from `public_test` shops
  `dev_001`, `005`, `007`, `009`, `013`, `014` and their rulebook. `regression` uses `biz_*` shops
  VietNorm never saw, so this is an out-of-domain test of VietNorm, which is the honest one.

## Approaches

- **A. Measure only (picked).** Normalize the questions once, offline, feed the text to the
  existing runner, and leave the agent unchanged. Cheapest, and it isolates the effect of the text.
- B. A normalization node in the graph calling a VietNorm server behind a flag. Measures latency
  and failures too, but builds before knowing it helps, and needs a GGUF of `adapter_da`.
- C. A, plus a third arm giving the agent both texts, so a name VietNorm over-corrects can still
  be matched. About 50% more spend. Kept as the follow-up if A shows over-correction losses.

## Design

1. **Normalize (VietNorm repo, $0).** A `normalize` subcommand in `vlnorm.da_eval`: read a
   questions JSONL and a list of ids, build prompts with `build_da_messages` and
   `domains/ban_hang.yaml`, generate with Gemma-4-E2B NF4 + `adapter_da` (phase B configuration 4,
   the demo model, seed 42), apply `postprocess(max_ratio=2.0)`, write `{id, question, original,
   raw}` per row plus a config with sha256 of the inputs, the adapter revision, and timings. It runs
   on the local RTX 3050 (4 GB) with the VietNorm venv; Kaggle if it does not fit. Output:
   `DA-Agent/eval/reports/vietnorm/normalized.jsonl`, plus `normalized_changed.jsonl` (the
   changed rows only, the file the run takes).
2. **Count before spending.** Report how many of the 150 questions change, and which kinds of
   change (abbreviation expanded, diacritics added, a product or customer name touched), from a
   token diff. A question whose text does not change gets the same input in both arms, so the
   expected difference there is zero.
3. **Runner override (DA-Agent, TDD).** `eval.datamate.run --question-text <file>`: a JSONL of
   `{id, question}` that replaces only the `question` field of matching ids after the set is
   loaded and checked. Ids, shops, `as_of_date`, holdout checks, and scoring by id stay those of
   the original `questions.jsonl`. An id in the file that is not in the selected set is an error,
   so a wrong file cannot pass silently.
4. **Run.** Same commit, same route (Groq `gpt-oss-20b`), same limits; `--set regression --ids`
   the changed ids, once with the original text and once with `--question-text`. Cost estimate
   from the changed count (about $0.002 per question per arm) is reported before the run.
5. **Report.** Correct, wrong, and abstain per arm on the changed subset, and the score
   (correct − wrong) difference against T; every flip listed by question id with the
   kind of change that caused it; the cost. Aggregates go to `docs/eval/README.md` and a learning
   note in Vietnamese.

## Decision rule (fixed before any run)

Only the n changed questions can differ, so the comparison is the score difference on them.
The noise band comes from the pass^3 measurement on `smoke`: score standard deviation 3.1 on 30
questions, about 0.32 variance per question, so the difference of two single runs on n questions
has a standard deviation of about 0.8 × √n (n = 25: 4; n = 50: 5.7; n = 100: 8). With
T = 1.6 × √n, rounded up (two standard deviations):

- normalized − original ≥ +T: worth pursuing (B or C), with repeated runs first.
- ≤ −T: stop; record the cause from the flips.
- in between: inconclusive with one run. Report the flips; pass^k is the next step if wanted.

T is fixed from n before the run, and written into the report with n.

## Left to the builder

The exact token diff used to classify changes; the report's table layout; the batch size that
fits in 4 GB.
