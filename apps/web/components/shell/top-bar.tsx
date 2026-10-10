"use client";

import Link from "next/link";
import { Menu, Orbit, Rocket } from "lucide-react";
import { useShallow } from "zustand/react/shallow";
import { useStore, isAgentActive } from "@/lib/store";
import { progressPercent } from "@/lib/progress";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { AgentProgressView } from "@/components/agents/agent-progress";
import { Dot } from "@/components/common/status";
import { UsageGauge } from "@/components/mission/usage-gauge";
import { WeatherButton } from "@/components/mission/weather";
import { DayRibbon } from "@/components/mission/day-ribbon";
import { DoctorIndicator } from "@/components/integrations/doctor/indicator";
import { ConnectionBadge } from "./connection-badge";
import { OfflineBanner } from "./offline-banner";
import { TaskDonePill } from "./task-done";
import { Logo } from "./logo";
import { useAttentionCount } from "./project-rail";

/** Narrow screens: open the project rail (a slide-over from the right); a dot when a project needs you. */
function RailToggle() {
  const set = useStore((s) => s.set);
  const waiting = useAttentionCount();
  return (
    <button
      type="button"
      aria-label={waiting ? `Projects (${waiting} need you)` : "Projects"}
      onClick={() => set({ railOpen: true })}
      className="relative flex size-8 shrink-0 items-center justify-center rounded-lg text-white/55 transition-colors hover:bg-white/[0.06] hover:text-white md:hidden"
    >
      <Orbit className="size-4" />
      {waiting > 0 && (
        <span className="absolute top-1 right-1 flex size-3.5 items-center justify-center rounded-full bg-[#facc15] font-mono text-[8.5px] font-semibold text-black shadow-[0_0_8px_#facc15]">
          {waiting}
        </span>
      )}
    </button>
  );
}

function ReadyToPushPill() {
  const ships = useStore((s) => s.ships);
  const projects = useStore((s) => s.projects);
  // projects with a pending "Task done" notice are listed by TaskDonePill instead
  const ready = Object.values(ships).filter((s) => s.stage === "ready_to_push" && !s.ready_notice);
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
  const set = useStore((s) => s.set);
  return (
    <header data-shell="topbar" className="sticky top-0 z-30 border-b border-white/[0.05] bg-[#07080b]/75 backdrop-blur-md">
      <OfflineBanner />
      <div data-shell="topbar-row" className="flex h-14 items-center gap-2 px-3 sm:gap-3 sm:px-5">
        {/* narrow screens: the sidebar is a slide-over */}
        <button
          type="button"
          aria-label="Open menu"
          onClick={() => set({ sidebarOpen: true })}
          className="flex size-8 shrink-0 items-center justify-center rounded-lg text-white/55 transition-colors hover:bg-white/[0.06] hover:text-white md:hidden"
        >
          <Menu className="size-4" />
        </button>
        <Link href="/" className="flex shrink-0 items-center gap-2 text-white/90 md:hidden" aria-label="TanayOS home">
          <Logo />
        </Link>

        <div className="flex min-w-0 items-center gap-2 overflow-x-auto whitespace-nowrap [scrollbar-width:none] sm:gap-3">
          <RunningAgentsPill />
          <TaskDonePill />
          <ReadyToPushPill />
        </div>

        <div className="ml-auto flex shrink-0 items-center gap-2">
          <ConnectionBadge />
          <DoctorIndicator />
          <WeatherButton />
          <UsageGauge />
        </div>
        <RailToggle />
      </div>
      {/* today's timeline hangs just under the bar (absolute: no layout shift) */}
      <DayRibbon />
    </header>
  );
}
