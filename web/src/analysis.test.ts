import { describe, expect, it } from "vitest";
import type { QueryRecord, Run, RunResult } from "./api";
import {
  NOTE_CODES,
  analysisHeadline,
  changeSegments,
  drillFollowUp,
  evidenceAnalyses,
  noteText,
  pLabel,
  whyChangedFollowUp,
} from "./analysis";
import { en } from "./i18n/en";
import { vi } from "./i18n/vi";

const CHANGE: QueryRecord = {
  sql: "SELECT day, branch, SUM(amount) AS revenue FROM orders GROUP BY ALL",
  columns: ["dimension", "segment", "before", "after", "change", "share_percent", "status"],
  rows: [
    ["(total)", "(all)", 6000, 4650, -1350, 100, "both"],
    ["branch", "Q1", 3000, 1550, -1450, 107.4, "both"],
    ["branch", "Q3", 3000, 3100, 100, -7.4, "both"],
    ["category", "Đồ uống", 4000, 2500, -1500, 111.1, "both"],
    ["category", "(blank)", 2000, 2150, 150, -11.1, "both"],
  ],
  analysis: {
    kind: "explain_change",
    arguments: {
      x: "day",
      y: "revenue",
      dimensions: ["branch", "category"],
      before: { start: "2026-09-01", end: "2026-09-30" },
      after: { start: "2026-10-01", end: "2026-10-31" },
    },
    summary: {
      before: { start: "2026-09-01", end: "2026-09-30", total: 6000 },
      after: { start: "2026-10-01", end: "2026-10-31", total: 4650 },
      change: -1350,
      change_percent: -22.5,
      flat: false,
      dimensions: ["category", "branch"],
      top: { dimension: "category", segment: "Đồ uống", change: -1500, share_percent: 111.1 },
    },
    notes: [],
  },
};

const MONTHLY: QueryRecord = {
  sql: "SELECT date_trunc('month', day) AS month, SUM(amount) AS revenue FROM orders GROUP BY 1",
  columns: ["month", "revenue"],
  rows: [
    ["2026-08-01", 6200],
    ["2026-09-01", 6000],
    ["2026-10-01", 4650],
  ],
};

function run(queries: QueryRecord[], evidence: number[], extra: Partial<RunResult> = {}): Run {
  return {
    id: "r1",
    dataset_id: "d1",
    question: "Doanh thu theo tháng",
    as_of: "2026-11-26",
    conversation_id: "c1",
    status: "succeeded",
    attempts: 1,
    error: null,
    traces: [],
    result: {
      answer: { kind: "number", value: 4650 },
      stop_reason: "answered",
      steps: [],
      iterations: 2,
      error: null,
      question_for_user: null,
      queries,
      ...extra,
    },
    explanations: evidence.map((index) => ({ query_index: index }) as never),
  };
}

describe("evidenceAnalyses", () => {
  it("picks only evidence records with an analysis", () => {
    const found = evidenceAnalyses(run([MONTHLY, CHANGE, CHANGE], [1, 1]));

    expect(found.map((a) => a.index)).toEqual([1]);
    expect(found[0].info.kind).toBe("explain_change");
    expect(evidenceAnalyses(run([MONTHLY, CHANGE], [0]))).toEqual([]);
  });
});

describe("changeSegments", () => {
  it("groups by dimension in table order and skips the total", () => {
    const groups = changeSegments(CHANGE);

    expect(groups.map((g) => g.dimension)).toEqual(["branch", "category"]);
    expect(groups[0].segments.map((s) => s.segment)).toEqual(["Q1", "Q3"]);
    expect(groups[0].segments[0]).toMatchObject({ change: -1450, share: 107.4 });
  });
});

describe("whyChangedFollowUp", () => {
  it("needs a time series and no explain_change yet", () => {
    expect(whyChangedFollowUp(run([MONTHLY], [0]), en)).not.toBeNull();
    expect(whyChangedFollowUp(run([MONTHLY, CHANGE], [0, 1]), en)).toBeNull();
    const byBranch: QueryRecord = { sql: "SELECT 1", columns: ["branch", "revenue"], rows: [["Q1", 1], ["Q3", 2]] };
    expect(whyChangedFollowUp(run([byBranch], [0]), en)).toBeNull();
    const single: QueryRecord = { ...MONTHLY, rows: [["2026-10-01", 4650]] };
    expect(whyChangedFollowUp(run([single], [0]), en)).toBeNull();
  });

  it("names the last two periods and forces explain_change", () => {
    const followUp = whyChangedFollowUp(run([MONTHLY], [0]), vi);

    expect(followUp).toEqual({
      kind: "explain_change",
      question: "Vì sao revenue thay đổi từ 2026-09 sang 2026-10?",
    });
    expect(whyChangedFollowUp(run([MONTHLY], [0]), en)?.question).toBe(
      "Why did revenue change from 2026-09 to 2026-10?",
    );
  });

  it("reads a chart drawn with make_chart too", () => {
    const chart = {
      data: { values: [{ m: "2026-09-01", v: 1 }, { m: "2026-10-01", v: 2 }] },
      encoding: { x: { field: "m", type: "temporal" }, y: { field: "v", type: "quantitative" } },
    };
    const steps = [{ tool: "make_chart", ok: true, chart }];
    const total: QueryRecord = { sql: "SELECT 1", columns: ["t"], rows: [[3]] };

    expect(whyChangedFollowUp(run([total], [0], { steps }), en)?.question).toBe(
      "Why did v change from 2026-09 to 2026-10?",
    );
  });

  it("takes each period once, in order, from a series per branch or a newest-first query", () => {
    const byBranch: QueryRecord = {
      sql: "SELECT 1",
      columns: ["month", "branch", "revenue"],
      rows: [
        ["2026-10-01", "Q1", 3],
        ["2026-10-01", "Q3", 4],
        ["2026-09-01", "Q1", 5],
        ["2026-09-01", "Q3", 6],
      ],
    };
    expect(whyChangedFollowUp(run([byBranch], [0]), en)?.question).toBe(
      "Why did revenue change from 2026-09 to 2026-10?",
    );
  });

  it("is not offered for an unanswered run", () => {
    const unanswered = run([MONTHLY], [0], { answer: { kind: "unanswerable" } });
    expect(whyChangedFollowUp(unanswered, en)).toBeNull();
  });
});

