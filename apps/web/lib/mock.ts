// Realistic mock data so the UI is fully usable when the orchestrator is offline.
// Everything is generated relative to `now` at boot (never at module load) so SSR stays deterministic.
import type {
  Agent,
  ChatMessage,
  ClaudeUsageSnapshot,
  Intent,
  ModelInfo,
  Project,
  RouterDecision,
  ShipConfig,
  ShipState,
  ShipStep,
  Task,
  TanayEvent,
} from "./types";

const iso = (t: number) => new Date(t).toISOString();
const MIN = 60_000;
const HOUR = 60 * MIN;

let counter = 0;
export const mockId = (prefix: string) => `${prefix}_${Date.now().toString(36)}${(counter++).toString(36)}`;

export function mockProjects(now: number): Project[] {
  return [
    {
      id: "pantheon",
      name: "Pantheon",
      path: "~/code/Pantheon",
      status: "ACTIVE",
      description: "Pantheon PF debate education platform (Next.js + Supabase).",
      aliases: ["pantheon", "debate", "pf", "lessons", "drills"],
      skills: ["pantheon", "git"],
      color: "#7c9cff",
      staging_url: "http://localhost:3000",
      last_activity: iso(now - 40_000),
      active_agents: 1,
      active_tasks: 3,
      git: { is_repo: true, branch: "staging", changed_files: 7, ahead: 2, behind: 0, last_commit: "Add drill timer component" },
    },
    {
      id: "racing-ai",
      name: "Racing AI",
      path: "~/code/EvoRacingSim",
      status: "ACTIVE",
      description: "Evolutionary racing / driving simulator.",
      aliases: ["racing", "racing ai", "evo", "sim"],
      skills: ["racing-ai", "git"],
      color: "#ff8a5c",
      staging_url: null,
      last_activity: iso(now - 3 * MIN),
      active_agents: 1,
      active_tasks: 2,
      git: { is_repo: true, branch: "main", changed_files: 3, ahead: 0, behind: 1, last_commit: "Normalize sensor rays" },
    },
    {
      id: "racing-generations",
      name: "Racing Generations",
      path: "~/code/RacingGenerations",
      status: "PAUSED",
      description: "Racing generations viewer / reward tuning.",
      aliases: ["racing generations", "generations", "rewards"],
      skills: ["racing-ai", "git"],
      color: "#ffc35c",
      staging_url: null,
      last_activity: iso(now - 26 * HOUR),
      active_agents: 0,
      active_tasks: 1,
      git: { is_repo: true, branch: "main", changed_files: 0, ahead: 0, behind: 0, last_commit: "Reward curve plot" },
    },
    {
      id: "rov",
      name: "Purdue ROV",
      path: "~/code/ROV",
      status: "BLOCKED",
      description: "Purdue ROV — computer vision, 3D reconstruction, surface code.",
      aliases: ["rov", "purdue rov", "x18", "x19", "iceberg"],
      skills: ["rov"],
      color: "#5ce1c8",
      staging_url: null,
      last_activity: iso(now - 2 * HOUR),
      active_agents: 0,
      active_tasks: 1,
      git: { is_repo: false, branch: null, changed_files: 0, ahead: 0, behind: 0, last_commit: null },
    },
    {
      id: "tanayos",
      name: "TanayOS",
      path: "~/code/TanayOS",
      status: "ACTIVE",
      description: "This command center.",
      aliases: ["tanayos", "tanay os", "dashboard"],
      skills: ["git"],
      color: "#c9c9d6",
      staging_url: "http://127.0.0.1:4100",
      last_activity: iso(now - 9 * MIN),
      active_agents: 0,
      active_tasks: 2,
      git: { is_repo: true, branch: "main", changed_files: 18, ahead: 0, behind: 0, last_commit: "Scaffold orchestrator" },
    },
  ];
}

