"use client";

import { useMemo, useState } from "react";
import Link from "next/link";
import { ArchiveRestore, ChevronRight } from "lucide-react";
import { toast } from "sonner";
import { unarchiveProject } from "@/lib/actions";
import { useEffects, useMounted } from "@/lib/effects";
import { relTime } from "@/lib/format";
import { useStore } from "@/lib/store";
import type { Project } from "@/lib/types";
import { useNow } from "@/lib/use-now";
import { cn } from "@/lib/utils";
import { Orbit } from "@/components/home/orbit";
import { Constellation } from "./constellation";
import { WeatherCard } from "./weather";

/** /projects: weather summary on top, then the live constellation ("off" keeps the classic orbit), then the
 *  collapsible list of archived projects (which never appear in the sky or the rail). */
export function ProjectsView() {
  const { on } = useEffects();
  const mounted = useMounted();
  return (
    <div className="flex h-[calc(100dvh-3.5rem)] min-h-[520px] flex-col">
      <div className="shrink-0 px-4 pt-6 sm:px-6">
        <WeatherCard />
      </div>
      <div className="relative min-h-0 flex-1">{mounted && (on ? <Constellation /> : <Orbit />)}</div>
      <ArchivedProjects />
    </div>
  );
}

function ArchivedProjects() {
  const all = useStore((s) => s.projects);
  const archived = useMemo(
    () => all.filter((p) => p.status === "ARCHIVED").sort((a, b) => (b.last_activity ?? "").localeCompare(a.last_activity ?? "")),
    [all],
  );
  const [open, setOpen] = useState(false);
  if (!archived.length) return null;
  return (
    <section className="shrink-0 border-t border-white/[0.05] px-4 sm:px-6">
      <button
        type="button"
        onClick={() => setOpen((o) => !o)}
        aria-expanded={open}
        className="flex w-full items-center gap-1.5 py-2.5 text-left text-xs text-white/40 transition-colors hover:text-white/75"
      >
        <ChevronRight className={cn("size-3.5 transition-transform", open && "rotate-90")} />
        <span className="label">Archived ({archived.length})</span>
      </button>
      {open && (
        <ul className="max-h-[30dvh] space-y-0.5 overflow-y-auto pb-3">
          {archived.map((p) => (
            <ArchivedRow key={p.id} project={p} />
          ))}
        </ul>
      )}
    </section>
  );
}

function ArchivedRow({ project: p }: { project: Project }) {
  const now = useNow();
  const [busy, setBusy] = useState(false);
  const unarchive = async () => {
    setBusy(true);
    try {
      await unarchiveProject(p.id);
      toast.success(`${p.name} unarchived`);
    } catch (err) {
      toast.error(`Couldn't unarchive ${p.name}`, { description: err instanceof Error ? err.message : String(err) });
    } finally {
      setBusy(false);
    }
  };
  return (
    <li className="group flex items-center gap-3 rounded-lg px-2 py-1.5 opacity-60 transition-opacity hover:bg-white/[0.03] hover:opacity-100">
      <span className="size-2 shrink-0 rounded-full" style={{ background: p.color ?? "#c9c9d6" }} aria-hidden />
      <Link href={`/projects/${p.id}`} className="min-w-0 truncate text-sm text-white/75 hover:text-white">
        {p.name}
      </Link>
      <span className="ml-auto shrink-0 font-mono text-[10.5px] text-white/35">{relTime(p.last_activity, now)}</span>
      <button
        type="button"
        disabled={busy}
        onClick={() => void unarchive()}
        className="inline-flex shrink-0 items-center gap-1 rounded-md border border-white/10 px-2 py-0.5 text-[11px] text-white/60 transition-colors hover:border-white/25 hover:text-white disabled:opacity-50"
      >
        <ArchiveRestore className="size-3" /> Unarchive
      </button>
    </li>
  );
}
