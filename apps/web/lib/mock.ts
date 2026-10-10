// Realistic mock data so the UI is fully usable when the orchestrator is offline.
// Everything is generated relative to `now` at boot (never at module load) so SSR stays deterministic.
import type {
  Agent,
  AgentProgress,
  ReportItem,
  ShipLink,
  ShipReport,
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
  Conversation,
  Topic,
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
      last_activity: iso(now - 6 * MIN),
      active_agents: 0,
      active_tasks: 2,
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
      active_agents: 0,
      active_tasks: 1,
      git: { is_repo: true, branch: "main", changed_files: 3, ahead: 0, behind: 1, last_commit: "Normalize sensor rays" },
    },
    {
      id: "racing-generations",
      name: "Racing Generations",
      path: "~/code/RacingGenerations",
      status: "ARCHIVED",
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
      status: "ARCHIVED",
      description: "This command center.",
      aliases: ["tanayos", "tanay os", "dashboard"],
      skills: ["git"],
      color: "#c9c9d6",
      staging_url: "http://127.0.0.1:4100",
      last_activity: iso(now - 20_000),
      active_agents: 1,
      active_tasks: 3,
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
      status: "COMPLETED",
      task: PANTHEON_TASK,
      started_at: iso(now - 24 * MIN),
      finished_at: iso(now - 6 * MIN),
      git_branch: "staging",
      worktree_path: null,
      exit_code: 0,
      summary: "Fixed 9 of 12 Supabase bugs on staging; one question about the streak table before I touch it.",
    },
    {
      id: "agt_rac01",
      type: "claude_code",
      project_id: "racing-ai",
      task_id: "tsk_rac1",
      model: "claude-sonnet",
      process_id: 48302,
      working_directory: "~/code/EvoRacingSim",
      status: "COMPLETED",
      task: RACING_TASK,
      started_at: iso(now - 31 * MIN),
      finished_at: iso(now - 3 * MIN),
      git_branch: "main",
      worktree_path: null,
      exit_code: 0,
      summary: "The 3D race against the AI works again — countdown starts the race, the AI car drives, and the race ends after the last lap.",
    },
    {
      id: "agt_tos02",
      type: "claude_code",
      project_id: "tanayos",
      task_id: "tsk_tos4",
      model: "claude-opus",
      process_id: 48544,
      working_directory: "~/code/TanayOS",
      status: "RUNNING",
      task: "Add a right-hand project rail with attention glow",
      started_at: iso(now - 4 * MIN),
      finished_at: null,
      git_branch: "main",
      worktree_path: null,
      exit_code: null,
      summary: null,
      progress: {
        todos: [
          { content: "Derive attention per project", status: "completed" },
          { content: "Push attention live over the WebSocket", status: "completed" },
          { content: "Build the rail with big project circles", status: "in_progress" },
          { content: "Glow + pop animations (reduced-motion safe)", status: "pending" },
          { content: "Tests, lint, typecheck", status: "pending" },
        ],
        done: 2,
        total: 5,
        percent: 40,
        current: "Build the rail with big project circles",
        subagents: [{ id: "toolu_tos02_0", description: "Explore the existing orbit node visuals", status: "completed", started_at: iso(now - 3 * MIN), finished_at: iso(now - 2 * MIN) }],
        tool_calls: 23,
      },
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
    t("tsk_pan1", "pantheon", "Fix Supabase-reported bugs", "DONE", 24, "agt_pan01", 1),
    t("tsk_pan2", "pantheon", "Fix lesson card overflow on mobile", "TODO", 300),
    t("tsk_pan3", "pantheon", "Permissions for practice submissions", "WAITING", 900),
    t("tsk_rac1", "racing-ai", "Fix 3D race against the AI", "DONE", 31, "agt_rac01", 1),
    t("tsk_rac2", "racing-ai", "Export best genome to JSON", "TODO", 1400),
    t("tsk_gen1", "racing-generations", "Reward curve smoothing", "TODO", 2000, null, 3),
    t("tsk_rov1", "rov", "OpenCV arm64 build", "BLOCKED", 160, "agt_rov01", 1),
    t("tsk_tos1", "tanayos", "Claude usage scanner", "DONE", 72, "agt_tos01"),
    t("tsk_tos2", "tanayos", "Files page (Phase 7)", "TODO", 600, null, 3),
    t("tsk_tos3", "tanayos", "Wire WebSocket reconnect", "IN_PROGRESS", 30),
    t("tsk_tos4", "tanayos", "Project rail with attention glow", "IN_PROGRESS", 4, "agt_tos02", 1),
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
    e("agent.started", 4 * 60, "tanayos", { task: "Add a right-hand project rail with attention glow" }, "agt_tos02"),
    e("agent.completed", 6 * 60, "pantheon", { summary: "Fixed 9 of 12 Supabase bugs; one question" }, "agt_pan01"),
    e("model.request", 70, null, { provider: "ollama", model: "qwen3:8b", kind: "route" }),
    e("agent.completed", 3 * 60, "racing-ai", { summary: "3D race vs AI fixed" }, "agt_rac01"),
    e("task.completed", 3 * 60, "racing-ai", { title: "Fix 3D race against the AI" }),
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
        "1 agent running — TanayOS (project rail, 40%). Racing AI is ready to push, Pantheon is waiting on your answer about the streak table. Purdue ROV is BLOCKED on the OpenCV arm64 build. Claude 5h usage ≈ 64% (estimate).",
      created_at: iso(now - 20 * MIN + 1500),
      route: route("system_query", null, "system"),
      provider: "system",
      agent_id: null,
      handoff_url: null,
    },
  ];
}

