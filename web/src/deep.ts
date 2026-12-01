// Deep analysis runs (ADR 0062): the plan's parts while they run, then the report with each part
// openable. Event and result shapes come from src/da_agent/agent/deep.py.

import type { RunResult } from "./api";
import type { Messages } from "./i18n/en";
import { type Answer, initialTrail, reduceTrail, stopReasonText, type Trail } from "./run";
import type { SseEvent } from "./sse";

export interface DeepPart {
  question: string;
  analysis: string | null;
  /** "answered", a stop reason, or "skipped" when the parts before it used up the budget or time. */
  stopReason: string;
  answer: Answer | null;
  steps: [number, number];
  queries: [number, number];
  /** The report's sentence about this part, when it has one. */
  finding: string | null;
}

export interface DeepRecord {
  parts: DeepPart[];
  summary: string | null;
  caveat: string;
  /** The report was written by code from the parts, because the model's could not be checked. */
  fallback: boolean;
}

type Data = Record<string, unknown>;

function isRecord(value: unknown): value is Data {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function range(value: unknown, length: number): [number, number] | null {
  if (!Array.isArray(value) || value.length !== 2) return null;
  const [start, end] = value;
  if (!Number.isInteger(start) || !Number.isInteger(end)) return null;
  return 0 <= start && start <= end && end <= length ? [start, end] : null;
}

/** The deep record of a run's result, or null for a plain run or anything malformed. */
export function deepRecord(result: RunResult | null | undefined): DeepRecord | null {
  const deep = result?.deep;
  if (!result || !isRecord(deep) || !Array.isArray(deep.parts)) return null;
  if (deep.summary !== null && typeof deep.summary !== "string") return null;
  const findings = new Map<number, string>();
  for (const finding of Array.isArray(deep.findings) ? deep.findings : []) {
    if (isRecord(finding) && Number.isInteger(finding.part) && typeof finding.text === "string") {
      findings.set(finding.part as number, finding.text);
    }
  }
  const parts: DeepPart[] = [];
  for (const [index, part] of deep.parts.entries()) {
    if (!isRecord(part) || typeof part.question !== "string") return null;
    const steps = range(part.steps, result.steps.length);
    const queries = range(part.queries, result.queries.length);
    if (!steps || !queries) return null;
    parts.push({
      question: part.question,
      analysis: typeof part.analysis === "string" ? part.analysis : null,
      stopReason: typeof part.stop_reason === "string" ? part.stop_reason : "skipped",
      answer: isRecord(part.answer) && typeof part.answer.kind === "string" ? (part.answer as unknown as Answer) : null,
      steps,
      queries,
      finding: findings.get(index + 1) ?? null,
    });
  }
  return {
    parts,
    summary: deep.summary,
    caveat: typeof deep.caveat === "string" ? deep.caveat : "",
    fallback: deep.fallback === true,
  };
}

/** The line under a part's question: the report's finding, why the part has no answer, or
 * nothing when the part answered and the report says nothing more about it. */
export function partNote(part: DeepPart, m: Messages): { text: string; muted: boolean } | null {
  if (part.finding) return { text: part.finding, muted: false };
  if (part.stopReason === "skipped") return { text: m.deep.skipped, muted: true };
  if (part.answer?.kind === "unanswerable") {
    return { text: part.answer.reason || m.deep.notAnswered, muted: true };
  }
  if (part.stopReason === "answered") return null;
  return { text: stopReasonText(part.stopReason, m) ?? m.deep.notAnswered, muted: true };
}

/** One part as a run result of its own, so the answer, charts, and analysis cards render as usual. */
export function partResult(result: RunResult, part: DeepPart): RunResult {
  return {
    answer: part.answer,
    stop_reason: part.stopReason,
    steps: result.steps.slice(...part.steps),
    iterations: 0,
    error: null,
    question_for_user: null,
    queries: result.queries.slice(...part.queries),
  };
}

export interface DeepTrailPart {
  question: string;
  status: "waiting" | "running" | "done";
  stopReason?: string;
  trail: Trail;
}

export interface DeepTrail {
  parts: DeepTrailPart[];
  seen: string[];
  /** The parts are done and the report is being written. */
  reporting: boolean;
}

export function initialDeepTrail(): DeepTrail {
  return { parts: [], seen: [], reporting: false };
}

function setPart(trail: DeepTrail, n: unknown, change: (part: DeepTrailPart) => DeepTrailPart): DeepTrail {
  if (!Number.isInteger(n) || (n as number) < 1 || (n as number) > trail.parts.length) return trail;
  const index = (n as number) - 1;
  return { ...trail, parts: trail.parts.map((part, i) => (i === index ? change(part) : part)) };
}

/** Folds one progress event into the deep trail; events of a part go to that part's own trail. */
export function reduceDeep(trail: DeepTrail, event: SseEvent): DeepTrail {
  if (event.id && trail.seen.includes(event.id)) return trail;
  let data: unknown;
  try {
    data = JSON.parse(event.data);
  } catch {
    return trail;
  }
  if (!isRecord(data)) return trail;
  const next: DeepTrail = { ...trail, seen: event.id ? [...trail.seen, event.id] : trail.seen };
  switch (event.event) {
    case "deep_plan":
      return {
        ...next,
        parts: (Array.isArray(data.parts) ? data.parts : []).filter(isRecord).map((part) => ({
          question: String(part.question ?? ""),
          status: "waiting",
          trail: initialTrail(),
        })),
      };
    case "part": {
      const inner = data.event;
      if (!isRecord(inner) || typeof inner.type !== "string") return next;
      const unwrapped: SseEvent = { id: event.id, event: inner.type, data: JSON.stringify(inner) };
      return setPart(next, data.part, (part) => ({
        ...part,
        status: part.status === "done" ? "done" : "running",
        trail: reduceTrail(part.trail, unwrapped),
      }));
    }
    case "part_done":
      return setPart(next, data.part, (part) => ({
        ...part,
        status: "done",
        stopReason: typeof data.stop_reason === "string" ? data.stop_reason : undefined,
      }));
    case "report":
      return { ...next, reporting: true };
    default:
      return next;
  }
}
