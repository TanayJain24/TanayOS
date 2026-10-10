"use client";

import { useState } from "react";
import Link from "next/link";
import { toast } from "sonner";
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
  Loader2,
  PanelRight,
  Send,
  TriangleAlert,
  X,
} from "lucide-react";
import { sendBackToClaude, setReportVerdict } from "@/lib/actions";
import { verifyOnStaging } from "@/lib/extension";
import { launchHref } from "@/lib/launch";
import { hostOf, verifyTarget } from "@/lib/ship";
import { notifyError } from "@/lib/notify";
import { reportCounts, verdictOf } from "@/lib/progress";
import type { Project, ReportItem, ReviewVerdict, SendBackResult, ShipLink, ShipReport, ShipState } from "@/lib/types";
import { cn } from "@/lib/utils";
import { useEffects } from "@/lib/effects";
import { play } from "@/lib/sound";
import { useBurst } from "@/components/chat/burst";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";

const GREEN = "#4ade80";
const AMBER = "#fbbf24";
const NEEDS_WORK = "#f59e0b";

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

export function LinkButtons({ links, size = "lg", projectId }: { links: ShipLink[]; size?: "lg" | "sm"; projectId?: string }) {
  if (!links.length) return null;
  return (
    <div className={cn("grid gap-2", size === "lg" && links.length > 1 && "sm:grid-cols-2")}>
      {links.map((l, i) => (
        <a
          key={l.url}
          href={projectId ? launchHref(projectId, l.url) : l.url}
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

/** "Verify on staging" (or the local URL): hands off to the TanayOS Verify extension when installed, else a new tab. */
export function VerifyStagingButton({
  projectId,
  ship,
  project,
  size = "sm",
  className,
  onOpened,
}: {
  projectId: string;
  ship: ShipState;
  project?: Project;
  size?: "sm" | "xs";
  className?: string;
  onOpened?: () => void;
}) {
  const target = verifyTarget(ship, project?.staging_url);
  if (!target) return null;
  return (
    <Button
      size={size}
      className={cn("bg-[#a78bfa] text-black hover:bg-[#a78bfa]/85", className)}
      title={target.url}
      onClick={() => {
        verifyOnStaging(target.url, projectId); // synchronous in the click handler
        onOpened?.();
      }}
    >
      <PanelRight /> {target.label}
    </Button>
  );
}

function VerdictToggle({
  active,
  color,
  onClick,
  label,
  children,
  burst: burstColor,
  sound,
}: {
  active: boolean;
  color: string;
  onClick: () => void;
  label: string;
  children: React.ReactNode;
  /** Particle color when it turns on. */
  burst?: string;
  sound?: "pop" | "thud";
}) {
  const [burst, fire] = useBurst();
  const fx = useEffects();
  return (
    <motion.button
      type="button"
      aria-pressed={active}
      aria-label={label}
      title={active ? `${label} — click again to clear` : label}
      onClick={() => {
        if (!active) {
          fire(burstColor ?? color);
          if (sound) play(sound);
        }
        onClick();
      }}
      whileTap={fx.on ? { scale: 0.82 } : undefined}
      animate={fx.on && active ? { scale: [1, 1.18, 1] } : { scale: 1 }}
      transition={{ duration: 0.32, ease: "easeOut" }}
      className={cn(
        "relative inline-flex h-6 min-w-7 items-center justify-center gap-1 rounded-md border px-1.5 font-mono text-[10.5px] whitespace-nowrap transition-colors",
        active ? "font-medium text-black" : "border-white/10 text-white/55 hover:border-white/25 hover:text-white/85",
      )}
      style={active ? { background: color, borderColor: color, boxShadow: `0 0 10px -3px ${color}` } : undefined}
    >
      {children}
      {burst}
    </motion.button>
  );
}

function NoteField({ initial, onSave }: { initial: string; onSave: (note: string) => void }) {
  const [draft, setDraft] = useState(initial);
  const save = () => {
    if (draft.trim() !== initial.trim()) onSave(draft.trim());
  };
  return (
    <input
      value={draft}
      onChange={(e) => setDraft(e.target.value)}
      onBlur={save}
      onKeyDown={(e) => {
        if (e.key === "Enter") (e.target as HTMLInputElement).blur();
      }}
      placeholder="What's still wrong? (sent to Claude)"
      aria-label="Note for Claude"
      className="mt-1.5 h-7 w-full rounded-md border border-[#f59e0b]/30 bg-black/30 px-2 text-[12px] text-white/85 outline-none placeholder:text-white/30 focus:border-[#f59e0b]/60"
    />
  );
}

/** One checklist item, dense: bold one-line title + one muted how-to-verify line (2-line clamp, click to expand)
 * + ✓/✗. What Claude changed (detail + files) sits behind a collapsed "details" toggle; ✗ adds a note field. */
function VerifyRow({
  item,
  onVerdict,
}: {
  item: ReportItem;
  onVerdict: (verdict: ReviewVerdict, note?: string) => void;
}) {
  const [verifyOpen, setVerifyOpen] = useState(false);
  const [details, setDetails] = useState(false);
  const v = verdictOf(item);
  const done = v === "fixed";
  const bad = v === "needs_work";
  const hasDetails = !!(item.detail || item.files.length);
  return (
    <li
      className={cn(
        "rounded-md border px-2.5 py-1.5 transition-colors",
        done ? "border-transparent bg-white/[0.015]" : bad ? "" : "border-white/[0.06] bg-white/[0.025] hover:border-white/[0.12]",
      )}
      style={bad ? { borderColor: `${NEEDS_WORK}40`, background: `${NEEDS_WORK}0a` } : undefined}
    >
      <div className="flex items-start gap-2">
        <span
          className={cn("mt-[3px] flex size-[15px] shrink-0 items-center justify-center rounded-[4px] border", v === "unchecked" ? "border-white/25" : "border-transparent")}
          style={done ? { background: GREEN } : bad ? { background: NEEDS_WORK } : undefined}
          aria-hidden
        >
          {done && <Check className="size-2.5 text-black" strokeWidth={3} />}
          {bad && <X className="size-2.5 text-black" strokeWidth={3} />}
        </span>
        <span className="min-w-0 flex-1">
          <span
            title={item.title}
            className={cn("block truncate text-[12.5px] leading-snug font-medium", done ? "text-white/40 line-through decoration-white/20" : "text-white/90")}
          >
            {item.title}
          </span>
          {item.how_to_verify && (
            <button
              type="button"
              onClick={() => setVerifyOpen((o) => !o)}
              title={verifyOpen ? undefined : item.how_to_verify}
              className={cn(
                "block w-full text-left text-[11.5px] leading-snug text-white/45 hover:text-white/65",
                !verifyOpen && "line-clamp-2",
                done && "text-white/30",
              )}
            >
              {item.how_to_verify}
            </button>
          )}
          {hasDetails && (
            <button
              type="button"
              onClick={() => setDetails((d) => !d)}
              aria-expanded={details}
              className="mt-0.5 inline-flex items-center gap-0.5 font-mono text-[10px] text-white/30 hover:text-white/60"
            >
              <ChevronRight className={cn("size-2.5 transition-transform", details && "rotate-90")} /> details
            </button>
          )}
          {details && (
            <span className="mt-1 block space-y-1">
              {item.detail && <span className="block text-[11.5px] leading-snug text-white/55">{item.detail}</span>}
              {item.files.length > 0 && <Files files={item.files} />}
            </span>
          )}
        </span>
        <span className="flex shrink-0 items-center gap-1">
          <VerdictToggle active={done} color={GREEN} burst={GREEN} sound="pop" label="Fixed" onClick={() => onVerdict(done ? "unchecked" : "fixed")}>
            <Check className="size-3" strokeWidth={2.5} />
          </VerdictToggle>
          <VerdictToggle active={bad} color={NEEDS_WORK} burst="#f87171" sound="thud" label="Needs work" onClick={() => onVerdict(bad ? "unchecked" : "needs_work")}>
            <X className="size-3" strokeWidth={2.5} />
          </VerdictToggle>
        </span>
      </div>
      {bad && (
        <div className="pl-[23px]">
          <NoteField initial={item.note ?? ""} onSave={(note) => onVerdict("needs_work", note)} />
        </div>
      )}
    </li>
  );
}

/** "Send N back to Claude": a follow-up run for every needs_work item. */
function SendBack({ projectId, ship, count }: { projectId: string; ship: ShipState; count: number }) {
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<SendBackResult | null>(null);
  const send = async () => {
    setBusy(true);
    try {
      const r = await sendBackToClaude(projectId);
      setResult(r);
      toast.success(
        r.status === "started"
          ? `Sent ${r.items} item${r.items === 1 ? "" : "s"} back to Claude — follow-up run started`
          : `Sent ${r.items} item${r.items === 1 ? "" : "s"} back — queued${r.position ? ` (#${r.position})` : ""} behind the running agent`,
      );
    } catch (err) {
      notifyError("Couldn't send them back to Claude", err);
    } finally {
      setBusy(false);
    }
  };
  // the server sets sent_back once a follow-up run for these items started (or is queued)
  if (ship.sent_back || result) {
    return (
      <div className="mt-2.5 flex flex-wrap items-center gap-2 font-mono text-[11px] text-white/55">
        <Send className="size-3.5" style={{ color: NEEDS_WORK }} />
        <span>
          Sent back to Claude
          {result?.status === "queued" ? ` · queued${result.position ? ` #${result.position}` : ""} — starts when the folder frees up` : ""}
        </span>
        {(result?.agent_id ?? ship.agent_id) && (
          <Link href={`/agents/${result?.agent_id ?? ship.agent_id}`} className="text-[#c4b5fd] hover:underline">
            view agent
          </Link>
        )}
      </div>
    );
  }
  return (
    <div className="mt-2.5 flex flex-wrap items-center gap-2.5">
      <Button
        size="sm"
        disabled={busy}
        onClick={() => void send()}
        className="text-black hover:brightness-110"
        style={{ background: NEEDS_WORK }}
      >
        {busy ? <Loader2 className="animate-spin" /> : <Send />} Send {count} back to Claude
      </Button>
    </div>
  );
}

/** Links + verdict checklist of fixed items (✓ fixed / ✗ needs work + note) + not-fixed blockers + notes. */
export function VerifyChecklist({ projectId, ship, project, showLinks = true }: { projectId: string; ship: ShipState; project?: Project; showLinks?: boolean }) {
  const [hideDone, setHideDone] = useState(false);
  const report = ship.report;
  const links = shipLinks(ship, project);
  const counts = reportCounts(report);
  const { fixed, verified, needsWork } = counts;
  const pctOk = fixed ? (verified / fixed) * 100 : 0;
  const pctBad = fixed ? (needsWork / fixed) * 100 : 0;
  const all = fixed > 0 && verified === fixed;

  const setVerdict = (index: number, verdict: ReviewVerdict, note?: string) =>
    setReportVerdict(projectId, "fixed", index, verdict, note).catch((err) => notifyError("Couldn't save that verdict", err));

  return (
    <div className="space-y-4">
      {showLinks && links.length > 0 && (
        <div className="space-y-2">
          {report && fixed > 0 && (
            <div className="flex flex-wrap items-center gap-2">
              <VerifyStagingButton projectId={projectId} ship={ship} project={project} />
              <span className="text-[11.5px] text-white/40">Opens the site — tick each fix off right there in the side panel.</span>
            </div>
          )}
          <LinkButtons links={links} projectId={projectId} />
        </div>
      )}

      {report && fixed > 0 && (
        <div>
          <div className="mb-2 flex flex-wrap items-center gap-x-3 gap-y-1">
            <ListChecks className="size-4 shrink-0" style={{ color: all ? GREEN : "#a78bfa" }} />
            <span className="text-[13px] font-medium text-white/90">Things to verify</span>
            <span className={cn("font-mono text-[11px] tabular-nums", all ? "text-[#86efac]" : "text-white/55")}>
              {verified}/{fixed} verified
              {needsWork > 0 && <span style={{ color: NEEDS_WORK }}> · {needsWork} need{needsWork === 1 ? "s" : ""} work</span>}
            </span>
            {verified > 0 && !all && (
              <button type="button" onClick={() => setHideDone((h) => !h)} className="ml-auto font-mono text-[10.5px] text-white/35 hover:text-white/70">
                {hideDone ? "show verified" : "hide verified"}
              </button>
            )}
          </div>
          <div className="mb-2.5 flex h-1 overflow-hidden rounded-full bg-white/[0.06]">
            <div className="h-full transition-[width] duration-500" style={{ width: `${pctOk}%`, background: all ? GREEN : "#a78bfa" }} />
            <div className="h-full transition-[width] duration-500" style={{ width: `${pctBad}%`, background: NEEDS_WORK }} />
          </div>
          <ul className="space-y-1">
            {report.fixed.map((it, i) =>
              hideDone && verdictOf(it) === "fixed" ? null : (
                <VerifyRow key={i} item={it} onVerdict={(verdict, note) => void setVerdict(i, verdict, note)} />
              ),
            )}
          </ul>
          {all && (
            <p className="mt-2 flex items-center gap-1.5 text-[12px] text-[#86efac]">
              <CircleCheckBig className="size-3.5" /> Everything checked out.
            </p>
          )}
          {needsWork > 0 && <SendBack projectId={projectId} ship={ship} count={needsWork} />}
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
  const { fixed, notFixed, verified, needsWork } = reportCounts(r);
  const pushed = ["pushed", "promoting", "promoted"].includes(ship.stage);
  return (
    <div className="mt-2.5 flex flex-wrap items-center gap-x-3 gap-y-1.5 rounded-lg border border-white/[0.05] bg-black/20 px-2.5 py-2">
      {r.summary && <span className="min-w-0 basis-full truncate text-[12px] text-white/65 sm:basis-auto sm:flex-1">{r.summary}</span>}
      <span className="flex items-center gap-2.5 font-mono text-[11px]">
        <span style={{ color: GREEN }}>{fixed} fixed</span>
        {notFixed > 0 && <span style={{ color: AMBER }}>{notFixed} not fixed</span>}
        {pushed && fixed > 0 && <span className="text-white/50">{verified}/{fixed} verified</span>}
        {needsWork > 0 && (
          <span style={{ color: NEEDS_WORK }}>
            {needsWork} need{needsWork === 1 ? "s" : ""} work
          </span>
        )}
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
          <DialogDescription>Open the site and mark each fix ✓ fixed or ✗ needs work as you check it.</DialogDescription>
        </DialogHeader>
        <VerifyChecklist projectId={project.id} ship={ship} project={project} />
        {promoteHint && <p className="text-[11.5px] text-[#fbbf24]/85">{promoteHint}</p>}
      </DialogContent>
    </Dialog>
  );
}
