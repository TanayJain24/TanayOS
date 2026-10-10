"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import {
  ArrowRight,
  ChevronRight,
  Circle,
  CircleCheck,
  CircleDashed,
  CircleX,
  ExternalLink,
  FileDiff,
  GitMerge,
  ListChecks,
  ListOrdered,
  Loader2,
  RefreshCw,
  TriangleAlert,
  Upload,
} from "lucide-react";
import { ackShip, loadDevServer, loadShip, openUrl, promoteShip, pushShip, rerunShipChecks } from "@/lib/actions";
import { duration } from "@/lib/format";
import { notifyError } from "@/lib/notify";
import { SHIP_STAGE, effectiveShipConfig, hasShipWorkflow, hostOf } from "@/lib/ship";
import { useStore } from "@/lib/store";
import type { Project, ShipConfig, ShipStage, ShipState, ShipStep } from "@/lib/types";
import { useNow } from "@/lib/use-now";
import { cn } from "@/lib/utils";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Dot } from "@/components/common/status";
import { TaskDoneBadge } from "@/components/shell/task-done";
import { reportCounts } from "@/lib/progress";
import { DevServerControl } from "./dev-server-control";
import { celebrate } from "@/components/chat/burst";
import { LazyDiffSheet } from "@/components/chat/diff-sheet-lazy";
import { play } from "@/lib/sound";
import { PreexistingCallout, ReportCompactLine, ReportReview, VerifyChecklist, VerifyDialog, VerifyStagingButton, shipLinks } from "./ship-report";

const POST_PUSH: ShipStage[] = ["pushed", "promoting", "promoted"];

type Busy = null | "checks" | "push" | "promote" | "dev";

