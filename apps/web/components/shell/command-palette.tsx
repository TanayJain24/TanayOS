"use client";

// ⌘K / Ctrl+K (rebindable, lib/keybinds) command palette: fuzzy search over projects, chats, agents and actions, with a live preview of the
// highlighted item. Arrow keys + Enter. Anything that opens a site runs synchronously inside the key/click handler
// (through /launch or the Verify extension) so popup blockers never get in the way.

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { ReactNode } from "react";
import { usePathname, useRouter } from "next/navigation";
import { AnimatePresence, motion } from "framer-motion";
import {
  Archive,
  ArchiveRestore,
  Bot,
  CircleHelp,
  CornerDownLeft,
  ExternalLink,
  Focus,
  FolderGit2,
  MessageSquare,
  Plus,
  Search,
  Settings,
  ShieldCheck,
  Sparkles,
  Volume2,
  VolumeX,
} from "lucide-react";
import { useStore, isAgentActive } from "@/lib/store";
import { toast } from "sonner";
import { archiveProject, openTopic, startNewTopic, unarchiveProject } from "@/lib/actions";
import { launchHref } from "@/lib/launch";
import { verifyOnStaging } from "@/lib/extension";
import { verifyTarget, SHIP_STAGE } from "@/lib/ship";
import { api } from "@/lib/api";
import { mockConversationMessages } from "@/lib/live";
import { useEffects, useEffectsStore, type EffectsLevel } from "@/lib/effects";
import { play } from "@/lib/sound";
import { ATTENTION } from "@/lib/attention";
import { AGENT_STATUS_COLOR, PROJECT_STATUS_COLOR, humanize, relTime } from "@/lib/format";
import { allTopics, orderTopics, topicActivity, topicChatId } from "@/lib/topics";
import { useNow } from "@/lib/use-now";
import type { ChatMessage } from "@/lib/types";
import { cn } from "@/lib/utils";
import { formatKeybind, useBindings, useIsMac, useKeybind } from "@/lib/keybinds";
import { openHelp } from "./keybind-handlers";

/* ------------------------------ fuzzy match ------------------------------ */

/** Higher is better; -1 = no match. Substrings beat scattered subsequences; word starts and prefixes get a bonus. */
function score(query: string, text: string): number {
  if (!query) return 0;
  const q = query.toLowerCase();
  const t = text.toLowerCase();
  const at = t.indexOf(q);
  if (at !== -1) return 1000 - at * 3 + (at === 0 ? 300 : /[\s\-_/·@]/.test(t[at - 1]) ? 150 : 0) - t.length * 0.5;
  let ti = 0;
  let s = 0;
  let prev = -2;
  for (const ch of q) {
    if (ch === " ") continue;
    const i = t.indexOf(ch, ti);
    if (i === -1) return -1;
    s += i === prev + 1 ? 12 : i === 0 || /[\s\-_/·@]/.test(t[i - 1]) ? 9 : 1;
    s -= Math.min(i - ti, 8) * 0.6;
    prev = i;
    ti = i + 1;
  }
  return s * 4 - t.length * 0.3;
}

/* ------------------------------ items ------------------------------ */

type Kind = "action" | "project" | "chat" | "agent";
const GROUP_LABEL: Record<Kind, string> = { action: "Actions", project: "Projects", chat: "Chats", agent: "Agents" };
const GROUP_ORDER: Kind[] = ["action", "project", "chat", "agent"];

interface Item {
  id: string;
  kind: Kind;
  title: string;
  hint?: string;
  keywords?: string;
  icon: ReactNode;
  color?: string;
  /** Runs synchronously in the key / click handler. */
  run: () => void;
  /** For the preview pane. */
  ref?: string;
  detail?: string;
}

