import type { AnalysisInfo, Dataset } from "./api";
import type { Messages } from "./i18n/en";

/** Insight cards: what stands out in a dataset, computed by code when its build is installed
 * (docs/design/2026-12-01-insight-cards.md). The web only reads and words them. */

const CARD_KINDS = new Set(["explain_change", "trend", "outliers"]);

export interface InsightCard extends AnalysisInfo {
  sql: string;
  table: { columns: string[]; rows: unknown[][]; truncated?: boolean };
}

function isCard(value: unknown): value is InsightCard {
  if (typeof value !== "object" || value === null) return false;
  const card = value as Partial<InsightCard>;
  return (
    typeof card.kind === "string" &&
    CARD_KINDS.has(card.kind) &&
    typeof card.summary === "object" &&
    card.summary !== null &&
    typeof card.arguments === "object" &&
    card.arguments !== null &&
    typeof card.table === "object" &&
    card.table !== null &&
    Array.isArray(card.table.rows)
  );
}

/** The cards of a ready dataset; none for any other state or an unreadable summary. */
export function insightCards(dataset: Dataset): InsightCard[] {
  if (dataset.status !== "ready") return [];
  const insights = (dataset.summary as { insights?: { cards?: unknown } } | null)?.insights;
  const cards = insights?.cards;
  if (!Array.isArray(cards)) return [];
  return cards.filter(isCard).map((card) => ({ ...card, notes: Array.isArray(card.notes) ? card.notes : [] }));
}

function afterMonth(card: InsightCard): string {
  const after = card.summary.after as { start?: string } | undefined;
  return after?.start ? after.start.slice(0, 7) : "";
}

function days(card: InsightCard): string[] {
  return card.table.rows
    .filter((row): row is unknown[] => Array.isArray(row))
    .map((row) => String(row[0] ?? "").slice(0, 10))
    .filter(Boolean);
}

/** A question to ask next, put into the composer by the card's button. */
export function cardQuestion(card: InsightCard, m: Messages): string {
  const label = card.arguments.y ?? "";
  switch (card.kind) {
    case "explain_change":
      return m.insights.changeQuestion(label, afterMonth(card));
    case "trend":
      return m.insights.trendQuestion(label);
    case "outliers":
      return m.insights.dayQuestion(days(card)[0] ?? "");
    default:
      return "";
  }
}

/** One line under the headline: where a change happened, or which days stood out. */
export function cardDetail(card: InsightCard, m: Messages): string {
  if (card.kind === "explain_change") {
    const top = card.summary.top as { dimension?: string; segment?: string; share_percent?: number } | null;
    if (!top?.segment) return "";
    const share = typeof top.share_percent === "number" ? Math.round(top.share_percent) : null;
    return m.insights.changeDetail(String(top.dimension ?? ""), String(top.segment), share);
  }
  if (card.kind === "outliers") return m.insights.daysDetail(days(card).slice(0, 3).join(", "));
  return "";
}