export function ShipPanel({ projectId, compact = false, className }: { projectId: string; compact?: boolean; className?: string }) {
  const project = useStore((s) => s.projects.find((p) => p.id === projectId));
  const ship = useStore((s) => s.ships[projectId]);
  const storedConfig = useStore((s) => s.shipConfigs[projectId]);
  const dev = useStore((s) => s.devServers[projectId]);
  const mode = useStore((s) => s.mode);
  const [busy, setBusy] = useState<Busy>(null);
  const [dialog, setDialog] = useState<null | "push" | "promote" | "verify">(null);
  const [diffOpen, setDiffOpen] = useState(false);

  useEffect(() => {
    if (mode !== "live") return;
    if (!useStore.getState().ships[projectId]) void loadShip(projectId);
    void loadDevServer(projectId);
  }, [projectId, mode]);

  const config = effectiveShipConfig(storedConfig, ship);
  if (!project || !ship || !hasShipWorkflow(config, ship)) return null;

  const run = async (kind: Exclude<Busy, null>, fn: () => Promise<void>, failMsg: string) => {
    setBusy(kind);
    try {
      await fn();
      return true;
    } catch (err) {
      notifyError(failMsg, err);
      return false;
    } finally {
      setBusy(null);
    }
  };

  const meta = SHIP_STAGE[ship.stage];
  const branch = ship.current_branch ?? config?.branch ?? ship.branch ?? "remote";
  const isRepo = project.git?.is_repo !== false;
  // With a config, trust it; without one, infer from what the server reports.
  const showPush = isRepo && (config ? !!config.push_command : ship.can_push || ship.steps.some((s) => s.name === "push"));
  const showPromote = isRepo && (config ? !!config.promote_command : ship.can_promote || ship.steps.some((s) => s.name === "promote"));
  const showChecks = config ? config.checks.length > 0 : ship.steps.length > 0;
  const showDev = !!dev || !!config?.open_local_after;
  // Nothing to show or do: keep the page quiet.
  if (ship.stage === "idle" && !ship.steps.length && !ship.queue.length && !ship.commits_ahead && !showDev) return null;
  const stageBusy = !!meta.busy;
  const canPush = ship.can_push && !stageBusy && busy === null;
  const canPromote = ship.can_promote && !stageBusy && busy === null;
  const promoteLabel = config?.promote_label || "Promote to main";
  const hint = ship.stage === "pushed" && !showPromote ? "Pushed. Open it and tick off each fix as you verify it." : meta.hint;
  const report = ship.report ?? null;
  const postPush = POST_PUSH.includes(ship.stage);
  const counts = reportCounts(report);
  const links = shipLinks(ship, project);
  const hasVerify = postPush && (!!report || links.length > 0);
  const promoteHint =
    showPromote && ship.can_promote && counts.fixed > 0 && counts.verified < counts.fixed
      ? `Verify all items before promoting (${counts.verified}/${counts.fixed} checked).`
      : null;
  const preexisting = ship.stage !== "idle" ? (ship.preexisting_changes ?? []) : [];
  const localReady =
    !!ship.local_url && ["ready_to_push", "pushing", "pushed", "promoting", "promoted", "checks_failed"].includes(ship.stage);
  const taskDone = !!ship.ready_notice;
  // pre-push (or compact) "Verify on staging"; post-push the full panel shows it inside the checklist
  const showVerifyStaging = !!report?.fixed.length && !stageBusy && (compact || !postPush);
  // Opening is always the user's click (window.open inside the handler); it also acknowledges "Task done".
  const openLocal = () => {
    openUrl(ship.local_url, projectId);
    void ackShip(projectId);
  };

  const actions = (
    <div className="flex flex-wrap items-center gap-2">
      {ship.local_url && !(taskDone && !compact) && (
        <Button
          size="sm"
          variant={localReady || taskDone ? "default" : "outline"}
          className={localReady || taskDone ? "bg-[#4ade80] text-black hover:bg-[#4ade80]/85" : undefined}
          onClick={openLocal}
          title={ship.local_url}
        >
          <ExternalLink /> Open {hostOf(ship.local_url)}
        </Button>
      )}
      {showVerifyStaging && !(taskDone && !compact) && <VerifyStagingButton projectId={projectId} ship={ship} project={project} onOpened={() => void ackShip(projectId)} />}
      {hasVerify && (
        <Button
          size="sm"
          variant="outline"
          onClick={() => setDialog("verify")}
          className="border-[#a78bfa]/35 text-[#c4b5fd] hover:bg-[#a78bfa]/10"
        >
          <ListChecks /> Verify
          {counts.fixed > 0 && (
            <span className="font-mono text-[10.5px] text-[#c4b5fd]/70 tabular-nums">
              {counts.verified}/{counts.fixed}
              {counts.needsWork > 0 && <span className="text-[#f59e0b]"> · {counts.needsWork}✗</span>}
            </span>
          )}
        </Button>
      )}
      {showPush && (
        <Button size="sm" variant="outline" disabled={!canPush} onClick={() => setDialog("push")}>
          <Upload /> Push to {branch}
        </Button>
      )}
      {showPromote && (
        <Button
          size="sm"
          variant="outline"
          disabled={!canPromote}
          onClick={() => setDialog("promote")}
          className={canPromote ? "border-[#f87171]/40 text-[#fca5a5] hover:bg-[#f87171]/10" : undefined}
        >
          <GitMerge /> {promoteLabel}
        </Button>
      )}
      {ship.agent_id && ship.stage !== "agent_running" && ship.stage !== "queued" && (
        <Button size="sm" variant="ghost" onClick={() => setDiffOpen(true)} className="text-white/60 hover:text-white">
          <FileDiff /> View diff
        </Button>
      )}
      {promoteHint && !compact && <span className="font-mono text-[10.5px] text-[#fbbf24]/80">{promoteHint}</span>}
      {!compact && showChecks && (
        <Button
          size="sm"
          variant="ghost"
          disabled={stageBusy || busy !== null}
          onClick={() => void run("checks", () => rerunShipChecks(projectId), "Couldn't re-run checks")}
        >
          {busy === "checks" ? <Loader2 className="animate-spin" /> : <RefreshCw />} Re-run checks
        </Button>
      )}
    </div>
  );

  const dialogs = (
    <>
      {showPush && (
        <PushDialog
          open={dialog === "push"}
          onOpenChange={(o) => setDialog(o ? "push" : null)}
          project={project}
          ship={ship}
          config={config}
          branch={branch}
          busy={busy === "push"}
          onConfirm={async () => {
            const ok = await run("push", () => pushShip(projectId), `Push to ${branch} failed`);
            // success → straight into the verify checklist; failure → the pipeline + toast show what happened
            const after = useStore.getState().ships[projectId];
            setDialog(ok && after && (after.report || shipLinks(after, project).length) ? "verify" : null);
          }}
        />
      )}
      <PromoteDialog
        key={dialog === "promote" ? "promote-open" : "promote-closed"}
        open={dialog === "promote"}
        onOpenChange={(o) => setDialog(o ? "promote" : null)}
        project={project}
        config={config}
        label={promoteLabel}
        hint={promoteHint}
        review={counts}
        busy={busy === "promote"}
        onConfirm={async () => {
          const ok = await run("promote", () => promoteShip(projectId), "Promote failed");
          setDialog(null);
          if (ok && useStore.getState().ships[projectId]?.stage !== "failed") {
            // production is live: a short, tasteful celebration (respects the effects level + sound setting)
            celebrate();
            play("celebrate");
          }
        }}
      />
      <VerifyDialog open={dialog === "verify"} onOpenChange={(o) => setDialog(o ? "verify" : null)} project={project} ship={ship} promoteHint={promoteHint} />
      <LazyDiffSheet
        open={diffOpen}
        onOpenChange={setDiffOpen}
        agentId={ship.agent_id ?? null}
        title={`${project.name} · changes`}
        color={project.color ?? undefined}
      />
    </>
  );

  if (compact) {
    return (
      <section className={cn("panel p-3", className)}>
        <div className="mb-2.5 flex flex-wrap items-center gap-x-3 gap-y-1.5">
          <span className="label">ship</span>
          <StagePill stage={ship.stage} />
          {taskDone && <TaskDoneBadge />}
          <span className="min-w-0 flex-1 truncate text-xs text-white/45">{hint}</span>
          <Link href={`/projects/${projectId}`} className="inline-flex items-center gap-1 text-[11px] text-white/50 hover:text-white/85">
            Ship status <ArrowRight className="size-3" />
          </Link>
        </div>
        <div className="mb-3 flex flex-wrap items-center gap-1.5">
          {ship.steps.map((s, i) => (
            <span key={`${s.name}-${i}`} className="flex items-center gap-1.5">
              {i > 0 && <span className="h-px w-2.5 bg-white/10" />}
              <span className="inline-flex items-center gap-1 rounded-md border border-white/[0.06] bg-black/20 px-1.5 py-0.5 font-mono text-[10px] text-white/60">
                <StepIcon status={s.status} className="size-3" />
                {s.name}
              </span>
            </span>
          ))}
        </div>
        <div className="flex flex-wrap items-center justify-between gap-2">
          {actions}
          {showPush && <CommitsLine ship={ship} branch={branch} />}
        </div>
        {report && <ReportCompactLine ship={ship} onVerify={() => setDialog("verify")} />}
        {dialogs}
      </section>
    );
  }

  return (
    <section
      className={cn("panel overflow-hidden", className)}
      style={{ borderColor: taskDone ? "#4ade8070" : ship.stage === "ready_to_push" ? "#4ade8040" : ship.stage === "checks_failed" ? "#fb923c40" : undefined }}
    >
      <div className="flex flex-wrap items-start justify-between gap-3 border-b border-white/[0.05] p-4">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2.5">
            <h2 className="label">Ship{config?.branch ? ` · ${config.branch}` : ""}</h2>
            <StagePill stage={ship.stage} />
            {taskDone && <TaskDoneBadge />}
          </div>
          {taskDone && (
            <div className="mt-2.5 flex flex-wrap items-center gap-2">
              {ship.local_url && (
                <Button size="sm" className="bg-[#4ade80] text-black hover:bg-[#4ade80]/85" onClick={openLocal} title={ship.local_url}>
                  <ExternalLink /> Open {hostOf(ship.local_url)}
                </Button>
              )}
              {!!report?.fixed.length && <VerifyStagingButton projectId={projectId} ship={ship} project={project} onOpened={() => void ackShip(projectId)} />}
              <Button size="sm" variant="ghost" className="text-white/50" onClick={() => void ackShip(projectId)}>
                Dismiss
              </Button>
            </div>
          )}
          <p className="mt-1.5 text-sm text-white/55">{hint}</p>
          <div className="mt-1.5">{showPush && <CommitsLine ship={ship} branch={branch} />}</div>
        </div>
        {showDev && (
          <DevServerControl projectId={projectId} />
        )}
      </div>

      {(showPush || showPromote || showChecks || ship.local_url) && <div className="border-b border-white/[0.05] px-4 py-3">{actions}</div>}

      {preexisting.length > 0 && <PreexistingCallout files={preexisting} className="mx-4 mt-4" />}

      {postPush && (report || links.length > 0) && (
        <div className="border-b border-white/[0.05] p-4">
          <div className="mb-3 flex items-center gap-2">
            <h3 className="label">verify</h3>
            {report?.summary && <span className="min-w-0 truncate text-xs text-white/45">{report.summary}</span>}
          </div>
          <VerifyChecklist projectId={projectId} ship={ship} project={project} />
        </div>
      )}

      {!postPush && report && ship.stage !== "agent_running" && ship.stage !== "queued" && (
        <div className="border-b border-white/[0.05] p-4">
          <h3 className="label mb-2.5">report</h3>
          <ReportReview report={report} />
        </div>
      )}

      <div className="p-4">
        {ship.steps.length ? (
          <Pipeline steps={ship.steps} />
        ) : (
          <p className="text-xs text-white/35">No run yet. Start a coding task and the pipeline appears here.</p>
        )}

        {ship.queue.length > 0 && (
          <div className="mt-4 rounded-lg border border-white/[0.06] bg-black/20 p-3">
            <div className="mb-1.5 flex items-center gap-1.5 font-mono text-[11px] text-white/45">
              <ListOrdered className="size-3.5" /> {ship.queue.length} prompt{ship.queue.length === 1 ? "" : "s"} waiting for the folder
            </div>
            <ol className="space-y-1">
              {ship.queue.map((q, i) => (
                <li key={i} className="flex gap-2 text-xs text-white/60">
                  <span className="font-mono text-white/25">{i + 1}.</span>
                  <span className="min-w-0 truncate">{q}</span>
                </li>
              ))}
            </ol>
          </div>
        )}
        {ship.agent_id && (
          <Link
            href={`/agents/${ship.agent_id}`}
            className="mt-3 inline-flex items-center gap-1 text-[11px] text-white/40 hover:text-white/80"
          >
            View agent {ship.agent_id} <ArrowRight className="size-3" />
          </Link>
        )}
      </div>
      {dialogs}
    </section>
  );
}

