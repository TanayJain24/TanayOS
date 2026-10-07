"use client";

// "Task done": an agent run finished and the result is running locally. Nothing opens
// on its own — the user clicks "Open localhost" (window.open inside the click handler).
// The notice lives in ShipState.ready_notice and is cleared with POST /ship/ack.

import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { toast } from "sonner";
import { ArrowRight, CircleCheck, ExternalLink, X } from "lucide-react";
import { useShallow } from "zustand/react/shallow";
import { ackShip, openUrl } from "@/lib/actions";
import { hostOf, taskDoneSummary } from "@/lib/ship";
import { useStore } from "@/lib/store";
import { cn } from "@/lib/utils";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";

const GREEN = "#4ade80";
const toastId = (projectId: string) => `task-done-${projectId}`;

/** Project ids whose ship state has an unacknowledged "Task done" notice. */
export function useTaskDoneIds(): string[] {
  return useStore(
    useShallow((s) =>
      Object.values(s.ships)
        .filter((x) => x.ready_notice)
        .map((x) => x.project_id),
    ),
  );
}

function useTaskDone(projectId: string) {
  const ship = useStore((s) => s.ships[projectId]);
  const project = useStore((s) => s.projects.find((p) => p.id === projectId));
  const agentSummary = useStore((s) => (ship?.agent_id ? s.agents.find((a) => a.id === ship.agent_id)?.summary : null));
  return {
    ship,
    name: project?.name ?? projectId,
    color: project?.color ?? GREEN,
    summary: ship ? taskDoneSummary(ship, agentSummary) : "",
  };
}

/** Open localhost / Review / dismiss. Every action acknowledges the notice. */
function TaskDoneActions({ projectId, url, onDone, className }: { projectId: string; url: string | null; onDone?: () => void; className?: string }) {
  const ack = () => {
    onDone?.();
    void ackShip(projectId);
  };
  return (
    <div className={cn("flex items-center gap-1.5", className)}>
      {url && (
        <button
          type="button"
          onClick={() => {
            openUrl(url); // synchronous in the click handler, so popup blockers allow it
            ack();
          }}
          className="inline-flex h-7 items-center gap-1.5 rounded-md bg-[#4ade80] px-2.5 text-[12px] font-medium text-black transition-colors hover:bg-[#4ade80]/85"
          title={url}
        >
          <ExternalLink className="size-3.5" /> Open {hostOf(url)}
        </button>
      )}
      <Link
        href={`/projects/${projectId}`}
        onClick={ack}
        className="inline-flex h-7 items-center gap-1 rounded-md border border-white/10 px-2.5 text-[12px] text-white/75 transition-colors hover:border-white/20 hover:text-white"
      >
        Review <ArrowRight className="size-3" />
      </Link>
    </div>
  );
}

function DismissButton({ projectId, onDone }: { projectId: string; onDone?: () => void }) {
  return (
    <button
      type="button"
      aria-label="Dismiss"
      title="Dismiss"
      onClick={() => {
        onDone?.();
        void ackShip(projectId);
      }}
      className="-m-1 rounded-md p-1 text-white/35 transition-colors hover:bg-white/5 hover:text-white/80"
    >
      <X className="size-3.5" />
    </button>
  );
}

function TaskDoneToast({ projectId }: { projectId: string }) {
  const { ship, name, summary } = useTaskDone(projectId);
  if (!ship) return null;
  return (
    <div
      role="status"
      className="flex w-[min(356px,calc(100vw-24px))] items-start gap-3 rounded-xl border bg-[#0b1410]/95 p-3.5 shadow-2xl backdrop-blur"
      style={{ borderColor: `${GREEN}66`, boxShadow: `0 0 0 1px ${GREEN}26, 0 14px 44px -12px ${GREEN}66` }}
    >
      <div className="mt-0.5 rounded-md p-1.5" style={{ background: `${GREEN}22`, color: GREEN }}>
        <CircleCheck className="size-4" />
      </div>
      <div className="min-w-0 flex-1">
        <div className="flex items-center gap-2">
          <span className="min-w-0 flex-1 truncate text-sm font-medium text-white">
            <span style={{ color: GREEN }}>✓ Task done</span> — {name}
          </span>
          <DismissButton projectId={projectId} />
        </div>
        <p className="mt-0.5 truncate text-[12.5px] text-white/60">{summary}</p>
        <TaskDoneActions projectId={projectId} url={ship.local_url} className="mt-2.5" />
      </div>
    </div>
  );
}

/**
 * Keeps one persistent toast per project with a pending notice (on load too), and
 * removes it once the notice is acknowledged anywhere (toast, top bar, project page, server).
 */
export function TaskDoneNotifier() {
  const ids = useTaskDoneIds();
  const shown = useRef(new Set<string>());
  useEffect(() => {
    for (const id of ids) {
      if (shown.current.has(id)) continue;
      shown.current.add(id);
      toast.custom(() => <TaskDoneToast projectId={id} />, { id: toastId(id), duration: Infinity, dismissible: false });
    }
    for (const id of [...shown.current]) {
      if (ids.includes(id)) continue;
      shown.current.delete(id);
      toast.dismiss(toastId(id));
    }
  }, [ids]);
  return null;
}

/** Top bar: "1 task done" → popover listing them with Open / Review. */
export function TaskDonePill() {
  const ids = useTaskDoneIds();
  const [open, setOpen] = useState(false);
  if (!ids.length) return null;
  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger
        className="flex items-center gap-1.5 rounded-full border border-[#4ade80]/40 bg-[#4ade80]/10 px-2.5 py-1 font-mono text-[11px] text-[#86efac] shadow-[0_0_14px_-4px_#4ade80] transition-colors hover:border-[#4ade80]/60 hover:bg-[#4ade80]/15"
      >
        <CircleCheck className="size-3" />
        <span className="tabular-nums">{ids.length}</span> task{ids.length === 1 ? "" : "s"} done
      </PopoverTrigger>
      <PopoverContent align="start" className="w-[22rem] max-w-[calc(100vw-2rem)] space-y-2 p-2.5">
        <div className="px-1 font-mono text-[10px] tracking-widest text-white/40 uppercase">Finished — ready to review</div>
        {ids.map((id) => (
          <TaskDoneRow key={id} projectId={id} onDone={() => ids.length <= 1 && setOpen(false)} />
        ))}
      </PopoverContent>
    </Popover>
  );
}

function TaskDoneRow({ projectId, onDone }: { projectId: string; onDone: () => void }) {
  const { ship, name, color, summary } = useTaskDone(projectId);
  if (!ship) return null;
  return (
    <div className="rounded-lg border border-white/[0.07] bg-black/25 p-2.5">
      <div className="flex items-center gap-2">
        <span className="size-1.5 shrink-0 rounded-full" style={{ background: color }} />
        <span className="min-w-0 flex-1 truncate text-[13px] text-white/90">{name}</span>
        <DismissButton projectId={projectId} onDone={onDone} />
      </div>
      <p className="mt-0.5 truncate text-[12px] text-white/50">{summary}</p>
      <TaskDoneActions projectId={projectId} url={ship.local_url} onDone={onDone} className="mt-2" />
    </div>
  );
}

/** Green "Task done" badge (project page ship panel). */
export function TaskDoneBadge({ className }: { className?: string }) {
  return (
    <span
      className={cn(
        "inline-flex items-center gap-1 rounded-full border border-[#4ade80]/45 bg-[#4ade80]/15 px-2 py-0.5 font-mono text-[10px] tracking-wider text-[#86efac] uppercase",
        className,
      )}
    >
      <CircleCheck className="size-3" /> Task done
    </span>
  );
}