function useItems(close: () => void): Item[] {
  const router = useRouter();
  const pathname = usePathname();
  const projects = useStore((s) => s.projects);
  const conversations = useStore((s) => s.conversations);
  const agents = useStore((s) => s.agents);
  const ships = useStore((s) => s.ships);
  const devServers = useStore((s) => s.devServers);
  const topics = useStore((s) => s.topics);
  const topicChats = useStore((s) => s.topicChats);
  const effects = useEffectsStore();
  const mac = useIsMac();
  const focusKey = useBindings("focus")[0];
  const helpKey = useBindings("help")[0];
  const newChatKey = useBindings("newChat")[0];
  const settingsKey = useBindings("goSettings")[0];

  return useMemo(() => {
    const keyHint = (b: string | undefined) => (b ? formatKeybind(b, mac) : undefined);
    const go = (href: string) => {
      close();
      router.push(href);
    };
    const toChat = () => {
      if (pathname !== "/" && pathname !== "/chat") router.push("/");
    };
    const out: Item[] = [];

    out.push({
      id: "a:new-chat",
      kind: "action",
      title: "New topic",
      hint: keyHint(newChatKey),
      keywords: "new chat start conversation create topic folder",
      icon: <Plus className="size-4" />,
      detail: "Create a topic — it gets its own single, long-running chat. Each project and General already have one.",
      run: () => {
        close();
        startNewTopic();
      },
    });
    for (const p of projects) {
      const url = devServers[p.id]?.url ?? ships[p.id]?.local_url ?? null;
      out.push({
        id: `a:local:${p.id}`,
        kind: "action",
        title: `Open localhost for ${p.name}`,
        keywords: `site dev server launch ${p.id} ${p.aliases.join(" ")}`,
        icon: <ExternalLink className="size-4" />,
        color: p.color ?? undefined,
        ref: p.id,
        detail: "Opens the site in a new tab through /launch — starts the dev server first if it's down.",
        run: () => {
          // synchronous in the handler: popup blockers allow it
          window.open(launchHref(p.id, url), "_blank", "noopener,noreferrer");
          close();
        },
      });
      const v = verifyTarget(ships[p.id], p.staging_url);
      if (v) {
        out.push({
          id: `a:verify:${p.id}`,
          kind: "action",
          title: `${v.label} · ${p.name}`,
          keywords: `verify staging checklist ${p.id} ${p.aliases.join(" ")}`,
          icon: <ShieldCheck className="size-4" />,
          color: p.color ?? undefined,
          ref: p.id,
          detail: "Hands off to the TanayOS Verify extension (side-panel checklist) when installed, else opens a new tab.",
          run: () => {
            verifyOnStaging(v.url, p.id);
            close();
          },
        });
      }
      const archived = p.status === "ARCHIVED";
      out.push({
        id: `a:archive:${p.id}`,
        kind: "action",
        title: `${archived ? "Unarchive" : "Archive"} ${p.name}`,
        keywords: `${archived ? "unarchive restore show" : "archive hide"} project ${p.id} ${p.aliases.join(" ")}`,
        icon: archived ? <ArchiveRestore className="size-4" /> : <Archive className="size-4" />,
        color: p.color ?? undefined,
        ref: p.id,
        detail: archived
          ? "Bring it back to the project rail and the constellation."
          : "Hide it from the project rail; chats and files are kept. Unarchive anytime from Projects.",
        run: () => {
          close();
          const undo = archived ? archiveProject : unarchiveProject;
          (archived ? unarchiveProject : archiveProject)(p.id).then(
            () =>
              toast.success(`${p.name} ${archived ? "unarchived" : "archived"}`, {
                action: { label: "Undo", onClick: () => void undo(p.id).catch(() => {}) },
              }),
            (err: unknown) => toast.error(`Couldn't ${archived ? "unarchive" : "archive"} ${p.name}`, { description: err instanceof Error ? err.message : String(err) }),
          );
        },
      });
    }
    out.push(
      {
        id: "a:settings",
        kind: "action",
        title: "Settings",
        hint: keyHint(settingsKey),
        keywords: "preferences config",
        icon: <Settings className="size-4" />,
        detail: "Connection, help, keyboard shortcuts, dev servers, effects & sound.",
        run: () => go("/settings"),
      },
      {
        id: "a:help",
        kind: "action",
        title: "Help & features",
        hint: keyHint(helpKey),
        keywords: "help guide docs how features keyboard shortcuts keybindings keys",
        icon: <CircleHelp className="size-4" />,
        detail: "A searchable guide to everything TanayOS does, plus the keyboard shortcuts (and how to change them).",
        run: () => {
          close();
          openHelp(router);
        },
      },
      {
        id: "a:focus",
        kind: "action",
        title: effects.focus ? "Exit focus mode" : "Toggle focus mode",
        hint: keyHint(focusKey),
        keywords: "zen distraction hide sidebar",
        icon: <Focus className="size-4" />,
        detail: `Hide the sidebar and project rail and keep just the chat. Press ${keyHint(focusKey) ?? "Esc"} (or Esc) to exit.`,
        run: () => {
          close();
          effects.setFocus(!effects.focus);
        },
      },
      {
        id: "a:sound",
        kind: "action",
        title: effects.sound ? "Turn sounds off" : "Turn sounds on",
        keywords: "toggle sounds audio mute",
        icon: effects.sound ? <VolumeX className="size-4" /> : <Volume2 className="size-4" />,
        detail: "Tiny synthesized UI sounds: task done, verify, palette ticks.",
        run: () => {
          const on = !effects.sound;
          effects.setSound(on);
          if (on) play("pop");
          close();
        },
      },
    );
    (["full", "subtle", "off"] as EffectsLevel[]).forEach((lvl) =>
      out.push({
        id: `a:fx:${lvl}`,
        kind: "action",
        title: `Effects level: ${lvl[0].toUpperCase()}${lvl.slice(1)}${effects.level === lvl ? "  ✓" : ""}`,
        keywords: "effects animation motion visual",
        icon: <Sparkles className="size-4" />,
        detail:
          lvl === "full"
            ? "Everything: ambient background, cursor glow, boot sequence, motion."
            : lvl === "subtle"
              ? "Still ambient background and small motion only."
              : "Flat background, no extra effects.",
        run: () => {
          effects.setLevel(lvl);
          close();
        },
      }),
    );

    // archived projects stay searchable, just after the live ones
    for (const p of [...projects].sort((a, b) => Number(a.status === "ARCHIVED") - Number(b.status === "ARCHIVED"))) {
      out.push({
        id: `p:${p.id}`,
        kind: "project",
        title: p.name,
        hint: p.status === "ARCHIVED" ? "archived" : undefined,
        keywords: `${p.id} ${p.aliases.join(" ")} ${p.description}`,
        icon: <FolderGit2 className="size-4" />,
        color: p.color ?? undefined,
        ref: p.id,
        run: () => go(`/projects/${p.id}`),
      });
    }
    // chats = topics: each topic is one chat
    const st = { conversations, projects, topics, topicChats };
    for (const t of orderTopics(allTopics(projects, topics), st)) {
      const n = topicActivity(t.id, st).messages;
      out.push({
        id: `c:${t.id}`,
        kind: "chat",
        title: t.title,
        hint: t.archived ? "archived" : t.kind === "project" ? "project chat" : t.kind === "general" ? "general chat" : "topic chat",
        keywords: `${t.id} chat topic ${t.kind} ${n ? "" : "empty"}`,
        icon: <MessageSquare className="size-4" />,
        color: t.color,
        ref: topicChatId(t.id, st) ?? `draft:${t.id}`,
        run: () => {
          close();
          void openTopic(t.id);
          toChat();
        },
      });
    }
    const sortedAgents = [...agents].sort((a, b) => Number(isAgentActive(b)) - Number(isAgentActive(a)) || ((b.started_at ?? "") > (a.started_at ?? "") ? 1 : -1));
    for (const a of sortedAgents) {
      const p = projects.find((x) => x.id === a.project_id);
      out.push({
        id: `g:${a.id}`,
        kind: "agent",
        title: a.task || a.id,
        hint: p?.name,
        keywords: `${p?.name ?? ""} ${a.status} ${a.git_branch ?? ""}`,
        icon: <Bot className="size-4" />,
        color: AGENT_STATUS_COLOR[a.status],
        ref: a.id,
        run: () => go(`/agents/${a.id}`),
      });
    }
    return out;
  }, [projects, conversations, agents, ships, devServers, topics, topicChats, effects, close, router, pathname, mac, focusKey, helpKey, newChatKey, settingsKey]);
}

