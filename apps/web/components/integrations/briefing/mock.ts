// Demo data for `?mock=1` (never used against a real backend).

import type { Briefing, BriefingSettings, DailySettings, JobStatus, Summary, WeeklyList, WeeklySettings } from "./api";

const BRIEF_MD = `# Good morning — Friday, Oct 9

A packed but manageable day: two meetings before lunch, one homework deadline tonight, and Claude wrapped up the Racing AI start fix overnight.

**Today:** 3 meetings · 1 deadline today · 2 emails to reply · 1 project needs you

## Calendar
- 09:30–10:20 **CS 373** lecture (LWSN B155)
- 11:00 1:1 with Prof. Rivera
- 16:00 Pantheon sync

## Deadlines
- **CS 381 HW4** due 23:59 (Gradescope)

## Email
- Prof. Smith — "Re: extension request" (needs a reply)
- Purdue Hackers — sponsorship form (needs a reply)

## Needs you
- **Racing AI** — 3 commits ready to push

## Claude finished
- **Racing AI** — Race the AI never starts: 4 fixed, 1 not fixed (needs Docker)
- **Pantheon** — Fix leaderboard mobile layout

## Claude usage
- 5h: **42%** (ok) · resets 13:00
- 7d: **61%** (warn) · resets Mon 09:00
`;

const W41 = `# Week 41 · Oct 5 – Oct 11, 2026

_3 active projects · 47 commits (+9,812/−3,104) · 7 Claude runs · written by claude (claude-opus-5-5)_

## Racing AI
**In one line:** Made "Race the AI" start reliably by fixing a UDP port race between the dashboard and TORCS opponents.

### What I built
- A port-readiness wait in \`start.sh\` so each AI opponent's UDP port is open before the dashboard sends to it
- A copy step that ships the checkout's \`gui_race.sh\` into the container, keeping the script and image in sync

### The technical problem
TORCS opens an opponent's UDP port only after the previous car connects. The dashboard started sending to ports 3502+ immediately, so packets were dropped and the race never began.

### Approach & architecture
- Treated it as a startup-ordering bug, not a networking bug: added an explicit readiness check per port
- Kept the fix in the start script (one place) rather than adding retries in every client

### Trade-offs
- Startup is ~1–2 s slower per opponent in exchange for deterministic starts
- Polling the port is simpler than a handshake protocol but couples the script to TORCS' port scheme

### Tools & tech
Docker Desktop, TORCS, UDP sockets, Bash, Python

### Outcomes
- 4 of 5 reported issues fixed; the lap-timer issue is blocked on running Docker in the sandbox
- Verified manually: a 3-opponent race starts on the first try

### How I'd explain this in an interview
1. **Situation** Our racing simulator's "race against AI" mode hung at the countdown. **Action** I traced the startup sequence and found the dashboard sent UDP packets to opponent ports before TORCS opened them. **Result** Adding a per-port readiness wait made starts deterministic.
2. **Situation** Script drift between the repo and the Docker image caused confusing bugs. **Action** I copied the checkout's script into the container at start. **Result** One source of truth, no rebuilds needed for script changes.

## Pantheon
**In one line:** Shipped the student portal polish and a fundraising ledger with an approval queue.

### What I built
- Student portal: rebuilt pages, content modules, an assignments inbox
- Fundraising ledger: club ledger, requests, approval queue, PDF export

### The technical problem
Clubs needed auditable money flows; the old campaign model couldn't represent approvals.

### Approach & architecture
- Modeled the ledger as append-only entries with a separate approval state
- Built UI against a typed data contract first, backend later

### Trade-offs
- Sample data first means the backend contract may still change

### Tools & tech
Next.js, React, TypeScript, Supabase, Tailwind

### Outcomes
- 136 commits; lint + typecheck green on staging

### How I'd explain this in an interview
1. **Situation** Student clubs tracked fundraising in spreadsheets. **Action** I designed an append-only ledger with an approval queue. **Result** Every change is attributable and reviewable.

## Glossary
- **UDP** — a connectionless transport protocol; no delivery guarantee, so the receiver must be ready.
- **Race condition** — behavior that depends on the timing of independent events.
- **Append-only ledger** — records are never edited, only added, which makes history auditable.
- **Typed data contract** — a shared type definition the UI and backend both code against.

_No activity: ROV._
`;

