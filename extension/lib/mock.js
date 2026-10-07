// In-file mock backend for visual checks: open sidepanel.html?mock=1 (also ?mock=offline | nomatch | noreport | done | down).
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
      summary: "Fixed 6 of 7 issues. The leaderboard sort needs a DB migration.",
      fixed: [
        {
          title: "Race the AI countdown starts again",
          detail: "Moved the countdown start into onReady so a null ref on first render can't skip it.",
          files: ["app/race/RaceClient.tsx", "app/race/useCountdown.ts"],
          how_to_verify: "Race the AI → pick a topic → Start → 3-2-1 then the first prompt",
          verdict: "fixed",
          checked: true,
          note: "",
        },
        {
          title: "Drill timer keeps real time",
          detail: "Timer uses a Date.now() delta instead of counting interval ticks.",
          files: ["components/drills/Timer.tsx"],
          how_to_verify: "Drills → start a 2:00 drill, switch tabs → ends on time vs. a stopwatch",
          verdict: "needs_work",
          checked: false,
          note: "Still ends ~1s late after switching tabs.",
        },
        {
          title: "Weighing card fits on phones",
          detail: "Added min-w-0 + break-words to the card text.",
          files: ["components/lessons/WeighingCard.tsx"],
          how_to_verify: "Lesson 3.2 at iPhone SE width → card text wraps, no sideways scroll",
          verdict: "fixed",
          checked: true,
          note: "",
        },
        {
          title: "No login loop after session expires",
          detail: "Middleware skips /login and /api/auth/*.",
          files: ["middleware.ts", "lib/auth/session.ts"],
          how_to_verify: "Delete the session cookie, reload → lands on /login once, sign-in works",
          verdict: "unchecked",
          checked: false,
          note: "",
        },
        {
          title: "Mic permission asked only once",
          detail: "Reuses the first MediaStream instead of requesting a new one on Record.",
          files: ["components/speech/Recorder.tsx"],
          how_to_verify: "Speech drill → Record → one mic prompt, recording starts",
          verdict: "unchecked",
          checked: false,
          note: "",
        },
        {
          title: "Past assignments open from the calendar",
          detail: "Calendar events link to /assignments/[id] for past dates too.",
          files: ["app/calendar/CalendarGrid.tsx"],
          how_to_verify: "Calendar → click a past assignment → it opens the assignment",
          verdict: "unchecked",
          checked: false,
          note: "",
        },
      ],
      not_fixed: [
        {
          title: "Leaderboard sorts by score",
          detail: "practice_runs.score is a string, so ORDER BY sorts lexically.",
          files: ["supabase/migrations/"],
          blocker: "Needs migration 20261007_score_int.sql run on staging.",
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
  let siteStartedAt = 0;
  return {
    mock: true,
    async activeTab() {
      if (variant === "down") return { id: 1, windowId: 1, url: "http://localhost:3000/race" };
      return { id: 1, windowId: 1, url: variant === "nomatch" ? "https://news.ycombinator.com/" : "https://staging.pantheon.example.com/race" };
    },
    onTabChange() {},
    async match() {
      await sleep(250);
      if (variant === "offline") return { offline: true, result: null };
      if (variant === "nomatch") return { offline: false, result: null };
      return { offline: false, result: { project_id: "pantheon", project_name: "Pantheon", ship: structuredClone(ship) } };
    },
    // ?mock=down: the tab's local site isn't serving until "Start it" (then ~3s of compiling)
    async siteStatus() {
      await sleep(150);
      if (variant !== "down") return { state: "ready" };
      if (!siteStartedAt) return { state: "stopped", detail: "the dev server is not running" };
      return Date.now() - siteStartedAt > 3000 ? { state: "ready" } : { state: "starting", detail: "compiling" };
    },
    async ensureSite() {
      await sleep(200);
      siteStartedAt = siteStartedAt || Date.now();
      return { state: "starting", detail: "starting the dev server" };
    },
    async reloadTab() {},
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
