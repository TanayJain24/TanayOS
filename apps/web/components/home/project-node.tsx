"use client";

import { useState } from "react";
import Link from "next/link";
import { AnimatePresence, motion } from "framer-motion";
import { AlertTriangle, Clock, FileDiff, GitBranch, GitCommitHorizontal, Rocket } from "lucide-react";
import type { AgentProgress, Project, ShipStage } from "@/lib/types";
import { AgentProgressView } from "@/components/agents/agent-progress";
import { SHIP_ATTENTION, SHIP_STAGE } from "@/lib/ship";
import { PROJECT_STATUS_COLOR, relTime } from "@/lib/format";
import { useNow } from "@/lib/use-now";

export interface NodeState {
  agents: number;
  failing: boolean;
  active: boolean;
  ship?: ShipStage;
  /** "pushed" only needs attention when there's a promote step still to do */
  canPromote?: boolean;
  /** An agent run finished and the "Task done" notice hasn't been acknowledged yet. */
  done?: boolean;
  /** Progress of the project's running agent (TodoWrite plan / subagents), when known. */
  progress?: AgentProgress | null;
  /** 0–100, null = no plan yet (ring keeps spinning). */
  percent?: number | null;
}

export const monogram = (name: string) => {
  const words = name.split(/\s+/).filter(Boolean);
  return words.length > 1 ? (words[0][0] + words[1][0]).toUpperCase() : name.slice(0, 2);
};