export function mockAgents(now: number): Agent[] {
  return [
    {
      id: "agt_pan01",
      type: "claude_code",
      project_id: "pantheon",
      task_id: "tsk_pan1",
      model: "claude-opus",
      process_id: 48211,
      working_directory: "~/code/Pantheon",
      status: "RUNNING",
      task: "Add a timed rebuttal drill mode to the drills page",
      started_at: iso(now - 14 * MIN),
      finished_at: null,
      git_branch: "staging",
      worktree_path: null,
      exit_code: null,
      summary: null,
    },
    {
      id: "agt_rac01",
      type: "claude_code",
      project_id: "racing-ai",
      task_id: "tsk_rac1",
      model: "claude-sonnet",
      process_id: 48302,
      working_directory: "~/code/EvoRacingSim",
      status: "RUNNING",
      task: "Penalize wall contact in the fitness function and rerun 50 generations",
      started_at: iso(now - 6 * MIN),
      finished_at: null,
      git_branch: "main",
      worktree_path: null,
      exit_code: null,
      summary: null,
    },
    {
      id: "agt_tos01",
      type: "claude_code",
      project_id: "tanayos",
      task_id: "tsk_tos1",
      model: "claude-opus",
      process_id: null,
      working_directory: "~/code/TanayOS",
      status: "COMPLETED",
      task: "Write the Claude usage scanner for ~/.claude/projects",
      started_at: iso(now - 70 * MIN),
      finished_at: iso(now - 52 * MIN),
      git_branch: "main",
      worktree_path: null,
      exit_code: 0,
      summary: "Added usage scanner with 5h / 7d rolling windows and thresholds.",
    },
    {
      id: "agt_rov01",
      type: "claude_code",
      project_id: "rov",
      task_id: "tsk_rov1",
      model: "claude-sonnet",
      process_id: null,
      working_directory: "~/code/ROV",
      status: "FAILED",
      task: "Fix OpenCV build on arm64 for the iceberg mesh pipeline",
      started_at: iso(now - 2.5 * HOUR),
      finished_at: iso(now - 2 * HOUR),
      git_branch: null,
      worktree_path: null,
      exit_code: 1,
      summary: "cmake could not find a compatible OpenCV for arm64.",
    },
  ];
}

export function mockTasks(now: number): Task[] {
  const t = (
    id: string,
    project_id: string,
    title: string,
    status: Task["status"],
    agoMin: number,
    assigned_agent: string | null = null,
    priority = 2,
  ): Task => ({
    id,
    project_id,
    title,
    description: "",
    status,
    priority,
    assigned_agent,
    created_at: iso(now - agoMin * MIN),
    completed_at: status === "DONE" ? iso(now - agoMin * MIN + 20 * MIN) : null,
    related_files: [],
  });
  return [
    t("tsk_pan1", "pantheon", "Timed rebuttal drill mode", "IN_PROGRESS", 15, "agt_pan01", 1),
    t("tsk_pan2", "pantheon", "Fix lesson card overflow on mobile", "TODO", 300),
    t("tsk_pan3", "pantheon", "Permissions for practice submissions", "WAITING", 900),
    t("tsk_rac1", "racing-ai", "Penalize wall contact in fitness", "IN_PROGRESS", 7, "agt_rac01", 1),
    t("tsk_rac2", "racing-ai", "Export best genome to JSON", "TODO", 1400),
    t("tsk_gen1", "racing-generations", "Reward curve smoothing", "TODO", 2000, null, 3),
    t("tsk_rov1", "rov", "OpenCV arm64 build", "BLOCKED", 160, "agt_rov01", 1),
    t("tsk_tos1", "tanayos", "Claude usage scanner", "DONE", 72, "agt_tos01"),
    t("tsk_tos2", "tanayos", "Files page (Phase 7)", "TODO", 600, null, 3),
    t("tsk_tos3", "tanayos", "Wire WebSocket reconnect", "IN_PROGRESS", 30),
    t("tsk_rov2", "rov", "Calibrate stereo cameras", "FAILED", 3000),
  ];
}

export function mockUsage(now: number): ClaudeUsageSnapshot {
  return {
    computed_at: iso(now),
    windows: [
      {
        window: "5h",
        input_tokens: 412_000,
        output_tokens: 188_000,
        cache_read_tokens: 3_900_000,
        cache_creation_tokens: 610_000,
        messages: 214,
        weighted_tokens: 5_120_000,
        limit: 8_000_000,
        percent: 64,
        level: "warn",
        resets_at: iso(now + 1.7 * HOUR),
      },
      {
        window: "7d",
        input_tokens: 4_100_000,
        output_tokens: 1_900_000,
        cache_read_tokens: 38_000_000,
        cache_creation_tokens: 5_200_000,
        messages: 2410,
        weighted_tokens: 49_200_000,
        limit: 120_000_000,
        percent: 41,
        level: "ok",
        resets_at: iso(now + 3.2 * 24 * HOUR),
      },
    ],
    by_project: { pantheon: 2_900_000, "racing-ai": 1_400_000, tanayos: 820_000 },
    active_sessions: 2,
  };
}