const W40 = `# Week 40 · Sep 28 – Oct 4, 2026

_1 active project · 12 commits (+1,204/−310) · 2 Claude runs · written by gemini (gemini-2.5-flash)_

## TanayOS
**In one line:** Added topic chats with auto-filing of messages into project folders.

### What I built
- One long-running chat per topic, with migration of old conversations

### How I'd explain this in an interview
1. **Situation** Chats about different projects were mixed together. **Action** I added topics and a deterministic + LLM placement step. **Result** Messages land in the right project chat with an undo.

## Glossary
- **Idempotent migration** — a migration that can run more than once without changing the result after the first run.
`;

let settings: BriefingSettings = {
  daily: { enabled: true, time: "08:00", intro: true, notify: true, sections: {} },
  weekly: {
    enabled: true,
    weekday: 6,
    time: "18:00",
    writer: "auto",
    allow_gemini: true,
    claude_model: "",
    skip_claude_above_percent: 90,
    notify: true,
  },
  timezone: "EDT",
  own_sections: { claude: "Claude finished", attention: "Needs you", usage: "Claude usage" },
};

let status: JobStatus = { running: false };
let generateUntil = 0;

const summaries: Summary[] = [
  {
    week: "2026-W41",
    title: "Week 41 · Oct 5 – Oct 11, 2026",
    generated_at: "2026-10-11T22:01:00Z",
    provider: "claude",
    model: "claude-opus-5-5",
    cost_usd: 0.61,
    projects: ["Racing AI", "Pantheon", "TanayOS"],
    totals: { projects: 3, commits: 47, runs: 7, insertions: 9812, deletions: 3104 },
    markdown: W41,
  },
  {
    week: "2026-W40",
    title: "Week 40 · Sep 28 – Oct 4, 2026",
    generated_at: "2026-10-04T22:02:00Z",
    provider: "gemini",
    model: "gemini-2.5-flash",
    projects: ["TanayOS"],
    totals: { projects: 1, commits: 12, runs: 2, insertions: 1204, deletions: 310 },
    markdown: W40,
  },
];

export const mockBriefing = {
  today: (): Briefing => ({
    title: "Good morning — Friday, Oct 9",
    markdown: BRIEF_MD,
    intro: "",
    headline: ["3 meetings", "1 deadline today", "2 emails to reply", "1 project needs you"],
    notification: "Good morning — 3 meetings, 1 deadline today, 2 emails to reply, 1 project needs you",
    sections: [
      { title: "Calendar", source: "google", count: 3 },
      { title: "Deadlines", source: "school", count: 1 },
      { title: "Email", source: "gmail", count: 2 },
      { title: "Needs you", source: "attention", count: 1 },
      { title: "Claude finished", source: "claude", count: 2 },
      { title: "Claude usage", source: "usage", count: 2 },
    ],
    available_sections: ["attention", "claude", "gmail", "google", "school", "todoist", "usage"],
    since: new Date(Date.now() - 864e5).toISOString(),
    generated_at: new Date().toISOString(),
    sent_today: false,
  }),
  settings: () => settings,
  saveSettings: (patch: { daily?: Partial<DailySettings>; weekly?: Partial<WeeklySettings> }) => {
    settings = {
      ...settings,
      daily: { ...settings.daily, ...(patch.daily ?? {}), sections: { ...settings.daily.sections, ...(patch.daily?.sections ?? {}) } },
      weekly: { ...settings.weekly, ...(patch.weekly ?? {}) },
    };
    return settings;
  },
  weekly: (): WeeklyList => ({
    // eslint-disable-next-line @typescript-eslint/no-unused-vars
    summaries: summaries.map(({ markdown, ...e }) => e),
    status: mockBriefing.status(),
    current_week: "2026-W41",
  }),
  summary: (week: string): Summary => {
    const s = summaries.find((x) => x.week === week);
    if (!s) throw new Error(`no summary for ${week}`);
    return s;
  },
  status: (): JobStatus => {
    if (status.running && Date.now() > generateUntil) {
      status = { running: false, ok: true, week: status.week, provider: "claude", model: "claude-opus-5-5" };
    }
    return status;
  },
  generate: (week?: string) => {
    generateUntil = Date.now() + 4000;
    status = { running: true, week: week ?? "2026-W41", stage: "writing", started_at: new Date().toISOString() };
    return { started: true, status };
  },
};
