"use client";

import { useState } from "react";
import { motion } from "framer-motion";
import { ExternalLink, ListPlus, Wand2 } from "lucide-react";
import { toast } from "sonner";
import { cn } from "@/lib/utils";
import { todoistApi, type ReportOffer, type TodoistMapping, type TodoistProject, type TodoistStatus } from "./api";

export function Switch({
  on,
  onChange,
  label,
  disabled,
}: {
  on: boolean;
  onChange: (v: boolean) => void;
  label: string;
  disabled?: boolean;
}) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={on}
      aria-label={label}
      disabled={disabled}
      onClick={() => onChange(!on)}
      className={cn(
        "relative h-5 w-9 shrink-0 rounded-full border transition-colors disabled:opacity-40",
        on ? "border-[#7c9cff]/50 bg-[#7c9cff]/35" : "border-white/10 bg-white/[0.06]",
      )}
    >
      <motion.span
        className="absolute top-0.5 left-0.5 size-[14px] rounded-full bg-white shadow"
        animate={{ x: on ? 16 : 0 }}
        transition={{ type: "spring", stiffness: 700, damping: 35 }}
      />
    </button>
  );
}

export function SmallButton({
  children,
  onClick,
  disabled,
  tone = "default",
  title,
}: {
  children: React.ReactNode;
  onClick?: () => void;
  disabled?: boolean;
  tone?: "default" | "primary" | "danger";
  title?: string;
}) {
  return (
    <button
      type="button"
      title={title}
      onClick={onClick}
      disabled={disabled}
      className={cn(
        "flex items-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-[12px] transition-colors disabled:pointer-events-none disabled:opacity-40",
        tone === "primary" && "border-[#7c9cff]/40 bg-[#7c9cff]/15 text-white/90 hover:bg-[#7c9cff]/25",
        tone === "danger" && "border-white/[0.08] text-white/45 hover:border-red-400/30 hover:text-red-300",
        tone === "default" && "border-white/[0.08] text-white/60 hover:border-white/15 hover:text-white/90",
      )}
    >
      {children}
    </button>
  );
}

const AUTO = "__auto__";
const NONE = "__none__";

export function MappingTable({
  status,
  projects,
  onStatus,
}: {
  status: TodoistStatus;
  projects: TodoistProject[];
  onStatus: (s: TodoistStatus) => void;
}) {
  const [busy, setBusy] = useState<string | null>(null);

  const change = async (row: TodoistMapping, value: string) => {
    setBusy(row.project_id);
    try {
      onStatus(
        value === AUTO
          ? await todoistApi.autoMap(row.project_id)
          : await todoistApi.setMapping(row.project_id, value === NONE ? null : value),
      );
    } catch (e) {
      toast.error("Couldn't update the mapping", { description: String((e as Error).message) });
    } finally {
      setBusy(null);
    }
  };

  if (!status.mappings.length) return <p className="text-[12px] text-white/35">No TanayOS projects yet.</p>;

  return (
    <div className="overflow-hidden rounded-lg border border-white/[0.06]">
      <table className="w-full text-left text-[12.5px]">
        <thead className="bg-white/[0.02] text-[11px] tracking-wide text-white/35 uppercase">
          <tr>
            <th className="px-3 py-2 font-medium">TanayOS project</th>
            <th className="px-3 py-2 font-medium">Todoist project</th>
          </tr>
        </thead>
        <tbody>
          {status.mappings.map((row) => {
            const known = projects.some((p) => p.id === row.todoist_project_id);
            return (
              <tr key={row.project_id} className="border-t border-white/[0.05]">
                <td className="px-3 py-2 text-white/80">{row.project_name}</td>
                <td className="px-3 py-1.5">
                  <select
                    aria-label={`Todoist project for ${row.project_name}`}
                    value={row.todoist_project_id ?? NONE}
                    disabled={busy === row.project_id || !status.connected}
                    onChange={(e) => change(row, e.target.value)}
                    className="w-full max-w-[280px] rounded-md border border-white/[0.08] bg-[#0d0f14] px-2 py-1 text-[12.5px] text-white/80 outline-none focus:border-[#7c9cff]/50 disabled:opacity-50"
                  >
                    <option value={NONE}>
                      {status.settings.auto_map_projects ? `Auto: TanayOS / ${row.project_name} (on first task)` : "Inbox (not mapped)"}
                    </option>
                    <option value={AUTO}>Create “TanayOS / {row.project_name}” now</option>
                    {row.todoist_project_id && !known && (
                      <option value={row.todoist_project_id}>{row.todoist_project_name ?? row.todoist_project_id}</option>
                    )}
                    {projects.map((p) => (
                      <option key={p.id} value={p.id}>
                        {p.path}
                      </option>
                    ))}
                  </select>
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

export function ReportOffers({
  offers,
  connected,
  onChanged,
}: {
  offers: ReportOffer[];
  connected: boolean;
  onChanged: () => void;
}) {
  const [busy, setBusy] = useState<string | null>(null);
  if (!offers.length) return null;

  const add = async (offer: ReportOffer, keys?: string[]) => {
    setBusy(offer.project_id + (keys?.[0] ?? ""));
    try {
      const r = await todoistApi.fromReport(offer.project_id, keys);
      toast.success(`Added ${r.created.length} task${r.created.length === 1 ? "" : "s"} to Todoist`);
      onChanged();
    } catch (e) {
      toast.error("Couldn't add to Todoist", { description: String((e as Error).message) });
    } finally {
      setBusy(null);
    }
  };

  return (
    <div className="space-y-3">
      {offers.map((offer) => (
        <div key={offer.project_id} className="rounded-lg border border-amber-300/15 bg-amber-300/[0.03] p-3">
          <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
            <div className="text-[12.5px] text-white/80">
              <span className="font-medium">{offer.project_name}</span>
              <span className="text-white/40"> — Claude couldn&apos;t fix {offer.pending} item{offer.pending === 1 ? "" : "s"}</span>
            </div>
            <SmallButton tone="primary" disabled={!connected || busy !== null} onClick={() => add(offer)}>
              <ListPlus className="size-3.5" /> Add all {offer.pending}
            </SmallButton>
          </div>
          <ul className="space-y-1.5">
            {offer.items.map((it) => (
              <li key={it.key} className="flex items-start justify-between gap-3 text-[12px]">
                <div className="min-w-0">
                  <div className={cn("text-white/75", it.added && "text-white/35 line-through")}>{it.title}</div>
                  <div className="text-white/40">{it.blocker}</div>
                </div>
                {it.added ? (
                  it.url && (
                    <a href={it.url} target="_blank" rel="noreferrer" className="flex shrink-0 items-center gap-1 text-[#9db3ff] hover:underline">
                      Open <ExternalLink className="size-3" />
                    </a>
                  )
                ) : (
                  <SmallButton disabled={!connected || busy !== null} onClick={() => add(offer, [it.key])}>
                    <Wand2 className="size-3" /> Add
                  </SmallButton>
                )}
              </li>
            ))}
          </ul>
        </div>
      ))}
    </div>
  );
}
