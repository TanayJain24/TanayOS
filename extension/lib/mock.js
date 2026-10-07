// In-file mock backend for visual checks: open sidepanel.html?mock=1 (also ?mock=offline | nomatch | noreport | done).
// Same interface as the real backend in sidepanel.js; nothing leaves the page.

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

function mockShip() {
  return {
    project_id: "pantheon",
    stage: "pushed",
    agent_id: "agent_mock1",
    branch: "staging",
    current_branch: "staging",
    commits_ahead: 0,
    can_push: false,
    can_promote: true,
    local_url: "http://localhost:3000",
    links: [
      { label: "Local", url: "http://localhost:3000" },
      { label: "Staging", url: "https://staging.pantheon.example.com" },
    ],
    questions: [],
    report: {
      summary:
        "Fixed 5 of the 6 reported issues on staging: the Race the AI countdown, drill timer drift, the weighing card overflow, the login redirect loop and the speech recorder permissions prompt. The leaderboard sort needs a DB migration I didn't run.",
      fixed: [
        {
          title: "Race the AI: countdown never starts",
          detail: "The countdown effect depended on a ref that was null on first render. Moved the start into the onReady callback and added a cleanup so it can't double-fire.",
          files: ["app/race/RaceClient.tsx", "app/race/useCountdown.ts"],
          how_to_verify: "Open /race, pick any topic, click Start. A 3-2-1 countdown should appear and the first prompt should load right after.",
          verdict: "fixed",
          checked: true,
          note: "",
        },
        {
          title: "Drill timer drifts by ~1s per minute",
          detail: "Replaced setInterval tick counting with a Date.now() delta so background-tab throttling can't skew it.",
          files: ["components/drills/Timer.tsx"],
          how_to_verify: "Start a 2:00 drill and compare with a phone stopwatch. It should end within half a second of 0:00, even if you switch tabs midway.",
          verdict: "needs_work",
          checked: false,
          note: "Still ends ~1s late after switching tabs.",
        },
        {
          title: "Weighing card text overflows on mobile",
          detail: "Added min-w-0 + break-words to the flex child and clamped the title to 3 lines.",
          files: ["components/lessons/WeighingCard.tsx"],
          how_to_verify: "In devtools, set the viewport to iPhone SE and open Lesson 3.2. The weighing card text should wrap with no horizontal scroll.",
          verdict: "fixed",
          checked: true,
          note: "",
        },
        {
          title: "Login redirect loop after session expiry",
          detail: "Middleware now skips /login and /api/auth/* so the expired-session redirect can't redirect to itself.",
          files: ["middleware.ts", "lib/auth/session.ts"],
          how_to_verify: "Log in, delete the session cookie in devtools, then reload any page. You should land on /login exactly once and be able to sign back in.",
          verdict: "unchecked",
          checked: false,
          note: "",
        },
        {
          title: "Speech recorder asks for mic permission twice",
          detail: "Reuse the MediaStream from the first getUserMedia call instead of requesting a new one on Record.",
          files: ["components/speech/Recorder.tsx"],
          how_to_verify: "Open a speech drill in a fresh profile, click Record. Chrome should prompt for the mic once, and recording should start right after you allow it.",
          verdict: "unchecked",
          checked: false,
          note: "",
        },
      ],
      not_fixed: [
        {
          title: "Leaderboard sorts by name instead of score",
          detail: "The score column is a string in practice_runs, so ORDER BY sorts lexically.",
          files: ["supabase/migrations/"],
          blocker: "Needs a migration to change practice_runs.score to integer. I wrote it (20261007_score_int.sql) but didn't run it against staging.",
        },
      ],
      notes: [
        "Pre-existing change in app/layout.tsx was left untouched.",
        "Run `npm run db:migrate` on staging before checking the leaderboard.",
      ],
      commits: ["a1b2c3d Fix race countdown start", "d4e5f6a Timer: use wall-clock delta", "0718abc Fix login redirect loop"],
      questions: [],
    },
    updated_at: new Date().toISOString(),
  };
}

export function createMockBackend(variant) {
  let ship = mockShip();
  if (variant === "done") for (const it of ship.report.fixed) Object.assign(it, { verdict: "fixed", checked: true, note: "" });
  if (variant === "noreport") Object.assign(ship, { stage: "agent_running", report: null, links: [] });
  let events = null;
  return {
    mock: true,
    async activeTab() {
      return { id: 1, windowId: 1, url: variant === "nomatch" ? "https://news.ycombinator.com/" : "https://staging.pantheon.example.com/race" };
    },
    onTabChange() {},
    async match() {
      await sleep(250);
      if (variant === "offline") return { offline: true, result: null };
      if (variant === "nomatch") return { offline: false, result: null };
      return { offline: false, result: { project_id: "pantheon", project_name: "Pantheon", ship: structuredClone(ship) } };
    },
    async project() {
      return { project: { id: "pantheon", name: "Pantheon", color: "#7c9cff" } };
    },
    async verdict(_pid, { section, index, verdict, note }) {
      await sleep(300);
      const it = ship.report[section][index];
      if (!it) throw Object.assign(new Error("bad index"), { status: 404 });
      it.verdict = verdict;
      it.checked = verdict === "fixed";
      if (note !== undefined) it.note = note;
      return structuredClone(ship);
    },
    async sendBack() {
      await sleep(500);
      const n = ship.report.fixed.filter((i) => i.verdict === "needs_work").length;
      if (!n) throw Object.assign(new Error("No items marked needs work."), { status: 409 });
      return { status: "queued", position: 1, items: n };
    },
    connect(onEvent, onStatus) {
      events = onEvent;
      onStatus(variant === "offline" ? "offline" : "live");
      return () => {};
    },
    notifyShip() {},
    _emit: (ev) => events && events(ev),
  };
}
