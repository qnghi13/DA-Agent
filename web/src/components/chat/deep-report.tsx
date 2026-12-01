import { Check, ChevronDown, ChevronRight, Circle, Info, Loader2 } from "lucide-react";
import { type ReactNode, useEffect, useRef, useState } from "react";
import type { RunResult } from "@/api";
import { useT } from "@/i18n/context";
import { type DeepPart, type DeepRecord, type DeepTrail, partNote, partResult } from "@/deep";
import { activity } from "@/run";
import { StatusBadge } from "@/components/status-badge";
import { Button } from "@/components/ui/button";

function useElapsed(): number {
  const started = useRef(Date.now());
  const [now, setNow] = useState(Date.now());
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, []);
  return Math.max(0, Math.round((now - started.current) / 1000));
}

/** A deep run while it runs: the planned parts as a checklist, with the current part's activity. */
export function DeepProgress({ deep, queued }: { deep: DeepTrail; queued: boolean }) {
  const m = useT();
  const elapsed = useElapsed();
  const current = deep.parts.find((part) => part.status === "running");
  const headline = queued
    ? m.chat.waiting
    : deep.reporting
      ? m.deep.reporting
      : deep.parts.length === 0
        ? m.deep.planning
        : current
          ? activity(current.trail, m)
          : m.chat.working;
  return (
    <div className="flex flex-col gap-2" role="status" aria-live="polite">
      <div className="flex items-center gap-2 text-sm">
        <StatusBadge tone="info" busy>
          {queued ? m.chat.queued : m.deep.toggle}
        </StatusBadge>
        <span className="text-foreground font-medium">{headline}</span>
        <span className="text-muted-foreground tabular-nums">{elapsed} s</span>
      </div>
      {deep.parts.length > 0 && (
        <ol className="border-border ml-2 flex flex-col gap-1.5 border-l pl-4">
          {deep.parts.map((part, i) => (
            <li key={i} className="flex items-start gap-2 text-sm">
              {part.status === "done" ? (
                <Check className="text-success mt-0.5 size-3.5 shrink-0" aria-label={m.common.done} />
              ) : part.status === "running" ? (
                <Loader2 className="text-info mt-0.5 size-3.5 shrink-0 animate-spin" aria-hidden />
              ) : (
                <Circle className="text-muted-foreground mt-0.5 size-3.5 shrink-0" aria-hidden />
              )}
              <span className={part.status === "waiting" ? "text-muted-foreground" : "text-foreground"}>
                {part.question}
              </span>
            </li>
          ))}
        </ol>
      )}
    </div>
  );
}

function PartNote({ part }: { part: DeepPart }) {
  const m = useT();
  const note = partNote(part, m);
  if (!note) return null;
  return (
    <p className={note.muted ? "text-muted-foreground text-sm" : "text-[15px] leading-relaxed"}>{note.text}</p>
  );
}

/** A finished deep run: the summary, one card per part with its finding, and the caveat. A part
 * opens to its own answer, analysis cards, and charts, drawn by renderPart. */
export function DeepReport({
  record,
  result,
  renderPart,
}: {
  record: DeepRecord;
  result: RunResult;
  renderPart: (part: RunResult) => ReactNode;
}) {
  const m = useT();
  const [open, setOpen] = useState<number | null>(null);
  return (
    <div className="flex flex-col gap-3">
      {record.summary && <p className="text-[15px] leading-relaxed">{record.summary}</p>}
      {record.fallback && (
        <p className="text-muted-foreground flex items-start gap-2 text-sm">
          <Info className="mt-0.5 size-3.5 shrink-0" aria-hidden />
          {m.deep.fallback}
        </p>
      )}
      <ol className="flex flex-col gap-2">
        {record.parts.map((part, i) => {
          const shown = open === i;
          const runnable = part.stopReason !== "skipped";
          return (
            <li key={i} className="flex flex-col gap-2 rounded-xl border p-3">
              <div className="text-muted-foreground text-xs font-medium tracking-wide uppercase">
                {m.deep.part(i + 1)}
              </div>
              <p className="text-sm font-medium">{part.question}</p>
              <PartNote part={part} />
              {runnable && (
                <Button
                  variant="ghost"
                  size="sm"
                  className="self-start"
                  aria-expanded={shown}
                  onClick={() => setOpen(shown ? null : i)}
                >
                  {shown ? <ChevronDown /> : <ChevronRight />}
                  {shown ? m.deep.hidePart : m.deep.showPart}
                </Button>
              )}
              {shown && <div className="flex flex-col gap-3 border-t pt-3">{renderPart(partResult(result, part))}</div>}
            </li>
          );
        })}
      </ol>
      {record.caveat && <p className="text-muted-foreground text-sm">{record.caveat}</p>}
    </div>
  );
}