export function ProjectNode({
  project: p,
  x,
  y,
  origin,
  size,
  state,
  index,
  above,
  labelAbove,
  narrow,
}: {
  project: Project;
  x: number;
  y: number;
  origin: { x: number; y: number };
  size: number;
  state: NodeState;
  index: number;
  above: boolean;
  labelAbove?: boolean;
  narrow?: boolean;
}) {
  const [hover, setHover] = useState(false);
  const color = p.color ?? "#c9c9d6";
  const ring = state.failing ? "#fb923c" : color;
  const dim = !state.active && !state.agents && !state.failing;

  return (
    <motion.div
      className="absolute"
      style={{ width: size, height: size, marginLeft: -size / 2, marginTop: -size / 2, zIndex: hover ? 30 : 10 }}
      initial={{ left: origin.x, top: origin.y, opacity: 0, scale: 0.4 }}
      animate={{ left: x, top: y, opacity: 1, scale: 1 }}
      transition={{ type: "spring", stiffness: 140, damping: 20, delay: 0.05 + index * 0.05 }}
      onHoverStart={() => setHover(true)}
      onHoverEnd={() => setHover(false)}
    >
      <Link href={`/projects/${p.id}`} className="group relative block h-full w-full rounded-full outline-none" aria-label={p.name}>
        {/* glow for active projects */}
        {(state.active || state.agents > 0) && !state.failing && (
          <span
            className="animate-soft-pulse absolute -inset-6 rounded-full"
            style={{ background: `radial-gradient(circle, ${color}33 0%, ${color}14 45%, transparent 70%)` }}
          />
        )}
        {state.failing && <span className="absolute -inset-5 rounded-full" style={{ background: "radial-gradient(circle, #fb923c2a 0%, transparent 70%)" }} />}

        {/* body */}
        <span
          className="absolute inset-0 rounded-full border bg-[#0b0d12] transition-all duration-300 group-hover:scale-[1.06] group-focus-visible:ring-2 group-focus-visible:ring-white/40"
          style={{
            borderColor: `${ring}${dim ? "33" : "66"}`,
            boxShadow: hover ? `0 0 0 4px ${ring}14, 0 0 30px -6px ${ring}88` : `inset 0 0 18px -6px ${ring}55`,
          }}
        />

        {/* progress ring: arc = percent of the agent's plan, with a faint orbiting glint */}
        {state.agents > 0 && state.percent != null && (
          <svg viewBox="0 0 100 100" className="absolute -inset-[7px] h-[calc(100%+14px)] w-[calc(100%+14px)]" aria-hidden>
            <circle cx="50" cy="50" r="47" fill="none" stroke={color} strokeOpacity="0.15" strokeWidth="1.5" />
            <circle
              cx="50"
              cy="50"
              r="47"
              fill="none"
              stroke={state.percent >= 100 ? "#4ade80" : color}
              strokeWidth="2.5"
              strokeLinecap="round"
              pathLength={100}
              strokeDasharray={`${Math.max(2, state.percent)} 100`}
              transform="rotate(-90 50 50)"
              style={{ transition: "stroke-dasharray 0.8s ease-out", filter: `drop-shadow(0 0 3px ${color})` }}
            />
          </svg>
        )}
        {state.agents > 0 && state.percent != null && (
          <svg viewBox="0 0 100 100" className="animate-orbit-spin absolute -inset-[7px] h-[calc(100%+14px)] w-[calc(100%+14px)] opacity-60" aria-hidden>
            <circle cx="50" cy="50" r="47" fill="none" stroke="white" strokeOpacity="0.5" strokeWidth="1" strokeLinecap="round" strokeDasharray="6 290" />
          </svg>
        )}
        {/* rotating ring when an agent is running without a plan yet */}
        {state.agents > 0 && state.percent == null && (
          <svg viewBox="0 0 100 100" className="animate-orbit-spin absolute -inset-[7px] h-[calc(100%+14px)] w-[calc(100%+14px)]" aria-hidden>
            <circle cx="50" cy="50" r="47" fill="none" stroke={color} strokeOpacity="0.15" strokeWidth="1.5" />
            <circle cx="50" cy="50" r="47" fill="none" stroke={color} strokeWidth="2" strokeLinecap="round" strokeDasharray="60 236" />
          </svg>
        )}

        <span
          className="absolute inset-0 flex items-center justify-center font-mono text-sm tracking-wide"
          style={{ color: dim ? "#ffffff66" : color }}
        >
          {monogram(p.name)}
        </span>

        {state.agents > 0 && (
          <span
            className="absolute -right-1 -bottom-1 flex size-5 items-center justify-center rounded-full border border-[#07080b] font-mono text-[10px] font-medium text-black"
            style={{ background: color }}
          >
            {state.agents}
          </span>
        )}
        {state.done ? (
          <span
            className="absolute top-0 left-1/2 z-10 inline-flex -translate-x-1/2 -translate-y-1/2 items-center gap-0.5 rounded-full border border-[#07080b] bg-[#4ade80] px-1.5 py-px font-mono text-[9px] leading-tight font-medium whitespace-nowrap text-black"
            style={{ boxShadow: "0 0 12px -2px #4ade80" }}
          >
            ✓ done
          </span>
        ) : state.ship && SHIP_ATTENTION[state.ship] && (state.ship !== "pushed" || state.canPromote) && (
          <span
            className="absolute top-0 left-1/2 z-10 -translate-x-1/2 -translate-y-1/2 rounded-full border border-[#07080b] px-1.5 py-px font-mono text-[9px] leading-tight font-medium whitespace-nowrap text-black"
            style={{ background: SHIP_STAGE[state.ship].color, boxShadow: `0 0 12px -2px ${SHIP_STAGE[state.ship].color}` }}
          >
            {SHIP_ATTENTION[state.ship]}
          </span>
        )}
        {state.failing && (
          <span className="absolute -top-1 -right-1 flex size-5 items-center justify-center rounded-full border border-[#07080b] bg-[#fb923c] text-black">
            <AlertTriangle className="size-3" />
          </span>
        )}
      </Link>

      {/* label */}
      <div
        className={`pointer-events-none absolute left-1/2 flex ${narrow ? "w-28" : "w-44"} -translate-x-1/2 text-center ${
          labelAbove ? "bottom-full mb-3 flex-col-reverse" : "top-full mt-2.5 flex-col"
        }`}
      >
        <div className={dim ? "truncate text-[13px] text-white/50" : "truncate text-[13px] text-white/90"}>{p.name}</div>
        <div className="mt-0.5 flex items-center justify-center gap-1.5 overflow-hidden font-mono text-[10px] whitespace-nowrap text-white/35">
          {state.agents > 0 && state.percent != null && (
            <span className="rounded-sm px-1 text-black tabular-nums" style={{ background: color }}>
              {Math.round(state.percent)}%
            </span>
          )}
          <span style={{ color: PROJECT_STATUS_COLOR[p.status] }}>{p.status.toLowerCase()}</span>
          {narrow ? (
            state.agents > 0 && <span>· {state.agents} ag</span>
          ) : (
            <>
              <span>·</span>
              <span>{state.agents} ag</span>
              <span>·</span>
              <span>{p.active_tasks} tasks</span>
            </>
          )}
        </div>
      </div>

      <AnimatePresence>
        {hover && <HoverCard project={p} above={above} color={color} ship={state.ship} progress={state.agents > 0 ? state.progress : null} />}
      </AnimatePresence>
    </motion.div>
  );
}

