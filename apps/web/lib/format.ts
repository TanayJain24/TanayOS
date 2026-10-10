import type { AgentStatus, ProjectStatus, TaskStatus, UsageLevel } from "./types";

export function relTime(iso: string | null | undefined, now: number): string {
  if (!iso || !now) return "—";
  const diff = Math.max(0, now - new Date(iso).getTime());
  const s = Math.floor(diff / 1000);
  if (s < 10) return "just now";
  if (s < 60) return `${s}s ago`;
  const m = Math.floor(s / 60);
  if (m < 60) return `${m}m ago`;
  const h = Math.floor(m / 60);
  if (h < 24) return `${h}h ago`;
  return `${Math.floor(h / 24)}d ago`;
}

export function duration(fromIso: string | null | undefined, toMs: number): string {
  if (!fromIso || !toMs) return "—";
  const s = Math.max(0, Math.floor((toMs - new Date(fromIso).getTime()) / 1000));
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const sec = s % 60;
  if (h) return `${h}h ${m.toString().padStart(2, "0")}m`;
  if (m) return `${m}m ${sec.toString().padStart(2, "0")}s`;
  return `${sec}s`;
}

export function until(iso: string | null | undefined, now: number): string {
  if (!iso || !now) return "—";
  const s = Math.max(0, Math.floor((new Date(iso).getTime() - now) / 1000));
  const d = Math.floor(s / 86400);
  const h = Math.floor((s % 86400) / 3600);
  const m = Math.floor((s % 3600) / 60);
  if (d) return `${d}d ${h}h`;
  if (h) return `${h}h ${m}m`;
  return `${m}m`;
}

export function bytes(n: number | null | undefined): string {
  if (n == null) return "—";
  const units = ["B", "KB", "MB", "GB", "TB"];
  let i = 0;
  let v = n;
  while (v >= 1024 && i < units.length - 1) {
    v /= 1024;
    i++;
  }
  return `${v.toFixed(v >= 10 || i === 0 ? 0 : 1)} ${units[i]}`;
}

export function compact(n: number | null | undefined): string {
  if (n == null) return "—";
  return new Intl.NumberFormat("en", { notation: "compact", maximumFractionDigits: 1 }).format(n);
}

export const LEVEL_STYLE: Record<UsageLevel, { color: string; label: string }> = {
  ok: { color: "#4ade80", label: "OK" },
  warn: { color: "#facc15", label: "Warning" },
  high: { color: "#fb923c", label: "High" },
  critical: { color: "#f87171", label: "Critical" },
};

export function levelFor(percent: number): UsageLevel {
  // matches the backend alerts: 80% and 90% only
  if (percent >= 90) return "critical";
  if (percent >= 80) return "high";
  return "ok";
}

export const AGENT_STATUS_COLOR: Record<AgentStatus, string> = {
  QUEUED: "#a1a1aa",
  STARTING: "#93c5fd",
  RUNNING: "#4ade80",
  WAITING: "#facc15",
  COMPLETED: "#71717a",
  FAILED: "#f87171",
  STOPPED: "#a1a1aa",
};

export const PROJECT_STATUS_COLOR: Record<ProjectStatus, string> = {
  ACTIVE: "#4ade80",
  PAUSED: "#a1a1aa",
  BLOCKED: "#fb923c",
  COMPLETE: "#71717a",
  ARCHIVED: "#52525b",
};

export const TASK_STATUS_ORDER: TaskStatus[] = ["IN_PROGRESS", "BLOCKED", "WAITING", "TODO", "DONE", "FAILED"];

export const TASK_STATUS_COLOR: Record<TaskStatus, string> = {
  TODO: "#a1a1aa",
  IN_PROGRESS: "#4ade80",
  BLOCKED: "#fb923c",
  WAITING: "#facc15",
  DONE: "#71717a",
  FAILED: "#f87171",
};

export const humanize = (s: string) => s.replace(/_/g, " ").toLowerCase();