function filterItems(items: Item[], query: string): Item[] {
  const q = query.trim();
  if (!q) {
    // a calm default view: core actions, then projects, recent chats, active agents
    const caps: Record<Kind, number> = { action: 4, project: 6, chat: 5, agent: 4 };
    const counts: Record<Kind, number> = { action: 0, project: 0, chat: 0, agent: 0 };
    const core = new Set(["a:new-chat", "a:settings", "a:help", "a:focus", "a:sound"]);
    return items.filter((it) => {
      if (it.kind === "action" && !core.has(it.id)) return false;
      return counts[it.kind]++ < caps[it.kind];
    });
  }
  const scored = items
    .map((it) => ({ it, s: Math.max(score(q, it.title), it.keywords ? score(q, it.keywords) - 250 : -1) }))
    .filter((x) => x.s > -1);
  // keep groups together, best group first
  const best: Partial<Record<Kind, number>> = {};
  for (const x of scored) best[x.it.kind] = Math.max(best[x.it.kind] ?? -Infinity, x.s);
  const caps: Record<Kind, number> = { action: 8, project: 8, chat: 8, agent: 6 };
  const counts: Record<Kind, number> = { action: 0, project: 0, chat: 0, agent: 0 };
  return scored
    .sort((a, b) => (best[b.it.kind]! - best[a.it.kind]!) || GROUP_ORDER.indexOf(a.it.kind) - GROUP_ORDER.indexOf(b.it.kind) || b.s - a.s)
    .map((x) => x.it)
    .filter((it) => counts[it.kind]++ < caps[it.kind]);
}

