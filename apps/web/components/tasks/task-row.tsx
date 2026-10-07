"use client";

import Link from "next/link";
import { Bot } from "lucide-react";
import type { Task } from "@/lib/types";
import { relTime } from "@/lib/format";
import { useNow } from "@/lib/use-now";
import { useStore } from "@/lib/store";
import { TaskStatusPill } from "@/components/common/status";

export function TaskRow({ task: t, showProject }: { task: Task; showProject?: boolean }) {
  const now = useNow();
  const project = useStore((s) => (showProject ? s.projects.find((p) => p.id === t.project_id) : undefined));
  return (
    <div className="flex items-center gap-3 rounded-lg px-2 py-2 transition-colors hover:bg-white/[0.025]">
      <TaskStatusPill status={t.status} />
      <div className="min-w-0 flex-1">
        <div className="truncate text-sm text-white/80">{t.title}</div>
        <div className="mt-0.5 flex items-center gap-2 font-mono text-[10px] text-white/30">
          {project && (
            <Link href={`/projects/${project.id}`} className="flex items-center gap-1 hover:text-white/70">
              <span className="size-1.5 rounded-full" style={{ background: project.color ?? "#c9c9d6" }} />
              {project.name}
            </Link>
          )}
          <span>P{t.priority}</span>
          <span>{relTime(t.created_at, now)}</span>
        </div>
      </div>
      {t.assigned_agent && (
        <Link
          href={`/agents/${t.assigned_agent}`}
          className="flex items-center gap-1 rounded-md border border-white/[0.07] px-1.5 py-0.5 font-mono text-[10px] text-white/40 hover:text-white/80"
        >
          <Bot className="size-3" /> {t.assigned_agent}
        </Link>
      )}
    </div>
  );
}
