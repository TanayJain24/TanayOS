"use client";

import Link from "next/link";
import { MessageSquare, Rocket } from "lucide-react";
import { useShallow } from "zustand/react/shallow";
import { useStore, isAgentActive } from "@/lib/store";
import { progressPercent } from "@/lib/progress";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { AgentProgressView } from "@/components/agents/agent-progress";
import { Dot } from "@/components/common/status";
import { UsagePill } from "./usage-pill";
import { ConnectionBadge } from "./connection-badge";

export function Logo() {
  return (
    <svg viewBox="0 0 24 24" className="size-5" aria-hidden>
      <circle cx="12" cy="12" r="10" fill="none" stroke="currentColor" strokeOpacity="0.25" />
      <circle cx="12" cy="12" r="6" fill="none" stroke="currentColor" strokeOpacity="0.5" />
      <circle cx="12" cy="12" r="2.2" fill="currentColor" />
      <circle cx="20.5" cy="8" r="1.3" fill="#7c9cff" />
    </svg>
  );
}

function ReadyToPushPill() {
  const ships = useStore((s) => s.ships);
  const projects = useStore((s) => s.projects);
  const ready = Object.values(ships).filter((s) => s.stage === "ready_to_push");
  if (!ready.length) return null;
  const first = projects.find((p) => p.id === ready[0].project_id);
  const name = first?.name ?? ready[0].project_id;
  return (
    <Link
      href={`/projects/${ready[0].project_id}`}
      className="flex items-center gap-1.5 rounded-full border border-[#4ade80]/25 bg-[#4ade80]/[0.06] px-2.5 py-1 font-mono text-[11px] text-[#86efac] transition-colors hover:border-[#4ade80]/45 hover:bg-[#4ade80]/10"
    >
      <Rocket className="size-3" />
      <span className="max-w-[9rem] truncate">{name}</span>
      <span className="hidden text-[#86efac]/70 sm:inline">ready to push</span>
      {ready.length > 1 && <span className="text-[#86efac]/60">+{ready.length - 1}</span>}
    </Link>
  );
}

function RunningAgentsPill() {
  const active = useStore(useShallow((s) => s.agents.filter(isAgentActive)));
  const projects = useStore((s) => s.projects);
  const running = active.length;
  const pcts = active.map((a) => progressPercent(a.progress)).filter((x): x is number => x !== null);
  const avg = pcts.length ? pcts.reduce((x, y) => x + y, 0) / pcts.length : null;
  const pill = (
    <Link
      href="/agents"
      className="relative hidden items-center gap-2 overflow-hidden rounded-full border border-white/[0.07] px-2.5 py-1 font-mono text-[11px] text-white/60 transition-colors hover:border-white/15 hover:text-white/85 sm:flex"
    >
      <Dot color={running ? "#4ade80" : "#52525b"} pulse={running > 0} className="size-1.5 [&>span]:size-1.5" />
      <span className="tabular-nums">{running}</span> agent{running === 1 ? "" : "s"} running
      {avg !== null && <span className="text-white/40 tabular-nums">· {Math.round(avg)}%</span>}
      {avg !== null && (
        <span className="absolute inset-x-3 bottom-0 h-px bg-white/[0.06]">
          <span className="absolute inset-y-0 left-0 bg-[#4ade80] transition-[width] duration-700" style={{ width: `${avg}%`, boxShadow: "0 0 6px #4ade80" }} />
        </span>
      )}
    </Link>
  );
  if (!running) return pill;
  return (
    <Tooltip>
      <TooltipTrigger render={<span className="hidden sm:flex" />}>{pill}</TooltipTrigger>
      <TooltipContent side="bottom" className="w-72 max-w-72 flex-col items-stretch gap-2.5 bg-[#12141b] p-3 text-white ring-1 ring-white/10">
        {active.slice(0, 6).map((a) => {
          const p = projects.find((x) => x.id === a.project_id);
          const color = p?.color ?? "#7c9cff";
          return (
            <div key={a.id} className="min-w-0">
              <div className="mb-1 flex items-center gap-1.5 text-[11.5px]">
                <span className="size-1.5 shrink-0 rounded-full" style={{ background: color }} />
                <span className="shrink-0 text-white/85">{p?.name ?? a.project_id ?? "agent"}</span>
                <span className="min-w-0 truncate text-white/40">{a.task}</span>
              </div>
              {a.progress ? (
                <AgentProgressView progress={a.progress} variant="mini" color={color} />
              ) : (
                <div className="font-mono text-[10.5px] text-white/40">working…</div>
              )}
            </div>
          );
        })}
        {active.length > 6 && <div className="font-mono text-[10px] text-white/35">+{active.length - 6} more</div>}
      </TooltipContent>
    </Tooltip>
  );
}

export function TopBar() {

  return (
    <header className="sticky top-0 z-40 border-b border-white/[0.05] bg-[#07080b]/75 backdrop-blur-md">
      <div className="mx-auto flex h-14 max-w-7xl items-center gap-4 px-5 sm:px-8">
        <Link href="/" className="flex items-center gap-2.5 text-white/90 transition-colors hover:text-white">
          <Logo />
          <span className="text-[15px] font-medium tracking-tight">TanayOS</span>
        </Link>

        <RunningAgentsPill />

        <ReadyToPushPill />

        <div className="ml-auto flex items-center gap-2">
          <ConnectionBadge />
          <Link
            href="/chat"
            className="flex size-8 items-center justify-center rounded-full border border-white/[0.07] text-white/55 transition-colors hover:border-white/15 hover:text-white"
            aria-label="Chat"
          >
            <MessageSquare className="size-3.5" />
          </Link>
          <UsagePill />
        </div>
      </div>
    </header>
  );
}
