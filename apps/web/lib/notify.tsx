"use client";

import Link from "next/link";
import { toast } from "sonner";
import { AlertTriangle, ArrowRight, Flame, OctagonAlert, Rocket } from "lucide-react";
import type { ShipConfig, ShipState, UsageLevel } from "./types";
import { LEVEL_STYLE } from "./format";
import { hostOf } from "./ship";

export function notifyUsageWarning(data: Record<string, unknown>) {
  const level = (data.level as UsageLevel) ?? "warn";
  const window = String(data.window ?? "5h");
  const percent = typeof data.percent === "number" ? Math.round(data.percent) : null;
  const message = String(data.message ?? `Claude ${window} usage at ${percent ?? "?"}%`);
  const style = LEVEL_STYLE[level] ?? LEVEL_STYLE.warn;
  const Icon = level === "critical" ? OctagonAlert : level === "high" ? Flame : AlertTriangle;

  toast.custom(
    () => (
      <div
        className="flex w-[356px] items-start gap-3 rounded-xl border bg-[#0d0f13]/95 p-3.5 shadow-2xl backdrop-blur"
        style={{ borderColor: `${style.color}55`, boxShadow: `0 0 0 1px ${style.color}22, 0 12px 40px -12px ${style.color}55` }}
      >
        <div className="mt-0.5 rounded-md p-1.5" style={{ background: `${style.color}1f`, color: style.color }}>
          <Icon className="size-4" />
        </div>
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-2">
            <span className="font-mono text-[10px] tracking-widest uppercase" style={{ color: style.color }}>
              {style.label} · {window}
            </span>
            {percent !== null && <span className="font-mono text-xs text-white/80">{percent}%</span>}
          </div>
          <p className="mt-1 text-sm text-white/85">{message}</p>
          <p className="mt-1 text-[11px] text-white/40">Self-calibrated estimate — not an official limit.</p>
        </div>
      </div>
    ),
    { duration: level === "critical" ? Infinity : level === "high" ? 12000 : 7000 },
  );
}

export function notifyError(title: string, err?: unknown) {
  toast.error(title, { description: err instanceof Error ? err.message : err ? String(err) : undefined });
}

/** Toast when a ship pipeline reaches a point where the user has to act. */
export function notifyShipStage(ship: ShipState, projectName: string, config?: ShipConfig) {
  let color: string;
  let title: string;
  let body: string;
  let Icon = Rocket;
  if (ship.stage === "ready_to_push") {
    // the persistent "Task done" card (components/shell/task-done.tsx) covers this one
    if (ship.ready_notice) return;
    color = "#4ade80";
    title = "Ready to push";
    const target = ship.current_branch ?? config?.branch ?? ship.branch ?? "remote";
    body = ship.local_url
      ? `${projectName} is running on ${hostOf(ship.local_url)}. Review, then push to ${target}.`
      : `${projectName} passed checks. Review the diff, then push to ${target}.`;
  } else if (ship.stage === "checks_failed") {
    color = "#fb923c";
    title = "Checks failed";
    const failed = ship.steps.filter((s) => s.status === "failed").map((s) => s.name);
    body = `${projectName}: ${failed.length ? failed.join(", ") : "a check"} failed. Nothing was pushed.`;
    Icon = AlertTriangle;
  } else return;

  toast.custom(
    (id) => (
      <div
        className="flex w-[356px] items-start gap-3 rounded-xl border bg-[#0d0f13]/95 p-3.5 shadow-2xl backdrop-blur"
        style={{ borderColor: `${color}55`, boxShadow: `0 0 0 1px ${color}22, 0 12px 40px -12px ${color}55` }}
      >
        <div className="mt-0.5 rounded-md p-1.5" style={{ background: `${color}1f`, color }}>
          <Icon className="size-4" />
        </div>
        <div className="min-w-0 flex-1">
          <span className="font-mono text-[10px] tracking-widest uppercase" style={{ color }}>
            {title} · {projectName}
          </span>
          <p className="mt-1 text-sm text-white/85">{body}</p>
          <Link
            href={`/projects/${ship.project_id}`}
            onClick={() => toast.dismiss(id)}
            className="mt-2 inline-flex items-center gap-1 text-[11px] text-white/60 hover:text-white"
          >
            Ship status <ArrowRight className="size-3" />
          </Link>
        </div>
      </div>
    ),
    { duration: ship.stage === "ready_to_push" ? 15000 : 10000 },
  );
}
