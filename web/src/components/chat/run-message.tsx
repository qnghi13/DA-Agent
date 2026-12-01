import {
  AlertCircle,
  BookMarked,
  BookmarkPlus,
  Check,
  ChevronRight,
  CircleHelp,
  Copy,
  Loader2,
  PanelRight,
  Sigma,
  Sparkles,
  X,
} from "lucide-react";
import { lazy, Suspense, useEffect, useReducer, useRef, useState } from "react";
import { type Api, type Explanation, type Run, type RunResult, type RunStatus } from "@/api";
import { errorMessage } from "@/i18n/errors";
import { useT } from "@/i18n/context";
import type { Messages } from "@/i18n/en";
import { RunFeedbackControl } from "@/components/chat/run-feedback";
import { type MetricChoice, SaveMetricDialog } from "@/components/chat/save-metric-dialog";
import { DataTable } from "@/components/data-table";
import { StatusBadge } from "@/components/status-badge";
import { describeExpr, explanationLines, uniqueExplanations } from "@/explain";
import { Button } from "@/components/ui/button";
import {
  type Trail,
  type TrailStep,
  activity,
  answerSummary,
  formatAnswer,
  initialTrail,
  isLongText,
  isRunActive,
  reduceTrail,
  runCharts,
  stopReasonText,
  toolLabel,
} from "@/run";
import type { SseEvent } from "@/sse";
import { type FollowUp, evidenceAnalyses, whyChangedFollowUp } from "@/analysis";
import { AnalysisCard } from "@/components/chat/analysis-card";
import { DeepProgress, DeepReport } from "@/components/chat/deep-report";
import { type DeepTrail, deepRecord, initialDeepTrail, reduceDeep } from "@/deep";

// Vega is large; load it only when a chart is on screen.
const Chart = lazy(() => import("@/Chart"));

export interface Evidence {
  run: Run;
  trail: Trail;
}

/** One question and the agent's reply: live progress while it runs, then the answer. */
export function RunMessage({
  api,
  runId,
  active,
  onShowWork,
  onCorrect,
  onOpenMemory,
  onStatus,
  onVersion,
  onFollowUp,
}: {
  api: Api;
  runId: string;
  active: boolean;
  /** Asks a follow-up in the conversation, such as why a total changed (ADR 0051). */
  onFollowUp?: (followUp: FollowUp) => void;
  /** Called with the run's status whenever it changes, so the composer can offer Stop. */
  onStatus?: (runId: string, status: RunStatus) => void;
  /** Called with the data version the run read, once it is loaded. */
  onVersion?: (runId: string, version: number) => void;
  onShowWork: (evidence: Evidence, trigger: HTMLElement) => void;
  /** Opens memory to write a correction linked to this run. */
  onCorrect?: (run: Run, trigger: HTMLElement) => void;
  /** Opens memory, where saved definitions are listed. */
  onOpenMemory?: (trigger: HTMLElement) => void;
}) {
  const m = useT();
  const [run, setRun] = useState<Run | null>(null);
  const [trail, dispatch] = useReducer(
    (state: Trail, event: SseEvent | "reset") =>
      event === "reset" ? initialTrail() : reduceTrail(state, event),
    undefined,
    initialTrail,
  );
  // A deep run's parts, each with its own trail (ADR 0062); empty for other runs.
  const [deepTrail, dispatchDeep] = useReducer(
    (state: DeepTrail, event: SseEvent | "reset") =>
      event === "reset" ? initialDeepTrail() : reduceDeep(state, event),
    undefined,
    initialDeepTrail,
  );
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    dispatch("reset");
    dispatchDeep("reset");
    const onEvent = (event: SseEvent) => {
      dispatch(event);
      dispatchDeep(event);
    };
    (async () => {
      try {
        setRun(await api.getRun(runId));
        await api.streamRunEvents(runId, onEvent, controller.signal);
        if (!controller.signal.aborted) setRun(await api.getRun(runId));
      } catch (caught) {
        if (!controller.signal.aborted) setError(errorMessage(caught, m));
      }
    })();
    return () => controller.abort();
  }, [api, runId]);

  // The stream's end status counts too, so a failed final fetch never leaves the run "running".
  const ended = trail.status === "running" ? undefined : trail.status;
  const status = run && isRunActive(run.status) && ended ? ended : run?.status;
  useEffect(() => {
    if (status) onStatus?.(runId, status);
  }, [onStatus, runId, status]);

  const dataVersion = run ? (run.dataset_version ?? 1) : undefined;
  useEffect(() => {
    if (dataVersion !== undefined) onVersion?.(runId, dataVersion);
  }, [onVersion, runId, dataVersion]);

  if (!run) {
    return error ? (
      <p role="alert" className="text-danger text-sm">
        {error}
      </p>
    ) : (
      <div className="bg-muted h-16 animate-pulse rounded-xl" aria-label={m.common.loading} />
    );
  }

  const finished = !isRunActive(run.status);
  return (
    <article className="flex flex-col gap-3" aria-busy={!finished && !error}>
      <div className="flex justify-end">
        <div className="bg-secondary max-w-[85%] rounded-2xl rounded-br-md border px-4 py-2.5 text-[15px] leading-relaxed whitespace-pre-wrap">
          {run.question}
          <div className="text-muted-foreground mt-1 text-right text-[11px]">{m.chat.asOf(run.as_of ?? "")}</div>
        </div>
      </div>
      {finished ? (
        <Answer
          api={api}
          onOpenMemory={onOpenMemory}
          run={run}
          trail={trail}
          active={active}
          onShowWork={(trigger) => onShowWork({ run, trail }, trigger)}
          onCorrect={onCorrect && ((trigger) => onCorrect(run, trigger))}
          onFollowUp={onFollowUp}
        />
      ) : run.deep ? (
        <DeepProgress
          deep={deepTrail}
          queued={run.status === "queued" && deepTrail.parts.length === 0}
        />
      ) : (
        <Progress
          trail={trail}
          queued={run.status === "queued" && trail.steps.length === 0 && trail.turns === 0}
        />
      )}
      {error && (
        <p role="alert" className="text-danger text-sm">
          {error}
        </p>
      )}
    </article>
  );
}