function HoverCard({
  project: p,
  above,
  color,
  ship,
  progress,
}: {
  project: Project;
  above: boolean;
  color: string;
  ship?: ShipStage;
  progress?: AgentProgress | null;
}) {
  const now = useNow();
  const g = p.git;
  return (
    <motion.div
      initial={{ opacity: 0, y: above ? 6 : -6, scale: 0.97 }}
      animate={{ opacity: 1, y: 0, scale: 1 }}
      exit={{ opacity: 0, scale: 0.97 }}
      transition={{ duration: 0.14 }}
      className={`pointer-events-none absolute left-1/2 z-50 w-64 -translate-x-1/2 rounded-xl border border-white/10 bg-[#0f1117]/95 p-3 text-left shadow-2xl backdrop-blur ${
        above ? "bottom-full mb-4" : "top-full mt-14"
      }`}
    >
      <div className="mb-2 flex items-center gap-2">
        <span className="size-2 rounded-full" style={{ background: color }} />
        <span className="text-sm text-white">{p.name}</span>
      </div>
      {p.description && <p className="mb-2.5 line-clamp-2 text-xs text-white/45">{p.description}</p>}
      {progress && <AgentProgressView progress={progress} variant="mini" color={color} className="mb-2.5" />}
      <dl className="space-y-1.5 font-mono text-[11px] text-white/70">
        {g?.is_repo ? (
          <>
            <Row icon={<GitBranch className="size-3" />}>
              {g.branch ?? "detached"}
              {(g.ahead > 0 || g.behind > 0) && (
                <span className="ml-1.5 text-white/40">
                  ↑{g.ahead} ↓{g.behind}
                </span>
              )}
            </Row>
            <Row icon={<FileDiff className="size-3" />}>
              <span className={g.changed_files ? "text-[#facc15]" : ""}>{g.changed_files}</span>changed file{g.changed_files === 1 ? "" : "s"}
            </Row>
            {g.last_commit && (
              <Row icon={<GitCommitHorizontal className="size-3" />}>
                <span className="truncate">{g.last_commit}</span>
              </Row>
            )}
          </>
        ) : (
          <Row icon={<GitBranch className="size-3" />}>not a git repo</Row>
        )}
        <Row icon={<Clock className="size-3" />}>last activity {relTime(p.last_activity, now)}</Row>
        {ship && ship !== "idle" && (
          <Row icon={<Rocket className="size-3" />}>
            <span style={{ color: SHIP_STAGE[ship].color }}>ship · {SHIP_STAGE[ship].label.toLowerCase()}</span>
          </Row>
        )}
      </dl>
    </motion.div>
  );
}

function Row({ icon, children }: { icon: React.ReactNode; children: React.ReactNode }) {
  return (
    <div className="flex min-w-0 items-center gap-2">
      <span className="shrink-0 text-white/35">{icon}</span>
      <span className="flex min-w-0 items-center gap-1 truncate">{children}</span>
    </div>
  );
}
