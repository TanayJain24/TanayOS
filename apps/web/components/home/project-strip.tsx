"use client";

// Compact, one-line project strip above the chat: a small ring per project with its
// status, running-agent progress, agent count and "done" badge. The big orbit lives on /projects.

import Link from "next/link";
import { ArrowRight } from "lucide-react";
import { projectAgentCount, projectHasFailure, useStore } from "@/lib/store";
import { SHIP_ATTENTION, SHIP_STAGE, shipIsWarning } from "@/lib/ship";
import { progressPercent, projectProgress } from "@/lib/progress";
import { PROJECT_STATUS_COLOR } from "@/lib/format";
import type { Project } from "@/lib/types";
import { cn } from "@/lib/utils";
import { monogram } from "./project-node";

export function ProjectStrip({ className }: { className?: string }) {
  const projects = useStore((s) => s.projects);
  if (!projects.length) return null;
  return (
    <div className={cn("border-b border-white/[0.04]", className)}>
      <div className="flex items-center gap-2 overflow-x-auto px-3 py-2 [scrollbar-width:none] sm:px-5 [&::-webkit-scrollbar]:hidden">
        {projects.map((p) => (
          <ProjectChip key={p.id} project={p} />
        ))}
        <Link
          href="/projects"
          className="ml-1 flex shrink-0 items-center gap-1 font-mono text-[10.5px] whitespace-nowrap text-white/30 transition-colors hover:text-white/70"
        >
          orbit <ArrowRight className="size-3" />
        </Link>
      </div>
    </div>
  );
}

function ProjectChip({ project: p }: { project: Project }) {
  const agents = useStore((s) => s.agents);
  const ship = useStore((s) => s.ships[p.id]);
  const count = projectAgentCount(agents, p.id);
  const percent = count > 0 ? progressPercent(projectProgress(agents, p.id)) : null;
  const failing = p.status === "BLOCKED" || projectHasFailure(agents, p.id) || shipIsWarning(ship?.stage);
  const done = !!ship?.ready_notice;
  const attention = !done && ship?.stage && SHIP_ATTENTION[ship.stage] && (ship.stage !== "pushed" || ship.can_promote) ? ship.stage : null;
  const color = p.color ?? "#c9c9d6";
  const dim = p.status !== "ACTIVE" && !count && !failing && !done;

  return (
    <Link
      href={`/projects/${p.id}`}
      title={p.name}
      className={cn(
        "group flex h-9 shrink-0 items-center gap-2 rounded-full border bg-white/[0.015] py-1 pr-3 pl-1 transition-colors hover:bg-white/[0.04]",
        done ? "border-[#4ade80]/35" : failing ? "border-[#fb923c]/30" : "border-white/[0.06] hover:border-white/[0.12]",
      )}
    >
      <span className="relative flex size-7 shrink-0 items-center justify-center">
        <span
          className="absolute inset-0 rounded-full border bg-[#0b0d12]"
          style={{ borderColor: `${failing ? "#fb923c" : color}${dim ? "33" : "66"}` }}
        />
        {count > 0 && (
          <svg viewBox="0 0 100 100" className={cn("absolute -inset-[3px]", percent == null && "animate-orbit-spin")} aria-hidden>
            <circle cx="50" cy="50" r="46" fill="none" stroke={color} strokeOpacity="0.15" strokeWidth="5" />
            <circle
              cx="50"
              cy="50"
              r="46"
              fill="none"
              stroke={percent != null && percent >= 100 ? "#4ade80" : color}
              strokeWidth="7"
              strokeLinecap="round"
              pathLength={100}
              strokeDasharray={percent != null ? `${Math.max(3, percent)} 100` : "25 75"}
              transform="rotate(-90 50 50)"
              style={{ transition: "stroke-dasharray 0.8s ease-out" }}
            />
          </svg>
        )}
        <span className="relative font-mono text-[9.5px] tracking-wide" style={{ color: dim ? "#ffffff66" : color }}>
          {monogram(p.name)}
        </span>
      </span>
      <span className={cn("max-w-[9rem] truncate text-[12px]", dim ? "text-white/45" : "text-white/80 group-hover:text-white")}>{p.name}</span>
      {done ? (
        <span className="rounded-full bg-[#4ade80] px-1.5 py-px font-mono text-[9px] leading-tight font-medium text-black shadow-[0_0_10px_-2px_#4ade80]">
          ✓ done
        </span>
      ) : count > 0 ? (
        <span className="font-mono text-[10px] text-white/45 tabular-nums">
          {percent != null ? `${Math.round(percent)}%` : `${count} ag`}
        </span>
      ) : attention ? (
        <span className="font-mono text-[10px] whitespace-nowrap" style={{ color: SHIP_STAGE[attention].color }}>
          {SHIP_ATTENTION[attention]}
        </span>
      ) : (
        <span
          className="size-1.5 shrink-0 rounded-full"
          style={{ background: failing ? "#fb923c" : PROJECT_STATUS_COLOR[p.status] }}
          aria-label={p.status.toLowerCase()}
        />
      )}
    </Link>
  );
}
