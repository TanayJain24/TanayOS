// Demo data for ?mock=1 (never used against a live API).
import type { CheckStatus, DoctorCheck, DoctorRun, DoctorStatus, FixResult, ProviderHealth } from "./api";

const ago = (s: number) => new Date(Date.now() - s * 1000).toISOString();

function c(id: string, name: string, group: string, status: CheckStatus, detail: string, fix: DoctorCheck["fix"] = null, critical = false): DoctorCheck {
  return { id, name, group, status, ok: status === "ok", detail, critical, source: group === "Integrations" ? id.split(".")[0] : "core", fix };
}

const FALLBACK = {
  id: "fb-demo",
  at: ago(140),
  preferred: "gemini",
  from: "gemini-3.5-flash",
  to: "qwen3:4b-instruct",
  provider: "ollama:qwen3:4b-instruct",
  reason: "gemini-3.5-flash overloaded (503), gemini-3.8-flash overloaded (503)",
  note: "gemini-3.5-flash overloaded (503), gemini-3.8-flash overloaded (503) → answered by local Qwen (qwen3:4b-instruct)",
  intent: "general_question",
};

const fixed = new Set<string>();

export function mockRun(fast: boolean): DoctorRun {
  const checks: DoctorCheck[] = [
    c("api", "API (orchestrator)", "Services", "ok", "Answering on :4200 in 4 ms · up 3h", null, true),
    c("web", "Web app", "Services", "ok", "http://127.0.0.1:4100/ answered in 38 ms"),
    c("launchagents", "LaunchAgents", "Services", "ok", "orchestrator: running (pid 70599) · web: running (pid 65367)"),
    c("components", "Core components", "Services", "ok", "router ✓, answerer ✓, agent_manager ✓, usage_monitor ✓"),
    c("extension", "Chrome extension", "Services", "ok", "Last request 41s ago (212 since the API started)"),
    fixed.has("ollama_running")
      ? c("ollama_running", "Ollama running", "Models", "ok", "http://127.0.0.1:11434 · 3 model(s) pulled", null, true)
      : c("ollama_running", "Ollama running", "Models", "fail", "Not reachable at http://127.0.0.1:11434.", { label: "Start Ollama", command: "open -a Ollama", action: true }, true),
    c("ollama_model", "Local model", "Models", "ok", "qwen3:4b-instruct is pulled"),
    c("ollama_vision", "Local vision model", "Models", "warn", "qwen2.5vl:7b isn't pulled — image questions need Gemini or go to ChatGPT.", { label: "Pull qwen2.5vl:7b", command: "ollama pull qwen2.5vl:7b", action: true }),
    c("ollama_speed", "Local model speed", "Models", fast ? "ok" : "warn", fast ? "Last answer took 6.2 s (3 min ago) · qwen3:4b-instruct is loaded in memory" : "Tiny test answer in 17.9 s — slow: Low Power Mode or memory pressure?"),
    { ...c("gemini", "Gemini API key", "Models", "warn", "Key works, but gemini-3.5-flash overloaded (503) → answered by gemini-3.8-flash · tested 4 min ago", { label: "Re-test now", action: true }), answered_by: "gemini-3.8-flash" },
    c("model_fallback", "Answer fallbacks", "Models", "warn", `Falling back now: ${FALLBACK.note} (2 min ago)`),
    c("claude_cli", "Claude Code CLI", "Tools", "ok", "2.1.296 (Claude Code) · logged in", null, true),
    c("docker", "Docker", "Tools", "warn", "Docker isn't running.", { label: "Start Docker", command: "open -a Docker", action: true }),
    c("git", "git + GitHub CLI", "Tools", "ok", "git 2.56.0 · gh logged in as tanay"),
    c("notifications", "Notifications", "Tools", "ok", "terminal-notifier found. If banners don't appear: System Settings → Notifications → terminal-notifier → Allow.", { label: "Send a test notification", action: true }),
    c("disk", "Disk space", "Machine", "ok", "98.7 GB free of 460.4 GB"),
    c("memory", "Memory pressure", "Machine", "warn", "39% memory free · swap 7.4 GB used · Ollama holds qwen3:4b-instruct (3.0 GB) — expect slow local answers.", { label: "Free memory", command: "Quit unused apps/browser tabs; `ollama stop <model>` unloads a model", action: false }),
    c("low_power", "Low Power Mode", "Machine", "warn", "On — local Qwen answers are ~3× slower.", { label: "Turn it off on the charger", command: "System Settings → Battery → Low Power Mode → Only on Battery", action: false }),
    c("db", "Database & backups", "Data & projects", "ok", "DB 3.0 MB (+1.2 MB WAL) · 3 backup(s), newest 1h ago", { label: "Back up now", action: true }),
    c("projects", "Project folders", "Data & projects", "ok", "All 5 project folders exist"),
    c("devserver.pantheon", "Dev server · Pantheon", "Data & projects", "warn", "Crashed · http://localhost:3000 — see its log on the project page.", { label: "Restart it", action: true }),
    c("devserver.racing-ai", "Dev server · Racing AI", "Data & projects", "ok", "Stopped (starts on demand)"),
    c("claude_sessions", "External Claude sessions", "Data & projects", "ok", "2 open, none inside a TanayOS project"),
    c("google.calendar", "Google Calendar", "Integrations", "ok", "3 calendars synced 2 min ago"),
    c("todoist.token", "Todoist", "Integrations", "fail", "TODOIST_TOKEN isn't set.", { label: "How to fix", command: "Add TODOIST_TOKEN=… to .env", action: false }),
  ];
  const summary = { ok: 0, warn: 0, fail: 0 } as Record<CheckStatus, number>;
  checks.forEach((x) => (summary[x.status] += 1));
  return {
    ran_at: new Date().toISOString(),
    fast,
    duration_ms: fast ? 1840 : 8350,
    summary,
    checks,
    groups: ["Services", "Models", "Tools", "Machine", "Data & projects", "Integrations"],
    models: { falling_back: true, fallback: FALLBACK },
  };
}