/* ------------------------------ palette ------------------------------ */

export function CommandPalette() {
  const [open, setOpen] = useState(false);
  const { level } = useEffects();

  // ⌘K / Ctrl+K by default — rebindable in Settings → Keyboard shortcuts (lib/keybinds)
  useKeybind("palette", () => setOpen((o) => !o));

  const close = useCallback(() => setOpen(false), []);
  const motionOn = level !== "off";

  return (
    <AnimatePresence>
      {open && (
        <motion.div
          data-palette=""
          className="fixed inset-0 z-[2147482000] flex items-start justify-center px-3 pt-[12vh]"
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
          exit={{ opacity: 0 }}
          transition={{ duration: motionOn ? 0.16 : 0 }}
        >
          <div className="absolute inset-0 bg-[#05060a]/55 backdrop-blur-[3px]" onClick={close} />
          <motion.div
            initial={motionOn ? { opacity: 0, scale: 0.97, y: -8, filter: "blur(6px)" } : false}
            animate={{ opacity: 1, scale: 1, y: 0, filter: "blur(0px)" }}
            exit={motionOn ? { opacity: 0, scale: 0.98, y: -4, filter: "blur(4px)" } : { opacity: 0 }}
            transition={{ type: "spring", stiffness: 520, damping: 38, mass: 0.7 }}
            className="relative w-full max-w-[860px]"
          >
            <PaletteBody close={close} />
          </motion.div>
        </motion.div>
      )}
    </AnimatePresence>
  );
}

