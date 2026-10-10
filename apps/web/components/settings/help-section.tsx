"use client";

// Settings → Help & features: a searchable guide to what TanayOS does. Short entries, grouped, each with an
// optional "Try it" link. Keep the text true to the code (routing rules live in services/model-router, the
// ship workflow in services/orchestrator/ship.py) — update an entry when the behavior changes.

import { useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import {
  Bot,
  ChevronRight,
  Gauge,
  Globe,
  Keyboard,
  MessageSquare,
  Orbit,
  PanelRight,
  Search,
  ServerCog,
  ShieldCheck,
  Sparkles,
  X,
} from "lucide-react";
import { startNewTopic } from "@/lib/actions";
import { useEffectsStore } from "@/lib/effects";
import { formatKeybind, useBindings, useIsMac, type KeybindActionId } from "@/lib/keybinds";
import { Section } from "@/components/common/page";
import { cn } from "@/lib/utils";

type Try = { label: string; href: string } | { label: string; run: (router: ReturnType<typeof useRouter>) => void };

interface Entry {
  id: string;
  title: string;
  body: string;
  keywords?: string;
  /** Show the action's current shortcut next to the title. */
  keybind?: KeybindActionId;
  code?: string;
  try?: Try;
}

interface Group {
  id: string;
  title: string;
  icon: React.ComponentType<{ className?: string }>;
  color: string;
  entries: Entry[];
}

const toChat = (router: ReturnType<typeof useRouter>) => {
  router.push("/");
};
const newTopic = () => startNewTopic();

export const HELP: Group[] = [
  {
    id: "chat",
    title: "Chat & routing",
    icon: MessageSquare,
    color: "#7c9cff",
    entries: [
      {
        id: "topics",
        title: "One chat per topic",
        body: "Every project, General and each topic you create with “New topic” has exactly one long-running chat — the sidebar lists the topics, and clicking one opens its chat (TanayOS never creates topics on its own). Scroll up to load older messages; “Jump to latest” takes you back down. A row's ⋯ menu has Clear chat, plus Rename / Delete for your own topics (deleting a topic deletes its chat). Switch topics from the pill in the chat header or with the next/previous topic shortcuts.",
        keywords: "sidebar folder topic custom general chat clear rename delete history scroll older jump latest one chat",
        try: { label: "New topic", run: newTopic },
      },
      {
        id: "sticky",
        title: "Sticky project follow-ups",
        body: "Inside a project's chat, messages are about that project unless they clearly name another one — generic words like “dashboard” or “site” don't count. Follow-ups like “yes”, “do it” or “implement that” resolve against your previous request in the same chat.",
        keywords: "follow up context default project yes do it implement",
      },
      {
        id: "automove",
        title: "Auto-move + Undo",
        body: "When a message clearly belongs to another project (you named it, or the router is very sure), the exchange is filed into that project's chat and you see “Moved to X · Undo · Keep here”. Undo moves both messages back. When TanayOS is only guessing, it adds a “Move there” button instead and moves nothing.",
        keywords: "moved undo keep here suggest move filing",
      },
      {
        id: "mentions",
        title: "@-mentions",
        body: "Type @ in the message box to pick a project (↑↓, Enter or Tab; Esc closes). It becomes a removable chip and counts as explicitly naming that project, so routing targets it. Archived projects are listed last.",
        keywords: "@ mention at project chip target",
        try: { label: "Open chat", run: toChat },
      },
      {
        id: "slash",
        title: "Slash commands",
        body: "Answered by TanayOS itself, no AI: /projects, /agents, /status [project], /usage, /models, /start <project> <prompt>, /stop <agent-id>, /help. Type / in the message box for suggestions.",
        keywords: "slash command /start /stop /status /usage /models /help deterministic",
        code: "/start pantheon fix the login redirect",
      },
      {
        id: "who",
        title: "Claude vs local Qwen vs Gemini",
        body: "Status, usage and slash commands are answered from system state. Coding requests go to Claude Code. General questions go to Gemini (falling back to local Qwen); quick local tasks stay on Qwen via Ollama. Images go to Gemini vision → local qwen2.5vl → an “ask ChatGPT” link. The route chip under each reply shows who answered and why.",
        keywords: "router routing claude gemini qwen ollama local model image vision chatgpt route chip",
      },
      {
        id: "start-confirm",
        title: "When Claude starts on its own",
        body: "Claude only starts automatically when the routing rules are confident; otherwise the reply offers “Start Claude on X”. Risky wording (delete, prod, credentials, push to main) never auto-starts — you get “Start anyway on X”.",
        keywords: "confirm start risky delete prod suggested command",
      },
      {
        id: "images",
        title: "Images",
        body: "Attach, paste or drop up to 4 images (8 MB each). A photo plus a coding request about a project becomes a coding task; otherwise it's an image question.",
        keywords: "image photo screenshot paste drop attach homework",
      },
    ],
  },
  {
    id: "claude",
    title: "Claude agents",
    icon: Bot,
    color: "#a78bfa",
    entries: [
      {
        id: "inplace",
        title: "Runs happen in place",
        body: "Claude works directly in the project's folder (on its configured branch, after a git pull when the project asks for one) — no worktrees. When it finishes, TanayOS runs the project's checks and starts its dev server.",
        keywords: "in place worktree folder branch pull checks",
        try: { label: "Agents", href: "/agents" },
      },
      {
        id: "one-session",
        title: "One Claude per folder",
        body: "Only one session runs in a folder at a time; extra requests queue and start when it frees up. If any other Claude is already open there (even your own terminal), the run stops with “another Claude instance is already running” — close that session and try again.",
        keywords: "queue queued another claude instance running busy folder",
      },
      {
        id: "subagents",
        title: "Subagents",
        body: "One Claude session can spawn its own subagents for independent work. They show as a “N subagents · M running” chip on the agent, and as moons around the project's circle.",
        keywords: "subagent parallel task tool",
      },
      {
        id: "progress",
        title: "Progress & moons",
        body: "Claude's todo list drives the progress bar (“3/7 · current step”). Each running subagent is a small moon orbiting its project in the right rail; it puffs out when done and flashes red on failure (static dots on Subtle, hidden on Off).",
        keywords: "progress bar todo moons orbit",
        try: { label: "Agents", href: "/agents" },
      },
      {
        id: "taskdone",
        title: "Task done card",
        body: "When a run is ready you get a “✓ Task done” card and a top-bar pill with Verify, Open localhost and Review. Nothing opens by itself — you click.",
        keywords: "task done toast notice ready review open localhost",
        keybind: "verifyReady",
      },
      {
        id: "push",
        title: "Ask before push",
        body: "Agents can edit, test and commit, but can't push. Pushing only happens when you click “Push to <branch>” and confirm; force pushes and deletes are refused.",
        keywords: "push confirm git safety commit",
      },
      {
        id: "pantheon",
        title: "Pantheon: staging → main",
        body: "Pantheon runs on the staging branch with lint + typecheck checks. After you push to staging and verify it, “Promote staging → main (production)” needs the “I've verified staging works” box; it's fast-forward only and warns if checklist items are unchecked or need work.",
        keywords: "pantheon staging main production promote supabase",
        try: { label: "Projects", href: "/projects" },
      },
    ],
  },
  {
    id: "verify",
    title: "Verify on staging",
    icon: PanelRight,
    color: "#5ce1c8",
    entries: [
      {
        id: "extension",
        title: "Chrome side panel",
        body: "The TanayOS Verify extension shows Claude's “Fixed” checklist in Chrome's side panel next to the site — it never touches the page itself. Load it once from chrome://extensions → Developer mode → Load unpacked.",
        keywords: "extension chrome side panel install verify",
        try: { label: "Install steps", href: "/settings#extension" },
      },
      {
        id: "verdicts",
        title: "✓ Fixed / ✗ Needs work",
        body: "Mark each item ✓ Fixed or ✗ Needs work, with an optional note (autosaves). In the panel: j/k move, f = fixed, n = needs work.",
        keywords: "verdict checklist fixed needs work note",
        keybind: "verifyReady",
      },
      {
        id: "sendback",
        title: "Send back to Claude",
        body: "“Send N back to Claude” starts (or queues) a follow-up run listing every ✗ item with your notes, in the same folder and workflow.",
        keywords: "send back follow up fix again",
      },
    ],
  },
  {
    id: "sites",
    title: "Sites",
    icon: Globe,
    color: "#4ade80",
    entries: [
      {
        id: "launch",
        title: "Launch page",
        body: "Open-site buttons go through /launch, which starts the project's dev server if it's down, waits until the page answers, then redirects (Back returns to TanayOS). If it doesn't come up you see the log with Retry / Open anyway.",
        keywords: "launch open localhost site starting",
      },
      {
        id: "devservers",
        title: "Dev servers",
        body: "Settings → Dev servers (and each project page) shows running / starting / stopped / crashed with Open, Start, Restart and Stop. Servers you started outside TanayOS are shown but never stopped from here.",
        keywords: "dev server npm run dev port restart stop crashed",
        try: { label: "Dev servers", href: "/settings#dev-servers" },
      },
      {
        id: "localhost",
        title: "“localhost isn't working”",
        body: "Say something like “pantheon localhost isn't working” or “restart the dev server” and TanayOS restarts (or starts) that project's server and replies with an Open link — Claude isn't involved.",
        keywords: "localhost not working broken restart refresh site",
        code: "pantheon localhost isn't working",
      },
    ],
  },
  {
    id: "projects",
    title: "Projects",
    icon: Orbit,
    color: "#facc15",
    entries: [
      {
        id: "rail",
        title: "Right rail: why a project wants you",
        body: "A project's circle lights up and floats to the top when it needs you, most urgent first: Needs your answer, Confirm start, Checks failed, Run failed, Needs work, Ready to push, Task done. Its card has the matching button (Answer, Start, Verify, Open, Review) and Dismiss.",
        keywords: "rail attention needs answer confirm checks failed ready to push dismiss",
        keybind: "toggleRail",
      },
      {
        id: "archive",
        title: "Archive / unarchive",
        body: "Archive from the project page's ⋯ menu or the command palette. Archived projects leave the rail and the constellation, never ask for attention, and their chats fold into an “Archived” group; unarchive from the banner, the palette or the list at the bottom of Projects.",
        keywords: "archive unarchive hide project",
        try: { label: "Projects", href: "/projects" },
      },
      {
        id: "constellation",
        title: "Constellation",
        body: "Projects drawn as planets in a 3D starfield: size follows recent activity and running agents, a glow means attention. Drag to rotate, scroll to zoom, click to open. With effects off you get the flat orbit.",
        keywords: "constellation planets 3d orbit map",
        keybind: "goProjects",
        try: { label: "Projects", href: "/projects" },
      },
      {
        id: "ribbon",
        title: "Timeline ribbon",
        body: "The strip under the top bar is today, midnight to midnight: agent runs as bars (click to open), commits and pushes as dots, Claude usage as a faint gradient. It can be collapsed.",
        keywords: "timeline day ribbon today runs commits",
      },
      {
        id: "weather",
        title: "Weather",
        body: "A one-glance sky for everything: Stormy (a failure or usage ≥ 90%), Overcast (2+ projects need you or ≥ 80%), Mostly clear (1 needs you or ≥ 60%), otherwise Clear.",
        keywords: "weather sky status summary stormy",
        try: { label: "Projects", href: "/projects" },
      },
    ],
  },
  {
    id: "usage",
    title: "Usage",
    icon: Gauge,
    color: "#fbbf24",
    entries: [
      {
        id: "gauge",
        title: "Claude usage gauge",
        body: "The top-bar gauge shows your rolling 5-hour Claude Code usage (amber at 80%, red at 90%); hover for the 5h and 7-day windows and reset times, click for Models. It's read from ~/.claude logs — limits are your own estimates in .env.",
        keywords: "usage gauge tokens limit 5h 7d window claude",
        try: { label: "Models", href: "/models" },
      },
      {
        id: "alerts",
        title: "Alerts at 80% and 90%",
        body: "Crossing 80% or 90% of a window shows a toast (the 90% one stays until closed) and a macOS notification. They re-arm once usage drops below 75%.",
        keywords: "alert warning notification 80 90 rate limit",
      },
    ],
  },
  {
    id: "effects",
    title: "Effects & sound",
    icon: Sparkles,
    color: "#f472b6",
    entries: [
      {
        id: "levels",
        title: "Effects level",
        body: "Full (ambient background, cursor glow, boot sequence, motion), Subtle (small motion only) or Off. macOS Reduce motion always caps it at Subtle. Each topic chat also gets its own background theme.",
        keywords: "effects animation motion reduce cursor glow boot theme",
        try: { label: "Effects", href: "/settings#effects" },
      },
      {
        id: "sound",
        title: "Sounds",
        body: "Tiny synthesized cues for task done, verify and palette ticks. Off by default.",
        keywords: "sound audio chime mute",
      },
      {
        id: "focus",
        title: "Focus mode",
        body: "Hides the sidebar, project rail and ribbon so only the chat and the active agent remain.",
        keywords: "focus zen distraction hide",
        keybind: "focus",
        try: { label: "Toggle focus", run: () => useEffectsStore.getState().setFocus(!useEffectsStore.getState().focus) },
      },
    ],
  },
  {
    id: "service",
    title: "Always-on service",
    icon: ServerCog,
    color: "#93c5fd",
    entries: [
      {
        id: "servicesh",
        title: "scripts/service.sh",
        body: "Installs two macOS LaunchAgents (API + UI) that start at login and restart if they crash. Subcommands: install, uninstall, status (safe any time), logs [orchestrator|web] [-f], --print [DIR]. Stop scripts/dev.sh before installing — same ports.",
        keywords: "service launchd launchagent always on login install status logs",
        code: "scripts/service.sh status",
      },
      {
        id: "offline",
        title: "When the backend is down",
        body: "A red banner appears, the last real data stays on screen greyed out, sending is disabled, and the UI reconnects on its own. Demo data only with ?mock=1.",
        keywords: "offline backend down reconnect mock",
      },
    ],
  },
  {
    id: "privacy",
    title: "Privacy",
    icon: ShieldCheck,
    color: "#86efac",
    entries: [
      {
        id: "local",
        title: "What stays local",
        body: "Everything binds to 127.0.0.1 (API :4200, UI :4100). Routing and local answers run on Ollama on this Mac; status, usage and slash commands never touch an AI. Claude Code runs on your machine with your own account.",
        keywords: "local private 127.0.0.1 ollama network",
      },
      {
        id: "gemini",
        title: "What goes to Gemini",
        body: "General questions and images (when GEMINI_API_KEY is set), plus a short project context: project names and descriptions, or for one project its path, branch, last commit, staging URL and open task titles. Code and files are not sent.",
        keywords: "gemini google cloud api key context sent data",
      },
      {
        id: "ext-access",
        title: "What the extension can see",
        body: "Only the active tab's URL (to match it to a project) and the TanayOS API on 127.0.0.1:4200. It never reads or changes the pages you visit.",
        keywords: "extension permissions tabs url privacy",
        try: { label: "Extension", href: "/settings#extension" },
      },
    ],
  },
  {
    id: "keys",
    title: "Keyboard",
    icon: Keyboard,
    color: "#c4b5fd",
    entries: [
      {
        id: "palette",
        title: "Command palette",
        body: "Fuzzy search over projects, chats, agents and actions (open a site, verify, archive, effects…), with a live preview.",
        keywords: "palette search command quick open",
        keybind: "palette",
      },
      {
        id: "shortcuts",
        title: "Keyboard shortcuts",
        body: "Every shortcut can be changed below in Keyboard shortcuts: click Change and press the new keys. Single keys never fire while you're typing.",
        keywords: "keyboard shortcuts keybindings hotkeys rebind",
        keybind: "help",
        try: { label: "Shortcuts", href: "/settings#shortcuts" },
      },
    ],
  },
];

const norm = (s: string) => s.toLowerCase().normalize("NFKD").replace(/[̀-ͯ]/g, "");

function matches(e: Entry, g: Group, terms: string[]): boolean {
  const hay = norm(`${e.title} ${e.body} ${e.keywords ?? ""} ${e.code ?? ""} ${g.title}`);
  return terms.every((t) => hay.includes(t));
}

export function HelpSection() {
  const [query, setQuery] = useState("");
  const inputRef = useRef<HTMLInputElement>(null);
  const terms = useMemo(() => norm(query).split(/\s+/).filter(Boolean), [query]);
  const groups = useMemo(
    () => HELP.map((g) => ({ ...g, entries: terms.length ? g.entries.filter((e) => matches(e, g, terms)) : g.entries })).filter((g) => g.entries.length),
    [terms],
  );
  const total = groups.reduce((n, g) => n + g.entries.length, 0);

  // "?" / the palette's Help land here: put the cursor in the search box
  useEffect(() => {
    const focus = () => setTimeout(() => inputRef.current?.focus({ preventScroll: true }), 350);
    if (window.location.hash === "#help") focus();
    window.addEventListener("tanayos:help", focus);
    const onHash = () => window.location.hash === "#help" && focus();
    window.addEventListener("hashchange", onHash);
    return () => {
      window.removeEventListener("tanayos:help", focus);
      window.removeEventListener("hashchange", onHash);
    };
  }, []);

  return (
    <Section title="Help & features" right={<span className="font-mono text-[10.5px] text-white/30">{terms.length ? `${total} found` : `${total} topics`}</span>}>
      <div className="relative mb-3">
        <Search className="pointer-events-none absolute top-1/2 left-3 size-3.5 -translate-y-1/2 text-white/35" />
        <input
          ref={inputRef}
          type="search"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Escape" && query) {
              e.preventDefault();
              setQuery("");
            }
          }}
          placeholder="Search help — e.g. push, mentions, localhost, Gemini…"
          aria-label="Search help"
          className="h-9 w-full rounded-lg border border-white/[0.08] bg-white/[0.03] pr-8 pl-8 text-[13px] text-white/90 outline-none placeholder:text-white/30 focus:border-[#7c9cff]/50 [&::-webkit-search-cancel-button]:hidden"
        />
        {query && (
          <button
            type="button"
            aria-label="Clear search"
            onClick={() => {
              setQuery("");
              inputRef.current?.focus();
            }}
            className="absolute top-1/2 right-2 -translate-y-1/2 rounded p-1 text-white/35 hover:text-white/80"
          >
            <X className="size-3.5" />
          </button>
        )}
      </div>

      {!terms.length && (
        <nav aria-label="Help topics" className="mb-4 flex flex-wrap gap-1.5">
          {HELP.map((g) => (
            <a
              key={g.id}
              href={`#help-${g.id}`}
              onClick={(e) => {
                e.preventDefault();
                document.getElementById(`help-${g.id}`)?.scrollIntoView({ behavior: "smooth", block: "start" });
              }}
              className="inline-flex items-center gap-1.5 rounded-full border border-white/[0.08] px-2.5 py-1 text-[11.5px] text-white/60 transition-colors hover:border-white/15 hover:text-white/90"
            >
              <g.icon className="size-3" />
              {g.title}
            </a>
          ))}
        </nav>
      )}

      {groups.length ? (
        <div className="space-y-5">
          {groups.map((g) => (
            <div key={g.id} id={`help-${g.id}`} className="scroll-mt-6">
              <div className="mb-1.5 flex items-center gap-2 text-[12.5px] font-medium text-white/80">
                <span className="grid size-5 place-items-center rounded-md" style={{ background: `${g.color}1f`, color: g.color }}>
                  <g.icon className="size-3" />
                </span>
                {g.title}
              </div>
              <div className="divide-y divide-white/[0.05] rounded-xl border border-white/[0.06] bg-white/[0.015]">
                {g.entries.map((e) => (
                  <HelpEntry key={e.id} entry={e} terms={terms} />
                ))}
              </div>
            </div>
          ))}
        </div>
      ) : (
        <p className="rounded-lg border border-dashed border-white/[0.08] px-4 py-6 text-center text-sm text-white/40">
          Nothing matches &ldquo;{query}&rdquo;. Try a shorter word, or ask in chat.
        </p>
      )}
    </Section>
  );
}