/** Racing AI's long-running chat: ~120 messages over the last week (exercises infinite scroll + date separators). */
const RACING_EXCHANGES: [string, string, "local" | "external" | "claude_code"][] = [
  ["how is the ai opponent steering right now?", "It follows the spline's tangent with a PD controller on cross-track error (kp 1.8, kd 0.35) and looks 0.9s ahead for the target point.", "local"],
  ["why does it clip the inside wall on turn 4?", "The look-ahead point cuts the corner: at 0.9s the target sits past the apex, so the PD pulls it inside early. Clamp the look-ahead to the next apex on tight turns.", "local"],
  ["what's a good reward for staying on the racing line?", "Reward progress along the centerline (Δs per tick), subtract 0.2 × |cross-track error|, and a flat −5 for wall contact. Keep it dense so PPO doesn't stall.", "external"],
  ["ppo or sac for the throttle policy?", "SAC handles the continuous throttle/brake better and is more sample-efficient; PPO is simpler to tune. With ~2M steps of sim budget I'd try SAC first.", "external"],
  ["the sim runs at 40fps with 8 cars, can we speed it up", "Batch the raycasts: one `Physics.RaycastCommand` job for all cars instead of 8×12 individual casts. That usually doubles the frame rate.", "local"],
  ["add a debug overlay that draws each car's target point", "Started a Claude Code agent on **Racing AI** for the debug overlay.", "claude_code"],
  ["what's our best lap vs the ai on monza now?", "You: 1:21.4. AI (hard): 1:19.8, (medium): 1:23.1. The hard AI gains most in the Lesmo corners.", "local"],
  ["make medium a bit faster, it feels too easy", "Bump medium's max speed factor from 0.88 → 0.92 and its brake point 4% later. That should land it around 1:21–1:22.", "local"],
  ["the ai crashes into me when I brake early", "Its collision avoidance only checks the car directly ahead on the spline, not your actual position. Add a short forward box-cast and ease off throttle when it hits a car.", "local"],
  ["can the cars draft behind each other?", "Yes — reduce drag by up to 25% when a car is within 12m behind another and within ±2m laterally. It adds overtakes on straights for free.", "external"],
  ["should the ai rubber-band?", "Mild rubber-banding (±4% top speed based on gap) keeps races close without feeling unfair. Turn it off on hard.", "external"],
  ["train it on the new nürburgring track", "Started a Claude Code agent on **Racing AI** to add the Nürburgring spline and kick off training.", "claude_code"],
  ["training reward plateaued at 0.62", "Plateau at 0.62 usually means it learned to stay on track but not to brake late. Add a lap-time improvement bonus and lower entropy coefficient to 0.005.", "external"],
  ["what's left for the 3d race mode?", "1. Countdown + false-start rule\n2. Lap timer HUD\n3. AI difficulty picker\n4. Results screen\n\nThe first two are done.", "local"],
];