/* ------------------------------- pieces ------------------------------- */

/** "Push to <branch>" for chat cards: same confirm dialog as the panel; nothing when the project can't push now. */
export function ShipPushAction({ projectId, className, onPushed }: { projectId: string; className?: string; onPushed?: () => void }) {
  const project = useStore((s) => s.projects.find((p) => p.id === projectId));
  const ship = useStore((s) => s.ships[projectId]);
  const storedConfig = useStore((s) => s.shipConfigs[projectId]);
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const config = effectiveShipConfig(storedConfig, ship);
  if (!project || !ship || !ship.can_push || SHIP_STAGE[ship.stage].busy) return null;
  if (config && !config.push_command) return null;
  const branch = ship.current_branch ?? config?.branch ?? ship.branch ?? "remote";
  return (
    <>
      <button type="button" onClick={() => setOpen(true)} className={className}>
        <Upload className="size-3" /> Push to {branch}
      </button>
      <PushDialog
        open={open}
        onOpenChange={setOpen}
        project={project}
        ship={ship}
        config={config}
        branch={branch}
        busy={busy}
        onConfirm={async () => {
          setBusy(true);
          try {
            await pushShip(projectId);
            setOpen(false);
            onPushed?.();
          } catch (err) {
            notifyError(`Push to ${branch} failed`, err);
          } finally {
            setBusy(false);
          }
        }}
      />
    </>
  );
}

