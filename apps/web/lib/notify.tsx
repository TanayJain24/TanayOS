"use client";

import { toast } from "sonner";
import { AlertTriangle, Flame, OctagonAlert } from "lucide-react";
import type { UsageLevel } from "./types";
import { LEVEL_STYLE } from "./format";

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