/** A topic's single chat for mock mode, plus agent → chat links for agents' reports. */
export function mockConversations(
  now: number,
  statusChat: ChatMessage[],
): {
  conversations: Conversation[];
  messages: Record<string, ChatMessage[]>;
  agentConversations: Record<string, string>;
  topics: Topic[];
} {
  const DAY = 24 * HOUR;
  const msg = (conv: string, id: string, role: ChatMessage["role"], content: string, ago: number, extra: Partial<ChatMessage> = {}): ChatMessage => ({
    id,
    conversation_id: conv,
    role,
    content,
    created_at: iso(now - ago),
    route: null,
    provider: role === "assistant" ? "claude_code" : null,
    agent_id: null,
    handoff_url: null,
    ...extra,
  });

  // ~120 Racing AI messages spread over 6 days (a few sessions a day), then today's "fix the 3d race" request
  const racing: ChatMessage[] = [];
  const sessions = [6 * DAY + 3 * HOUR, 5 * DAY + 6 * HOUR, 4 * DAY + 2 * HOUR, 3 * DAY + 7 * HOUR, 2 * DAY + 4 * HOUR, DAY + 5 * HOUR, DAY + HOUR, 5 * HOUR];
  let n = 0;
  for (let si = 0; si < sessions.length; si++) {
    for (let k = 0; k < 7; k++) {
      const [q, a, kind] = RACING_EXCHANGES[n % RACING_EXCHANGES.length];
      const round = Math.floor(n / RACING_EXCHANGES.length);
      const ago = sessions[si] - k * 9 * MIN;
      const id = `msg_ra${String(n).padStart(3, "0")}`;
      racing.push(msg("chat-racing-ai", `${id}u`, "user", round ? `${q} (again — round ${round + 1})` : q, ago));
      racing.push(
        msg("chat-racing-ai", `${id}a`, "assistant", a, ago - 4000, {
          provider: kind === "claude_code" ? "claude_code" : kind === "external" ? "gemini" : "ollama",
          route: route(kind === "claude_code" ? "coding_task" : "general_question", "racing-ai", kind === "claude_code" ? "claude_code" : kind),
        }),
      );
      n++;
    }
  }
  racing.push(
    msg("chat-racing-ai", "msg_r21", "user", "the ai opponent is way too good on hard, ideas?", 2 * HOUR),
    msg("chat-racing-ai", "msg_r22", "assistant", "Cap its look-ahead to ~0.6s on hard, add a little steering noise, and let it brake 5–10% early into hairpins. That keeps it fast but beatable.", 2 * HOUR - 4000, {
      provider: "ollama",
      route: route("general_question", "racing-ai", "local"),
    }),
    msg("chat-racing-ai", "msg_r1", "user", "the 3d race against the ai wasn't working for me last time, fix it", 32 * MIN),
    msg("chat-racing-ai", "msg_r2", "assistant", "Started a Claude Code agent on **Racing AI** for: “the 3d race against the ai wasn't working for me last time, fix it”.", 32 * MIN - 2000, {
      agent_id: "agt_rac01",
      route: route("coding_task", "racing-ai", "claude_code"),
    }),
  );

  const messages: Record<string, ChatMessage[]> = {
    "chat-general": [
      msg("chat-general", "msg_g21", "user", "zustand vs redux for a small dashboard?", 5 * HOUR),
      msg("chat-general", "msg_g22", "assistant", "Zustand. One store file, no providers or reducers, selectors keep re-renders tight. Redux Toolkit only pays off with a big team or heavy middleware needs.", 5 * HOUR - 3000, {
        provider: "ollama",
        route: route("general_question", null, "local"),
      }),
      ...statusChat.map((m) => ({ ...m, conversation_id: "chat-general" })),
    ],
    "chat-racing-ai": racing,
    "chat-pantheon": [
      msg("chat-pantheon", "msg_p31", "user", "what should the drill timer say when time runs out?", 3 * DAY),
      msg("chat-pantheon", "msg_p32", "assistant", "Keep it short and neutral: **“Time — finish your sentence.”** PF judges expect a grace sentence, so it shouldn't feel like a hard cut.", 3 * DAY - 4000, {
        provider: "gemini",
        route: route("general_question", "pantheon", "external"),
      }),
      msg("chat-pantheon", "msg_p1", "user", "pantheon: sweep the Supabase auth bugs on staging", DAY + 3 * HOUR),
      msg("chat-pantheon", "msg_p2", "assistant", "Started a Claude Code agent on **Pantheon** for the Supabase bug sweep.", DAY + 3 * HOUR - 2000, {
        agent_id: "agt_pan01",
        route: route("coding_task", "pantheon", "claude_code"),
      }),
      msg("chat-pantheon", "msg_p21", "user", "the lesson card overflows on mobile in pantheon, can you look", 2 * HOUR),
      msg("chat-pantheon", "msg_p22", "assistant", "The card's title row has `whitespace-nowrap` and a fixed `min-w-[340px]`. On a 375px viewport that pushes the CTA off-screen — dropping the min width and letting the title wrap fixes it.", 2 * HOUR - 3000, {
        provider: "ollama",
        route: route("general_question", "pantheon", "local"),
      }),
      msg("chat-pantheon", "msg_p23", "user", "ok do it", 2 * HOUR - 60_000),
      msg("chat-pantheon", "msg_p24", "assistant", "Started a Claude Code agent on **Pantheon** for the lesson card overflow.", 2 * HOUR - 62_000, {
        route: route("coding_task", "pantheon", "claude_code"),
      }),
      msg(
        "chat-pantheon",
        "msg_p3",
        "assistant",
        `**Pantheon**: Claude finished. 9 fixed, 3 not fixed.\n\n**Claude needs your answer** (reply with \`@pantheon …\`):\n- ${PANTHEON_QUESTION}`,
        6 * MIN,
        { provider: "system", route: route("coding_task", "pantheon", "claude_code") },
      ),
    ],
    "chat-topic-habit-tracker-app": [
      msg("chat-topic-habit-tracker-app", "msg_h1", "user", "MVP scope for a habit tracker app — what's the smallest useful version?", DAY + 5 * HOUR),
      msg("chat-topic-habit-tracker-app", "msg_h2", "assistant", "1. Add a habit (name + days of week)\n2. Tap to check off today\n3. Streak count per habit\n4. Local reminders\n\nSkip accounts, social and charts for v1.", DAY + 5 * HOUR - 5000, {
        provider: "gemini",
        route: route("general_question", null, "external"),
      }),
    ],
    "chat-rov": [
      msg("chat-rov", "msg_v1", "user", "why does the opencv build fail on the rov pi?", 4 * DAY),
      msg("chat-rov", "msg_v2", "assistant", "The arm64 wheel for `opencv-python` 4.10 isn't published for Python 3.13. Pin 3.12 or build from source with `-DWITH_FFMPEG=OFF`.", 4 * DAY - 4000, {
        provider: "ollama",
        route: route("general_question", "rov", "local"),
      }),
    ],
    "chat-racing-generations": [
      msg("chat-racing-generations", "msg_g1", "user", "ideas for a better reward function in racing generations", 19 * DAY),
      msg("chat-racing-generations", "msg_g2", "assistant", "Reward progress along the centerline, penalise wall contact and idle time, and add a small bonus for lap time improvement.", 19 * DAY - 5000, {
        provider: "gemini",
        route: route("general_question", "racing-generations", "external"),
      }),
    ],
  };
  for (const list of Object.values(messages)) list.sort((x, y) => (x.created_at < y.created_at ? -1 : 1));
  const conv = (topic: string, title: string): Conversation => {
    const id = `chat-${topic}`;
    const list = messages[id];
    return { id, title, topic, created_at: list[0].created_at, updated_at: list[list.length - 1].created_at, message_count: list.length };
  };
  return {
    conversations: [
      conv("general", "General"),
      conv("racing-ai", "Racing AI"),
      conv("pantheon", "Pantheon"),
      conv("topic-habit-tracker-app", "Habit Tracker App"),
      conv("rov", "Purdue ROV"),
      conv("racing-generations", "Racing Generations"),
    ],
    messages,
    agentConversations: { agt_rac01: "chat-racing-ai", agt_pan01: "chat-pantheon", agt_tos02: "chat-general" },
    topics: [
      {
        id: "topic-habit-tracker-app",
        title: "Habit Tracker App",
        kind: "custom",
        created_at: iso(now - 3 * DAY),
        conversation_id: "chat-topic-habit-tracker-app",
      },
    ],
  };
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
  /** The current chat's project (sticky context): used when the message names no other project. */
  defaultProject: string | null = null,
): { reply: ChatMessage; agent: Agent | null } {
  const lower = message.toLowerCase();
  const project =
    projects.find((p) => [p.id, p.name.toLowerCase(), ...p.aliases].some((a) => lower.includes(a.toLowerCase()))) ??
    projects.find((p) => p.id === defaultProject) ??
    null;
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
    "racing-ai": plain(["python -m pytest -q"], true),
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

export const PANTHEON_QUESTION = "Which table should the streak counter read from: practice_runs or practice_log? Both have a completed_at.";

const allOk = (steps: ShipStep[], now: number) => steps.map((x) => ({ ...x, status: "ok" as const, started_at: x.started_at ?? iso(now), finished_at: iso(now) }));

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
    // pushed to staging, being verified: 5 fixes (2 ✓, 1 ✗ needs work, 2 to check) + Claude's open question
    // → "Needs your answer" + "Needs work"
    pantheon: (() => {
      const base = pantheonScenario(PANTHEON_TASK);
      const verdicts: [ReportItem["verdict"], string][] = [
        ["fixed", ""],
        ["fixed", ""],
        ["needs_work", "Still double-counts when I open the lesson from the dashboard instead of /lessons."],
        ["unchecked", ""],
        ["unchecked", ""],
      ];
      const fixed = base.report.fixed.slice(0, 5).map((it, i) => ({ ...it, verdict: verdicts[i][0], note: verdicts[i][1], checked: verdicts[i][0] === "fixed" }));
      return {
        ...idle("pantheon"),
        stage: "pushed" as const,
        agent_id: "agt_pan01",
        task_id: "tsk_pan1",
        steps: allOk(mockShipSteps(configs.pantheon, now - 24 * MIN), now - 6 * MIN).map((x) => (x.name === "promote" ? shipStep("promote") : x)),
        local_url: "http://localhost:3000",
        can_promote: true,
        report: { ...base.report, fixed, questions: [PANTHEON_QUESTION] },
        links: base.links,
        review: { total: 5, fixed: 2, needs_work: 1, unchecked: 2 },
        questions: [PANTHEON_QUESTION],
        updated_at: iso(now - 6 * MIN),
      };
    })(),
    // checks passed, localhost is up, two commits waiting → "Ready to push" + "Task done"
    "racing-ai": {
      ...idle("racing-ai"),
      stage: "ready_to_push",
      agent_id: "agt_rac01",
      task_id: "tsk_rac1",
      steps: allOk(mockShipSteps(configs["racing-ai"], now - 31 * MIN), now - 3 * MIN).map((x) => (x.name === "push" ? shipStep("push") : x)),
      local_url: "http://localhost:8000",
      commits_ahead: 2,
      can_push: true,
      report: racingScenario().report,
      links: [{ label: "Local", url: "http://localhost:8000" }],
      ready_notice: true,
      updated_at: iso(now - 3 * MIN),
    },
    "racing-generations": idle("racing-generations"),
    // an agent at 40% (see mockAgents → agt_tos02)
    tanayos: {
      ...idle("tanayos"),
      stage: "agent_running",
      agent_id: "agt_tos02",
      task_id: "tsk_tos4",
      steps: mockShipSteps(configs.tanayos, now - 4 * MIN),
    },
    rov: idle("rov"),
  };
}