function PaletteBody({ close }: { close: () => void }) {
  const [query, setQuery] = useState("");
  const [sel, setSel] = useState(0);
  const items = useItems(close);
  const shown = useMemo(() => filterItems(items, query), [items, query]);
  const index = Math.min(sel, Math.max(0, shown.length - 1));
  const current = shown[index];
  const listRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    inputRef.current?.focus();
  }, []);

  useEffect(() => {
    const el = listRef.current?.querySelector<HTMLElement>(`[data-idx="${index}"]`);
    el?.scrollIntoView({ block: "nearest" });
  }, [index]);

  const move = (d: number) => {
    if (!shown.length) return;
    setSel((index + d + shown.length) % shown.length);
    play("tick");
  };

  const onKeyDown = (e: React.KeyboardEvent) => {
    if (e.key === "ArrowDown" || (e.ctrlKey && e.key === "n")) {
      e.preventDefault();
      move(1);
    } else if (e.key === "ArrowUp" || (e.ctrlKey && e.key === "p")) {
      e.preventDefault();
      move(-1);
    } else if (e.key === "Enter") {
      e.preventDefault();
      current?.run();
    } else if (e.key === "Escape") {
      e.preventDefault();
      e.stopPropagation();
      close();
    } else if (e.key === "Tab") {
      e.preventDefault();
      move(e.shiftKey ? -1 : 1);
    }
  };

  return (
    <div className="glass overflow-hidden rounded-2xl" role="dialog" aria-label="Command palette" onKeyDown={onKeyDown}>
      <div className="flex items-center gap-3 border-b border-white/[0.07] px-4">
        <Search className="size-4 shrink-0 text-white/35" />
        <input
          ref={inputRef}
          value={query}
          onChange={(e) => {
            setQuery(e.target.value);
            setSel(0);
          }}
          placeholder="Search projects, chats, agents, actions…"
          className="h-13 min-w-0 flex-1 bg-transparent text-[15px] text-white/90 outline-none placeholder:text-white/30"
          role="combobox"
          aria-expanded
          aria-controls="palette-list"
          aria-activedescendant={current ? `pal-${current.id}` : undefined}
          spellCheck={false}
          autoComplete="off"
        />
        <kbd className="hidden rounded-md border border-white/10 px-1.5 py-0.5 font-mono text-[10px] text-white/35 sm:block">esc</kbd>
      </div>
      <div className="flex h-[min(440px,62vh)]">
        <div ref={listRef} id="palette-list" role="listbox" className="min-w-0 flex-1 overflow-y-auto p-2 md:max-w-[52%] md:border-r md:border-white/[0.06]">
          {!shown.length && <div className="px-3 py-10 text-center text-sm text-white/35">No matches</div>}
          {shown.map((it, i) => {
            const header = shown[i - 1]?.kind !== it.kind ? GROUP_LABEL[it.kind] : null;
            const active = i === index;
            return (
              <div key={it.id}>
                {header && <div className="label px-2.5 pt-2.5 pb-1.5 first:pt-1">{header}</div>}
                <div
                  id={`pal-${it.id}`}
                  data-idx={i}
                  role="option"
                  aria-selected={active}
                  onMouseMove={() => i !== index && setSel(i)}
                  onClick={() => it.run()}
                  className={cn(
                    "relative flex cursor-pointer items-center gap-2.5 rounded-lg px-2.5 py-2 text-[13.5px] transition-colors duration-100",
                    active ? "text-white" : "text-white/65",
                  )}
                >
                  {active && (
                    <motion.div
                      layoutId="palette-hl"
                      className="absolute inset-0 rounded-lg border border-white/[0.08] bg-white/[0.07]"
                      transition={{ type: "spring", stiffness: 700, damping: 45 }}
                    />
                  )}
                  <span className="relative shrink-0" style={{ color: it.color ?? "rgb(255 255 255 / 0.5)" }}>
                    {it.icon}
                  </span>
                  <span className="relative min-w-0 flex-1 truncate">{it.title}</span>
                  {it.hint && <span className="relative max-w-[35%] shrink-0 truncate font-mono text-[10.5px] text-white/30">{it.hint}</span>}
                  {active && <CornerDownLeft className="relative size-3.5 shrink-0 text-white/40" />}
                </div>
              </div>
            );
          })}
        </div>
        <div className="hidden min-w-0 flex-1 overflow-y-auto p-5 md:block">
          <AnimatePresence mode="wait" initial={false}>
            {current && (
              <motion.div key={current.id} initial={{ opacity: 0, x: 6 }} animate={{ opacity: 1, x: 0 }} exit={{ opacity: 0 }} transition={{ duration: 0.12 }}>
                <Preview item={current} />
              </motion.div>
            )}
          </AnimatePresence>
        </div>
      </div>
      <div className="flex items-center gap-4 border-t border-white/[0.06] px-4 py-2 font-mono text-[10.5px] text-white/30">
        <span>
          <Kbd>↑</Kbd>
          <Kbd>↓</Kbd> move
        </span>
        <span>
          <Kbd>↵</Kbd> open
        </span>
        <span className="ml-auto">
          <Kbd>⌘</Kbd>
          <Kbd>K</Kbd> toggle
        </span>
      </div>
    </div>
  );
}

