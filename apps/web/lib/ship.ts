// Ship workflow helpers shared by the store, the panel, the orbit and the top bar.
import type { ShipConfig, ShipStage, ShipState } from "./types";

export const SHIP_STAGE: Record<ShipStage, { label: string; color: string; busy?: boolean; hint: string }> = {
  idle: { label: "Idle", color: "#71717a", hint: "Nothing pending." },
  queued: { label: "Queued", color: "#a1a1aa", busy: true, hint: "Waiting for the project folder to free up." },
  agent_running: { label: "Agent working", color: "#7c9cff", busy: true, hint: "Claude is editing the project. TanayOS runs checks when it finishes." },
  checking: { label: "Running checks", color: "#5ce1c8", busy: true, hint: "Lint and typecheck are running in the project folder." },
  checks_failed: { label: "Checks failed", color: "#fb923c", hint: "Fix the errors (or start a fix agent), then re-run checks." },
  starting_server: { label: "Starting dev server", color: "#5ce1c8", busy: true, hint: "Waiting for the local server to respond." },
  ready_to_push: { label: "Ready to push", color: "#4ade80", hint: "Review on localhost, then push to staging when you're happy." },
  pushing: { label: "Pushing", color: "#facc15", busy: true, hint: "Running the push command." },
  pushed: { label: "On staging", color: "#a78bfa", hint: "Verify staging, then promote to production when it works." },
  promoting: { label: "Promoting", color: "#f87171", busy: true, hint: "Running the promote command." },
  promoted: { label: "In production", color: "#4ade80", hint: "Promoted to main." },
  failed: { label: "Failed", color: "#f87171", hint: "Something went wrong — see the failed step." },
};

/** Stages that should draw the user's attention on the orbit. */
export const SHIP_ATTENTION: Partial<Record<ShipStage, string>> = {
  ready_to_push: "ready to push",
  pushed: "verify staging",
};

export const shipIsWarning = (stage: ShipStage | undefined) => stage === "checks_failed" || stage === "failed";

/** The project's ship config: from projects/*.yaml when the server sent it, else whatever ShipState carries. */
export function effectiveShipConfig(config: ShipConfig | undefined, state: ShipState | undefined): ShipConfig | undefined {
  if (config) return config;
  if (!state || state.push_command === undefined) return undefined;
  return {
    use_worktree: false,
    branch: state.branch ?? null,
    pull_before_start: false,
    checks: state.checks ?? [],
    open_local_after: false,
    push_command: state.push_command ?? null,
    promote_command: state.promote_command ?? null,
    promote_label: state.promote_label || "Promote to main",
  };
}

/** A project "has" the ship workflow if its config says so, or the server reports real ship activity. */
export function hasShipWorkflow(config: ShipConfig | undefined, state: ShipState | undefined): boolean {
  if (config && (config.use_worktree === false || !!config.push_command || config.checks.length > 0)) return true;
  return !!state && (state.stage !== "idle" || state.steps.length > 0 || state.queue.length > 0);
}

export function hostOf(url: string | null | undefined): string {
  if (!url) return "localhost";
  try {
    return new URL(url).host;
  } catch {
    return url;
  }
}

/** One line for the "Task done" notice: report counts, else the agent's summary, else where it's running. */
export function taskDoneSummary(ship: ShipState, agentSummary?: string | null): string {
  const r = ship.report;
  if (r && (r.fixed.length || r.not_fixed.length)) {
    const parts = [`${r.fixed.length} fixed`];
    if (r.not_fixed.length) parts.push(`${r.not_fixed.length} not fixed`);
    return parts.join(" · ");
  }
  const first = (r?.summary || agentSummary || "").trim().split("\n")[0]?.trim();
  if (first) return first;
  return ship.local_url ? `Running on ${hostOf(ship.local_url)}` : "Ready to review.";
}

/** Where "Verify" opens: the "Staging" link, else the local URL, else the project's staging_url. */
export function verifyTarget(
  ship: ShipState | null | undefined,
  stagingUrl?: string | null,
): { url: string; label: string; staging: boolean } | null {
  const staging = ship?.links?.find((l) => /staging/i.test(l.label))?.url;
  if (staging) return { url: staging, label: "Verify on staging", staging: true };
  if (ship?.local_url) return { url: ship.local_url, label: `Verify on ${hostOf(ship.local_url)}`, staging: false };
  if (stagingUrl) return { url: stagingUrl, label: "Verify on staging", staging: true };
  return null;
}
