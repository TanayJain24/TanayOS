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
  const out: ReviewSummary = {
    total: items.length,
    fixed: 0,
    needs_work: 0,
    unchecked: 0,
  };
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

/* ------------------------------ activity (effects) ------------------------------ */

/** What Claude is doing right now, coarse-grained: drives the rail's breathing speed. */
export type ActivityKind = "think" | "edit" | "run" | "commit" | "idle";

const COMMIT_RE = /\bgit\s+commit\b|^\s*commit(?:ting)?\b/i;
const THINK_RE = /^\s*(read|reading|search|searching|grep|glob|thinking|explor|investigat|look|trac|reproduc|audit|check|understand|web|fetch)/i;
const EDIT_RE = /^\s*(edit|editing|writ|writing|fix|implement|add|build|refactor|creat|updat|multiedit)/i;

export function isCommitActivity(current: string | null | undefined): boolean {
  return !!current && COMMIT_RE.test(current);
}

export function activityKind(current: string | null | undefined): ActivityKind {
  if (!current) return "idle";
  if (isCommitActivity(current)) return "commit";
  if (THINK_RE.test(current) || current.endsWith("…")) return "think";
  if (EDIT_RE.test(current)) return "edit";
  return "run";
}

const FILE_RE = /(?:^|[\s("'`])((?:[\w.@-]+\/)*[\w@-][\w.@-]*\.[a-z][a-z0-9]{0,6})(?=$|[\s)"'`:,])/gi;

/** "Editing visualization/server.py" → "server.py" (the last file-looking token), else null. */
export function fileFromActivity(text: string | null | undefined): string | null {
  if (!text) return null;
  let last: string | null = null;
  for (const m of text.matchAll(FILE_RE)) {
    const path = m[1];
    if (/^\d+(\.\d+)+$/.test(path) || /^(e\.g|i\.e|etc)\./i.test(path)) continue;
    last = path;
  }
  return last ? (last.split("/").pop() ?? last) : null;
}

const ANSI_RE = new RegExp(String.fromCharCode(27) + "\\[[0-9;]*m", "g");
const TOOL_FILE_RE = /\b(Read|Edit|MultiEdit|Write|NotebookEdit)\(([^)\s]+)\)/g;

/** The file in the newest Read/Edit/Write(...) line of an agent's terminal output (scans the tail only). */
export function fileFromOutput(chunks: { chunk: string }[] | undefined): { file: string; editing: boolean } | null {
  if (!chunks?.length) return null;
  for (let i = chunks.length - 1, n = 0; i >= 0 && n < 40; i--, n++) {
    let hit: RegExpMatchArray | null = null;
    for (const m of chunks[i].chunk.replace(ANSI_RE, "").matchAll(TOOL_FILE_RE)) hit = m;
    if (hit)
      return {
        file: hit[2].split("/").pop() ?? hit[2],
        editing: hit[1] !== "Read",
      };
  }
  return null;
}