export function StagePill({ stage }: { stage: ShipStage }) {
  const m = SHIP_STAGE[stage];
  return (
    <span
      className="inline-flex items-center gap-1.5 rounded-full border px-2 py-0.5 font-mono text-[10px] tracking-wider uppercase"
      style={{ borderColor: `${m.color}33`, color: m.color, background: `${m.color}0f` }}
    >
      <Dot color={m.color} pulse={m.busy} className="size-1.5 [&>span]:size-1.5" />
      {m.label}
    </span>
  );
}

function CommitsLine({ ship, branch }: { ship: ShipState; branch: string }) {
  const n = ship.commits_ahead;
  if (n > 0)
    return (
      <span className="font-mono text-[11px] text-[#facc15]/85">
        {n} commit{n === 1 ? "" : "s"} {branch === "remote" ? "" : `on ${branch} `}not pushed yet
      </span>
    );
  if (ship.stage === "pushed" || ship.stage === "promoted" || ship.stage === "promoting")
    return (
      <span className="font-mono text-[11px] text-white/35">
        {branch === "remote" ? "up to date with the remote" : `${branch} is up to date with origin`}
      </span>
    );
  return null;
}

function StepIcon({ status, className }: { status: ShipStep["status"]; className?: string }) {
  const c = cn("size-4 shrink-0", className);
  switch (status) {
    case "running":
      return <Loader2 className={cn(c, "animate-spin text-[#7c9cff]")} />;
    case "ok":
      return <CircleCheck className={cn(c, "text-[#4ade80]")} />;
    case "failed":
      return <CircleX className={cn(c, "text-[#f87171]")} />;
    case "skipped":
      return <CircleDashed className={cn(c, "text-white/25")} />;
    default:
      return <Circle className={cn(c, "text-white/20")} />;
  }
}