function useElapsed(): number {
  const started = useRef(Date.now());
  const [now, setNow] = useState(Date.now());
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, []);
  return Math.max(0, Math.round((now - started.current) / 1000));
}

function Progress({ trail, queued }: { trail: Trail; queued: boolean }) {
  const m = useT();
  const elapsed = useElapsed();
  return (
    <div className="flex flex-col gap-2" role="status" aria-live="polite">
      <div className="flex items-center gap-2 text-sm">
        <StatusBadge tone="info" busy>
          {queued ? m.chat.queued : m.chat.running}
        </StatusBadge>
        <span className="text-foreground font-medium">
          {queued ? m.chat.waiting : activity(trail, m)}
        </span>
        <span className="text-muted-foreground tabular-nums">{elapsed} s</span>
      </div>
      {trail.steps.length > 0 && (
        <ol className="border-border ml-2 flex flex-col gap-1.5 border-l pl-4">
          {trail.steps.map((step) => (
            <StepLine key={step.id} step={step} compact />
          ))}
          <li className="text-muted-foreground flex items-center gap-2 text-sm">
            <Loader2 className="text-info size-3.5 animate-spin" aria-hidden />
            {m.chat.working}
          </li>
        </ol>
      )}
    </div>
  );
}

/**
 * One step, in a line. Shared by the live progress, which keeps the plan to its step count, and
 * the evidence panel, which lists the plan.
 */
