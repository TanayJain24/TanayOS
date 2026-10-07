"use client";

import { useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { ArrowLeft, Copy, ExternalLink, FileDiff, FolderGit2, GitBranch, GitCommitHorizontal, Play } from "lucide-react";
import { toast } from "sonner";
import { loadProjectDetail } from "@/lib/actions";
import { relTime } from "@/lib/format";
import { isAgentActive, useStore } from "@/lib/store";
import type { TanayEvent } from "@/lib/types";
import { useNow } from "@/lib/use-now";
import { Button } from "@/components/ui/button";
import { Empty, Page, Section } from "@/components/common/page";
import { ProjectStatusPill } from "@/components/common/status";
import { EventFeed } from "@/components/common/event-feed";
import { AgentRow } from "@/components/agents/agent-row";
import { StartAgentDialog } from "@/components/agents/start-agent-dialog";
import { TaskRow } from "@/components/tasks/task-row";
import { ShipPanel } from "./ship-panel";

export function ProjectDetail({ id }: { id: string }) {
  const project = useStore((s) => s.projects.find((p) => p.id === id));
  const allAgents = useStore((s) => s.agents);
  const allTasks = useStore((s) => s.tasks);
  const allEvents = useStore((s) => s.events);
  const mode = useStore((s) => s.mode);
  const now = useNow();
  const [fetched, setFetched] = useState<TanayEvent[]>([]);
  const [startOpen, setStartOpen] = useState(false);

  useEffect(() => {
    if (mode !== "live") return;
    let cancelled = false;
    loadProjectDetail(id)
      .then((d) => !cancelled && d && setFetched(d.activity))
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [id, mode]);

  const agents = useMemo(() => allAgents.filter((a) => a.project_id === id), [allAgents, id]);
  const tasks = useMemo(() => allTasks.filter((t) => t.project_id === id), [allTasks, id]);
  const activity = useMemo(() => {
    const seen = new Set<string>();
    return [...allEvents.filter((e) => e.project_id === id), ...fetched]
      .filter((e) => (seen.has(e.id) ? false : (seen.add(e.id), true)))
      .sort((a, b) => (a.ts < b.ts ? 1 : -1))
      .slice(0, 40);
  }, [allEvents, fetched, id]);

  if (!project) {
    return (
      <Page>
        <Back />
        <div className="mt-16 text-center text-sm text-white/40">
          {mode === "connecting" ? "Loading…" : <>Project <span className="font-mono">{id}</span> not found.</>}
        </div>
      </Page>
    );
  }

  const color = project.color ?? "#c9c9d6";
  const active = agents.filter(isAgentActive);
  const openTasks = tasks.filter((t) => t.status !== "DONE");
  const g = project.git;

  const copyPath = async () => {
    try {
      await navigator.clipboard.writeText(project.path);
      toast.success("Path copied", { description: project.path });
    } catch {
      toast.message(project.path);
    }
  };

  return (
    <Page>
      <Back />
      <header className="mt-4 mb-8 flex flex-wrap items-end justify-between gap-4">
        <div className="flex items-center gap-4">
          <div
            className="flex size-14 items-center justify-center rounded-full border bg-[#0b0d12] font-mono text-sm"
            style={{ borderColor: `${color}66`, color, boxShadow: `0 0 30px -8px ${color}` }}
          >
            {project.name.slice(0, 2)}
          </div>
          <div>
            <div className="flex items-center gap-2.5">
              <h1 className="text-2xl font-medium tracking-tight text-white">{project.name}</h1>
              <ProjectStatusPill status={project.status} />
            </div>
            <p className="mt-1 text-sm text-white/50">{project.description}</p>
          </div>
        </div>
        <div className="flex flex-wrap gap-2">
          <Button size="sm" onClick={() => setStartOpen(true)}>
            <Play /> Start agent
          </Button>
          {project.staging_url && (
            <Button variant="outline" size="sm" render={<a href={project.staging_url} target="_blank" rel="noreferrer" />} nativeButton={false}>
              <ExternalLink /> Open staging
            </Button>
          )}
          <Button variant="outline" size="sm" onClick={() => void copyPath()}>
            <Copy /> Open repository
          </Button>
        </div>
      </header>

      <ShipPanel projectId={project.id} className="mb-4" />

      <div className="grid gap-4 lg:grid-cols-3">
        <div className="space-y-4 lg:col-span-2">
          <Section title={`Active agents · ${active.length}`}>
            {active.length ? active.map((a) => <AgentRow key={a.id} agent={a} showProject={false} />) : <Empty>No agents running on this project.</Empty>}
          </Section>
          <Section title={`Tasks · ${openTasks.length} open`}>
            {tasks.length ? (
              <div className="space-y-0.5">
                {tasks.map((t) => (
                  <TaskRow key={t.id} task={t} />
                ))}
              </div>
            ) : (
              <Empty>No tasks.</Empty>
            )}
          </Section>
          {agents.length > active.length && (
            <Section title="Past agents">
              {agents
                .filter((a) => !isAgentActive(a))
                .map((a) => (
                  <AgentRow key={a.id} agent={a} showProject={false} />
                ))}
            </Section>
          )}
        </div>

        <div className="space-y-4">
          <Section title="Repository">
            <button
              type="button"
              onClick={() => void copyPath()}
              className="group mb-3 flex w-full items-start gap-2 rounded-lg bg-black/30 p-2.5 text-left font-mono text-[11px] break-all text-white/60 hover:text-white/85"
            >
              <FolderGit2 className="mt-px size-3.5 shrink-0 text-white/35" />
              <span className="flex-1">{project.path}</span>
              <Copy className="size-3 shrink-0 opacity-0 transition-opacity group-hover:opacity-60" />
            </button>
            {g?.is_repo ? (
              <dl className="space-y-2 font-mono text-[12px]">
                <Stat icon={<GitBranch className="size-3.5" />} label="branch" value={g.branch ?? "detached"} />
                <Stat icon={<FileDiff className="size-3.5" />} label="changed" value={String(g.changed_files)} highlight={g.changed_files > 0} />
                <Stat icon={<span className="text-[11px]">⇅</span>} label="ahead / behind" value={`${g.ahead} / ${g.behind}`} />
                {g.last_commit && <Stat icon={<GitCommitHorizontal className="size-3.5" />} label="last commit" value={g.last_commit} />}
              </dl>
            ) : (
              <p className="text-xs text-white/35">Not a git repository.</p>
            )}
            <div className="mt-3 border-t border-white/[0.05] pt-3 font-mono text-[11px] text-white/35">
              last activity {relTime(project.last_activity, now)}
            </div>
            {project.skills.length > 0 && (
              <div className="mt-3 flex flex-wrap gap-1">
                {project.skills.map((s) => (
                  <span key={s} className="rounded border border-white/[0.07] px-1.5 py-0.5 font-mono text-[10px] text-white/45">
                    {s}
                  </span>
                ))}
              </div>
            )}
          </Section>
          <Section title="Recent activity">
            <EventFeed events={activity} />
          </Section>
        </div>
      </div>

      <StartAgentDialog open={startOpen} onOpenChange={setStartOpen} projectId={project.id} />
    </Page>
  );
}

function Stat({ icon, label, value, highlight }: { icon: React.ReactNode; label: string; value: string; highlight?: boolean }) {
  return (
    <div className="flex items-start gap-2">
      <span className="mt-0.5 w-4 shrink-0 text-white/35">{icon}</span>
      <span className="w-24 shrink-0 text-white/35">{label}</span>
      <span className={highlight ? "text-[#facc15]" : "min-w-0 break-words text-white/75"}>{value}</span>
    </div>
  );
}

function Back() {
  return (
    <Link href="/" className="inline-flex items-center gap-1.5 text-xs text-white/40 transition-colors hover:text-white/80">
      <ArrowLeft className="size-3.5" /> Orbit
    </Link>
  );
}
