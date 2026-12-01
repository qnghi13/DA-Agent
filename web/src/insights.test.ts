import { describe, expect, it } from "vitest";
import type { Dataset } from "./api";
import { analysisHeadline } from "./analysis";
import { cardDetail, cardQuestion, insightCards } from "./insights";
import { en } from "./i18n/en";
import { vi } from "./i18n/vi";

const CHANGE = {
  kind: "explain_change",
  sql: "SELECT ...",
  arguments: { x: "day", y: "doanh thu", dimensions: ["branch"] },
  summary: {
    before: { start: "2026-09-01", end: "2026-09-30", total: 1000 },
    after: { start: "2026-10-01", end: "2026-10-31", total: 880 },
    change: -120,
    change_percent: -12,
    top: { dimension: "branch", segment: "Q1", change: -100, share_percent: 83.3 },
  },
  notes: [],
  table: { columns: [], rows: [], truncated: false },
};
const OUTLIERS = {
  kind: "outliers",
  sql: "SELECT ...",
  arguments: { x: "period", y: "doanh thu" },
  summary: { outliers: 1 },
  notes: [],
  table: { columns: ["period", "value", "robust_z", "side"], rows: [["2026-02-21", 9000, 12.1, "high"]], truncated: false },
};

function dataset(insights: unknown): Dataset {
  return {
    id: "d1", name: "Shop", description: "", status: "ready", spec: null, error: null, files: [], documents: 0,
    summary: { insights } as Dataset["summary"],
  } as Dataset;
}

describe("insightCards", () => {
  it("reads the cards of a ready dataset", () => {
    expect(insightCards(dataset({ cards: [CHANGE, OUTLIERS] })).map((card) => card.kind)).toEqual([
      "explain_change",
      "outliers",
    ]);
  });

  it("gives none for a missing, malformed, or unknown summary", () => {
    expect(insightCards(dataset(undefined))).toEqual([]);
    expect(insightCards(dataset({ cards: "x" }))).toEqual([]);
    expect(insightCards(dataset({ cards: [{ kind: "regression" }, null] }))).toEqual([]);
    expect(insightCards({ ...dataset({ cards: [CHANGE] }), status: "proposed" })).toEqual([]);
  });

  it("drops a card without a table and skips rows that are not rows", () => {
    const noTable = { ...OUTLIERS, table: undefined };
    const badRows = { ...OUTLIERS, table: { ...OUTLIERS.table, rows: [null, ["2026-02-21", 9000, 12, "high"]] } };
    expect(insightCards(dataset({ cards: [noTable] }))).toEqual([]);
    const [card] = insightCards(dataset({ cards: [badRows] }));
    expect(cardQuestion(card, en)).toBe("What was different on 2026-02-21?");
    expect(cardDetail(card, en)).toContain("2026-02-21");
  });

  it("reuses the analysis headline", () => {
    const [card] = insightCards(dataset({ cards: [CHANGE] }));
    expect(analysisHeadline(card, vi)).toContain("doanh thu, 2026-10");
  });
});

describe("cardQuestion and cardDetail", () => {
  it("asks a follow-up for each kind in both languages", () => {
    const [change, outliers] = insightCards(dataset({ cards: [CHANGE, OUTLIERS] }));
    expect(cardQuestion(change, en)).toBe("Why did doanh thu change in 2026-10?");
    expect(cardQuestion(change, vi)).toBe("Vì sao doanh thu thay đổi trong 2026-10?");
    expect(cardQuestion(outliers, vi)).toBe("Ngày 2026-02-21 có gì khác thường?");
    expect(cardDetail(change, vi)).toContain("Q1");
    expect(cardDetail(outliers, en)).toContain("2026-02-21");
  });

  it("keeps a label with markup as plain text", () => {
    const [card] = insightCards(dataset({ cards: [{ ...CHANGE, arguments: { ...CHANGE.arguments, y: "<b>x</b>" } }] }));
    expect(cardQuestion(card, en)).toContain("<b>x</b>");
  });
});