export function StepLine({ step, compact = false }: { step: TrailStep; compact?: boolean }) {
  const m = useT();
  let ok = true;
  let text: string;
  if (step.kind === "plan") {
    const count = step.steps.length;
    text = m.chat.planned(count);
    if (!compact && count) {
      return (
        <li className="flex items-start gap-2 text-sm">
          <Check className="text-success mt-0.5 size-3.5 shrink-0" aria-label={m.common.done} />
          <div className="min-w-0">
            <span className="text-muted-foreground">{text}</span>
            <ol className="mt-1.5 flex list-decimal flex-col gap-1 pl-5 text-[13px] leading-relaxed">
              {step.steps.map((line, i) => (
                <li key={i} className="pl-1 break-words">
                  {line.replace(/^\d+\.\s*/, "")}
                </li>
              ))}
            </ol>
          </div>
        </li>
      );
    }
  } else if (step.kind === "verify") {
    ok = step.passed;
    text = step.passed ? m.chat.checked : m.chat.checkFailed;
  } else {
    ok = step.ok;
    text = toolLabel(step.tool, m);
    if (step.rowCount !== null) {
      text += m.chat.rows(new Intl.NumberFormat(m.locale).format(step.rowCount), step.rowCount);
    }
  }
  return (
    <li className="flex items-start gap-2 text-sm">
      {ok ? (
        <Check className="text-success mt-0.5 size-3.5 shrink-0" aria-label={m.common.done} />
      ) : (
        <X className="text-warning mt-0.5 size-3.5 shrink-0" aria-label={m.chat.problem} />
      )}
      <span className={ok ? "text-muted-foreground" : "text-foreground"}>{text}</span>
    </li>
  );
}

function answerText(run: Run, m: Messages): string | null {
  const answer = run.result?.answer;
  if (!answer) return null;
  const formatted = formatAnswer(answer, m);
  if ("text" in formatted) return formatted.text;
  if ("list" in formatted) return formatted.list.join("\n");
  return [formatted.table.columns, ...formatted.table.rows].map((row) => row.join("\t")).join("\n");
}

function Answer({
  api,
  onOpenMemory,
  run,
  trail,
  active,
  onShowWork,
  onCorrect,
  onFollowUp,
}: {
  api: Api;
  onOpenMemory?: (trigger: HTMLElement) => void;
  run: Run;
  trail: Trail;
  active: boolean;
  onShowWork: (trigger: HTMLElement) => void;
  onCorrect?: (trigger: HTMLElement) => void;
  onFollowUp?: (followUp: FollowUp) => void;
}) {
  const m = useT();
  const result = run.result;
  const deep = deepRecord(result);
  const analyses = deep ? [] : evidenceAnalyses(run);
  const whyChanged = onFollowUp && !deep ? whyChangedFollowUp(run, m) : null;
  const summary = answerSummary(run.status, result, m);
  // A deep run shows its charts inside each part.
  const charts = deep ? [] : runCharts(result?.steps ?? []);
  const text = answerText(run, m);
  const [copied, setCopied] = useState(false);
  const question = result?.question_for_user ?? trail.question;

  async function copy() {
    if (!text) return;
    try {
      await navigator.clipboard.writeText(text);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1500);
    } catch {
      // Clipboard blocked: the answer is still on screen to select.
    }
  }

  return (
    <div className="flex flex-col gap-3">
      <div className="flex flex-wrap items-center gap-2 text-sm">
        <StatusBadge tone={summary.tone}>
          {summary.tone === "success" && <Check className="size-3" aria-hidden />}
          {summary.label}
        </StatusBadge>
        {summary.detail && <span className="text-muted-foreground">{summary.detail}</span>}
      </div>

      {run.status === "failed" ? (
        <Callout icon={AlertCircle} tone="danger">
          {m.chat.runFailed(run.error ?? null)}
        </Callout>
      ) : question ? (
        <Callout icon={CircleHelp} tone="warning">
          <span className="font-medium">{m.chat.needsDetail}</span> {question}
          <span className="text-muted-foreground mt-1 block">{m.chat.askAgain}</span>
        </Callout>
      ) : deep && result?.answer ? (
        <DeepReport
          record={deep}
          result={result}
          renderPart={(part) => <PartBody run={run} result={part} onFollowUp={onFollowUp} />}
        />
      ) : result?.answer ? (
        <>
          <AnswerValue run={run} />
          {analyses.map(({ index, record, info }) => (
            <AnalysisCard key={index} record={record} info={info} onFollowUp={onFollowUp} />
          ))}
          {result.answer.kind !== "unanswerable" && (
            <HowCalculated api={api} run={run} onOpenMemory={onOpenMemory} />
          )}
        </>
      ) : (
        <p className="text-muted-foreground text-[15px]">
          {stopReasonText(result?.stop_reason ?? (run.status === "cancelled" ? "cancelled" : undefined), m) ??
            result?.error ??
            m.chat.noAnswer}
        </p>
      )}

      {charts.length > 0 && (
        <Suspense fallback={<div className="bg-muted h-48 animate-pulse rounded-lg" />}>
          <div className="flex flex-col gap-3 rounded-xl border p-4">
            {charts.map((spec, index) => (
              <Chart key={index} spec={spec} />
            ))}
          </div>
        </Suspense>
      )}

      <div className="flex flex-wrap items-center gap-2">
        <Button
          variant={active ? "secondary" : "outline"}
          size="sm"
          aria-pressed={active}
          onClick={(event) => onShowWork(event.currentTarget)}
        >
          <PanelRight />
          {m.chat.showWork}
        </Button>
        {whyChanged && (
          <Button variant="outline" size="sm" onClick={() => onFollowUp?.(whyChanged)}>
            <Sparkles />
            {m.analysis.whyChanged}
          </Button>
        )}
        {text && (
          <Button variant="ghost" size="sm" onClick={copy}>
            {copied ? <Check /> : <Copy />}
            {copied ? m.account.copied : m.chat.copy}
          </Button>
        )}
        {onCorrect && run.status === "succeeded" && (
          <Button
            variant="ghost"
            size="sm"
            title={m.chat.correctHint}
            onClick={(event) => onCorrect(event.currentTarget)}
          >
            <BookMarked />
            {m.chat.correct}
          </Button>
        )}
        {run.status === "succeeded" && <RunFeedbackControl api={api} run={run} />}
      </div>
    </div>
  );
}