export const MOCK_CHECK_OUTPUT: Record<string, string> = {
  "npm run lint": "> eslint\n\n✔ No ESLint warnings or errors",
  "npm run typecheck": "> tsc --noEmit\n\nFound 0 errors.",
  "python -m pytest -q": "........................                                  [100%]\n24 passed in 3.12s",
};

/* ------------------------------ agent scenarios ------------------------------ */
// A scripted run: TodoWrite plan advancing, subagents spawning/finishing, then a ship report.

export interface MockScenario {
  key: string;
  /** seconds from start at which each todo becomes in_progress (the previous one completes) */
  todos: { content: string; at: number }[];
  subagents: { description: string; at: number; dur: number; fail?: boolean }[];
  /** seconds from start at which the agent completes */
  doneAt: number;
  summary: string;
  report: ShipReport;
  links: ShipLink[];
  preexisting: string[];
  script: string[];
}

const item = (title: string, detail: string, files: string[], how_to_verify: string, blocker = ""): ReportItem => ({
  title,
  detail,
  files,
  how_to_verify,
  blocker,
  checked: false,
  verdict: "unchecked",
  note: "",
});

export const RACING_TASK = "the 3d race against the ai wasn't working for me last time, fix it";

function racingScenario(): MockScenario {
  return {
    key: "racing",
    todos: [
      { content: "Reproduce the 3D race-vs-AI flow locally", at: 1.5 },
      { content: "Trace why the AI car never leaves the grid", at: 6.5 },
      { content: "Fix countdown timer not starting the race", at: 12 },
      { content: "Load the trained genome for the AI opponent", at: 18 },
      { content: "Fix lap counter / finish detection", at: 24 },
      { content: "Run pytest + headless race smoke test", at: 30 },
      { content: "Commit and write the ship report", at: 36 },
    ],
    subagents: [
      { description: "Explore the 3D race scene and game loop", at: 3, dur: 10 },
      { description: "Audit how the AI opponent loads its genome", at: 4, dur: 12 },
      { description: "Check WebGL renderer console errors", at: 9, dur: 12 },
      { description: "Write a headless race smoke test", at: 21, dur: 11 },
    ],
    doneAt: 40,
    summary: "The 3D race against the AI works again — countdown starts the race, the AI car drives, and the race ends after the last lap.",
    report: {
      summary:
        "The 3D race against the AI works again: the countdown starts the race, the AI car loads its trained genome and drives, and finishing the last lap ends the race. One physics issue is left for you to decide on.",
      fixed: [
        item(
          "Countdown starts the race again",
          "The countdown now runs off the render loop's delta time.",
          ["web/race3d/countdown.js", "web/race3d/game.js"],
          "Race vs AI → Start → 3-2-1-GO, both cars move",
        ),
        item(
          "AI car drives after GO",
          "best_genome.json is resolved from the package and validated on load.",
          ["racing/ai/loader.py", "web/race3d/ai_driver.js"],
          "Race vs AI → after GO → orange AI car follows the track",
        ),
        item(
          "Race ends after the last lap",
          "Finish-line crossings use the right checkpoint index.",
          ["web/race3d/laps.js"],
          "Race vs AI → finish 3 laps → results screen with lap times",
        ),
      ],
      not_fixed: [
        item(
          "AI car clips through hairpin walls",
          "Happens on the hairpin at ~95% throttle.",
          ["racing/physics/step.py"],
          "",
          "Needs a 120 Hz physics substep, which changes training — approve or retrain first.",
        ),
      ],
      notes: ["No retraining needed — the existing best_genome.json (generation 212) is used."],
      commits: ["8be04d7 Fix race countdown and finish detection", "3c91a2e Load AI genome from the package path"],
    },
    links: [{ label: "Local", url: "http://localhost:8000" }],
    preexisting: [],
    script: [
      `${bold("✻ Claude Code")} ${dim("— " + RACING_TASK)}\r\n`,
      `${dim("> ")}Reading project structure…\r\n`,
      `  ${cyan("Read")}(web/race3d/game.js) ${dim("· 412 lines")}\r\n`,
      `  ${cyan("Read")}(web/race3d/countdown.js) ${dim("· 64 lines")}\r\n`,
      `  ${cyan("Grep")}("best_genome") ${dim("· 3 matches")}\r\n`,
      `  ${cyan("Read")}(racing/ai/loader.py) ${dim("· 88 lines")}\r\n`,
      `  ${green("Edit")}(web/race3d/countdown.js) ${green("+12")} ${ESC}31m-9${ESC}0m\r\n`,
      `  ${green("Edit")}(racing/ai/loader.py) ${green("+21")} ${ESC}31m-4${ESC}0m\r\n`,
      `  ${green("Edit")}(web/race3d/laps.js) ${green("+3")} ${ESC}31m-3${ESC}0m\r\n`,
      `  ${cyan("Bash")}(python -m pytest -q) ${dim("…")}\r\n`,
      `  ${green("✓")} 26 passed ${dim("(3.4s)")}\r\n`,
      `${dim("> ")}Thinking${dim("…")}\r\n`,
    ],
  };
}

