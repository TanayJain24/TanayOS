"use client";

// "Weather": the whole system in one glance — runs in flight, projects that need you, Claude 5h usage —
// folded into a sky condition. Shown at the top of /projects and as a popover from the top bar.

import Link from "next/link";
import { motion } from "framer-motion";
import { Activity, BellDot, Cloud, CloudLightning, CloudSun, Sun, type LucideIcon } from "lucide-react";
import { useStore, isAgentActive } from "@/lib/store";
import { ATTENTION } from "@/lib/attention";
import { useEffects } from "@/lib/effects";
import { useRailItems } from "@/components/shell/project-rail";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { Gauge, gaugeColor } from "./usage-gauge";

type Sky = "clear" | "fair" | "overcast" | "storm";

const SKY: Record<Sky, { icon: LucideIcon; title: string; color: string }> = {
  clear: { icon: Sun, title: "Clear skies", color: "#fde68a" },
  fair: { icon: CloudSun, title: "Mostly clear", color: "#c7d2fe" },
  overcast: { icon: Cloud, title: "Overcast", color: "#cbd5e1" },
  storm: { icon: CloudLightning, title: "Stormy", color: "#fb923c" },
};

export interface Weather {
  sky: Sky;
  runs: number;
  needs: number;
  failing: number;
  usage: number | null;
  attention: { id: string; name: string; color: string; kind: keyof typeof ATTENTION; message: string }[];
  summary: string;
}

export function useWeather(): Weather {
  const running = useStore((s) => s.agents.filter(isAgentActive).length);
  const usage = useStore((s) => s.usage);
  const items = useRailItems();
  const w5 = usage?.windows.find((w) => w.window === "5h");
  const pct = w5 ? Math.round(w5.percent) : null;
  const attention = items
    .filter((x) => x.attention.length)
    .map((x) => ({ id: x.project.id, name: x.project.name, color: x.color, kind: x.attention[0].kind, message: x.attention[0].message }));
  const needs = attention.length;
  const failing = items.filter((x) => x.failing || x.attention.some((a) => a.kind === "agent_failed" || a.kind === "checks_failed")).length;
  const u = pct ?? 0;
  const sky: Sky = failing > 0 || u >= 90 ? "storm" : needs >= 2 || u >= 80 ? "overcast" : needs >= 1 || u >= 60 ? "fair" : "clear";
  const parts = [
    running ? `${running} run${running === 1 ? "" : "s"} in flight` : "nothing running",
    needs ? `${needs} project${needs === 1 ? "" : "s"} need${needs === 1 ? "s" : ""} you` : "nothing waiting on you",
    pct === null ? null : `Claude at ${pct}% of 5h`,
  ].filter(Boolean);
  return { sky, runs: running, needs, failing, usage: pct, attention, summary: parts.join(" · ") };
}

function SkyIcon({ sky, size = 22 }: { sky: Sky; size?: number }) {
  const { full, on } = useEffects();
  const { icon: Icon, color } = SKY[sky];
  return (
    <span className="relative inline-flex shrink-0 items-center justify-center" style={{ width: size + 14, height: size + 14 }}>
      {on && (
        <span
          className={full ? "animate-soft-pulse absolute inset-0 rounded-full" : "absolute inset-0 rounded-full opacity-50"}
          style={{ background: `radial-gradient(circle, ${color}40 0%, transparent 68%)` }}
        />
      )}
      <motion.span
        className="relative inline-flex"
        animate={full ? (sky === "clear" ? { rotate: 360 } : { x: [0, 1.5, 0] }) : undefined}
        transition={full ? (sky === "clear" ? { duration: 60, ease: "linear", repeat: Infinity } : { duration: 5, ease: "easeInOut", repeat: Infinity }) : undefined}
      >
        <Icon style={{ width: size, height: size, color }} strokeWidth={1.5} />
      </motion.span>
    </span>
  );
}

function Stat({ icon, value, label, color }: { icon: React.ReactNode; value: React.ReactNode; label: string; color?: string }) {
  return (
    <div className="flex min-w-0 items-center gap-2">
      <span className="shrink-0 text-white/35">{icon}</span>
      <span className="font-mono text-[13px] text-white/90 tabular-nums" style={color ? { color } : undefined}>
        {value}
      </span>
      <span className="truncate text-[11.5px] text-white/40">{label}</span>
    </div>
  );
}