function Pipeline({ steps }: { steps: ShipStep[] }) {
  const now = useNow();
  const [toggled, setToggled] = useState<Record<string, boolean>>({});
  return (
    <ol className="relative">
      {steps.map((s, i) => {
        const key = `${s.name}-${i}`;
        const hasDetail = !!s.detail.trim();
        const open = hasDetail && (toggled[key] ?? (s.status === "failed" || s.status === "running"));
        const end = s.finished_at ? new Date(s.finished_at).getTime() : now;
        const last = i === steps.length - 1;
        return (
          <li key={key} className="relative flex gap-3 pb-3 last:pb-0">
            {!last && <span className="absolute top-5 bottom-0 left-[7.5px] w-px bg-white/[0.07]" aria-hidden />}
            <StepIcon status={s.status} className="mt-0.5" />
            <div className="min-w-0 flex-1">
              <button
                type="button"
                disabled={!hasDetail}
                onClick={() => setToggled((t) => ({ ...t, [key]: !open }))}
                className="group flex w-full items-center gap-2 text-left disabled:cursor-default"
              >
                <span
                  className={cn(
                    "font-mono text-[12px]",
                    s.status === "pending" || s.status === "skipped"
                      ? "text-white/35"
                      : s.status === "failed"
                        ? "text-[#fca5a5]"
                        : "text-white/80",
                  )}
                >
                  {s.name}
                </span>
                {s.status === "skipped" && <span className="font-mono text-[10px] text-white/25">skipped</span>}
                {hasDetail && (
                  <ChevronRight
                    className={cn("size-3 text-white/30 transition-transform group-hover:text-white/60", open && "rotate-90")}
                  />
                )}
                {s.started_at && (
                  <span className="ml-auto font-mono text-[10px] text-white/30 tabular-nums">
                    {duration(s.started_at, s.status === "running" ? now : end)}
                  </span>
                )}
              </button>
              {open && (
                <pre className="mt-1.5 max-h-56 overflow-auto rounded-md border border-white/[0.05] bg-black/40 p-2.5 font-mono text-[11px] leading-relaxed whitespace-pre-wrap text-white/60">
                  {s.detail.trimEnd().split("\n").slice(-16).join("\n")}
                </pre>
              )}
            </div>
          </li>
        );
      })}
    </ol>
  );
}

function Row({ k, children }: { k: string; children: React.ReactNode }) {
  return (
    <div className="flex gap-3 py-1.5">
      <dt className="w-20 shrink-0 font-mono text-[11px] text-white/35">{k}</dt>
      <dd className="min-w-0 flex-1 text-[12px] text-white/80">{children}</dd>
    </div>
  );
}

function Cmd({ children }: { children: React.ReactNode }) {
  return (
    <code className="block rounded-md border border-white/[0.07] bg-black/40 px-2 py-1 font-mono text-[12px] break-all text-white/90">
      {children}
    </code>
  );
}

function PushDialog({
  open,
  onOpenChange,
  project,
  ship,
  config,
  branch,
  busy,
  onConfirm,
}: {
  open: boolean;
  onOpenChange: (o: boolean) => void;
  project: Project;
  ship: ShipState;
  config: ShipConfig | undefined;
  branch: string;
  busy: boolean;
  onConfirm: () => void;
}) {
  const checks = ship.steps.filter((s) => config?.checks.includes(s.name));
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="border-white/10 bg-[#0d0f14] sm:max-w-md">
        <DialogHeader>
          <DialogTitle>
            Push {project.name} to {branch}?
          </DialogTitle>
          <DialogDescription>TanayOS will run exactly this in {project.path}:</DialogDescription>
        </DialogHeader>
        <Cmd>{config?.push_command ?? `(ship.push_command from projects/${project.id}.yaml)`}</Cmd>
        <dl className="divide-y divide-white/[0.05]">
          <Row k="branch">
            <span className="font-mono">{ship.current_branch ?? config?.branch ?? project.git?.branch ?? "current branch"}</span>
          </Row>
          <Row k="commits">
            {ship.commits_ahead} commit{ship.commits_ahead === 1 ? "" : "s"} not on the remote yet
          </Row>
          {checks.length > 0 && (
            <Row k="checks">
              <span className="flex flex-wrap gap-x-3 gap-y-1">
                {checks.map((c) => (
                  <span key={c.name} className="inline-flex items-center gap-1 font-mono text-[11px]">
                    <StepIcon status={c.status} className="size-3" /> {c.name}
                  </span>
                ))}
              </span>
            </Row>
          )}
        </dl>
        <p className="text-[11px] text-white/40">
          Agents never push. This only runs because you click Confirm.{config?.promote_command ? " Production is not touched." : ""}
        </p>
        <div className="flex justify-end gap-2">
          <Button variant="ghost" size="sm" onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          <Button size="sm" onClick={onConfirm} disabled={busy}>
            {busy ? <Loader2 className="animate-spin" /> : <Upload />} Confirm push
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  );
}

