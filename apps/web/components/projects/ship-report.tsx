"use client";

import { useState } from "react";
import { AnimatePresence, motion } from "framer-motion";
import {
  Ban,
  Check,
  ChevronRight,
  CircleCheckBig,
  ExternalLink,
  FileWarning,
  GitCommitHorizontal,
  Info,
  ListChecks,
  TriangleAlert,
} from "lucide-react";
import { checkReportItem } from "@/lib/actions";
import { hostOf } from "@/lib/ship";
import { notifyError } from "@/lib/notify";
import { reportCounts } from "@/lib/progress";
import type { Project, ReportItem, ShipLink, ShipReport, ShipState } from "@/lib/types";
import { cn } from "@/lib/utils";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";

const GREEN = "#4ade80";
const AMBER = "#fbbf24";

/** Links to show after a push: the server's list, else localhost + the project's staging URL. */
export function shipLinks(ship: ShipState, project?: Project): ShipLink[] {
  if (ship.links?.length) return ship.links;
  const out: ShipLink[] = [];
  if (project?.staging_url) out.push({ label: "Staging", url: project.staging_url });
  if (ship.local_url && ship.local_url !== project?.staging_url) out.push({ label: "Local", url: ship.local_url });
  return out;
}

/* ------------------------------- bits ------------------------------- */

function Files({ files, max = 3 }: { files: string[]; max?: number }) {
  if (!files.length) return null;
  return (
    <span className="flex flex-wrap gap-1">
      {files.slice(0, max).map((f) => (
        <span key={f} className="rounded border border-white/[0.07] bg-black/25 px-1.5 py-px font-mono text-[10px] text-white/45" title={f}>
          {f.split("/").slice(-2).join("/")}
        </span>
      ))}
      {files.length > max && <span className="px-1 font-mono text-[10px] text-white/30">+{files.length - max}</span>}
    </span>
  );
}

function GroupHeader({
  open,
  onToggle,
  color,
  icon,
  title,
  count,
  right,
}: {
  open: boolean;
  onToggle: () => void;
  color: string;
  icon: React.ReactNode;
  title: string;
  count: number;
  right?: React.ReactNode;
}) {
  return (
    <button type="button" onClick={onToggle} aria-expanded={open} className="group flex w-full items-center gap-2 py-1 text-left">
      <ChevronRight className={cn("size-3.5 text-white/30 transition-transform group-hover:text-white/60", open && "rotate-90")} />
      <span style={{ color }}>{icon}</span>
      <span className="text-[13px] font-medium text-white/85">{title}</span>
      <span className="rounded-full px-1.5 py-px font-mono text-[10px] tabular-nums" style={{ color, background: `${color}14` }}>
        {count}
      </span>
      {right && <span className="ml-auto">{right}</span>}
    </button>
  );
}

function Collapse({ open, children }: { open: boolean; children: React.ReactNode }) {
  return (
    <AnimatePresence initial={false}>
      {open && (
        <motion.div
          initial={{ height: 0, opacity: 0 }}
          animate={{ height: "auto", opacity: 1 }}
          exit={{ height: 0, opacity: 0 }}
          transition={{ duration: 0.18 }}
          className="overflow-hidden"
        >
          {children}
        </motion.div>
      )}
    </AnimatePresence>
  );
}

/** A one-line row that expands to detail / files / how to verify. */
function FixedRow({ item }: { item: ReportItem }) {
  const [open, setOpen] = useState(false);
  const more = !!(item.detail || item.files.length || item.how_to_verify);
  return (
    <li className="rounded-md hover:bg-white/[0.02]">
      <button
        type="button"
        disabled={!more}
        onClick={() => setOpen((o) => !o)}
        className="flex w-full items-start gap-2 px-2 py-1 text-left disabled:cursor-default"
      >
        <Check className="mt-0.5 size-3.5 shrink-0" style={{ color: GREEN }} strokeWidth={2.5} />
        <span className="min-w-0 flex-1 text-[12.5px] leading-snug text-white/80">{item.title}</span>
        {more && <ChevronRight className={cn("mt-0.5 size-3 shrink-0 text-white/25 transition-transform", open && "rotate-90")} />}
      </button>
      <Collapse open={open}>
        <div className="space-y-1.5 pr-2 pb-2 pl-7.5 text-[12px] text-white/55">
          {item.detail && <p className="leading-relaxed">{item.detail}</p>}
          {item.how_to_verify && (
            <p className="leading-relaxed text-white/45">
              <span className="font-mono text-[10px] tracking-wider text-white/30 uppercase">verify </span>
              {item.how_to_verify}
            </p>
          )}
          <Files files={item.files} max={6} />
        </div>
      </Collapse>
    </li>
  );
}