export function mockStatus(): DoctorStatus {
  const run = mockRun(true);
  const problems = run.checks.filter((x) => x.status !== "ok").map(({ id, name, status, detail }) => ({ id, name, status, detail }));
  return {
    ran_at: run.ran_at,
    level: problems.some((p) => p.status === "fail") ? "fail" : problems.length ? "warn" : "ok",
    summary: run.summary,
    problems,
    falling_back: true,
    fallback: FALLBACK,
  };
}

export function mockModels(): ProviderHealth {
  return {
    gemini: {
      "gemini-3.5-flash": { model: "gemini-3.5-flash", status: "overloaded", latency_ms: 412, http_status: 503, at: ago(140) },
      "gemini-3.8-flash": { model: "gemini-3.8-flash", status: "overloaded", latency_ms: 380, http_status: 503, at: ago(139) },
      "gemini-flash-latest": { model: "gemini-flash-latest", status: "ok", latency_ms: 2210, http_status: 200, at: ago(1500) },
    },
    ollama: { status: "up", latency_ms: 6200, model: "qwen3:4b-instruct", at: ago(138) },
    falling_back: true,
    fallback: FALLBACK,
    recent_fallbacks: [FALLBACK, { ...FALLBACK, id: "fb-old", at: ago(5400), note: "local qwen3:4b-instruct not running → answered by gemini-3.5-flash" }],
    configured: { gemini: ["gemini-3.5-flash", "gemini-3.8-flash", "gemini-flash-latest"], local: "qwen3:4b-instruct", gemini_key: true },
  };
}

export async function mockFix(id: string): Promise<FixResult> {
  await new Promise((r) => setTimeout(r, 700));
  fixed.add(id);
  if (id === "ollama_running") return { ok: true, message: "Ran `open -a Ollama` — Ollama is up." };
  if (id === "db") return { ok: true, message: "Backed up to tanayos-20261009-231500.db (3.0 MB)." };
  return { ok: true, message: "Done (demo)." };
}
