import { cn } from "@/lib/utils";
import { AGENT_STATUS_COLOR, PROJECT_STATUS_COLOR, TASK_STATUS_COLOR, humanize } from "@/lib/format";
import type { AgentStatus, ProjectStatus, TaskStatus } from "@/lib/types";

export function Dot({ color, pulse, className }: { color: string; pulse?: boolean; className?: string }) {
  return (
    <span className={cn("relative inline-flex size-2 shrink-0", className)}>
      {pulse && <span className="absolute inset-0 animate-ping rounded-full opacity-60" style={{ background: color }} />}
      <span className="relative inline-flex size-2 rounded-full" style={{ background: color, boxShadow: `0 0 8px ${color}88` }} />
    </span>
  );
}

function Pill({ color, label, pulse }: { color: string; label: string; pulse?: boolean }) {
  return (
    <span
      className="inline-flex items-center gap-1.5 rounded-full border px-2 py-0.5 font-mono text-[10px] tracking-wider uppercase"
      style={{ borderColor: `${color}33`, color, background: `${color}0f` }}
    >
      <Dot color={color} pulse={pulse} className="size-1.5 [&>span]:size-1.5" />
      {label}
    </span>
  );
}

export const AgentStatusPill = ({ status }: { status: AgentStatus }) => (
  <Pill color={AGENT_STATUS_COLOR[status]} label={humanize(status)} pulse={status === "RUNNING" || status === "STARTING"} />
);

export const ProjectStatusPill = ({ status }: { status: ProjectStatus }) => (
  <Pill color={PROJECT_STATUS_COLOR[status]} label={humanize(status)} />
);

export const TaskStatusPill = ({ status }: { status: TaskStatus }) => (
  <Pill color={TASK_STATUS_COLOR[status]} label={humanize(status)} pulse={status === "IN_PROGRESS"} />
);