const Kbd = ({ children }: { children: ReactNode }) => (
  <kbd className="mr-1 inline-flex min-w-4 justify-center rounded border border-white/10 bg-white/[0.04] px-1 text-white/50">{children}</kbd>
);

/* ------------------------------ preview ------------------------------ */

function Preview({ item }: { item: Item }) {
  if (item.kind === "project" && item.ref) return <ProjectPreview id={item.ref} />;
  if (item.kind === "agent" && item.ref) return <AgentPreview id={item.ref} />;
  if (item.kind === "chat" && item.ref) return <ChatPreview id={item.ref} title={item.title} topic={item.hint} color={item.color} />;
  return (
    <div className="space-y-4">
      <div className="flex items-center gap-2.5 text-white/90">
        <span style={{ color: item.color ?? "rgb(255 255 255 / 0.6)" }}>{item.icon}</span>
        <span className="text-[15px] font-medium tracking-tight">{item.title}</span>
      </div>
      {item.detail && <p className="text-[13px] leading-relaxed text-white/50">{item.detail}</p>}
      {item.ref && <ProjectPreview id={item.ref} compact />}
      {item.hint && (
        <p className="font-mono text-[11px] text-white/35">
          shortcut <Kbd>{item.hint}</Kbd>
        </p>
      )}
    </div>
  );
}

function Stat({ k, children }: { k: string; children: ReactNode }) {
  return (
    <div className="flex gap-3 font-mono text-[11.5px]">
      <span className="w-20 shrink-0 text-white/30">{k}</span>
      <span className="min-w-0 truncate text-white/70">{children}</span>
    </div>
  );
}

