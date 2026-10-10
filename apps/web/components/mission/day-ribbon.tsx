"use client";

// Day timeline ribbon: a thin strip hanging under the top bar showing today (local time, 00:00 → 24:00).
// Agent runs are colored bars, pushes / promotes / commits are dots, Claude usage is a faint gradient
// behind them. Hover for details, click a bar for its agent. It overlays the page (absolute) so it never
// shifts layout, and can be collapsed (remembered per browser).

import { useMemo, useRef, useState, useSyncExternalStore } from "react";
import { useRouter } from "next/navigation";
import { AnimatePresence, motion } from "framer-motion";
import { ChevronDown, ChevronUp } from "lucide-react";
import { useStore } from "@/lib/store";
import { useNow } from "@/lib/use-now";
import { useEffects } from "@/lib/effects";
import { AGENT_STATUS_COLOR } from "@/lib/format";
import type { Agent, Project, ShipState, TanayEvent } from "@/lib/types";

const DAY = 86_400_000;
const KEY = "tanayos.ribbon.collapsed";
const listeners = new Set<() => void>();
function readCollapsed() {
  try {
    return localStorage.getItem(KEY) === "1";
  } catch {
    return false;
  }
}
function writeCollapsed(v: boolean) {
  try {
    localStorage.setItem(KEY, v ? "1" : "0");
  } catch {
    /* storage unavailable */
  }
  listeners.forEach((l) => l());
}
function useCollapsed() {
  return useSyncExternalStore(
    (cb) => {
      listeners.add(cb);
      return () => listeners.delete(cb);
    },
    readCollapsed,
    () => false,
  );
}

interface Bar {
  kind: "run";
  id: string;
  agent: Agent;
  start: number;
  end: number;
  running: boolean;
  lane: number;
  color: string;
  project: string;
}
interface Mark {
  kind: "commit" | "push" | "promote";
  id: string;
  t: number;
  color: string;
  project: string;
  projectId: string | null;
  text: string;
}
type Item = Bar | Mark;

const LANES = 3;
const MARK_STYLE: Record<Mark["kind"], { label: string; ring: string }> = {
  commit: { label: "Commit", ring: "#e4e4e7" },
  push: { label: "Pushed to staging", ring: "#7c9cff" },
  promote: { label: "Promoted to production", ring: "#4ade80" },
};

const ms = (iso: string | null | undefined) => (iso ? Date.parse(iso) : NaN);
const clock = (t: number) => new Date(t).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
function dur(a: number, b: number) {
  const m = Math.max(1, Math.round((b - a) / 60000));
  return m < 60 ? `${m}m` : `${Math.floor(m / 60)}h ${m % 60}m`;
}

function buildBars(agents: Agent[], projects: Project[], start: number, now: number): Bar[] {
  const byId = new Map(projects.map((p) => [p.id, p]));
  const runs = agents
    .map((a) => {
      const s = ms(a.started_at);
      const running = !a.finished_at && ["STARTING", "RUNNING", "WAITING"].includes(a.status);
      const e = running ? now : ms(a.finished_at) || s;
      return { a, s, e, running };
    })
    .filter((r) => Number.isFinite(r.s) && r.e >= start && r.s <= start + DAY)
    .sort((x, y) => x.s - y.s);
  const laneEnd: number[] = [];
  return runs.map(({ a, s, e, running }) => {
    let lane = laneEnd.findIndex((end) => end + 4 * 60_000 < s);
    if (lane === -1) lane = laneEnd.length < LANES ? laneEnd.length : laneEnd.indexOf(Math.min(...laneEnd));
    laneEnd[lane] = Math.max(laneEnd[lane] ?? 0, e);
    const p = a.project_id ? byId.get(a.project_id) : undefined;
    return {
      kind: "run" as const,
      id: a.id,
      agent: a,
      start: Math.max(s, start),
      end: Math.max(e, s + 60_000),
      running,
      lane,
      color: p?.color ?? "#7c9cff",
      project: p?.name ?? a.project_id ?? "agent",
    };
  });
}

