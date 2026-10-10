"use client";

// A compact project circle for one agent (agent page header): progress ring, breathing glow, subagent
// moons, and the finish burst / failure shake.

import type { Agent } from "@/lib/types";
import { isAgentActive } from "@/lib/store";
import { progressPercent } from "@/lib/progress";
import { cn } from "@/lib/utils";
import { BreathGlow } from "./breath-glow";
import { FailShake, FinishBurst, useAgentFinish } from "./finish-burst";
import { Moons } from "./moons";

const DONE = "#4ade80";

export function AgentOrb({ agent, color, label, size = 52, className }: { agent: Agent; color: string; label: string; size?: number; className?: string }) {
  const finish = useAgentFinish({ agentId: agent.id });
  const active = isAgentActive(agent);
  const p = agent.progress;
  const pct = progressPercent(p);
  const current = p ? (p.current ?? p.todos.find((t) => t.status === "in_progress")?.content ?? null) : null;
  const ring = agent.status === "FAILED" ? "#f87171" : !active && agent.status === "COMPLETED" ? DONE : color;
  const shown = active ? pct : agent.status === "COMPLETED" ? 100 : pct;

  return (
    <FailShake event={finish} className={cn("relative shrink-0", className)}>
      <div className="relative" style={{ width: size, height: size }}>
        {active && <BreathGlow color={color} current={current} inset={-12} />}
        <span
          aria-hidden
          className="absolute inset-0 rounded-full border bg-[#0b0d12]"
          style={{ borderColor: `${ring}66`, boxShadow: `inset 0 0 16px -6px ${ring}88` }}
        />
        <svg
          viewBox="0 0 100 100"
          className={cn("pointer-events-none absolute -inset-[5px] h-[calc(100%+10px)] w-[calc(100%+10px)]", active && shown == null && "animate-orbit-spin")}
          aria-hidden
        >
          <circle cx="50" cy="50" r="47" fill="none" stroke={ring} strokeOpacity="0.15" strokeWidth={3} />
          {(active || shown != null) && (
            <circle
              cx="50"
              cy="50"
              r="47"
              fill="none"
              stroke={shown != null && shown >= 100 ? DONE : ring}
              strokeWidth={3.5}
              strokeLinecap="round"
              pathLength={100}
              strokeDasharray={shown != null ? `${Math.max(2, shown)} 100` : "22 78"}
              transform="rotate(-90 50 50)"
              style={{ transition: "stroke-dasharray 0.8s ease-out", filter: `drop-shadow(0 0 3px ${ring})` }}
            />
          )}
        </svg>
        <span className="absolute inset-0 flex items-center justify-center font-mono text-[12px] tracking-wide" style={{ color }}>
          {label}
        </span>
        {active && p && p.subagents.length > 0 && <Moons subagents={p.subagents} color={color} size={size} gap={9} dot={4} />}
        <FinishBurst event={finish} color={color} size={size} stroke={3.5} />
      </div>
    </FailShake>
  );
}