export function WeatherCard({ variant = "page" }: { variant?: "page" | "popover" }) {
  const w = useWeather();
  const { on } = useEffects();
  const meta = SKY[w.sky];
  const page = variant === "page";
  return (
    <motion.section
      initial={on && page ? { opacity: 0, y: -6 } : false}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.45, ease: "easeOut" }}
      className={
        page
          ? "relative overflow-hidden rounded-2xl border border-white/[0.07] bg-gradient-to-br from-white/[0.035] to-white/[0.01] px-4 py-3 backdrop-blur-sm"
          : "w-[300px]"
      }
      aria-label="System weather"
    >
      {page && (
        <span
          aria-hidden
          className="pointer-events-none absolute -top-16 -left-10 size-48 rounded-full opacity-60 blur-2xl"
          style={{ background: `radial-gradient(circle, ${meta.color}1f 0%, transparent 70%)` }}
        />
      )}
      <div className={page ? "relative flex flex-wrap items-center gap-x-6 gap-y-2.5" : "relative flex flex-col gap-3"}>
        <div className="flex min-w-0 items-center gap-2.5">
          <SkyIcon sky={w.sky} size={page ? 22 : 20} />
          <div className="min-w-0">
            <div className="text-[14px] leading-tight text-white/90">{meta.title}</div>
            <div className={`font-mono text-[10.5px] text-white/40 ${page ? "truncate" : "leading-snug"}`}>{w.summary}</div>
          </div>
        </div>
        <div className={page ? "flex flex-wrap items-center gap-x-5 gap-y-1.5 sm:ml-auto" : "grid grid-cols-1 gap-1.5 border-t border-white/[0.06] pt-3"}>
          <Stat icon={<Activity className="size-3.5" />} value={w.runs} label={w.runs === 1 ? "run" : "runs"} color={w.runs ? "#86efac" : undefined} />
          <Stat
            icon={<BellDot className="size-3.5" />}
            value={w.needs}
            label={w.needs === 1 ? "needs you" : "need you"}
            color={w.needs ? "#facc15" : undefined}
          />
          <Stat icon={<Gauge pct={w.usage} size={18} />} value={w.usage === null ? "—" : `${w.usage}%`} label="Claude 5h" color={gaugeColor(w.usage)} />
        </div>
      </div>
      {w.attention.length > 0 && (
        <div className={page ? "relative mt-2.5 flex flex-wrap gap-1.5" : "relative mt-3 flex flex-col gap-1"}>
          {w.attention.slice(0, page ? 5 : 4).map((a) => {
            const meta = ATTENTION[a.kind];
            return (
              <Link
                key={a.id}
                href={`/projects/${a.id}`}
                title={a.message}
                className="group flex min-w-0 items-center gap-1.5 rounded-full border border-white/[0.07] bg-white/[0.02] px-2 py-0.5 text-[11px] text-white/70 transition-colors hover:border-white/15 hover:text-white"
              >
                <span className="size-1.5 shrink-0 rounded-full" style={{ background: a.color }} />
                <span className="truncate">{a.name}</span>
                <span className="shrink-0 font-mono text-[10px]" style={{ color: meta.color }}>
                  {meta.short.toLowerCase()}
                </span>
              </Link>
            );
          })}
        </div>
      )}
    </motion.section>
  );
}

/** Top-bar button: the current sky icon; opens the weather card. */
export function WeatherButton() {
  const w = useWeather();
  const { icon: Icon, color } = SKY[w.sky];
  return (
    <Popover>
      <PopoverTrigger
        aria-label={`System weather: ${SKY[w.sky].title}. ${w.summary}`}
        className="relative flex size-8 shrink-0 items-center justify-center rounded-lg text-white/60 transition-colors hover:bg-white/[0.06] hover:text-white data-[popup-open]:bg-white/[0.06]"
      >
        <Icon className="size-4" style={{ color }} strokeWidth={1.6} />
        {w.needs > 0 && <span className="absolute top-1.5 right-1.5 size-1.5 rounded-full bg-[#facc15] shadow-[0_0_6px_#facc15]" />}
      </PopoverTrigger>
      <PopoverContent align="end" className="p-3.5">
        <WeatherCard variant="popover" />
      </PopoverContent>
    </Popover>
  );
}
