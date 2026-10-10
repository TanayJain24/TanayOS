"use client";

import { useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { Archive, ArchiveRestore, ArrowLeft, Copy, ExternalLink, FileDiff, FolderGit2, GitBranch, GitCommitHorizontal, MoreHorizontal, Play } from "lucide-react";
import { toast } from "sonner";
import { archiveProject, loadProjectDetail, unarchiveProject } from "@/lib/actions";
import { relTime } from "@/lib/format";
import { isAgentActive, useStore } from "@/lib/store";
import type { Project, TanayEvent } from "@/lib/types";
import { useNow } from "@/lib/use-now";
import { Button } from "@/components/ui/button";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { Empty, Page, Section } from "@/components/common/page";
import { ProjectStatusPill } from "@/components/common/status";
import { EventFeed } from "@/components/common/event-feed";
import { AgentRow } from "@/components/agents/agent-row";
import { StartAgentDialog } from "@/components/agents/start-agent-dialog";
import { TaskRow } from "@/components/tasks/task-row";
import { ShipPanel } from "./ship-panel";
import { GitDeploysSection } from "@/components/integrations/deploys/git-deploys-section";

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
      {project.status === "ARCHIVED" && <ArchivedBanner project={project} />}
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
          <ProjectMenu project={project} />
        </div>
      </header>

      <ShipPanel projectId={project.id} className="mb-4" />

      <GitDeploysSection projectId={project.id} className="mb-4" />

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

const errText = (err: unknown) => (err instanceof Error ? err.message : String(err));

async function doUnarchive(p: Project) {
  try {
    await unarchiveProject(p.id);
    toast.success(`${p.name} unarchived`);
  } catch (err) {
    toast.error(`Couldn't unarchive ${p.name}`, { description: errText(err) });
  }
}

function ArchivedBanner({ project }: { project: Project }) {
  return (
    <div className="mt-4 flex items-center gap-2 rounded-lg border border-white/[0.08] bg-white/[0.03] px-3 py-2 text-xs text-white/55">
      <Archive className="size-3.5 shrink-0 text-white/40" />
      <span>Archived</span>
      <span className="text-white/25">·</span>
      <button type="button" onClick={() => void doUnarchive(project)} className="text-white/80 underline-offset-2 hover:text-white hover:underline">
        Unarchive
      </button>
      <span className="ml-auto hidden text-white/30 sm:inline">Hidden from the rail and the constellation.</span>
    </div>
  );
}

/** ⋯ menu next to the header actions: Archive (with a small confirm) / Unarchive. */
function ProjectMenu({ project }: { project: Project }) {
  const [open, setOpen] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const archived = project.status === "ARCHIVED";
  const archive = async () => {
    setOpen(false);
    try {
      await archiveProject(project.id);
      toast.success(`${project.name} archived`, {
        description: "Unarchive anytime from Projects.",
        action: { label: "Undo", onClick: () => void doUnarchive(project) },
      });
    } catch (err) {
      toast.error(`Couldn't archive ${project.name}`, { description: errText(err) });
    }
  };
  return (
    <Popover
      open={open}
      onOpenChange={(o) => {
        setOpen(o);
        if (!o) setConfirming(false);
      }}
    >
      <PopoverTrigger render={<Button variant="outline" size="icon-sm" aria-label="More project actions" />}>
        <MoreHorizontal />
      </PopoverTrigger>
      <PopoverContent side="bottom" align="end" className="w-64 p-1.5">
        {archived ? (
          <button
            type="button"
            onClick={() => {
              setOpen(false);
              void doUnarchive(project);
            }}
            className="flex w-full items-center gap-2 rounded-lg px-2.5 py-1.5 text-left text-xs text-white/75 hover:bg-white/[0.06] hover:text-white"
          >
            <ArchiveRestore className="size-3.5" /> Unarchive project
          </button>
        ) : confirming ? (
          <div className="p-1.5">
            <p className="text-xs leading-relaxed text-white/60">
              It&apos;ll be hidden from the rail; chats and files are kept. Unarchive anytime from Projects.
            </p>
            <div className="mt-2.5 flex justify-end gap-1.5">
              <Button variant="ghost" size="sm" onClick={() => setConfirming(false)}>
                Cancel
              </Button>
              <Button size="sm" onClick={() => void archive()}>
                <Archive /> Archive
              </Button>
            </div>
          </div>
        ) : (
          <button
            type="button"
            onClick={() => setConfirming(true)}
            className="flex w-full items-center gap-2 rounded-lg px-2.5 py-1.5 text-left text-xs text-white/75 hover:bg-white/[0.06] hover:text-white"
          >
            <Archive className="size-3.5" /> Archive project
          </button>
        )}
      </PopoverContent>
    </Popover>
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