function PromoteDialog({
  open,
  onOpenChange,
  project,
  config,
  label,
  hint,
  review,
  busy,
  onConfirm,
}: {
  open: boolean;
  onOpenChange: (o: boolean) => void;
  project: Project;
  config: ShipConfig | undefined;
  label: string;
  hint?: string | null;
  review?: { fixed: number; verified: number; needsWork: number; unchecked: number };
  busy: boolean;
  onConfirm: () => void;
}) {
  const [verified, setVerified] = useState(false);
  const warn = !!review && (review.needsWork > 0 || review.unchecked > 0);
  const change = (o: boolean) => {
    if (!o) setVerified(false);
    onOpenChange(o);
  };
  return (
    <Dialog open={open} onOpenChange={change}>
      <DialogContent className="border-[#f87171]/30 bg-[#110c0d] shadow-[0_0_60px_-20px_#f87171] sm:max-w-md">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2 text-[#fca5a5]">
            <TriangleAlert className="size-4" /> {label}?
          </DialogTitle>
          <DialogDescription>This deploys {project.name} to production. TanayOS will run exactly this:</DialogDescription>
        </DialogHeader>
        <Cmd>{config?.promote_command ?? `(ship.promote_command from projects/${project.id}.yaml)`}</Cmd>
        <ul className="space-y-1.5 rounded-lg border border-[#f87171]/20 bg-[#f87171]/[0.05] p-3 text-[12px] text-white/75">
          <li>• main is production — this goes live for real users.</li>
          <li>
            • Check staging yourself before promoting; this is the last step before real users see it.
          </li>
          <li>• Fast-forward only, never forced. It fails if main has diverged.</li>
        </ul>
        {warn && review ? (
          <div role="alert" className="flex items-start gap-2 rounded-lg border border-[#f59e0b]/35 bg-[#f59e0b]/[0.08] px-3 py-2 text-[12px] text-[#fcd34d]">
            <ListChecks className="mt-0.5 size-3.5 shrink-0" />
            <div className="min-w-0">
              <div className="font-medium">Not everything on staging checked out yet.</div>
              <ul className="mt-0.5 text-[#fcd34d]/85">
                {review.needsWork > 0 && (
                  <li>
                    • {review.needsWork} item{review.needsWork === 1 ? "" : "s"} marked needs work
                  </li>
                )}
                {review.unchecked > 0 && (
                  <li>
                    • {review.unchecked} of {review.fixed} not verified yet
                  </li>
                )}
              </ul>
              <div className="mt-0.5 text-[11px] text-white/40">You can still promote — this is just a heads-up.</div>
            </div>
          </div>
        ) : (
          hint && (
            <p className="flex items-center gap-1.5 text-[12px] text-[#fbbf24]/90">
              <ListChecks className="size-3.5" /> {hint}
            </p>
          )
        )}
        <label className="flex cursor-pointer items-center gap-2 text-sm text-white/80 select-none">
          <input type="checkbox" checked={verified} onChange={(e) => setVerified(e.target.checked)} className="size-4 accent-[#f87171]" />
          I&apos;ve verified staging works
        </label>
        <div className="flex justify-end gap-2">
          <Button variant="ghost" size="sm" onClick={() => change(false)}>
            Cancel
          </Button>
          <Button variant="destructive" size="sm" onClick={onConfirm} disabled={!verified || busy}>
            {busy ? <Loader2 className="animate-spin" /> : <GitMerge />} Confirm — deploy production
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  );
}