function buildMarks(events: TanayEvent[], ships: Record<string, ShipState>, projects: Project[], start: number): Mark[] {
  const byId = new Map(projects.map((p) => [p.id, p]));
  const out: Mark[] = [];
  const seen = new Set<string>();
  const add = (kind: Mark["kind"], t: number, projectId: string | null, text: string, id: string) => {
    if (!Number.isFinite(t) || t < start || t > start + DAY) return;
    const key = `${kind}:${projectId}:${Math.round(t / 60_000)}`;
    if (seen.has(key)) return;
    seen.add(key);
    const p = projectId ? byId.get(projectId) : undefined;
    out.push({ kind, id, t, projectId, color: p?.color ?? "#c9c9d6", project: p?.name ?? projectId ?? "—", text });
  };
  for (const e of events) {
    const t = ms(e.ts);
    if (e.type === "git.commit") add("commit", t, e.project_id, String(e.data?.message ?? "commit"), e.id);
    else if (e.type === "ship.updated") {
      const stage = (e.data as Partial<ShipState>)?.stage;
      const pid = (e.data as Partial<ShipState>)?.project_id ?? e.project_id;
      if (stage === "pushed") add("push", t, pid, "Pushed to staging", e.id);
      else if (stage === "promoted") add("promote", t, pid, "Promoted to production", e.id);
    }
  }
  for (const s of Object.values(ships)) {
    for (const step of s.steps) {
      if (step.status !== "ok" || !step.finished_at) continue;
      if (step.name === "push") add("push", ms(step.finished_at), s.project_id, step.detail || "Pushed to staging", `${s.project_id}:push`);
      if (step.name === "promote") add("promote", ms(step.finished_at), s.project_id, step.detail || "Promoted to production", `${s.project_id}:promote`);
    }
  }
  return out.sort((a, b) => a.t - b.t);
}

/** Faint usage gradient: 5h % samples from usage events + the live snapshot, ramped from the window start. */
function usageGradient(events: TanayEvent[], usage: ReturnType<typeof useStore.getState>["usage"], start: number, now: number): string | null {
  const pts: { t: number; p: number }[] = [];
  for (const e of events) {
    const t = ms(e.ts);
    if (t < start || t > now) continue;
    const d = e.data as Record<string, unknown>;
    if (e.type === "usage.warning" && d?.window === "5h" && typeof d.percent === "number") pts.push({ t, p: d.percent });
    if (e.type === "usage.claude" && Array.isArray(d?.windows)) {
      const w = (d.windows as { window?: string; percent?: number }[]).find((x) => x.window === "5h");
      if (typeof w?.percent === "number") pts.push({ t, p: w.percent });
    }
  }
  const w5 = usage?.windows.find((w) => w.window === "5h");
  if (w5) {
    pts.push({ t: now, p: w5.percent });
    const ws = ms(w5.resets_at) - 5 * 3_600_000;
    if (Number.isFinite(ws) && ws > start && ws < now) pts.push({ t: ws, p: 0 });
  }
  if (!pts.length) return null;
  pts.sort((a, b) => a.t - b.t);
  const pos = (t: number) => `${(((t - start) / DAY) * 100).toFixed(2)}%`;
  const col = (p: number) => {
    const a = Math.min(0.32, (p / 100) * 0.32);
    return `rgb(167 139 250 / ${a.toFixed(3)})`;
  };
  const stops = [`transparent ${pos(Math.max(start, pts[0].t - 30 * 60_000))}`, ...pts.map((x) => `${col(x.p)} ${pos(x.t)}`), `transparent ${pos(now + 1)}`];
  return `linear-gradient(90deg, ${stops.join(", ")})`;
}

