"use client";

import Link from "next/link";
import { useStore } from "@/lib/store";
import { LEVEL_STYLE, until } from "@/lib/format";
import { useNow } from "@/lib/use-now";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";

export function UsagePill() {
  const usage = useStore((s) => s.usage);
  const now = useNow();
  const w5 = usage?.windows.find((w) => w.window === "5h");
  const w7 = usage?.windows.find((w) => w.window === "7d");
  const style = w5 ? LEVEL_STYLE[w5.level] : { color: "#52525b", label: "—" };
  const pct = w5 ? Math.round(w5.percent) : null;

  return (
    <Tooltip>
      <TooltipTrigger
        render={<Link href="/models" />}
        className="group relative flex items-center gap-2 overflow-hidden rounded-full border px-2.5 py-1 font-mono text-[11px] transition-colors"
        style={{ borderColor: `${style.color}40`, background: `${style.color}0d` }}
      >
        <span className="hidden text-white/50 sm:inline">Claude 5h</span>
        <span className="tabular-nums" style={{ color: style.color }}>
          {pct === null ? "—" : `${pct}%`}
        </span>
        <span
          className="absolute bottom-0 left-0 h-px"
          style={{ width: `${Math.min(100, pct ?? 0)}%`, background: style.color }}
        />
      </TooltipTrigger>
      <TooltipContent side="bottom" align="end" className="max-w-[260px] flex-col items-start gap-1 bg-[#12141b] text-white ring-1 ring-white/10">
        {w5 && (
          <div className="font-mono text-[11px]">
            5h: {w5.percent.toFixed(0)}% · resets in {until(w5.resets_at, now)}
          </div>
        )}
        {w7 && (
          <div className="font-mono text-[11px]">
            7d: {w7.percent.toFixed(0)}% · resets in {until(w7.resets_at, now)}
          </div>
        )}
        <div className="text-[11px] leading-snug text-white/55">
          Limits are self-calibrated estimates — Anthropic doesn&apos;t publish exact plan limits.
        </div>
      </TooltipContent>
    </Tooltip>
  );
}
