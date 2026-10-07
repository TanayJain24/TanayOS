// Helpers for Agent.progress (TodoWrite plan + subagents derived from Claude's stream-json).
import type { Agent, AgentProgress, ReportItem, ReviewSummary, ReviewVerdict, ShipReport, ShipState } from "./types";

/** 0–100 from done/total; null while Claude hasn't written a todo list (→ indeterminate bar). */
export function progressPercent(p: AgentProgress | null | undefined): number | null {
  if (!p) return null;
  if (p.total > 0) return Math.max(0, Math.min(100, (p.done / p.total) * 100));
  return null;
}

/** True when there's anything worth drawing (a plan, subagents, or a current activity line). */
export function hasProgress(p: AgentProgress | null | undefined): p is AgentProgress {
  return !!p && (p.total > 0 || p.todos.length > 0 || p.subagents.length > 0 || !!p.current);
}

export function subagentCounts(p: AgentProgress | null | undefined) {
  const list = p?.subagents ?? [];
  return {
    total: list.length,
    running: list.filter((s) => s.status === "running").length,
    failed: list.filter((s) => s.status === "failed").length,
  };
}

/** "3/7 · Fixing countdown timer" (or just the current line when there's no plan). */
export function progressLine(p: AgentProgress | null | undefined): string {
  if (!p) return "";
  const cur = p.current ?? p.todos.find((t) => t.status === "in_progress")?.content ?? "";
  if (p.total > 0) return cur ? `${p.done}/${p.total} · ${cur}` : `${p.done}/${p.total}`;
  return cur;
}

/** Normalise a progress payload (agent.progress `data`, possibly wrapped as {progress}). */
export function asProgress(d: unknown): AgentProgress | null {
  if (!d || typeof d !== "object") return null;
  const raw = (d as { progress?: unknown }).progress && typeof (d as { progress?: unknown }).progress === "object" ? (d as { progress: object }).progress : d;
  const r = raw as Partial<AgentProgress>;
  if (!Array.isArray(r.todos) && !Array.isArray(r.subagents) && typeof r.total !== "number" && r.current === undefined) return null;
  const todos = Array.isArray(r.todos) ? r.todos : [];
  return {
    todos,
    done: typeof r.done === "number" ? r.done : todos.filter((t) => t.status === "completed").length,
    total: typeof r.total === "number" ? r.total : todos.length,
    percent: typeof r.percent === "number" ? r.percent : null,
    current: r.current ?? null,
    subagents: Array.isArray(r.subagents) ? r.subagents : [],
    tool_calls: typeof r.tool_calls === "number" ? r.tool_calls : 0,
  };
}

/** The most relevant running agent's progress for a project (most recently started). */
export function projectProgress(agents: Agent[], projectId: string): AgentProgress | null {
  const mine = agents
    .filter((a) => a.project_id === projectId && ["QUEUED", "STARTING", "RUNNING", "WAITING"].includes(a.status) && hasProgress(a.progress))
    .sort((a, b) => ((b.started_at ?? "") > (a.started_at ?? "") ? 1 : -1));
  return mine[0]?.progress ?? null;
}

/** An item's verdict; older servers only send `checked`. */
export const verdictOf = (item: ReportItem): ReviewVerdict => item.verdict ?? (item.checked ? "fixed" : "unchecked");

/** Verdict counts over report.fixed, computed from the items (always in sync with optimistic edits). */
export function reviewOf(r: ShipReport | null | undefined): ReviewSummary {
  const items = r?.fixed ?? [];
  const out: ReviewSummary = { total: items.length, fixed: 0, needs_work: 0, unchecked: 0 };
  for (const it of items) out[verdictOf(it)] += 1;
  return out;
}

/** The ship's review counts: derived from the report when there is one, else the server's summary. */
export const shipReview = (ship: ShipState | null | undefined): ReviewSummary =>
  ship?.report ? reviewOf(ship.report) : (ship?.review ?? { total: 0, fixed: 0, needs_work: 0, unchecked: 0 });

export function reportCounts(r: ShipReport | null | undefined) {
  const review = reviewOf(r);
  return {
    fixed: review.total,
    notFixed: r?.not_fixed.length ?? 0,
    verified: review.fixed,
    needsWork: review.needs_work,
    unchecked: review.unchecked,
  };
}

/** "3/5 verified · 1 needs work" */
export function reviewLine(c: { fixed: number; verified: number; needsWork: number }): string {
  return `${c.verified}/${c.fixed} verified${c.needsWork ? ` · ${c.needsWork} need${c.needsWork === 1 ? "s" : ""} work` : ""}`;
}