function ProjectPreview({ id, compact }: { id: string; compact?: boolean }) {
  const p = useStore((s) => s.projects.find((x) => x.id === id));
  const ship = useStore((s) => s.ships[id]);
  // select the stable array, filter outside the selector (a fresh array per call loops useSyncExternalStore)
  const agents = useStore((s) => s.agents);
  const active = useMemo(() => agents.filter((a) => a.project_id === id && isAgentActive(a)), [agents, id]);
  const dev = useStore((s) => s.devServers[id]);
  const now = useNow();
  if (!p) return null;
  const color = p.color ?? "#c9c9d6";
  const stage = ship && ship.stage !== "idle" ? SHIP_STAGE[ship.stage] : null;
  return (
    <div className={cn("space-y-4", compact && "rounded-xl border border-white/[0.06] bg-white/[0.02] p-3.5")}>
      {!compact && (
        <div className="flex items-center gap-3">
          <span className="size-9 rounded-full border" style={{ borderColor: `${color}66`, background: `radial-gradient(circle at 35% 30%, ${color}55, ${color}10 70%)`, boxShadow: `0 0 24px ${color}33` }} />
          <div className="min-w-0">
            <div className="truncate text-[15px] font-medium text-white/90">{p.name}</div>
            <div className="truncate text-[12px] text-white/40">{p.description || p.path}</div>
          </div>
        </div>
      )}
      <div className="space-y-1.5">
        <Stat k="status">
          <span style={{ color: PROJECT_STATUS_COLOR[p.status] }}>● {humanize(p.status)}</span>
        </Stat>
        {stage && (
          <Stat k="ship">
            <span style={{ color: stage.color }}>{stage.label}</span>
          </Stat>
        )}
        {p.git?.branch && (
          <Stat k="branch">
            {p.git.branch}
            {p.git.changed_files ? <span className="text-[#fbbf24]"> · {p.git.changed_files} changed</span> : null}
          </Stat>
        )}
        <Stat k="agents">{active.length ? `${active.length} working` : "idle"}</Stat>
        {dev?.url && (
          <Stat k="dev server">
            <span style={{ color: dev.running ? "#4ade80" : "#71717a" }}>{dev.running ? "running" : "stopped"}</span> · {dev.url}
          </Stat>
        )}
        {!compact && <Stat k="activity">{relTime(p.last_activity, now)}</Stat>}
      </div>
      {!compact && !!p.attention?.length && (
        <div className="space-y-1.5">
          <div className="label">Needs you</div>
          {p.attention.slice(0, 3).map((a) => (
            <div key={`${a.kind}${a.created_at}`} className="flex items-start gap-2 text-[12.5px] text-white/65">
              <span className="mt-1.5 size-1.5 shrink-0 rounded-full" style={{ background: ATTENTION[a.kind].color }} />
              <span className="min-w-0">
                <span style={{ color: ATTENTION[a.kind].color }}>{ATTENTION[a.kind].label}</span> — {a.message}
              </span>
            </div>
          ))}
        </div>
      )}
      {!compact && active[0] && <AgentProgressBlock id={active[0].id} />}
    </div>
  );
}

function AgentProgressBlock({ id }: { id: string }) {
  const a = useStore((s) => s.agents.find((x) => x.id === id));
  if (!a) return null;
  const pr = a.progress;
  const pct = pr?.percent ?? null;
  const color = AGENT_STATUS_COLOR[a.status];
  return (
    <div className="space-y-2 rounded-xl border border-white/[0.06] bg-white/[0.02] p-3">
      <div className="flex items-center justify-between font-mono text-[11px]">
        <span style={{ color }}>{humanize(a.status)}</span>
        {pr && pr.total > 0 && (
          <span className="text-white/40 tabular-nums">
            {pr.done}/{pr.total}
          </span>
        )}
      </div>
      <div className="relative h-1 overflow-hidden rounded-full bg-white/[0.07]">
        {pct !== null ? (
          <div className="h-full rounded-full transition-[width] duration-500" style={{ width: `${pct}%`, background: color }} />
        ) : isAgentActive(a) ? (
          <div className="animate-indeterminate absolute inset-y-0 w-1/3 rounded-full" style={{ background: color }} />
        ) : null}
      </div>
      {pr?.current && <div className="truncate text-[12px] text-white/55">{pr.current}</div>}
    </div>
  );
}