describe("drillFollowUp", () => {
  it("needs a top segment and a second dimension", () => {
    const followUp = drillFollowUp(CHANGE.analysis!, vi);

    expect(followUp?.kind).toBe("explain_change");
    expect(followUp?.question).toContain("Đồ uống");
    expect(followUp?.question).toContain("branch");
    const oneDimension = {
      ...CHANGE.analysis!,
      summary: { ...CHANGE.analysis!.summary, dimensions: ["category"] },
    };
    expect(drillFollowUp(oneDimension, vi)).toBeNull();
    const flat = { ...CHANGE.analysis!, summary: { ...CHANGE.analysis!.summary, top: null } };
    expect(drillFollowUp(flat, en)).toBeNull();
  });
});

describe("analysisHeadline", () => {
  it("says the change in English and Vietnamese", () => {
    expect(analysisHeadline(CHANGE.analysis!, en)).toBe(
      "revenue, 2026-10: 4,650, down 1,350 (22.5%) from 2026-09.",
    );
    expect(analysisHeadline(CHANGE.analysis!, vi)).toBe(
      "revenue, 2026-10: 4.650, giảm 1.350 (22,5%) so với 2026-09.",
    );
  });

  it("describes the other kinds", () => {
    const trend = {
      kind: "trend" as const,
      arguments: { x: "month", y: "revenue" },
      summary: { direction: "increasing", slope_per_period: 120.5, grain: "month" },
      notes: [],
    };
    expect(analysisHeadline(trend, en)).toBe("revenue is rising, by about 120.5 a month.");
    expect(analysisHeadline({ ...trend, summary: { direction: "no clear trend", grain: "month" } }, vi)).toBe(
      "revenue không có xu hướng rõ ràng.",
    );
  });
});

describe("balance headline", () => {
  it("says what remains at the end of the day in both languages", () => {
    const balance = {
      kind: "balance" as const,
      arguments: { x: "moved_on", y: "amount", as_of: "2025-11-12" },
      summary: { total: 60000, open_items: 2, as_of: "2025-11-12" },
      notes: [],
    };
    expect(analysisHeadline(balance, en)).toBe("60,000 remains in 2 items at the end of 2025-11-12.");
    expect(analysisHeadline(balance, vi)).toBe("Còn 60.000 ở 2 mục, tính đến hết ngày 2025-11-12.");
  });
});

