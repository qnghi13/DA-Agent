# 0062: Deep analysis plans an open question into parts, each a checked run, then a report

**Status:** Accepted, 2026-12-01. Builds on [0051](0051-fixed-analyses.md) and
[0061](0061-insight-cards.md). Design: [deep analysis](../design/2026-12-01-deep-analysis.md).

**Context:** People who do not work with data ask open questions, such as "How is the business
doing?" or "Why is profit down?". One run answers one question. An open question needs several
answers, such as the total and its change, where it changed, the trend, and unusual days, tied
together in a short report. Each number must stay checkable.

The prior art is **orchestrator and workers**: a lead step plans, workers answer, and the last step
writes from what the workers returned.

- OpenAI Deep Research;
- Anthropic's multi-agent research system;
- InsightPilot, where the LLM chooses analysis actions and an engine computes them.

**Decision:**
- **Opt in per question.** The user turns on "Deep analysis" in the composer (`RunRequest.deep`).
  The toggle turns off after sending.
- **A small graph on the run's checkpointer:** `plan -> part (repeats) -> report`.
  - **Plan.** One call returns 1 to 6 parts, each a question with an optional analysis kind. Code
    checks the count, the length, repeats, and the kinds; problems go back within 3 attempts.
    - A plan that still fails is the question itself as one part.
    - A provider outage is raised, so the job retries.
  - **Parts.** Each part is a full `run_graph` run, with its verify, repair, guards, and fixed
    analyses.
    - It has its own thread `<job>:part-<n>`, and sees the earlier parts as earlier turns.
    - Costs go under the job's id, so one budget covers everything.
    - A part that runs out of money or time skips the rest, and the report is still written.
    - A cancel or a lost lease ends the run with no report.
  - **Report.** One call writes a summary, one finding per answered part, and a caveat.
    - Code reads every number written, in both decimal conventions and with scale words (nghìn,
      triệu, tỷ). Dates, periods, and durations are skipped.
    - Each number must trace to the numbers the parts returned: answers, query rows, and analysis
      summaries.
    - After one round of feedback, or on a failed call, code writes the fallback: each part's
      question and answer.
- **The result stays a run.** The report is a text answer, and the steps and queries of every
  part are concatenated. The `deep` key holds which steps and queries belong to which part, so
  cancel, feedback, export, the HTML report, and conversation memory work unchanged.
- **Limits.** `deep_run_budget_usd` is 1.00 by default, capped by what the workspace has left.
  The token cap is the run cap times 8 (6 parts, the plan, and the report). Wall time is 900 s.
  The insight roles are copied into the payload when the run is created, so a resume plans the
  same way.
- **Web.**
  - While a deep run is in progress, the planned parts show as a checklist.
  - Afterwards it shows the summary, one card per part with its finding, and the caveat. A part
    opens to its own answer, analysis cards, and charts.

**Consequences:**
- **Checks at $0.**
  - Unit tests with fake models cover the plan checks, number reading and tracing, the fallback,
    the order of parts, resume after a kill, `llm_error`, cancel, and budget and deadline stops.
  - Integration tests on Postgres check a deep job end to end, and a worker killed between parts
    that resumes at the next part without planning again.
- **Real runs on the synthetic shop (Groq `gpt-oss-20b`, 2026-12-01):** 5 open questions, read
  by hand ([eval README](../eval/README.md)).
  - **Run 1 ($0.032):**
    - 2 reports fell back for checker gaps: a finding on an unanswerable part was refused, and
      "5 753 750" was read as three numbers;
    - one report led with GrabFood, citing a part that never answered (the data puts Q1 first);
    - one compared part of November with all of October.
  - **Fixes:**
    - only parts with an answer are cited or sent with rows;
    - findings may cover an unanswerable part;
    - space-grouped thousands are read;
    - the plan compares the same days when the last month is unfinished;
    - a fallback keeps its problems.
  - **Run 2 ($0.026):** the report fell back on 1 of 5 questions ("4 555 500.0"), which is fixed.
    Replayed at $0, all 3 failed reports now pass. 2 of 5 found the planted effect; the others
    were right about the data but shallow, such as 1 month instead of the 12-month trend, and an
    explain_change without branch (the gap of ADR 0051).
  - **In the app ($0.019, 3 runs):** the checklist, report, parts, and toggle work. One summary
    said "slightly up on the previous quarter" with no quarter-1 data and no number.
- **Not caught: claims without a number.** The check catches invented numbers, not invented
  comparisons. The report prompt now forbids claims no part measured, which is only a prompt.
- **Review fixes (2026-12-01):**
  - figures written after a period word ("cả năm 1,2 tỷ") are checked, since only labels up to 53
    and years are masked;
  - a unit right after a number ("1.500.000đ") keeps the whole number;
  - list lengths and row counts trace, so "3 chi nhánh" passes;
  - part threads are deleted with their dataset (ADR 0050);
  - a deep run makes no golden case;
  - earlier parts are clipped as conversation turns are;
  - a run where no part answered is `unanswerable`.
- **The number check is lenient by design:**
  - signs and units are not compared, so "down 18%" passes against -17.97;
  - counts written before a time word ("5 days") are skipped;
  - a number matches any part when it appears in the summary.

  It catches invented numbers, not a real number attached to the wrong claim. The parts stay one
  click away for that.
- **Known gaps:**
  - parts run in sequence, and there is no re-planning after a part answers;
  - time travel and golden reruns refuse deep runs;
  - the evidence panel lists every part's queries together;
  - there is no graded eval set for deep questions, only 5 read by hand;
  - qualitative claims are unchecked.

**Rejected:**
- **One run with more iterations that writes a report itself.** The current model lost track over
  many steps, and verify does not fit a long answer.
- **A fixed playbook from the insight roles.** It is cheap, but it answers one kind of question
  only.
- **Parts in parallel.** Running them in order lets a part drill into what the one before found.