function NotFixedList({ items }: { items: ReportItem[] }) {
  return (
    <ul className="space-y-1.5">
      {items.map((it, i) => (
        <li key={i} className="rounded-lg border px-3 py-2" style={{ borderColor: `${AMBER}26`, background: `${AMBER}08` }}>
          <div className="flex items-start gap-2">
            <Ban className="mt-0.5 size-3.5 shrink-0" style={{ color: AMBER }} />
            <div className="min-w-0 flex-1">
              <div className="text-[12.5px] leading-snug text-white/85">{it.title}</div>
              {it.blocker && (
                <div className="mt-1 text-[12px] leading-relaxed" style={{ color: `${AMBER}dd` }}>
                  <span className="font-mono text-[10px] tracking-wider uppercase opacity-70">blocked · </span>
                  {it.blocker}
                </div>
              )}
              {it.detail && <div className="mt-1 text-[11.5px] leading-relaxed text-white/45">{it.detail}</div>}
              {it.files.length > 0 && (
                <div className="mt-1.5">
                  <Files files={it.files} />
                </div>
              )}
            </div>
          </div>
        </li>
      ))}
    </ul>
  );
}

function Notes({ notes }: { notes: string[] }) {
  if (!notes.length) return null;
  return (
    <ul className="space-y-1">
      {notes.map((n, i) => (
        <li key={i} className="flex items-start gap-2 text-[12px] leading-relaxed text-white/60">
          <Info className="mt-0.5 size-3.5 shrink-0 text-[#7c9cff]" />
          <span className="min-w-0">{n}</span>
        </li>
      ))}
    </ul>
  );
}

export function PreexistingCallout({ files, className }: { files: string[]; className?: string }) {
  if (!files.length) return null;
  return (
    <div className={cn("flex items-start gap-2.5 rounded-lg border px-3 py-2.5", className)} style={{ borderColor: `${AMBER}30`, background: `${AMBER}0a` }}>
      <FileWarning className="mt-0.5 size-4 shrink-0" style={{ color: AMBER }} />
      <div className="min-w-0 text-[12px] leading-relaxed text-white/70">
        <span className="text-white/85">You had uncommitted changes in: </span>
        <span className="font-mono text-[11px] break-words text-white/60">{files.join(", ")}</span>
        <div className="text-[11px] text-white/40">They were there before the agent started — check they didn&apos;t end up in its commits.</div>
      </div>
    </div>
  );
}

/* ----------------------------- review (pre-push) ----------------------------- */

/** Ready-to-push report: summary, fixed (collapsible), not fixed with blockers, notes, commits. */
export function ReportReview({ report, compact = false }: { report: ShipReport; compact?: boolean }) {
  const many = report.fixed.length > 8;
  const [fixedOpen, setFixedOpen] = useState(!compact && !many);
  const [showAll, setShowAll] = useState(false);
  const [commitsOpen, setCommitsOpen] = useState(false);
  const fixed = showAll ? report.fixed : report.fixed.slice(0, 10);

  return (
    <div className="space-y-3">
      {report.summary && <p className="text-[13px] leading-relaxed text-white/75">{report.summary}</p>}

      {report.fixed.length > 0 && (
        <div>
          <GroupHeader
            open={fixedOpen}
            onToggle={() => setFixedOpen((o) => !o)}
            color={GREEN}
            icon={<CircleCheckBig className="size-3.5" />}
            title="Fixed"
            count={report.fixed.length}
          />
          <Collapse open={fixedOpen}>
            <ul className="mt-0.5 ml-1.5 border-l border-white/[0.06] pl-1.5">
              {fixed.map((it, i) => (
                <FixedRow key={i} item={it} />
              ))}
            </ul>
            {report.fixed.length > fixed.length && (
              <button type="button" onClick={() => setShowAll(true)} className="mt-1 ml-5 font-mono text-[11px] text-white/40 hover:text-white/75">
                Show all {report.fixed.length}
              </button>
            )}
          </Collapse>
        </div>
      )}

      {report.not_fixed.length > 0 && (
        <div>
          <div className="mb-1.5 flex items-center gap-2 py-1">
            <TriangleAlert className="ml-5.5 size-3.5" style={{ color: AMBER }} />
            <span className="text-[13px] font-medium text-white/85">Not fixed</span>
            <span className="rounded-full px-1.5 py-px font-mono text-[10px] tabular-nums" style={{ color: AMBER, background: `${AMBER}14` }}>
              {report.not_fixed.length}
            </span>
          </div>
          <NotFixedList items={report.not_fixed} />
        </div>
      )}

      <Notes notes={report.notes} />

      {report.commits.length > 0 && (
        <div>
          <GroupHeader
            open={commitsOpen}
            onToggle={() => setCommitsOpen((o) => !o)}
            color="#ff8a5c"
            icon={<GitCommitHorizontal className="size-3.5" />}
            title="Commits"
            count={report.commits.length}
          />
          <Collapse open={commitsOpen}>
            <ul className="mt-1 ml-5.5 space-y-0.5 font-mono text-[11px]">
              {report.commits.map((c, i) => {
                const [sha, ...rest] = c.split(" ");
                return (
                  <li key={i} className="flex gap-2 text-white/60">
                    <span className="text-[#ff8a5c]/80">{sha}</span>
                    <span className="min-w-0 truncate">{rest.join(" ")}</span>
                  </li>
                );
              })}
            </ul>
          </Collapse>
        </div>
      )}
    </div>
  );
}