/** One part of a deep run: its answer, analysis cards, and charts, as a run of its own shows them. */
function PartBody({
  run,
  result,
  onFollowUp,
}: {
  run: Run;
  result: RunResult;
  onFollowUp?: (followUp: FollowUp) => void;
}) {
  const charts = runCharts(result.steps);
  return (
    <>
      {result.answer && <AnswerValue run={{ ...run, result, explanations: undefined }} />}
      {result.queries.map((record, index) =>
        record.analysis ? (
          <AnalysisCard key={index} record={record} info={record.analysis} onFollowUp={onFollowUp} />
        ) : null,
      )}
      {charts.length > 0 && (
        <Suspense fallback={<div className="bg-muted h-48 animate-pulse rounded-lg" />}>
          <div className="flex flex-col gap-3 rounded-xl border p-4">
            {charts.map((spec, index) => (
              <Chart key={index} spec={spec} />
            ))}
          </div>
        </Suspense>
      )}
    </>
  );
}

function AnswerValue({ run }: { run: Run }) {
  const m = useT();
  const answer = run.result!.answer!;
  const formatted = formatAnswer(answer, m);
  return (
    <div className="flex flex-col gap-2">
      {"text" in formatted && (
        <p
          className={
            answer.kind === "unanswerable"
              ? "text-muted-foreground text-lg"
              : isLongText(answer, m)
                ? "text-[15px] leading-relaxed"
                : "text-3xl font-semibold tracking-tight tabular-nums"
          }
        >
          {formatted.text}
        </p>
      )}
      {"list" in formatted && (
        <ol className="flex flex-col gap-1 text-[15px]">
          {formatted.list.map((item, i) => (
            <li key={i} className="flex gap-3">
              <span className="text-muted-foreground w-5 text-right font-mono text-sm tabular-nums">
                {i + 1}
              </span>
              <span className="font-medium">{item}</span>
            </li>
          ))}
        </ol>
      )}
      {"table" in formatted && (
        <DataTable columns={formatted.table.columns} rows={formatted.table.rows} />
      )}
      {answer.reason && (
        <p className="text-muted-foreground text-[15px] leading-relaxed">{answer.reason}</p>
      )}
    </div>
  );
}

/** The answer's queries in plain words, read from the SQL (ADR 0035), with the definitions they
 * used and the measures that can be saved as one (docs/design/2026-11-15-metric-definitions.md). */
