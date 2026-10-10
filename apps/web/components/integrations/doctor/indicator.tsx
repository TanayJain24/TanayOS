"use client";

import Link from "next/link";
import { Stethoscope } from "lucide-react";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { STATUS_COLOR, type CheckStatus } from "./api";
import { fallbackHeadline, useDoctorStatus } from "./use-doctor-status";

/** Top-bar dot: green when all checks pass, amber on warnings / while answers fall back, red on a failing check.
 *  Links to /doctor; the tooltip says why. Renders nothing until the first status arrives. */
export function DoctorIndicator() {
  const { status, fallback } = useDoctorStatus();
  if (!status && !fallback) return null;
  const fails = status?.problems.filter((p) => p.status === "fail") ?? [];
  const warns = status?.problems.filter((p) => p.status === "warn") ?? [];
  const level: CheckStatus = fails.length ? "fail" : warns.length || fallback ? "warn" : "ok";
  const color = STATUS_COLOR[level];
  const label = level === "ok" ? "All systems OK" : level === "fail" ? `${fails.length} check${fails.length === 1 ? "" : "s"} failing` : fallback ? "Answers falling back" : `${warns.length} warning${warns.length === 1 ? "" : "s"}`;
  const listed = [...fails, ...warns].filter((p) => p.id !== "model_fallback").slice(0, 6);
  const more = fails.length + warns.length - listed.length - (warns.some((p) => p.id === "model_fallback") ? 1 : 0);

  return (
    <Tooltip>
      <TooltipTrigger
        render={
          <Link
            href="/doctor"
            aria-label={`Doctor: ${label}`}
            data-doctor-level={level}
            className="relative flex size-8 shrink-0 items-center justify-center rounded-lg text-white/45 transition-colors hover:bg-white/[0.06] hover:text-white"
          />
        }
      >
        <Stethoscope className="size-4" />
        <span
          className="absolute top-1.5 right-1.5 size-2 rounded-full"
          style={{ background: color, boxShadow: `0 0 6px ${color}` }}
        />
      </TooltipTrigger>
      <TooltipContent side="bottom" className="w-80 max-w-80 flex-col items-stretch gap-2 bg-[#12141b] p-3 text-white ring-1 ring-white/10">
        <div className="flex items-center gap-2 font-mono text-[11px]" style={{ color }}>
          <span className="size-1.5 rounded-full" style={{ background: color }} />
          {label}
        </div>
        {fallback && (
          <div className="rounded-md border border-[#facc15]/20 bg-[#facc15]/[0.05] px-2 py-1.5 text-[11.5px] leading-snug text-white/75">
            <div className="text-[#fde68a]">{fallbackHeadline(fallback)}</div>
            <div className="mt-0.5 font-mono text-[10px] text-white/45">{fallback.note}</div>
          </div>
        )}
        {listed.map((p) => (
          <div key={p.id} className="flex min-w-0 items-start gap-2 text-[11.5px]">
            <span className="mt-1.5 size-1.5 shrink-0 rounded-full" style={{ background: STATUS_COLOR[p.status] }} />
            <div className="min-w-0">
              <span className="text-white/85">{p.name}</span>
              <span className="text-white/45"> — {p.detail}</span>
            </div>
          </div>
        ))}
        {more > 0 && <div className="font-mono text-[10px] text-white/35">+{more} more</div>}
        <div className="font-mono text-[10px] text-white/30">Click for the full doctor report</div>
      </TooltipContent>
    </Tooltip>
  );
}