export function mockModels(): ModelInfo[] {
  return [
    { provider: "ollama", name: "qwen3:8b", size_bytes: 5_200_000_000, loaded: true, available: true, requests_today: 86, tokens_today: 141_200, quota_used_today: null, quota_limit: null },
    { provider: "ollama", name: "qwen2.5vl:7b", size_bytes: 6_000_000_000, loaded: false, available: true, requests_today: 3, tokens_today: 9_800, quota_used_today: null, quota_limit: null },
    { provider: "gemini", name: "gemini-2.5-flash", size_bytes: null, loaded: false, available: true, requests_today: 37, tokens_today: 88_400, quota_used_today: 37, quota_limit: 200 },
    { provider: "claude_code", name: "claude (CLI)", size_bytes: null, loaded: false, available: true, requests_today: 12, tokens_today: 0, quota_used_today: null, quota_limit: null },
  ];
}

export function mockActivity(now: number): TanayEvent[] {
  const e = (type: TanayEvent["type"], agoSec: number, project_id: string | null, data: Record<string, unknown>, agent_id: string | null = null): TanayEvent => ({
    id: mockId("evt"),
    type,
    ts: iso(now - agoSec * 1000),
    project_id,
    agent_id,
    task_id: null,
    data,
  });
  return [
    e("agent.started", 40, "pantheon", { task: "Add a timed rebuttal drill mode" }, "agt_pan01"),
    e("model.request", 70, null, { provider: "ollama", model: "qwen3:8b", kind: "route" }),
    e("agent.started", 360, "racing-ai", { task: "Penalize wall contact in fitness" }, "agt_rac01"),
    e("task.started", 365, "racing-ai", { title: "Penalize wall contact in fitness" }),
    e("usage.warning", 900, null, { level: "warn", window: "5h", percent: 61, message: "Claude 5h usage crossed 60% (estimate)" }),
    e("agent.completed", 52 * 60, "tanayos", { summary: "Usage scanner added" }, "agt_tos01"),
    e("git.commit", 53 * 60, "tanayos", { message: "Add Claude usage scanner" }),
    e("agent.failed", 2 * 3600, "rov", { exit_code: 1 }, "agt_rov01"),
    e("project.updated", 2 * 3600 + 30, "rov", { status: "BLOCKED" }),
    e("server.started", 3 * 3600, null, {}),
  ];
}

export function mockChat(now: number): ChatMessage[] {
  return [
    {
      id: "msg_m1",
      conversation_id: "default",
      role: "user",
      content: "status",
      created_at: iso(now - 20 * MIN),
      route: null,
      provider: null,
      agent_id: null,
      handoff_url: null,
    },
    {
      id: "msg_m2",
      conversation_id: "default",
      role: "assistant",
      content:
        "2 agents running — Pantheon (rebuttal drills, 14m) and Racing AI (fitness v3, 6m). Purdue ROV is BLOCKED on the OpenCV arm64 build. Claude 5h usage ≈ 64% (estimate).",
      created_at: iso(now - 20 * MIN + 1500),
      route: route("system_query", null, "system"),
      provider: "system",
      agent_id: null,
      handoff_url: null,
    },
  ];
}

function route(intent: Intent, project: string | null, agent: RouterDecision["agent"]): RouterDecision {
  return {
    project,
    intent,
    requires_coding_agent: intent === "coding_task",
    agent,
    risk: intent === "coding_task" ? "medium" : "low",
    skills: [],
    tools: [],
    task_title: null,
    confidence: 0.82,
    reason: "mock router (backend offline)",
    decided_by: "fallback",
  };
}

