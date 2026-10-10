"use client";

// The Claude 5h usage pill as a tiny fuel gauge: the needle swings to the 5h percent (spring overshoot on
// "full"), the arc fills behind it, and the color goes amber at 80% and red at 90%.

import Link from "next/link";
import { motion } from "framer-motion";
import { useStore } from "@/lib/store";
import { until } from "@/lib/format";
import { useNow } from "@/lib/use-now";
import { useEffects } from "@/lib/effects";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";

export function gaugeColor(pct: number | null): string {
  if (pct === null) return "#52525b";
  if (pct >= 90) return "#f87171";
  if (pct >= 80) return "#fbbf24";
  return "#86efac";
}

// geometry (viewBox 0 0 30 18): half circle centred at (15, 15.5), radius 11
const CX = 15;
const CY = 15.5;
const R = 11;
const ARC = `M ${CX - R} ${CY} A ${R} ${R} 0 0 1 ${CX + R} ${CY}`;

function tick(pct: number, inner: number, outer: number) {
  const a = Math.PI * (1 - pct / 100);
  return { x1: CX + inner * Math.cos(a), y1: CY - inner * Math.sin(a), x2: CX + outer * Math.cos(a), y2: CY - outer * Math.sin(a) };
}

export function Gauge({ pct, size = 30 }: { pct: number | null; size?: number }) {
  const { level } = useEffects();
  const v = Math.max(0, Math.min(100, pct ?? 0));
  const color = gaugeColor(pct);
  const angle = -90 + v * 1.8;
  const transition =
    level === "full"
      ? { type: "spring" as const, stiffness: 90, damping: 7, mass: 0.8 }
      : level === "subtle"
        ? { duration: 0.5, ease: "easeOut" as const }
        : { duration: 0 };
  return (
    <svg viewBox="0 0 30 18" width={size} height={(size * 18) / 30} aria-hidden className="shrink-0 overflow-visible">
      <path d={ARC} fill="none" stroke="white" strokeOpacity={0.1} strokeWidth={2.2} strokeLinecap="round" />
      <path
        d={ARC}
        fill="none"
        stroke={color}
        strokeWidth={2.2}
        strokeLinecap="round"
        pathLength={100}
        strokeDasharray={`${Math.max(0.01, v)} 100`}
        style={{ transition: level === "off" ? undefined : "stroke-dasharray 0.8s ease-out, stroke 0.6s", filter: level === "full" ? `drop-shadow(0 0 2px ${color}88)` : undefined }}
      />
      {/* redline marks at 80 and 90 */}
      {[80, 90].map((m) => (
        <line key={m} {...tick(m, R - 3.6, R - 2.2)} stroke={m === 90 ? "#f87171" : "#fbbf24"} strokeOpacity={0.7} strokeWidth={0.8} strokeLinecap="round" />
      ))}
      <g transform={`translate(${CX} ${CY})`}>
        {/* the invisible circle centres the group's box on the pivot, so it rotates about the hub */}
        <motion.g initial={{ rotate: level === "off" ? angle : -90 }} animate={{ rotate: angle }} transition={transition}>
          <circle r={R} fill="none" stroke="none" />
          <line x1={0} y1={1.6} x2={0} y2={-R + 2.4} stroke="white" strokeOpacity={0.92} strokeWidth={1.1} strokeLinecap="round" />
        </motion.g>
      </g>
      <circle cx={CX} cy={CY} r={1.7} fill="#07080b" stroke={color} strokeWidth={0.9} style={{ transition: "stroke 0.6s" }} />
    </svg>
  );
}

/** Top-bar replacement for the old UsagePill (same link + tooltip). */
export function UsageGauge() {
  const usage = useStore((s) => s.usage);
  const now = useNow();
  const w5 = usage?.windows.find((w) => w.window === "5h");
  const w7 = usage?.windows.find((w) => w.window === "7d");
  const pct = w5 ? Math.round(w5.percent) : null;
  const color = gaugeColor(pct);

  return (
    <Tooltip>
      <TooltipTrigger
        render={<Link href="/models" aria-label={pct === null ? "Claude usage" : `Claude 5h usage ${pct}%`} />}
        className="group relative flex items-center gap-1.5 rounded-full border py-0.5 pr-2.5 pl-1.5 font-mono text-[11px] transition-colors duration-500"
        style={{ borderColor: `${color}38`, background: `${color}0b` }}
      >
        <Gauge pct={pct} size={28} />
        <span className="hidden text-white/45 sm:inline">5h</span>
        <span className="tabular-nums transition-colors duration-500" style={{ color }}>
          {pct === null ? "—" : `${pct}%`}
        </span>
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
