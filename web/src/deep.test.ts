import { describe, expect, it } from "vitest";
import type { QueryRecord, RunResult } from "./api";
import { deepRecord, initialDeepTrail, partNote, partResult, reduceDeep } from "./deep";
import { en } from "./i18n/en";
import type { SseEvent } from "./sse";

function query(sql: string): QueryRecord {
  return { sql, columns: ["v"], rows: [[1]] };
}

const steps = [
  { tool: "run_sql", ok: true, sql: "SELECT 820" },
  { tool: "make_chart", ok: true, sql: "SELECT 820" },
  { tool: "analyze", ok: true, sql: "SELECT 40" },
];

function result(deep: unknown): RunResult {
  return {
    answer: { kind: "text", value: "Doanh thu 820.\n\n- 820." },
    stop_reason: "answered",
    steps,
    iterations: 4,
    error: null,
    question_for_user: null,
    queries: [query("SELECT 820"), query("SELECT 40")],
    deep,
  } as RunResult;
}

const DEEP = {
  parts: [
    {
      question: "Doanh thu tháng 11?",
      analysis: null,
      stop_reason: "answered",
      answer: { kind: "number", value: 820 },
      steps: [0, 2],
      queries: [0, 1],
    },
    {
      question: "Vì sao giảm?",
      analysis: "explain_change",
      stop_reason: "answered",
      answer: { kind: "text", value: "Q1 giảm 40" },
      steps: [2, 3],
      queries: [1, 2],
    },
    {
      question: "Ngày bất thường?",
      analysis: "outliers",
      stop_reason: "skipped",
      answer: null,
      steps: [3, 3],
      queries: [2, 2],
    },
  ],
  summary: "Doanh thu 820.",
  findings: [{ part: 1, text: "<b>820</b> đồng" }],
  caveat: "Dữ liệu không cho biết lý do.",
  fallback: false,
  plan_problems: [],
};

describe("deepRecord", () => {
  it("reads the parts, summary, findings, and caveat of a deep result", () => {
    const record = deepRecord(result(DEEP));
    expect(record?.parts.map((p) => p.question)).toEqual([
      "Doanh thu tháng 11?",
      "Vì sao giảm?",
      "Ngày bất thường?",
    ]);
    expect(record?.summary).toBe("Doanh thu 820.");
    expect(record?.caveat).toBe("Dữ liệu không cho biết lý do.");
    expect(record?.fallback).toBe(false);
  });

  it("keeps a finding with markup as plain text, for React to escape", () => {
    expect(deepRecord(result(DEEP))?.parts[0].finding).toBe("<b>820</b> đồng");
    expect(deepRecord(result(DEEP))?.parts[1].finding).toBeNull();
  });

  it("is null for a plain or malformed result", () => {
    expect(deepRecord(result(undefined))).toBeNull();
    expect(deepRecord(result(null))).toBeNull();
    expect(deepRecord(null)).toBeNull();
    expect(deepRecord(result({ ...DEEP, parts: "x" }))).toBeNull();
    expect(deepRecord(result({ ...DEEP, summary: 3 }))).toBeNull();
    const outOfRange = { ...DEEP, parts: [{ ...DEEP.parts[0], steps: [0, 9] }] };
    expect(deepRecord(result(outOfRange))).toBeNull();
  });
});

describe("partResult", () => {
  it("cuts the run's steps and queries to one part, with that part's answer", () => {
    const part = partResult(result(DEEP), deepRecord(result(DEEP))!.parts[1]);
    expect(part.steps).toEqual([steps[2]]);
    expect(part.queries.map((q) => q.sql)).toEqual(["SELECT 40"]);
    expect(part.answer).toEqual({ kind: "text", value: "Q1 giảm 40" });
    expect(part.stop_reason).toBe("answered");
    expect(part.deep).toBeUndefined();
  });
});

let nextId = 0;
function event(type: string, data: Record<string, unknown>): SseEvent {
  nextId += 1;
  return { id: String(nextId), event: type, data: JSON.stringify({ type, ...data }) };
}

describe("reduceDeep", () => {
  it("follows the plan, each part's own trail, and the report", () => {
    const plan = event("deep_plan", {
      parts: [
        { question: "A?", analysis: null },
        { question: "B?", analysis: "trend" },
      ],
    });
    let trail = reduceDeep(initialDeepTrail(), plan);
    expect(trail.parts.map((p) => [p.question, p.status])).toEqual([
      ["A?", "waiting"],
      ["B?", "waiting"],
    ]);

    const tool = event("part", { part: 1, event: { type: "tool", tool: "run_sql", ok: true, sql: "SELECT 1" } });
    trail = reduceDeep(trail, tool);
    trail = reduceDeep(trail, tool); // a repeat after a reconnect
    expect(trail.parts[0].status).toBe("running");
    expect(trail.parts[0].trail.steps).toHaveLength(1);

    trail = reduceDeep(trail, event("part_done", { part: 1, stop_reason: "answered" }));
    expect(trail.parts[0].status).toBe("done");
    expect(trail.parts[1].status).toBe("waiting");

    trail = reduceDeep(trail, event("report", { fallback: false }));
    expect(trail.reporting).toBe(true);
  });

  it("ignores parts it was not told about and events it cannot read", () => {
    let trail = reduceDeep(initialDeepTrail(), event("part", { part: 3, event: { type: "turn" } }));
    trail = reduceDeep(trail, { id: "x", event: "deep_plan", data: "not json" });
    expect(trail.parts).toEqual([]);
  });
});

describe("partNote", () => {
  const base = deepRecord(result(DEEP))!.parts;

  it("shows the finding when the report has one", () => {
    expect(partNote(base[0], en)).toEqual({ text: "<b>820</b> đồng", muted: false });
  });

  it("shows why a part could not be answered, not that it was answered", () => {
    const part = { ...base[1], finding: null, answer: { kind: "unanswerable", reason: "Không có dữ liệu quý 1." } };
    expect(partNote(part, en)).toEqual({ text: "Không có dữ liệu quý 1.", muted: true });
  });

  it("says nothing more for an answered part without a finding, and names a skipped part", () => {
    expect(partNote({ ...base[1], finding: null }, en)).toBeNull();
    expect(partNote(base[2], en)?.text).toBe(en.deep.skipped);
  });
});