function HelpEntry({ entry: e, terms }: { entry: Entry; terms: string[] }) {
  const router = useRouter();
  return (
    <div id={`help-entry-${e.id}`} className="px-3 py-2.5">
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
        <h3 className="text-[13px] text-white/90">
          <Highlight text={e.title} terms={terms} />
        </h3>
        {e.keybind && <EntryKeys id={e.keybind} />}
        {e.try && (
          <span className="ml-auto">
            {"href" in e.try ? (
              <Link href={e.try.href} className={tryClass}>
                {e.try.label} <ChevronRight className="size-3" />
              </Link>
            ) : (
              <button type="button" onClick={() => (e.try as { run: (r: typeof router) => void }).run(router)} className={tryClass}>
                {e.try.label} <ChevronRight className="size-3" />
              </button>
            )}
          </span>
        )}
      </div>
      <p className="mt-0.5 text-[12.5px] leading-relaxed text-white/55">
        <Highlight text={e.body} terms={terms} />
      </p>
      {e.code && <code className="mt-1.5 inline-block rounded bg-white/[0.06] px-1.5 py-0.5 font-mono text-[11.5px] text-white/75">{e.code}</code>}
    </div>
  );
}

const tryClass =
  "inline-flex items-center gap-0.5 rounded-md border border-white/[0.08] px-2 py-0.5 text-[11px] text-white/55 transition-colors hover:border-[#7c9cff]/40 hover:text-white/90";

function EntryKeys({ id }: { id: KeybindActionId }) {
  const mac = useIsMac();
  const list = useBindings(id);
  if (!list.length) return null;
  return (
    <span className="font-mono text-[10.5px] text-white/40">
      {list.map((b) => formatKeybind(b, mac)).join(" / ")}
    </span>
  );
}

/** Marks the search terms inside a string. */
function Highlight({ text, terms }: { text: string; terms: string[] }) {
  if (!terms.length) return <>{text}</>;
  const esc = terms.map((t) => t.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"));
  const parts = text.split(new RegExp(`(${esc.join("|")})`, "gi"));
  return (
    <>
      {parts.map((p, i) =>
        i % 2 ? (
          <mark key={i} className={cn("rounded-sm bg-[#7c9cff]/25 px-px text-white")}>
            {p}
          </mark>
        ) : (
          p
        ),
      )}
    </>
  );
}