export function DayRibbon() {
  const now = useNow();
  const collapsed = useCollapsed();
  const agents = useStore((s) => s.agents);
  const events = useStore((s) => s.events);
  const ships = useStore((s) => s.ships);
  const projects = useStore((s) => s.projects);
  const usage = useStore((s) => s.usage);
  const { on, full } = useEffects();
  const router = useRouter();
  const ref = useRef<HTMLDivElement>(null);
  const [hover, setHover] = useState<{ item: Item; x: number } | null>(null);

  // re-derive at most once a minute (now ticks every second)
  const minute = Math.floor(now / 60_000);
  const start = useMemo(() => {
    const d = new Date(minute * 60_000);
    d.setHours(0, 0, 0, 0);
    return d.getTime();
  }, [minute]);
  const tNow = minute * 60_000;
  const bars = useMemo(() => (minute ? buildBars(agents, projects, start, tNow) : []), [agents, projects, start, tNow, minute]);
  const marks = useMemo(() => (minute ? buildMarks(events, ships, projects, start) : []), [events, ships, projects, start, minute]);
  const grad = useMemo(() => (minute ? usageGradient(events, usage, start, tNow) : null), [events, usage, start, tNow, minute]);

  if (!now) return null;
  const lanes = Math.max(2, ...bars.map((b) => b.lane + 1));
  const pct = (t: number) => ((t - start) / DAY) * 100;
  const nowPct = pct(now);

  const pick = (clientX: number) => {
    const el = ref.current;
    if (!el) return;
    const r = el.getBoundingClientRect();
    const x = clientX - r.left;
    const t = start + (x / r.width) * DAY;
    const pxPerMs = r.width / DAY;
    let best: Item | null = null;
    let bestD = 7; // px
    for (const m of marks) {
      const d = Math.abs(m.t - t) * pxPerMs;
      if (d < bestD) {
        best = m;
        bestD = d;
      }
    }
    if (!best) {
      bestD = 6;
      for (const b of bars) {
        const d = t >= b.start && t <= b.end ? 0 : Math.min(Math.abs(t - b.start), Math.abs(t - b.end)) * pxPerMs;
        if (d < bestD || (d === 0 && best && best.kind === "run" && b.end - b.start < best.end - best.start)) {
          best = b;
          bestD = d;
        }
      }
    }
    setHover(best ? { item: best, x: Math.max(110, Math.min(r.width - 110, x)) } : null);
  };

  const open = () => {
    if (!hover) return;
    const it = hover.item;
    if (it.kind === "run") router.push(`/agents/${it.id}`);
    else if (it.projectId) router.push(`/projects/${it.projectId}`);
  };

  const toggle = (
    <button
      type="button"
      onClick={() => {
        writeCollapsed(!collapsed);
        setHover(null);
      }}
      aria-label={collapsed ? "Show today's timeline" : "Hide today's timeline"}
      aria-expanded={!collapsed}
      className="pointer-events-auto absolute top-0 right-1 flex h-3.5 w-6 items-center justify-center rounded-b-md border border-t-0 border-white/[0.06] bg-[#07080b]/80 text-white/30 backdrop-blur transition-colors hover:text-white/80"
    >
      {collapsed ? <ChevronDown className="size-3" /> : <ChevronUp className="size-3" />}
    </button>
  );

  if (collapsed) {
    return (
      <div data-timeline className="pointer-events-none absolute inset-x-0 top-full h-0" aria-hidden={false}>
        <div className="absolute inset-x-0 top-0 h-px bg-white/[0.03]">
          <div className="h-full bg-gradient-to-r from-transparent to-white/20" style={{ width: `${nowPct}%` }} />
        </div>
        {toggle}
      </div>
    );
  }

  const hours = [3, 6, 9, 12, 15, 18, 21];
  return (
    <div data-timeline className="pointer-events-none absolute inset-x-0 top-full" style={{ height: 0 }}>
      <div
        ref={ref}
        role="img"
        aria-label={`Today: ${bars.length} agent run${bars.length === 1 ? "" : "s"}, ${marks.length} commit${marks.length === 1 ? "" : "s"} and push${marks.length === 1 ? "" : "es"}`}
        onMouseMove={(e) => pick(e.clientX)}
        onMouseLeave={() => setHover(null)}
        onClick={open}
        className={`group/ribbon pointer-events-auto relative mr-8 h-3 overflow-hidden border-b border-white/[0.04] bg-[#07080b]/55 backdrop-blur-md hover:h-7 ${
          on ? "transition-[height] duration-200 ease-out" : ""
        } ${hover && (hover.item.kind === "run" || hover.item.projectId) ? "cursor-pointer" : ""}`}
      >
        {grad && <div className="absolute inset-0" style={{ background: grad }} />}
        {/* the rest of the day, dimmer */}
        <div className="absolute inset-y-0 right-0 bg-black/25" style={{ left: `${nowPct}%` }} />
        {/* hour ticks + labels (labels only when expanded) */}
        {hours.map((h) => (
          <div key={h} className="absolute inset-y-0" style={{ left: `${(h / 24) * 100}%` }}>
            <div className={`absolute top-0 w-px ${h % 6 === 0 ? "h-full bg-white/[0.07]" : "h-1/3 bg-white/[0.05]"}`} />
            <div className="absolute bottom-0.5 left-1 font-mono text-[8.5px] leading-none text-white/0 transition-colors group-hover/ribbon:text-white/30">
              {h === 12 ? "noon" : h < 12 ? `${h}a` : `${h - 12}p`}
            </div>
          </div>
        ))}
        {/* runs */}
        <div className={`absolute inset-x-0 top-[2px] bottom-[2px] group-hover/ribbon:bottom-[11px] ${on ? "transition-[bottom] duration-200" : ""}`}>
          {bars.map((b) => {
            const hot = hover?.item.kind === "run" && hover.item.id === b.id;
            const failed = b.agent.status === "FAILED";
            return (
              <div
                key={b.id}
                className="absolute rounded-full"
                style={{
                  left: `${pct(b.start)}%`,
                  width: `max(3px, ${pct(b.end) - pct(b.start)}%)`,
                  top: `${(b.lane / lanes) * 100 + 4}%`,
                  height: `${100 / lanes - 8}%`,
                  background: failed ? `linear-gradient(90deg, ${b.color}, #f87171)` : b.color,
                  opacity: hot ? 1 : b.running ? 0.95 : 0.6,
                  boxShadow: hot || (b.running && on) ? `0 0 8px ${b.color}` : undefined,
                }}
              >
                {b.running && full && (
                  <span className="animate-soft-pulse absolute top-1/2 -right-1 size-2 -translate-y-1/2 rounded-full" style={{ background: b.color }} />
                )}
              </div>
            );
          })}
        </div>
        {/* commits / pushes / promotes */}
        {marks.map((m) => {
          const hot = hover?.item.kind !== "run" && hover?.item.id === m.id;
          const big = m.kind !== "commit";
          return (
            <span
              key={m.id}
              className={`absolute top-[6px] -translate-x-1/2 -translate-y-1/2 rounded-full group-hover/ribbon:top-[8px] ${on ? "transition-[top] duration-200" : ""}`}
              style={{
                left: `${pct(m.t)}%`,
                width: big ? 6 : 4,
                height: big ? 6 : 4,
                background: big ? MARK_STYLE[m.kind].ring : m.color,
                border: big ? `1.5px solid ${m.color}` : "1px solid #07080b",
                boxShadow: hot || big ? `0 0 ${hot ? 10 : 5}px ${big ? MARK_STYLE[m.kind].ring : m.color}` : undefined,
                scale: hot ? 1.5 : 1,
              }}
            />
          );
        })}
        {/* now */}
        <div className="absolute inset-y-0 w-px bg-white/60 shadow-[0_0_6px_white]" style={{ left: `${nowPct}%` }} />
      </div>
      {toggle}

      <AnimatePresence>
        {hover && (
          <motion.div
            key={hover.item.id}
            initial={on ? { opacity: 0, y: -3 } : false}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0 }}
            transition={{ duration: 0.12 }}
            className="pointer-events-none absolute top-8 z-50 w-56 -translate-x-1/2 rounded-lg border border-white/10 bg-[#0f1117]/95 px-2.5 py-2 shadow-2xl backdrop-blur"
            style={{ left: hover.x }}
          >
            <RibbonTip item={hover.item} now={now} />
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  );
}