/* ------------------------------ verify (post-push) ------------------------------ */

export function LinkButtons({ links, size = "lg" }: { links: ShipLink[]; size?: "lg" | "sm" }) {
  if (!links.length) return null;
  return (
    <div className={cn("grid gap-2", size === "lg" && links.length > 1 && "sm:grid-cols-2")}>
      {links.map((l, i) => (
        <a
          key={l.url}
          href={l.url}
          target="_blank"
          rel="noreferrer"
          className={cn(
            "group flex items-center gap-3 rounded-xl border transition-all",
            size === "lg" ? "px-3.5 py-2.5" : "px-2.5 py-1.5",
            i === 0
              ? "border-[#a78bfa]/40 bg-[#a78bfa]/[0.12] text-white hover:border-[#a78bfa]/70 hover:bg-[#a78bfa]/20 hover:shadow-[0_0_24px_-6px_#a78bfa]"
              : "border-white/10 bg-white/[0.04] text-white/85 hover:border-white/20 hover:bg-white/[0.07]",
          )}
        >
          <ExternalLink className={cn("shrink-0", size === "lg" ? "size-4" : "size-3.5", i === 0 ? "text-[#c4b5fd]" : "text-white/50")} />
          <span className="min-w-0 flex-1">
            <span className={cn("block font-medium", size === "lg" ? "text-[13.5px]" : "text-[12px]")}>Open {l.label}</span>
            {size === "lg" && <span className="block truncate font-mono text-[10.5px] text-white/40">{hostOf(l.url)}</span>}
          </span>
          <ChevronRight className="size-3.5 text-white/30 transition-transform group-hover:translate-x-0.5" />
        </a>
      ))}
    </div>
  );
}

function VerifyRow({ item, onToggle }: { item: ReportItem; onToggle: (checked: boolean) => void }) {
  const c = item.checked;
  return (
    <li>
      <label
        className={cn(
          "flex cursor-pointer items-start gap-3 rounded-lg border px-3 py-2.5 transition-colors select-none",
          c ? "border-transparent bg-white/[0.015]" : "border-white/[0.06] bg-white/[0.025] hover:border-white/[0.12] hover:bg-white/[0.04]",
        )}
      >
        <input type="checkbox" className="peer sr-only" checked={c} onChange={(e) => onToggle(e.target.checked)} />
        <span
          className={cn(
            "mt-px flex size-[18px] shrink-0 items-center justify-center rounded-[5px] border transition-all peer-focus-visible:ring-2 peer-focus-visible:ring-white/40",
            c ? "border-transparent" : "border-white/25",
          )}
          style={c ? { background: GREEN, boxShadow: `0 0 10px -2px ${GREEN}` } : undefined}
        >
          {c && <Check className="size-3 text-black" strokeWidth={3} />}
        </span>
        <span className="min-w-0 flex-1">
          <span className={cn("block text-[13px] leading-snug", c ? "text-white/40 line-through decoration-white/20" : "text-white/90")}>{item.title}</span>
          {!c && item.how_to_verify && <span className="mt-1 block text-[12px] leading-relaxed text-white/50">{item.how_to_verify}</span>}
          {!c && item.files.length > 0 && (
            <span className="mt-1.5 block">
              <Files files={item.files} />
            </span>
          )}
        </span>
      </label>
    </li>
  );
}