function HowCalculated({
  api,
  run,
  onOpenMemory,
}: {
  api: Api;
  run: Run;
  onOpenMemory?: (trigger: HTMLElement) => void;
}) {
  const m = useT();
  const [choice, setChoice] = useState<MetricChoice | null>(null);
  const explanations = uniqueExplanations(run.explanations ?? [], m);
  if (explanations.length === 0) return null;
  const partial = explanations.some((explanation) => !explanation.complete);
  const used = uniqueById(explanations.flatMap((explanation) => explanation.metrics_used ?? []));
  return (
    <details className="group rounded-xl border px-4 py-3 text-sm">
      <summary className="text-muted-foreground flex cursor-pointer list-none items-center gap-2 font-medium select-none">
        <ChevronRight
          className="size-4 transition-transform group-open:rotate-90"
          aria-hidden
        />
        <Sigma className="size-4" aria-hidden />
        {m.chat.howCalculated}
      </summary>
      <div className="mt-3 flex flex-col gap-4">
        {used.length > 0 && (
          <div className="flex flex-wrap gap-1.5">
            {used.map((metric) => (
              <Button
                key={metric.id}
                variant="outline"
                size="sm"
                className="h-7 rounded-full text-xs"
                title={m.chat.openDefinition}
                onClick={(event) => onOpenMemory?.(event.currentTarget)}
              >
                <BookMarked className="text-info" />
                {m.chat.usedDefinition(metric.name)}
              </Button>
            ))}
          </div>
        )}
        {explanations.map((explanation, index) => (
          <div key={explanation.query_index} className="flex flex-col gap-1.5">
            {explanations.length > 1 && (
              <p className="text-muted-foreground text-xs font-medium">
                {m.chat.calculation(index + 1, explanations.length)}
              </p>
            )}
            <dl className="grid grid-cols-[minmax(0,8.5rem)_1fr] gap-x-3 gap-y-1.5">
              {explanationLines(explanation, m).map((line) => (
                <div key={line.label} className="contents">
                  <dt className="text-muted-foreground">{line.label}</dt>
                  <dd className="min-w-0 break-words">{line.text}</dd>
                </div>
              ))}
            </dl>
            <SaveMetricButtons
              explanation={explanation}
              onChoose={(candidate) =>
                setChoice({
                  runId: run.id,
                  datasetId: run.dataset_id,
                  queryIndex: explanation.query_index,
                  candidateIndex: candidate.index,
                  facts: candidate.facts,
                })
              }
            />
          </div>
        ))}
        {partial && (
          <p className="text-muted-foreground text-xs">{m.chat.partial}</p>
        )}
      </div>
      <SaveMetricDialog api={api} choice={choice} onClose={() => setChoice(null)} />
    </details>
  );
}

function uniqueById<T extends { id: string }>(items: T[]): T[] {
  return [...new Map(items.map((item) => [item.id, item])).values()];
}

type Candidate = NonNullable<Explanation["metric_candidates"]>[number];

/** Save as a definition, for each measure the API can read; named when there are several. */
function SaveMetricButtons({
  explanation,
  onChoose,
}: {
  explanation: Explanation;
  onChoose: (candidate: Candidate) => void;
}) {
  const m = useT();
  const candidates = explanation.metric_candidates ?? [];
  if (candidates.length === 0) return null;
  return (
    <div className="flex flex-wrap gap-1.5 pt-1">
      {candidates.map((candidate) => (
        <Button
          key={candidate.index}
          variant="ghost"
          size="sm"
          className="text-muted-foreground h-7 text-xs"
          onClick={() => onChoose(candidate)}
        >
          <BookmarkPlus />
          {candidates.length > 1
            ? m.chat.saveNamed(describeExpr(candidate.facts.measure, m))
            : m.chat.saveDefinition}
        </Button>
      ))}
    </div>
  );
}

function Callout({
  icon: Icon,
  tone,
  children,
}: {
  icon: typeof AlertCircle;
  tone: "danger" | "warning";
  children: React.ReactNode;
}) {
  const tones = {
    danger: "border-danger-line bg-danger-soft",
    warning: "border-warning-line bg-warning-soft",
  };
  return (
    <div className={`flex gap-3 rounded-lg border px-4 py-3 text-[15px] ${tones[tone]}`}>
      <Icon className={tone === "danger" ? "text-danger mt-0.5 size-4 shrink-0" : "text-warning mt-0.5 size-4 shrink-0"} />
      <div>{children}</div>
    </div>
  );
}