function RibbonTip({ item, now }: { item: Item; now: number }) {
  if (item.kind === "run") {
    const a = item.agent;
    return (
      <>
        <div className="flex items-center gap-1.5 text-[12px] text-white/90">
          <span className="size-1.5 shrink-0 rounded-full" style={{ background: item.color }} />
          <span className="truncate">{item.project}</span>
          <span className="ml-auto shrink-0 font-mono text-[9.5px]" style={{ color: AGENT_STATUS_COLOR[a.status] }}>
            {a.status.toLowerCase()}
          </span>
        </div>
        {a.task && <div className="mt-1 line-clamp-2 text-[11px] leading-snug text-white/50">{a.task}</div>}
        <div className="mt-1.5 font-mono text-[10px] text-white/40">
          {clock(item.start)} → {item.running ? "now" : clock(item.end)} · {dur(item.start, item.running ? now : item.end)}
        </div>
        <div className="mt-1 font-mono text-[9.5px] text-white/25">click to open agent</div>
      </>
    );
  }
  return (
    <>
      <div className="flex items-center gap-1.5 text-[12px] text-white/90">
        <span className="size-1.5 shrink-0 rounded-full" style={{ background: MARK_STYLE[item.kind].ring }} />
        <span>{MARK_STYLE[item.kind].label}</span>
        <span className="ml-auto shrink-0 font-mono text-[10px] text-white/40">{clock(item.t)}</span>
      </div>
      <div className="mt-1 flex items-center gap-1.5 text-[11px] text-white/55">
        <span className="size-1.5 shrink-0 rounded-full" style={{ background: item.color }} />
        <span className="shrink-0">{item.project}</span>
        {item.kind === "commit" && <span className="truncate text-white/40">· {item.text}</span>}
      </div>
    </>
  );
}
