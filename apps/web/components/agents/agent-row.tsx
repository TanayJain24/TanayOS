"use client";

import Link from "next/link";
import { ChevronRight, GitBranch } from "lucide-react";
import type { Agent, Project } from "@/lib/types";
import { duration, relTime } from "@/lib/format";
import { isAgentActive, useStore } from "@/lib/store";
import { useNow } from "@/lib/use-now";
import { hasProgress } from "@/lib/progress";
import { AgentStatusPill } from "@/components/common/status";
import { AgentProgressView } from "./agent-progress";

export function AgentRow({ agent: a, project, showProject = true }: { agent: Agent; project?: Project; showProject?: boolean }) {
  const now = useNow();
  const storeColor = useStore((s) => s.projects.find((p) => p.id === a.project_id)?.color);
  const active = isAgentActive(a);
  const end = a.finished_at ? new Date(a.finished_at).getTime() : now;
  const showProgress = active && hasProgress(a.progress);
  const color = project?.color ?? storeColor ?? "#7c9cff";
  const row = (
    <Link
      href={`/agents/${a.id}`}
      className={
        showProgress
          ? "group flex items-center gap-4 rounded-lg px-3 pt-2.5 pb-1.5"
          : "group flex items-center gap-4 rounded-lg border border-transparent px-3 py-2.5 transition-colors hover:border-white/[0.06] hover:bg-white/[0.03]"
      }
    >
      <AgentStatusPill status={a.status} />
      <div className="min-w-0 flex-1">
        <div className="truncate text-sm text-white/85">{a.task || "(no task)"}</div>
        <div className="mt-0.5 flex items-center gap-2 font-mono text-[11px] text-white/35">
          {showProject && project && (
            <span className="flex items-center gap-1.5">
              <span className="size-1.5 rounded-full" style={{ background: project.color ?? "#c9c9d6" }} />
              {project.name}
            </span>
          )}
          <span>{a.id}</span>
          {a.git_branch && (
            <span className="hidden items-center gap-1 sm:flex">
              <GitBranch className="size-3" />
              {a.git_branch}
            </span>
          )}
        </div>
      </div>
      <div className="text-right font-mono text-[11px] text-white/45 tabular-nums">
        <div>{active ? duration(a.started_at, now) : duration(a.started_at, end)}</div>
        <div className="text-white/25">{active ? "running" : relTime(a.finished_at, now)}</div>
      </div>
      <ChevronRight className="size-4 text-white/20 transition-transform group-hover:translate-x-0.5 group-hover:text-white/50" />
    </Link>
  );
  if (!showProgress) return row;
  return (
    <div className="rounded-lg border border-transparent transition-colors hover:border-white/[0.06] hover:bg-white/[0.03]">
      {row}
      <AgentProgressView progress={a.progress!} color={color} className="px-3 pb-2.5" />
    </div>
  );
}
