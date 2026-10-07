"use client";

import { useState } from "react";
import { useStore } from "@/lib/store";
import { TASK_STATUS_COLOR, TASK_STATUS_ORDER, humanize } from "@/lib/format";
import { cn } from "@/lib/utils";
import { Page, PageHeader, Empty } from "@/components/common/page";
import { TaskRow } from "./task-row";

export function TasksView() {
  const tasks = useStore((s) => s.tasks);
  const projects = useStore((s) => s.projects);
  const [filter, setFilter] = useState<string | null>(null);
  const visible = filter ? tasks.filter((t) => t.project_id === filter) : tasks;
  const groups = TASK_STATUS_ORDER.map((status) => ({
    status,
    items: visible.filter((t) => t.status === status).sort((a, b) => a.priority - b.priority || (a.created_at < b.created_at ? 1 : -1)),
  }));

  return (
    <Page>
      <PageHeader
        eyebrow="tasks"
        title="Tasks"
        description={`${visible.filter((t) => t.status !== "DONE").length} open · ${visible.length} total`}
      />
      <div className="mb-6 flex flex-wrap gap-1.5">
        <Chip active={!filter} onClick={() => setFilter(null)}>
          All
        </Chip>
        {projects.map((p) => (
          <Chip key={p.id} active={filter === p.id} onClick={() => setFilter(p.id)}>
            <span className="size-1.5 rounded-full" style={{ background: p.color ?? "#c9c9d6" }} />
            {p.name}
          </Chip>
        ))}
      </div>
      {!visible.length ? (
        <Empty>No tasks.</Empty>
      ) : (
        <div className="grid items-start gap-4 md:grid-cols-2">
          {groups
            .filter((g) => g.items.length)
            .map((g) => (
              <section key={g.status} className="panel p-3">
                <div className="mb-2 flex items-center gap-2 px-2">
                  <span className="size-1.5 rounded-full" style={{ background: TASK_STATUS_COLOR[g.status] }} />
                  <h2 className="label">{humanize(g.status)}</h2>
                  <span className="font-mono text-[10px] text-white/30">{g.items.length}</span>
                </div>
                <div className="space-y-0.5">
                  {g.items.map((t) => (
                    <TaskRow key={t.id} task={t} showProject />
                  ))}
                </div>
              </section>
            ))}
        </div>
      )}
    </Page>
  );
}

function Chip({ active, onClick, children }: { active: boolean; onClick: () => void; children: React.ReactNode }) {
  return (
    <button
      type="button"
      onClick={onClick}
      className={cn(
        "flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-xs transition-colors",
        active ? "border-white/25 bg-white/[0.08] text-white" : "border-white/[0.07] text-white/45 hover:text-white/80",
      )}
    >
      {children}
    </button>
  );
}