function AgentPreview({ id }: { id: string }) {
  const a = useStore((s) => s.agents.find((x) => x.id === id));
  const p = useStore((s) => s.projects.find((x) => x.id === a?.project_id));
  const now = useNow();
  if (!a) return null;
  const todos = a.progress?.todos ?? [];
  return (
    <div className="space-y-4">
      <div>
        <div className="mb-1 font-mono text-[10.5px] tracking-wide text-white/35 uppercase" style={{ color: p?.color ?? undefined }}>
          {p?.name ?? "agent"}
        </div>
        <div className="line-clamp-3 text-[14px] leading-snug text-white/90">{a.task}</div>
      </div>
      <AgentProgressBlock id={id} />
      <div className="space-y-1.5">
        {a.git_branch && <Stat k="branch">{a.git_branch}</Stat>}
        {a.model && <Stat k="model">{a.model}</Stat>}
        <Stat k="started">{relTime(a.started_at, now)}</Stat>
      </div>
      {!!todos.length && (
        <ul className="space-y-1">
          {todos.slice(0, 6).map((t, i) => (
            <li key={i} className={cn("flex gap-2 text-[12px]", t.status === "completed" ? "text-white/30 line-through" : t.status === "in_progress" ? "text-white/85" : "text-white/50")}>
              <span className="shrink-0">{t.status === "completed" ? "✓" : t.status === "in_progress" ? "›" : "·"}</span>
              <span className="min-w-0 truncate">{t.content}</span>
            </li>
          ))}
        </ul>
      )}
      {a.summary && <p className="line-clamp-4 text-[12.5px] leading-relaxed text-white/50">{a.summary}</p>}
    </div>
  );
}

const historyCache = new Map<string, ChatMessage[]>();
const NO_MESSAGES: ChatMessage[] = [];

function ChatPreview({ id, title, topic, color }: { id: string; title: string; topic?: string; color?: string }) {
  const activeId = useStore((s) => s.activeConversation);
  const activeChat = useStore((s) => s.chat);
  const mode = useStore((s) => s.mode);
  const conv = useStore((s) => s.conversations.find((c) => c.id === id));
  const now = useNow();
  const [fetched, setFetched] = useState<{ id: string; msgs: ChatMessage[] } | null>(null);

  const draft = id.startsWith("draft:");
  const local = draft ? NO_MESSAGES : activeId === id ? activeChat : mode === "mock" ? mockConversationMessages(id) : historyCache.get(id);

  useEffect(() => {
    if (local || mode === "mock" || draft) return;
    let cancelled = false;
    const t = window.setTimeout(() => {
      api
        .chatHistory(id, 12)
        .then((msgs) => {
          const sorted = [...msgs].sort((a, b) => (a.created_at < b.created_at ? -1 : 1));
          historyCache.set(id, sorted);
          if (!cancelled) setFetched({ id, msgs: sorted });
        })
        .catch(() => {});
    }, 120);
    return () => {
      cancelled = true;
      window.clearTimeout(t);
    };
  }, [id, local, mode, draft]);

  const msgs = (local ?? (fetched?.id === id ? fetched.msgs : null))?.filter((m) => m.role !== "system").slice(-4);

  return (
    <div className="space-y-4">
      <div>
        <div className="mb-1 font-mono text-[10.5px] tracking-wide uppercase" style={{ color: color ?? "rgb(255 255 255 / 0.4)" }}>
          {topic ?? "chat"}
        </div>
        <div className="text-[15px] font-medium tracking-tight text-white/90">{title}</div>
        {conv && (
          <div className="mt-0.5 font-mono text-[11px] text-white/30">
            {conv.message_count} messages · {relTime(conv.updated_at, now)}
          </div>
        )}
      </div>
      {!msgs ? (
        <div className="space-y-2">
          {[0, 1, 2].map((i) => (
            <div key={i} className="h-10 animate-pulse rounded-xl bg-white/[0.03]" />
          ))}
        </div>
      ) : msgs.length ? (
        <div className="space-y-2">
          {msgs.map((m) => (
            <div
              key={m.id}
              className={cn(
                "rounded-xl px-3 py-2 text-[12.5px] leading-relaxed",
                m.role === "user" ? "ml-6 bg-white/[0.06] text-white/80" : "mr-2 border border-white/[0.05] text-white/55",
              )}
            >
              <span className="line-clamp-3 whitespace-pre-wrap">{m.content}</span>
            </div>
          ))}
        </div>
      ) : (
        <p className="text-[12.5px] text-white/35">No messages yet.</p>
      )}
    </div>
  );
}