/** Tiny keyword router so mock mode still feels alive. */
export function mockReply(
  message: string,
  projects: Project[],
  hasImage: boolean,
  now: number,
): { reply: ChatMessage; agent: Agent | null } {
  const lower = message.toLowerCase();
  const project =
    projects.find((p) => [p.id, p.name.toLowerCase(), ...p.aliases].some((a) => lower.includes(a.toLowerCase()))) ?? null;
  const base = {
    id: mockId("msg"),
    conversation_id: "default",
    role: "assistant" as const,
    created_at: iso(now),
    agent_id: null as string | null,
    handoff_url: null as string | null,
  };

  if (hasImage) {
    return {
      reply: {
        ...base,
        content:
          "No vision model is reachable in offline mode. Copy your prompt and attach the image in ChatGPT instead.",
        route: route("image_question", project?.id ?? null, "external"),
        provider: "handoff",
        handoff_url: "https://chatgpt.com/",
      },
      agent: null,
    };
  }

  if (lower.startsWith("/")) {
    return {
      reply: {
        ...base,
        content: `\`${message.split(" ")[0]}\` would run deterministically on the orchestrator. Backend is offline — showing mock data.`,
        route: route("command", project?.id ?? null, "system"),
        provider: "system",
      },
      agent: null,
    };
  }

  const coding = /\b(fix|add|implement|refactor|build|write|update|create|bug|test)\b/.test(lower) && project;
  if (coding && project) {
    const agent: Agent = {
      id: mockId("agt"),
      type: "claude_code",
      project_id: project.id,
      task_id: null,
      model: "claude-opus",
      process_id: 50000 + Math.floor(Math.random() * 9000),
      working_directory: project.path,
      status: "RUNNING",
      task: message,
      started_at: iso(now),
      finished_at: null,
      git_branch: project.git?.branch ?? null,
      worktree_path: null,
      exit_code: null,
      summary: null,
    };
    return {
      reply: {
        ...base,
        content: `Started a Claude Code agent on **${project.name}** for: “${message}”.`,
        route: route("coding_task", project.id, "claude_code"),
        provider: "claude_code",
        agent_id: agent.id,
      },
      agent,
    };
  }

  if (/\b(usage|limit|quota|tokens)\b/.test(lower)) {
    return {
      reply: {
        ...base,
        content: "Claude 5h window ≈ 64% (warn), 7d ≈ 41%. These are self-calibrated estimates, not official limits.",
        route: route("usage_query", null, "system"),
        provider: "system",
      },
      agent: null,
    };
  }

  return {
    reply: {
      ...base,
      content: project
        ? `${project.name} is ${project.status.toLowerCase()} on \`${project.git?.branch ?? "?"}\` with ${project.active_agents} agent(s) running. (Mock answer — backend offline.)`
        : "I'm running on mock data right now — start the orchestrator on :4200 for real answers.",
      route: route(project ? "simple_question" : "general_question", project?.id ?? null, "local"),
      provider: "ollama",
    },
    agent: null,
  };
}

const ESC = "\u001b[";
const dim = (s: string) => `${ESC}2m${s}${ESC}0m`;
const green = (s: string) => `${ESC}32m${s}${ESC}0m`;
const cyan = (s: string) => `${ESC}36m${s}${ESC}0m`;
const yellow = (s: string) => `${ESC}33m${s}${ESC}0m`;
const bold = (s: string) => `${ESC}1m${s}${ESC}0m`;

/** Script of fake PTY lines a mock agent "prints". Cycles forever. */
export function mockScript(task: string): string[] {
  return [
    `${bold("✻ Claude Code")} ${dim("— " + task)}\r\n`,
    `${dim("> ")}Reading project structure…\r\n`,
    `  ${cyan("Read")}(app/drills/page.tsx) ${dim("· 182 lines")}\r\n`,
    `  ${cyan("Read")}(components/drill-card.tsx) ${dim("· 96 lines")}\r\n`,
    `  ${cyan("Grep")}("useTimer") ${dim("· 4 matches")}\r\n`,
    `${dim("> ")}Planning changes\r\n`,
    `  1. Add ${yellow("TimedRebuttal")} mode to drill config\r\n`,
    `  2. Countdown + auto-submit on expiry\r\n`,
    `  3. Persist attempts to Supabase\r\n`,
    `  ${green("Edit")}(components/drill-card.tsx) ${green("+41")} ${ESC}31m-6${ESC}0m\r\n`,
    `  ${green("Write")}(lib/drills/timed.ts) ${green("+88")}\r\n`,
    `  ${cyan("Bash")}(npm run lint) ${dim("…")}\r\n`,
    `  ${green("✓")} lint passed ${dim("(2.1s)")}\r\n`,
    `  ${cyan("Bash")}(npm test -- drills) ${dim("…")}\r\n`,
    `  ${green("✓")} 14 passed ${dim("(3.8s)")}\r\n`,
    `${dim("> ")}Thinking${dim("…")}\r\n`,
  ];
}

