// Project "attention": why a project wants the user (ready to push, task done, a question, a pending
// "Start Claude?" button, failures). The orchestrator derives it (Project.attention); in mock mode or with an
// older server we derive the same thing here from ShipState + the open chat.
import { shipReview } from "./progress";
import type { AttentionKind, ChatMessage, Project, ProjectAttention, ShipState } from "./types";

export const ATTENTION: Record<AttentionKind, { label: string; short: string; color: string }> = {
  needs_answer: { label: "Needs your answer", short: "Answer", color: "#facc15" },
  needs_confirmation: { label: "Confirm start", short: "Confirm", color: "#7c9cff" },
  checks_failed: { label: "Checks failed", short: "Checks", color: "#fb923c" },
  agent_failed: { label: "Run failed", short: "Failed", color: "#f87171" },
  deploy_failed: { label: "Deploy failed", short: "Deploy", color: "#ef4444" },
  needs_work: { label: "Needs work", short: "Fix", color: "#f59e0b" },
  ready_to_push: { label: "Ready to push", short: "Push", color: "#4ade80" },
  task_done: { label: "Task done", short: "Done", color: "#4ade80" },
};

/** Most urgent first (same order as the orchestrator's attention.PRIORITY). */
export const ATTENTION_PRIORITY: AttentionKind[] = [
  "needs_answer",
  "needs_confirmation",
  "checks_failed",
  "deploy_failed",
  "agent_failed",
  "needs_work",
  "ready_to_push",
  "task_done",
];

const byPriority = (a: ProjectAttention, b: ProjectAttention) => ATTENTION_PRIORITY.indexOf(a.kind) - ATTENTION_PRIORITY.indexOf(b.kind);

/** Key a dismissal is tied to: the same item stays hidden, a new run / suggestion glows again. */
export const attentionKey = (projectId: string, a: ProjectAttention) => `${projectId}:${a.kind}:${a.command ?? ""}:${a.created_at}`;

const START = /^\s*\/start\s+(\S+)/;

function resolveProject(word: string, projects: Project[]): Project | undefined {
  const w = word.toLowerCase();
  return projects.find((p) => p.id === w || p.name.toLowerCase() === w || p.aliases.some((a) => a.toLowerCase() === w));
}

/** ShipState → attention (mirror of orchestrator attention.ship_attention). */
export function shipAttention(ship: ShipState | undefined, projectName: string): ProjectAttention[] {
  if (!ship) return [];
  const done = ship.steps.map((s) => s.finished_at).filter((x): x is string => !!x).sort();
  const at = done[done.length - 1] ?? ship.updated_at;
  const out: ProjectAttention[] = [];
  const qs = ship.questions ?? [];
  if (qs.length) out.push({ kind: "needs_answer", message: qs[0] + (qs.length > 1 ? ` (+${qs.length - 1} more)` : ""), created_at: at });
  if (ship.stage === "checks_failed") {
    const failed = ship.steps.filter((s) => s.status === "failed").map((s) => s.name);
    out.push({ kind: "checks_failed", message: failed.length ? `Checks failed: ${failed.join(", ")}` : "Checks failed", created_at: at });
  } else if (ship.stage === "failed") {
    const step = [...ship.steps].reverse().find((s) => s.status === "failed");
    const detail = (step?.detail ?? "").split(/\s+/).join(" ").slice(-160);
    out.push({ kind: "agent_failed", message: step && detail ? `${step.name} failed: ${detail}` : "The last run failed", created_at: at });
  } else if (ship.stage === "ready_to_push") {
    const n = ship.commits_ahead;
    out.push({ kind: "ready_to_push", message: n ? `${n} commit${n === 1 ? "" : "s"} ready to push` : "Ready to review", created_at: at, url: ship.local_url });
  }
  const review = shipReview(ship);
  if (review.needs_work > 0 && !ship.sent_back) {
    const n = review.needs_work;
    out.push({ kind: "needs_work", message: `${n} item${n === 1 ? "" : "s"} need${n === 1 ? "s" : ""} work`, created_at: at });
  }
  if (ship.ready_notice) {
    const summary = (ship.report?.summary || `${projectName}: Claude finished`).split(/\s+/).join(" ").slice(0, 200);
    out.push({ kind: "task_done", message: summary, created_at: at, url: ship.local_url });
  }
  return out;
}

/** Unanswered "Start Claude on X?" buttons in the open conversation, keyed by project id. */
export function chatConfirmations(chat: ChatMessage[], projects: Project[]): Record<string, ProjectAttention> {
  const out: Record<string, ProjectAttention> = {};
  let lastUser = -1;
  chat.forEach((m, i) => {
    if (m.role === "user") lastUser = i;
  });
  for (const m of chat.slice(lastUser + 1)) {
    if (m.role !== "assistant" || !m.suggested_command) continue;
    const sm = START.exec(m.suggested_command);
    const pid = (sm && resolveProject(sm[1], projects)?.id) || m.route?.project;
    if (!pid) continue;
    out[pid] = {
      kind: "needs_confirmation",
      message: `${m.suggested_label ?? "Run the suggested command"}?`,
      created_at: m.created_at,
      conversation_id: m.conversation_id ?? null,
      command: m.suggested_command,
      label: m.suggested_label ?? null,
    };
  }
  return out;
}

/** The project's attention: the server's list when it sent one, else derived locally. Minus local dismissals.
 *  Archived projects never ask for attention. */
export function projectAttention(
  project: Project,
  ship: ShipState | undefined,
  confirmations: Record<string, ProjectAttention>,
  dismissed: Record<string, true>,
  /** Mock mode: the conversation a run was started from (where its question lives). */
  convOf?: (ship: ShipState) => string | null,
): ProjectAttention[] {
  if (project.status === "ARCHIVED") return [];
  let list: ProjectAttention[];
  if (Array.isArray(project.attention)) list = project.attention;
  else {
    const conv = ship && convOf ? convOf(ship) : null;
    list = shipAttention(ship, project.name).map((a) => ({ ...a, conversation_id: a.conversation_id ?? conv }));
    if (confirmations[project.id]) list.push(confirmations[project.id]);
  }
  return list.filter((a) => !dismissed[attentionKey(project.id, a)]).sort(byPriority);
}