function pantheonScenario(task: string): MockScenario {
  const fixed: [string, string[], string][] = [
    ["Practice form keeps your draft", ["components/practice-form.tsx"], "Practice → type an answer, refresh → it is still there"],
    ["Lesson progress counts once per view", ["lib/progress/track.ts"], "Lessons → open one, refresh twice → progress shows one view"],
    ["Dashboard sorts newest first", ["app/dashboard/page.tsx", "lib/queries.ts"], "Dashboard → newest items are at the top"],
    ["Timed drill keeps your typed answer", ["components/drill-card.tsx"], "Drills → timed drill, type, let it expire → answer saved"],
    ["Settings save without a reload", ["app/settings/page.tsx"], "Settings → change a field → saved without a reload"],
    ["Leaderboard ties share a rank", ["lib/leaderboard.ts"], "Leaderboard → two equal scores show the same rank"],
    ["Deck order sticks after editing", ["app/decks/[id]/edit/page.tsx"], "Decks → reorder, edit a card → order stays"],
    ["New lessons appear without hard refresh", ["app/lessons/page.tsx"], "Publish a lesson → Lessons list shows it right away"],
    ["Large images get a clear size error", ["lib/upload-limits.ts", "components/image-upload.tsx"], "Profile → upload a >5 MB image → size error shown"],
  ];
  return {
    key: "pantheon",
    todos: [
      { content: "Pull error logs from the last 14 days", at: 1 },
      { content: "Group errors by cause", at: 5 },
      { content: "Fix the practice form bugs", at: 10 },
      { content: "Fix query + caching bugs in lessons and dashboard", at: 15 },
      { content: "Fix settings and upload bugs", at: 21 },
      { content: "Run lint + typecheck", at: 27 },
      { content: "Commit on staging and write the ship report", at: 31 },
    ],
    subagents: [
      { description: "Scan logs for recurring errors", at: 2, dur: 9 },
      { description: "Review the data layer for repeated errors", at: 3, dur: 12 },
      { description: "Audit lesson/drill queries for N+1 and cache bugs", at: 8, dur: 14 },
      { description: "Check upload handling", at: 12, dur: 7 },
      { description: "Repro the settings save bug", at: 17, dur: 9, fail: true },
      { description: "Verify fixes against staging data", at: 24, dur: 7 },
    ],
    doneAt: 34,
    summary: "Fixed 9 of 12 Supabase-reported bugs on staging; 3 need your input.",
    report: {
      summary: "Went through 14 days of Supabase errors: 12 distinct bugs. Fixed 9 on staging (1 migration), 3 need a decision or access I don't have.",
      fixed: fixed.map(([t, f, v]) => item(t, "Fixed the underlying query/policy; see the files.", f, v)),
      not_fixed: [
        item("Realtime presence drops after ~10 min", "", ["lib/realtime.ts"], "", "Likely the Supabase plan's connection limit — check the dashboard."),
        item("Password reset emails land in spam", "", [], "", "Needs a custom SMTP sender with SPF/DKIM."),
        item("Old drill attempts without a user", "", ["supabase/migrations"], "", "Deleting is destructive — confirm delete or backfill."),
      ],
      notes: [
        "Verify the change on staging before promoting to production.",
        "Your uncommitted edits were left untouched and not committed.",
      ],
      commits: ["a41f0c2 Fix practice form draft", "5be9d13 Fix lesson progress + caching bugs", "e07c8aa Fix settings and upload bugs"],
    },
    links: [
      { label: "Staging", url: "https://staging.pantheon.example.com" },
      { label: "Local", url: "http://localhost:3000" },
    ],
    preexisting: ["app/(marketing)/page.tsx", ".env.local.example"],
    script: [
      `${bold("✻ Claude Code")} ${dim("— " + task)}\r\n`,
      `${dim("> ")}Querying Supabase logs…\r\n`,
      `  ${cyan("Bash")}(supabase logs --since 14d) ${dim("· 318 errors")}\r\n`,
      `  ${cyan("Read")}(supabase/migrations/0041_drills.sql) ${dim("· 140 lines")}\r\n`,
      `  ${cyan("Grep")}("from('practice_log')") ${dim("· 7 matches")}\r\n`,
      `  ${green("Write")}(components/practice-form.tsx) ${green("+38")}\r\n`,
      `  ${green("Edit")}(lib/progress/track.ts) ${green("+9")} ${ESC}31m-5${ESC}0m\r\n`,
      `  ${green("Edit")}(app/settings/page.tsx) ${green("+14")} ${ESC}31m-6${ESC}0m\r\n`,
      `  ${cyan("Bash")}(npm run typecheck) ${dim("…")}\r\n`,
      `  ${green("✓")} 0 errors ${dim("(6.2s)")}\r\n`,
      `${dim("> ")}Thinking${dim("…")}\r\n`,
    ],
  };
}