export const MOCK_DIFF = `diff --git a/components/drill-card.tsx b/components/drill-card.tsx
index 3b1c2aa..9f0e4d1 100644
--- a/components/drill-card.tsx
+++ b/components/drill-card.tsx
@@ -12,9 +12,16 @@ export function DrillCard({ drill }: Props) {
   const [answer, setAnswer] = useState("")
-  const submit = () => onSubmit(answer)
+  const timer = useTimer(drill.mode === "timed" ? drill.seconds : null)
+
+  useEffect(() => {
+    if (timer.expired) submit()
+  }, [timer.expired])
+
+  const submit = () => onSubmit(answer, { elapsed: timer.elapsed })

   return (
     <Card>
+      {timer.active && <Countdown value={timer.remaining} />}
       <DrillPrompt text={drill.prompt} />
diff --git a/lib/drills/timed.ts b/lib/drills/timed.ts
new file mode 100644
--- /dev/null
+++ b/lib/drills/timed.ts
@@ -0,0 +1,8 @@
+export type DrillMode = "standard" | "timed"
+
+export interface TimedConfig {
+  seconds: number
+  autoSubmit: boolean
+}
+
+export const DEFAULT_TIMED: TimedConfig = { seconds: 90, autoSubmit: true }
`;

/* ------------------------------ ship workflow ------------------------------ */

/** Mirrors the `ship:` blocks in projects/*.yaml. Every project edits in place; only Pantheon has staging → main. */
export function mockShipConfigs(): Record<string, ShipConfig> {
  const plain = (checks: string[], open_local_after = false): ShipConfig => ({
    use_worktree: false,
    branch: null,
    pull_before_start: false,
    checks,
    open_local_after,
    push_command: "git push origin HEAD",
    promote_command: null,
    promote_label: "Promote to main",
  });
  return {
    pantheon: {
      use_worktree: false,
      branch: "staging",
      pull_before_start: true,
      checks: ["npm run lint", "npm run typecheck"],
      open_local_after: true,
      push_command: "git push origin staging",
      promote_command: "git push origin origin/staging:main",
      promote_label: "Promote staging → main (production)",
    },
    "racing-ai": plain(["python -m pytest -q"]),
    "racing-generations": plain(["python -m pytest -q"]),
    tanayos: plain(["npm run lint", "npm run typecheck"]),
    // not a git repo: no checks, nothing to push
    rov: { ...plain([]), push_command: null },
  };
}

export const shipStep = (name: string, status: ShipStep["status"] = "pending", detail = "", now?: number): ShipStep => ({
  name,
  status,
  detail,
  started_at: status !== "pending" && now ? iso(now) : null,
  finished_at: (status === "ok" || status === "failed" || status === "skipped") && now ? iso(now) : null,
});

/** Fresh pipeline for one agent run of a ship project. */
export function mockShipSteps(config: ShipConfig, now: number, agentStatus: ShipStep["status"] = "running"): ShipStep[] {
  return [
    ...(config.branch ? [shipStep("branch", "ok", `on ${config.branch}`, now)] : []),
    ...(config.pull_before_start ? [shipStep("pull", "ok", `$ git pull --ff-only\nAlready up to date.`, now)] : []),
    shipStep("agent", agentStatus, "", now),
    ...config.checks.map((c) => shipStep(c)),
    ...(config.open_local_after ? [shipStep("dev server")] : []),
    ...(config.push_command ? [shipStep("push")] : []),
    ...(config.promote_command ? [shipStep("promote")] : []),
  ];
}

export function mockShipStates(now: number): Record<string, ShipState> {
  const configs = mockShipConfigs();
  const idle = (project_id: string): ShipState => ({
    project_id,
    stage: "idle",
    agent_id: null,
    task_id: null,
    steps: [],
    local_url: null,
    commits_ahead: 0,
    can_push: false,
    can_promote: false,
    queue: [],
    branch: configs[project_id]?.branch ?? null,
    current_branch: project_id === "rov" ? null : project_id === "pantheon" ? "staging" : "main",
    updated_at: iso(now),
  });
  return {
    pantheon: {
      ...idle("pantheon"),
      stage: "agent_running",
      agent_id: "agt_pan01",
      task_id: "tsk_pan1",
      steps: mockShipSteps(configs.pantheon, now - 14 * MIN),
      commits_ahead: 2,
      queue: ["Fix lesson card overflow on mobile"],
    },
    "racing-ai": {
      ...idle("racing-ai"),
      stage: "agent_running",
      agent_id: "agt_rac01",
      task_id: "tsk_rac1",
      steps: mockShipSteps(configs["racing-ai"], now - 6 * MIN),
    },
    "racing-generations": idle("racing-generations"),
    tanayos: idle("tanayos"),
    rov: idle("rov"),
  };
}

export const MOCK_CHECK_OUTPUT: Record<string, string> = {
  "npm run lint": "> eslint\n\n✔ No ESLint warnings or errors",
  "npm run typecheck": "> tsc --noEmit\n\nFound 0 errors.",
  "python -m pytest -q": "........................                                  [100%]\n24 passed in 3.12s",
};