/** Links + clickable checklist of fixed items + not-fixed blockers + notes. */
export function VerifyChecklist({ projectId, ship, project, showLinks = true }: { projectId: string; ship: ShipState; project?: Project; showLinks?: boolean }) {
  const [hideDone, setHideDone] = useState(false);
  const report = ship.report;
  const links = shipLinks(ship, project);
  const { fixed, verified } = reportCounts(report);
  const pct = fixed ? (verified / fixed) * 100 : 0;
  const all = fixed > 0 && verified === fixed;

  const toggle = (index: number, checked: boolean) =>
    checkReportItem(projectId, "fixed", index, checked).catch((err) => notifyError("Couldn't save that tick", err));

  return (
    <div className="space-y-4">
      {showLinks && <LinkButtons links={links} />}

      {report && fixed > 0 && (
        <div>
          <div className="mb-2 flex items-center gap-3">
            <ListChecks className="size-4 shrink-0" style={{ color: all ? GREEN : "#a78bfa" }} />
            <span className="text-[13px] font-medium text-white/90">Things to verify</span>
            <span className={cn("font-mono text-[11px] tabular-nums", all ? "text-[#86efac]" : "text-white/55")}>
              {verified}/{fixed} verified
            </span>
            {verified > 0 && !all && (
              <button type="button" onClick={() => setHideDone((h) => !h)} className="ml-auto font-mono text-[10.5px] text-white/35 hover:text-white/70">
                {hideDone ? "show verified" : "hide verified"}
              </button>
            )}
          </div>
          <div className="mb-2.5 h-1 overflow-hidden rounded-full bg-white/[0.06]">
            <div className="h-full rounded-full transition-[width] duration-500" style={{ width: `${pct}%`, background: all ? GREEN : "#a78bfa" }} />
          </div>
          <ul className="space-y-1.5">
            {report.fixed.map((it, i) =>
              hideDone && it.checked ? null : <VerifyRow key={i} item={it} onToggle={(checked) => void toggle(i, checked)} />,
            )}
          </ul>
          {all && (
            <p className="mt-2 flex items-center gap-1.5 text-[12px] text-[#86efac]">
              <CircleCheckBig className="size-3.5" /> Everything checked out.
            </p>
          )}
        </div>
      )}

      {report && report.not_fixed.length > 0 && (
        <div>
          <div className="mb-2 flex items-center gap-2">
            <TriangleAlert className="size-4" style={{ color: AMBER }} />
            <span className="text-[13px] font-medium text-white/90">Not fixed</span>
            <span className="font-mono text-[11px] text-white/45">{report.not_fixed.length}</span>
          </div>
          <NotFixedList items={report.not_fixed} />
        </div>
      )}

      {report && <Notes notes={report.notes} />}
    </div>
  );
}

/** Compact one-liner for the agent page's ship strip. */
export function ReportCompactLine({ ship, onVerify }: { ship: ShipState; onVerify?: () => void }) {
  const r = ship.report;
  if (!r) return null;
  const { fixed, notFixed, verified } = reportCounts(r);
  const pushed = ["pushed", "promoting", "promoted"].includes(ship.stage);
  return (
    <div className="mt-2.5 flex flex-wrap items-center gap-x-3 gap-y-1.5 rounded-lg border border-white/[0.05] bg-black/20 px-2.5 py-2">
      {r.summary && <span className="min-w-0 basis-full truncate text-[12px] text-white/65 sm:basis-auto sm:flex-1">{r.summary}</span>}
      <span className="flex items-center gap-2.5 font-mono text-[11px]">
        <span style={{ color: GREEN }}>{fixed} fixed</span>
        {notFixed > 0 && <span style={{ color: AMBER }}>{notFixed} not fixed</span>}
        {pushed && fixed > 0 && <span className="text-white/50">{verified}/{fixed} verified</span>}
      </span>
      {pushed && onVerify && (
        <button
          type="button"
          onClick={onVerify}
          className="inline-flex items-center gap-1 rounded-md border border-[#a78bfa]/30 bg-[#a78bfa]/10 px-2 py-0.5 text-[11px] text-[#c4b5fd] hover:bg-[#a78bfa]/20"
        >
          <ListChecks className="size-3" /> Verify
        </button>
      )}
    </div>
  );
}

export function VerifyDialog({
  open,
  onOpenChange,
  project,
  ship,
  promoteHint,
}: {
  open: boolean;
  onOpenChange: (o: boolean) => void;
  project: Project;
  ship: ShipState;
  promoteHint?: string | null;
}) {
  const where = ship.stage === "promoted" ? "production" : (ship.current_branch ?? ship.branch ?? "the remote");
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[88vh] overflow-y-auto border-white/10 bg-[#0d0f14] sm:max-w-xl">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <CircleCheckBig className="size-4 text-[#a78bfa]" /> {project.name} is on {where} — verify it
          </DialogTitle>
          <DialogDescription>Open the site and tick each fix off as you confirm it works.</DialogDescription>
        </DialogHeader>
        <VerifyChecklist projectId={project.id} ship={ship} project={project} />
        {promoteHint && <p className="text-[11.5px] text-[#fbbf24]/85">{promoteHint}</p>}
      </DialogContent>
    </Dialog>
  );
}