function genericScenario(task: string): MockScenario {
  return {
    key: "generic",
    todos: [
      { content: "Read the relevant code", at: 1 },
      { content: "Plan the change", at: 5 },
      { content: "Implement it", at: 9 },
      { content: "Run the project's checks", at: 16 },
      { content: "Commit and write the ship report", at: 20 },
    ],
    subagents: [{ description: "Explore the codebase for related code", at: 2, dur: 7 }],
    doneAt: 23,
    summary: "Changes committed and ready for review.",
    report: {
      summary: `Done: ${task}`,
      fixed: [item(task.length > 80 ? task.slice(0, 77) + "…" : task, "", [], "Open the app and try the changed flow.")],
      not_fixed: [],
      notes: [],
      commits: ["1f2e3d4 " + (task.length > 50 ? task.slice(0, 47) + "…" : task)],
    },
    links: [],
    preexisting: [],
    script: mockScript(task),
  };
}

/** "Send N back to Claude": re-fix exactly the items the user marked needs work (titles are the prompt's "- " lines). */
function followUpScenario(task: string): MockScenario {
  const titles = task
    .split("\n")
    .filter((l) => l.startsWith("- "))
    .map((l) => l.slice(2).split(" — user: ")[0]);
  return {
    key: "follow-up",
    todos: [
      { content: "Re-read the items you marked needs work", at: 1 },
      { content: "Reproduce each one with your notes", at: 4 },
      { content: "Fix them", at: 8 },
      { content: "Run the project's checks", at: 13 },
      { content: "Commit and write the ship report", at: 16 },
    ],
    subagents: [{ description: "Reproduce the reported issues", at: 2, dur: 6 }],
    doneAt: 18,
    summary: `Follow-up: re-fixed ${titles.length} item${titles.length === 1 ? "" : "s"} you sent back.`,
    report: {
      summary: `Follow-up run: went through the ${titles.length} item${titles.length === 1 ? "" : "s"} you marked needs work, using your notes.`,
      fixed: titles.map((t) => item(t, "Re-fixed using your note.", [], "Re-check the same steps as before.")),
      not_fixed: [],
      notes: [],
      commits: ["9d1c0ab Follow-up fixes from staging verification"],
    },
    links: [
      { label: "Staging", url: "https://staging.pantheon.example.com" },
      { label: "Local", url: "http://localhost:3000" },
    ],
    preexisting: [],
    script: mockScript(task.split("\n")[0]),
  };
}