describe("statistical tests", () => {
  const compared = {
    kind: "compare_groups" as const,
    arguments: { x: "day_type", y: "amount" },
    summary: {
      groups: 2, highest: "weekend", lowest: "weekday", difference: 6000, difference_percent: 12,
      p_value: 0.0031, significant: true,
    } as Record<string, unknown>,
    notes: [],
  };
  const withSummary = (changes: Record<string, unknown>) => ({
    ...compared,
    summary: { ...compared.summary, ...changes },
  });

  it("says how much two groups differ before the p-value", () => {
    expect(analysisHeadline(compared, en)).toBe(
      "amount: weekend averages 12% more than weekday. This is unlikely to be chance (p = 0.0031).",
    );
    expect(analysisHeadline(compared, vi)).toBe(
      "amount: weekend trung bình cao hơn weekday 12%. Khó có khả năng là ngẫu nhiên (p = 0,0031).",
    );
  });

  it("shows a small difference as itself when there is no percent", () => {
    const small = withSummary({ difference: 0.0042, difference_percent: null });
    expect(analysisHeadline(small, en)).toContain("weekend averages 0.0042 more than weekday.");
    expect(analysisHeadline(small, vi)).toContain("cao hơn weekday 0,0042.");
  });

  it("names the ends of three or more groups", () => {
    const three = withSummary({ groups: 3, highest: "A", lowest: "B", p_value: 0, compares: "means" });
    expect(analysisHeadline(three, en)).toBe(
      "amount differs between 3 groups: the average is highest in A and lowest in B, a gap of 12%. This is unlikely to be chance (p < 0.0001).",
    );
    expect(analysisHeadline(three, vi)).toBe(
      "amount khác nhau giữa 3 nhóm: trung bình cao nhất ở A, thấp nhất ở B, chênh 12%. Khó có khả năng là ngẫu nhiên (p < 0,0001).",
    );
  });

  it("words a rank test by ranks and medians, never averages", () => {
    const ranks = withSummary({
      compares: "ranks", highest: "store", lowest: "shopee", highest_median: 65.5, lowest_median: 50.5,
      difference: undefined, difference_percent: undefined,
    });
    expect(analysisHeadline(ranks, en)).toBe(
      "amount tends to be higher in store than in shopee (medians 65.5 and 50.5). This is unlikely to be chance (p = 0.0031).",
    );
    expect(analysisHeadline(ranks, vi)).toBe(
      "amount ở store thường cao hơn ở shopee (trung vị 65,5 và 50,5). Khó có khả năng là ngẫu nhiên (p = 0,0031).",
    );
    const three = { ...ranks, summary: { ...ranks.summary, groups: 3 } };
    expect(analysisHeadline(three, en)).toContain("tends to be highest in store and lowest in shopee (medians 65.5 and 50.5).");
    expect(analysisHeadline(three, vi)).toContain("thường cao nhất ở store, thấp nhất ở shopee (trung vị 65,5 và 50,5).");
  });

  it("never says that groups are the same", () => {
    const chance = withSummary({ groups: 3, p_value: 0.41, significant: false });
    expect(analysisHeadline(chance, en)).toBe(
      "The data does not show a real difference in amount between 3 groups (p = 0.41).",
    );
    expect(analysisHeadline(chance, vi)).toBe(
      "Dữ liệu chưa cho thấy khác biệt thật về amount giữa 3 nhóm (p = 0,41).",
    );
  });

  it("describes the shape of a column", () => {
    const skewed = {
      kind: "distribution" as const,
      arguments: { x: "amount", y: "amount" },
      summary: { shape: "right-skewed", normal: false, rows: 10234 } as Record<string, unknown>,
      notes: [],
    };
    const normal = { ...skewed, summary: { shape: "symmetric", normal: true, rows: 24 } };
    expect(analysisHeadline(skewed, en)).toBe(
      "amount is right-skewed and not normally distributed (10,234 values).",
    );
    expect(analysisHeadline(skewed, vi)).toBe(
      "amount lệch phải và không theo phân phối chuẩn (10.234 giá trị).",
    );
    expect(analysisHeadline(normal, en)).toBe(
      "amount is symmetric, and the data does not rule out a normal distribution (24 values).",
    );
    expect(analysisHeadline(normal, vi)).toBe(
      "amount đối xứng, và dữ liệu không bác bỏ phân phối chuẩn (24 giá trị).",
    );
  });

  it("does not call a tiny significant difference 0%", () => {
    const tiny = withSummary({ difference: 21, difference_percent: 0.04 });
    expect(analysisHeadline(tiny, en)).toContain("weekend averages 21 more than weekday.");
  });

  it("names both tests and their p-values when they disagree", () => {
    const params = { test: "mann_whitney", p_value: 0, default_test: "welch", default_p_value: 0.2828 };
    const note = { code: "default_disagrees", params, text: "fallback" };
    expect(noteText(note, en)).toContain("(Mann-Whitney) and the default (Welch) disagree: p < 0.0001 against p = 0.2828.");
    expect(noteText(note, vi)).toContain("p < 0,0001 so với p = 0,2828.");
  });

  it("never shows a p-value of zero", () => {
    expect(pLabel(0, en)).toBe("p < 0.0001");
    expect(pLabel(0.0199, vi)).toBe("p = 0,0199");
  });

  it("explains the method of every kind in both languages", () => {
    for (const kind of ["compare_groups", "distribution"]) {
      expect(en.analysis.methods[kind]).toBeTruthy();
      expect(vi.analysis.methods[kind]).toBeTruthy();
    }
  });
});

describe("notes", () => {
  it("every note code has a translation in both languages", () => {
    for (const code of NOTE_CODES) {
      const note = { code, params: { period: "2026-11", data_start: "2026-01-15", data_end: "2026-11-26", count: 2, grain: "month", column: "revenue", start: "2026-01-01", end: "2026-11-26", rows: 3, items: 2, total: -20, as_of: "2025-11-12", test: "student", p_value: 0.03, default_test: "welch", default_p_value: 0.2828 }, text: "fallback" };
      expect(noteText(note, en)).not.toBe("fallback");
      expect(noteText(note, vi)).not.toBe("fallback");
    }
  });

  it("falls back to the text for an unknown code", () => {
    expect(noteText({ code: "new_code", params: {}, text: "as written" }, vi)).toBe("as written");
  });
});