export function mockScenarioFor(projectId: string | null, task: string): MockScenario {
  if (task.startsWith("Follow-up from verification")) return followUpScenario(task);
  if (projectId === "racing-ai") return racingScenario();
  if (projectId === "pantheon" && /supabase|bug/i.test(task)) return pantheonScenario(task);
  return genericScenario(task);
}

export const PANTHEON_TASK = "check supabase for all the bugs and fix them";

export function emptyProgress(): AgentProgress {
  return { todos: [], done: 0, total: 0, percent: null, current: "Reading project…", subagents: [], tool_calls: 0 };
}

/**
 * Mock placement (the server does this after routing): a message that clearly names another project (by id, name or
 * @mention) is filed into that project's chat; one that only matches an alias gets a "Move there?" suggestion.
 */
export function mockPlacement(
  message: string,
  currentTopic: string,
  projects: Project[],
): { kind: "move" | "suggest"; project: Project } | null {
  const text = message.toLowerCase();
  if (text.startsWith("/")) return null;
  const esc = (w: string) => w.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const has = (w: string) => w.length > 1 && new RegExp(`(^|[^a-z0-9-])@?${esc(w.toLowerCase())}($|[^a-z0-9-])`).test(text);
  const strong = projects.find((p) => p.id !== currentTopic && (has(p.id) || has(p.name)));
  if (strong) {
    // "pantheon vs racing ai" while in Pantheon: mentioning the current project too means it stays
    const current = projects.find((p) => p.id === currentTopic);
    if (current && (has(current.id) || has(current.name))) return null;
    return { kind: "move", project: strong };
  }
  const weak = projects.find((p) => p.id !== currentTopic && p.aliases.some((a) => a.length > 3 && has(a)));
  return weak ? { kind: "suggest", project: weak } : null;
}
