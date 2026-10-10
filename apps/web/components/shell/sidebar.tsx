"use client";

// Left sidebar: the nav (same pill look the bottom bar had), "+ New chat" and the chats grouped into
// topic folders (one per project, General, and the user's own topics). Collapsible to icons on desktop;
// a slide-over on narrow screens.

import { Suspense, useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { AnimatePresence, motion } from "framer-motion";
import {
  Activity,
  Archive,
  ArrowRightLeft,
  Bot,
  Check,
  ChevronLeft,
  ChevronRight,
  Cpu,
  FolderOpen,
  FolderPlus,
  House,
  ListChecks,
  MoreHorizontal,
  Orbit,
  PanelLeftClose,
  PanelLeftOpen,
  Pencil,
  Plus,
  Settings,
  Trash2,
  X,
} from "lucide-react";
import {
  createTopic,
  deleteConversation,
  deleteTopic,
  moveConversation,
  newChat,
  openConversation,
  renameConversation,
  renameTopic,
} from "@/lib/actions";
import { notifyError } from "@/lib/notify";
import { useStore } from "@/lib/store";
import { GENERAL, topicOf, type TopicInfo } from "@/lib/topics";
import type { Conversation } from "@/lib/types";
import { cn } from "@/lib/utils";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { TopicPicker, useTopics } from "@/components/chat/topic-picker";
import { FolderCover } from "@/components/chat/folder-cover";
import { useFolderPulse } from "@/components/chat/route-flight";
import { Logo } from "./logo";
import { useRailItems } from "./project-rail";

const ITEMS = [
  { href: "/", label: "Home", icon: House },
  { href: "/projects", label: "Projects", icon: Orbit },
  { href: "/agents", label: "Agents", icon: Bot },
  { href: "/tasks", label: "Tasks", icon: ListChecks },
  { href: "/models", label: "Models", icon: Cpu },
  { href: "/files", label: "Files", icon: FolderOpen },
  { href: "/activity", label: "Activity", icon: Activity },
  { href: "/settings", label: "Settings", icon: Settings },
];

const COLLAPSED_KEY = "tanayos.sidebar.collapsed";
const FOLDERS_KEY = "tanayos.sidebar.folders";

export function Sidebar() {
  const collapsed = useStore((s) => s.sidebarCollapsed);
  const open = useStore((s) => s.sidebarOpen);
  const set = useStore((s) => s.set);

  // per-viewer convenience: remember collapsed/expanded (sidebar and each topic folder)
  useEffect(() => {
    try {
      if (localStorage.getItem(COLLAPSED_KEY) === "1") set({ sidebarCollapsed: true });
      const folders = JSON.parse(localStorage.getItem(FOLDERS_KEY) ?? "{}");
      if (folders && typeof folders === "object") set({ folderOpen: folders });
    } catch {
      /* storage unavailable */
    }
  }, [set]);
  const toggle = () => {
    const next = !useStore.getState().sidebarCollapsed;
    set({ sidebarCollapsed: next });
    try {
      localStorage.setItem(COLLAPSED_KEY, next ? "1" : "0");
    } catch {
      /* storage unavailable */
    }
  };

  // close the slide-over with Escape
  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && set({ sidebarOpen: false });
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, set]);

  return (
    <>
      <aside
        data-sidebar-root
        className={cn(
          "sticky top-0 z-40 hidden h-dvh shrink-0 border-r border-white/[0.05] bg-[#07080b] transition-[width] duration-200 md:block",
          collapsed ? "w-[68px]" : "w-64",
        )}
      >
        <SidebarBody collapsed={collapsed} onToggle={toggle} />
      </aside>

      <AnimatePresence>
        {open && (
          <div className="fixed inset-0 z-50 md:hidden">
            <motion.div
              className="absolute inset-0 bg-black/60 backdrop-blur-sm"
              initial={{ opacity: 0 }}
              animate={{ opacity: 1 }}
              exit={{ opacity: 0 }}
              onClick={() => set({ sidebarOpen: false })}
            />
            <motion.aside
              className="absolute inset-y-0 left-0 w-[min(18rem,85vw)] border-r border-white/[0.08] bg-[#07080b] shadow-2xl"
              initial={{ x: "-100%" }}
              animate={{ x: 0 }}
              exit={{ x: "-100%" }}
              transition={{ type: "spring", stiffness: 420, damping: 40 }}
            >
              <SidebarBody collapsed={false} onClose={() => set({ sidebarOpen: false })} />
            </motion.aside>
          </div>
        )}
      </AnimatePresence>
    </>
  );
}

function SidebarBody({ collapsed, onToggle, onClose }: { collapsed: boolean; onToggle?: () => void; onClose?: () => void }) {
  return (
    <div className="flex h-full flex-col gap-3 p-3">
      <div className={cn("flex h-8 items-center", collapsed ? "justify-center" : "justify-between pl-1.5")}>
        {!collapsed && (
          <Link href="/" className="flex items-center gap-2.5 text-white/90 transition-colors hover:text-white" onClick={onClose}>
            <Logo />
            <span className="text-[15px] font-medium tracking-tight">TanayOS</span>
          </Link>
        )}
        {onToggle && (
          <IconButton label={collapsed ? "Expand sidebar" : "Collapse sidebar"} onClick={onToggle} side={collapsed ? "right" : "bottom"}>
            {collapsed ? <PanelLeftOpen className="size-4" /> : <PanelLeftClose className="size-4" />}
          </IconButton>
        )}
        {onClose && (
          <IconButton label="Close menu" onClick={onClose}>
            <X className="size-4" />
          </IconButton>
        )}
      </div>

      <Suspense fallback={<Nav pathname={null} collapsed={collapsed} />}>
        <LiveNav collapsed={collapsed} />
      </Suspense>

      <NewChatButton collapsed={collapsed} />

      {!collapsed && <TopicFolders />}
    </div>
  );
}

function IconButton({ label, onClick, children, side = "bottom" }: { label: string; onClick: () => void; children: React.ReactNode; side?: "bottom" | "right" }) {
  return (
    <Tooltip>
      <TooltipTrigger
        render={<button type="button" aria-label={label} onClick={onClick} />}
        className="flex size-8 items-center justify-center rounded-lg text-white/45 transition-colors hover:bg-white/[0.06] hover:text-white/85"
      >
        {children}
      </TooltipTrigger>
      <TooltipContent side={side}>{label}</TooltipContent>
    </Tooltip>
  );
}

function LiveNav({ collapsed }: { collapsed: boolean }) {
  // usePathname is runtime data on dynamic routes; stream it in so the shell can prerender.
  return <Nav pathname={usePathname()} collapsed={collapsed} />;
}

function Nav({ pathname, collapsed }: { pathname: string | null; collapsed: boolean }) {
  const set = useStore((s) => s.set);
  const isActive = (href: string) =>
    pathname == null ? false : href === "/" ? pathname === "/" || pathname === "/chat" : pathname.startsWith(href);
  return (
    <nav className="flex flex-col gap-0.5 rounded-2xl border border-white/[0.08] bg-[#0b0d12]/85 p-1 shadow-[0_10px_40px_-10px_rgb(0_0_0/0.8)] backdrop-blur-xl">
      {ITEMS.map(({ href, label, icon: Icon }) => {
        const active = isActive(href);
        const link = (
          <Link
            key={href}
            href={href}
            onClick={() => set({ sidebarOpen: false })}
            aria-label={collapsed ? label : undefined}
            className={cn(
              "relative flex items-center gap-2 rounded-xl py-2 text-xs transition-colors",
              collapsed ? "justify-center px-2" : "px-3",
              active ? "text-white" : "text-white/45 hover:text-white/80",
            )}
          >
            {active && (
              <motion.span
                layoutId="nav-active"
                className="absolute inset-0 rounded-xl bg-white/[0.07] ring-1 ring-white/[0.08]"
                transition={{ type: "spring", stiffness: 500, damping: 40 }}
              />
            )}
            <Icon className="relative size-4 shrink-0" />
            {!collapsed && <span className="relative">{label}</span>}
          </Link>
        );
        if (!collapsed) return link;
        return (
          <Tooltip key={href}>
            <TooltipTrigger render={<span className="block" />}>{link}</TooltipTrigger>
            <TooltipContent side="right">{label}</TooltipContent>
          </Tooltip>
        );
      })}
    </nav>
  );
}

function NewChatButton({ collapsed }: { collapsed: boolean }) {
  const router = useRouter();
  const start = () => {
    newChat();
    router.push("/");
  };
  if (collapsed)
    return (
      <div className="flex justify-center">
        <IconButton label="New chat" onClick={start} side="right">
          <Plus className="size-4" />
        </IconButton>
      </div>
    );
  return (
    <button
      type="button"
      onClick={start}
      className="flex items-center gap-2 rounded-xl border border-white/[0.08] px-3 py-2 text-xs text-white/75 transition-colors hover:border-white/15 hover:bg-white/[0.04] hover:text-white"
    >
      <Plus className="size-4" /> New chat
    </button>
  );
}

/* ------------------------------ topic folders ------------------------------ */

const FOLDER_PREVIEW = 5;

interface Folder {
  topic: TopicInfo;
  chats: Conversation[];
  /** Most recent chat in it (ISO), "" when empty. */
  updated: string;
  attention: boolean;
  unread: boolean;
}

function setFolderOpen(id: string, open: boolean) {
  const next = { ...useStore.getState().folderOpen, [id]: open };
  useStore.getState().set({ folderOpen: next });
  try {
    localStorage.setItem(FOLDERS_KEY, JSON.stringify(next));
  } catch {
    /* storage unavailable */
  }
}

/** Projects (most recent activity first), General, then the user's own topics. */
function useFolders(): Folder[] {
  const conversations = useStore((s) => s.conversations);
  const projects = useStore((s) => s.projects);
  const topics = useStore((s) => s.topics);
  const active = useStore((s) => s.activeConversation);
  const unread = useStore((s) => s.unread);
  const all = useTopics();
  const rail = useRailItems();
  return useMemo(() => {
    const needsYou = new Set(rail.filter((r) => r.attention.length).map((r) => r.project.id));
    const byTopic = new Map<string, Conversation[]>();
    for (const c of conversations) {
      // a chat whose exchanges were all filed elsewhere is empty: hide it unless it's open
      if (!c.message_count && c.id !== active) continue;
      const t = topicOf(c, projects, topics);
      byTopic.set(t, [...(byTopic.get(t) ?? []), c]);
    }
    const lastActivity = new Map(projects.map((p) => [p.id, p.last_activity ?? ""]));
    const folders = all.map((topic): Folder => {
      const chats = (byTopic.get(topic.id) ?? []).sort((a, b) => (a.updated_at < b.updated_at ? 1 : -1));
      return {
        topic,
        chats,
        updated: chats[0]?.updated_at ?? "",
        attention: needsYou.has(topic.id),
        unread: chats.some((c) => unread[c.id] && c.id !== active),
      };
    });
    const recency = (f: Folder) => {
      const pa = lastActivity.get(f.topic.id) ?? "";
      return f.updated > pa ? f.updated : pa;
    };
    const rank = (f: Folder) => (f.topic.kind === "project" ? 0 : f.topic.kind === "general" ? 1 : 2);
    return folders.sort((a, b) => rank(a) - rank(b) || recency(b).localeCompare(recency(a)));
  }, [conversations, projects, topics, active, unread, all, rail]);
}

function TopicFolders() {
  const folders = useFolders();
  const folderOpen = useStore((s) => s.folderOpen);
  const active = useStore((s) => s.activeConversation);
  const [creating, setCreating] = useState(false);
  const any = folders.some((f) => f.chats.length);
  const live = folders.filter((f) => !f.topic.archived);
  const archived = folders.filter((f) => f.topic.archived);
  // default: the first few folders with chats (and the one holding the open chat) start open
  const defaults = useMemo(() => {
    const open = new Set(folders.filter((f) => f.chats.length && !f.topic.archived).slice(0, 3).map((f) => f.topic.id));
    for (const f of folders) if (f.chats.some((c) => c.id === active)) open.add(f.topic.id);
    return open;
  }, [folders, active]);

  return (
    <div className="-mx-1 flex min-h-0 flex-1 flex-col overflow-y-auto px-1">
      <div className="flex items-center justify-between px-2 pb-1">
        <span className="font-mono text-[10px] tracking-widest text-white/30 uppercase">Chats</span>
        <button
          type="button"
          onClick={() => setCreating(true)}
          className="flex items-center gap-1 rounded-md px-1.5 py-0.5 text-[11px] text-white/40 transition-colors hover:bg-white/[0.05] hover:text-white/80"
        >
          <FolderPlus className="size-3" /> New topic
        </button>
      </div>
      {creating && <NewTopicInput onDone={() => setCreating(false)} />}
      {!any && <p className="px-2 pt-1 pb-2 text-[11px] text-white/30">No conversations yet.</p>}
      <div className="space-y-0.5 pb-3">
        {live.map((f) => (
          <TopicFolder key={f.topic.id} folder={f} open={folderOpen[f.topic.id] ?? defaults.has(f.topic.id)} />
        ))}
        {archived.length > 0 && <ArchivedGroup folders={archived} folderOpen={folderOpen} defaults={defaults} />}
      </div>
    </div>
  );
}

const ARCHIVED_GROUP = "__archived";

/** Archived projects' folders, tucked into one group at the bottom (collapsed by default, remembered). */
function ArchivedGroup({ folders, folderOpen, defaults }: { folders: Folder[]; folderOpen: Record<string, boolean>; defaults: Set<string> }) {
  const holdsActive = useStore((s) => folders.some((f) => f.chats.some((c) => c.id === s.activeConversation)));
  const open = folderOpen[ARCHIVED_GROUP] ?? false;
  const chats = folders.reduce((n, f) => n + f.chats.length, 0);
  return (
    <div className="mt-2 border-t border-white/[0.05] pt-2">
      <button
        type="button"
        onClick={() => setFolderOpen(ARCHIVED_GROUP, !open)}
        aria-expanded={open}
        className={cn(
          "flex w-full items-center gap-2 rounded-lg py-1.5 pr-2 pl-1.5 text-left text-[12px] text-white/40 transition-colors hover:bg-white/[0.04] hover:text-white/70",
          holdsActive && !open && "bg-white/[0.04] text-white/60",
        )}
      >
        <motion.span className="flex shrink-0" initial={false} animate={{ rotate: open ? 90 : 0 }} transition={{ type: "spring", stiffness: 600, damping: 30 }}>
          <ChevronRight className="size-3 text-white/25" />
        </motion.span>
        <Archive className="size-3.5 shrink-0 text-white/35" />
        <span className="min-w-0 flex-1 truncate">Archived</span>
        <span className="shrink-0 font-mono text-[10px] text-white/20 tabular-nums">{chats || folders.length}</span>
      </button>
      <AnimatePresence initial={false}>
        {open && (
          <motion.div
            initial={{ height: 0, opacity: 0 }}
            animate={{ height: "auto", opacity: 1 }}
            exit={{ height: 0, opacity: 0 }}
            transition={{ duration: 0.2, ease: "easeOut" }}
            className="overflow-hidden pl-2 opacity-70 saturate-50 transition-[filter,opacity] hover:opacity-100 hover:saturate-100"
          >
            {folders.map((f) => (
              <TopicFolder key={f.topic.id} folder={f} open={folderOpen[f.topic.id] ?? defaults.has(f.topic.id)} />
            ))}
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  );
}

function NewTopicInput({ onDone }: { onDone: () => void }) {
  const [draft, setDraft] = useState("");
  const done = useRef(false);
  const commit = () => {
    if (done.current) return;
    done.current = true;
    onDone();
    const title = draft.trim();
    if (!title) return;
    createTopic(title)
      .then((t) => t && setFolderOpen(t.id, true))
      .catch((err) => notifyError("Couldn't create the topic", err));
  };
  return (
    <div className="mb-1 flex items-center gap-1.5 rounded-lg bg-white/[0.06] px-2 py-1">
      <FolderPlus className="size-3.5 shrink-0 text-white/40" />
      <input
        autoFocus
        value={draft}
        placeholder="Topic name, e.g. Habit Tracker App"
        onChange={(e) => setDraft(e.target.value)}
        onBlur={commit}
        onKeyDown={(e) => {
          if (e.key === "Enter") commit();
          if (e.key === "Escape") {
            done.current = true;
            onDone();
          }
        }}
        className="min-w-0 flex-1 bg-transparent text-[12.5px] text-white outline-none placeholder:text-white/30"
        aria-label="New topic name"
      />
    </div>
  );
}

function useStartChatIn() {
  const router = useRouter();
  return (topic: string) => {
    newChat(topic);
    const here = window.location.pathname;
    if (here !== "/" && here !== "/chat") router.push("/");
  };
}

function TopicFolder({ folder: f, open }: { folder: Folder; open: boolean }) {
  const startIn = useStartChatIn();
  const [showAll, setShowAll] = useState(false);
  const [mode, setMode] = useState<"view" | "rename" | "delete">("view");
  const [menu, setMenu] = useState(false);
  const holdsActive = useStore((s) => f.chats.some((c) => c.id === s.activeConversation));
  const draftHere = useStore((s) => !s.activeConversation && (s.draftTopic ?? GENERAL) === f.topic.id);
  const custom = f.topic.kind === "custom";
  const visible = showAll ? f.chats : f.chats.slice(0, FOLDER_PREVIEW);
  const pulse = useFolderPulse(f.topic.id);

  if (mode === "rename")
    return (
      <InlineRename
        initial={f.topic.title}
        label="Topic name"
        onDone={(title) => {
          setMode("view");
          if (title && title !== f.topic.title) renameTopic(f.topic.id, title).catch((err) => notifyError("Couldn't rename the topic", err));
        }}
      />
    );

  if (mode === "delete")
    return (
      <ConfirmRow
        text={`Delete “${f.topic.title}”? Its chats move to General.`}
        onConfirm={() => {
          setMode("view");
          deleteTopic(f.topic.id).catch((err) => notifyError("Couldn't delete the topic", err));
        }}
        onCancel={() => setMode("view")}
      />
    );

  return (
    <div>
      <div
        data-topic-folder={f.topic.id}
        className={cn(
          "group/folder relative flex items-center rounded-lg transition-colors hover:bg-white/[0.04]",
          (holdsActive || draftHere) && !open && "bg-white/[0.04]",
        )}
      >
        <AnimatePresence>
          {pulse > 0 && (
            // an exchange just landed here (routing animation): a ring + glow in the topic's color
            <motion.span
              key={pulse}
              aria-hidden
              className="pointer-events-none absolute inset-0 rounded-lg"
              style={{ boxShadow: `inset 0 0 0 1px ${f.topic.color}aa, 0 0 18px -2px ${f.topic.color}88`, background: `${f.topic.color}14` }}
              initial={{ opacity: 0, scale: 0.96 }}
              animate={{ opacity: [0, 1, 0], scale: [0.96, 1.02, 1] }}
              transition={{ duration: 0.9, ease: "easeOut" }}
            />
          )}
        </AnimatePresence>
        <button
          type="button"
          onClick={() => setFolderOpen(f.topic.id, !open)}
          aria-expanded={open}
          className="flex min-w-0 flex-1 items-center gap-2 py-1.5 pr-1 pl-1.5 text-left text-[12.5px] text-white/70 hover:text-white/90"
        >
          <motion.span
            className="flex shrink-0"
            initial={false}
            animate={{ rotate: open ? 90 : 0 }}
            transition={{ type: "spring", stiffness: 600, damping: 30 }}
          >
            <ChevronRight className="size-3 text-white/30" />
          </motion.span>
          <motion.span
            key={pulse}
            className="flex shrink-0"
            initial={pulse ? { scale: 1.6 } : false}
            animate={{ scale: 1 }}
            transition={{ type: "spring", stiffness: 500, damping: 14 }}
          >
            <FolderCover topic={f.topic} active={holdsActive || draftHere} />
          </motion.span>
          <span className={cn("min-w-0 flex-1 truncate", f.topic.kind === "general" && "text-white/60")}>{f.topic.title}</span>
          {f.attention && (
            <span className="size-1.5 shrink-0 rounded-full bg-[#facc15] shadow-[0_0_6px_#facc15]" aria-label="needs you" title="Needs you" />
          )}
          {f.unread && (!open || !f.attention) && (
            <span className="size-1.5 shrink-0 rounded-full bg-[#7c9cff] shadow-[0_0_6px_#7c9cff]" aria-label="unread" />
          )}
          {!open && f.chats.length > 0 && <span className="shrink-0 font-mono text-[10px] text-white/25 tabular-nums">{f.chats.length}</span>}
        </button>
        <div className="flex shrink-0 items-center pr-1 opacity-0 transition-opacity group-focus-within/folder:opacity-100 group-hover/folder:opacity-100">
          <button
            type="button"
            aria-label={`New chat in ${f.topic.title}`}
            title={`New chat in ${f.topic.title}`}
            onClick={() => {
              setFolderOpen(f.topic.id, true);
              startIn(f.topic.id);
            }}
            className="rounded p-1 text-white/40 hover:bg-white/[0.08] hover:text-white/85"
          >
            <Plus className="size-3" />
          </button>
          {custom && (
            <Popover open={menu} onOpenChange={setMenu}>
              <PopoverTrigger aria-label="Topic options" className="rounded p-1 text-white/40 hover:bg-white/[0.08] hover:text-white/85">
                <MoreHorizontal className="size-3" />
              </PopoverTrigger>
              <PopoverContent side="right" align="start" className="w-44 p-1">
                <MenuItem icon={Pencil} label="Rename" onClick={() => (setMenu(false), setMode("rename"))} />
                <MenuItem icon={Trash2} label="Delete" danger onClick={() => (setMenu(false), setMode("delete"))} />
              </PopoverContent>
            </Popover>
          )}
        </div>
      </div>

      {open && (
        <div className="ml-[13px] border-l border-white/[0.06] pl-1.5">
          {!f.chats.length && (
            <button
              type="button"
              onClick={() => startIn(f.topic.id)}
              className="flex w-full items-center gap-1.5 rounded-lg px-2 py-1.5 text-left text-[11.5px] text-white/30 hover:bg-white/[0.04] hover:text-white/60"
            >
              <Plus className="size-3" /> New chat in {f.topic.title}
            </button>
          )}
          {visible.map((c) => (
            <HistoryRow key={c.id} conversation={c} topic={f.topic.id} />
          ))}
          {f.chats.length > FOLDER_PREVIEW && (
            <button
              type="button"
              onClick={() => setShowAll((v) => !v)}
              className="w-full rounded-lg px-2 py-1 text-left font-mono text-[10.5px] text-white/35 hover:bg-white/[0.04] hover:text-white/70"
            >
              {showAll ? "Show less" : `Show all (${f.chats.length})`}
            </button>
          )}
        </div>
      )}
    </div>
  );
}

function MenuItem({
  icon: Icon,
  label,
  onClick,
  danger,
  trailing,
}: {
  icon: React.ComponentType<{ className?: string }>;
  label: string;
  onClick: () => void;
  danger?: boolean;
  trailing?: React.ReactNode;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      className={cn(
        "flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left text-[12.5px] transition-colors",
        danger ? "text-[#fca5a5] hover:bg-[#f87171]/10" : "text-white/75 hover:bg-white/[0.06] hover:text-white",
      )}
    >
      <Icon className="size-3.5 shrink-0 opacity-70" />
      <span className="flex-1">{label}</span>
      {trailing}
    </button>
  );
}

function InlineRename({ initial, label, onDone }: { initial: string; label: string; onDone: (value: string | null) => void }) {
  const [draft, setDraft] = useState(initial);
  const inputRef = useRef<HTMLInputElement>(null);
  const done = useRef(false);
  useEffect(() => inputRef.current?.select(), []);
  const finish = (value: string | null) => {
    if (done.current) return;
    done.current = true;
    onDone(value);
  };
  return (
    <div className="flex items-center gap-1 rounded-lg bg-white/[0.06] px-2 py-1">
      <input
        ref={inputRef}
        value={draft}
        onChange={(e) => setDraft(e.target.value)}
        onBlur={() => finish(draft.trim())}
        onKeyDown={(e) => {
          if (e.key === "Enter") finish(draft.trim());
          if (e.key === "Escape") finish(null);
        }}
        className="min-w-0 flex-1 bg-transparent text-[12.5px] text-white outline-none"
        aria-label={label}
      />
      <Check className="size-3.5 text-white/40" />
    </div>
  );
}

function ConfirmRow({ text, onConfirm, onCancel }: { text: string; onConfirm: () => void; onCancel: () => void }) {
  return (
    <div className="flex items-center gap-1.5 rounded-lg border border-[#f87171]/25 bg-[#f87171]/[0.06] px-2 py-1.5 text-[12px]">
      <span className="min-w-0 flex-1 truncate text-white/70" title={text}>
        {text}
      </span>
      <button type="button" className="rounded px-1.5 py-0.5 text-[#fca5a5] hover:bg-[#f87171]/15" onClick={onConfirm}>
        Delete
      </button>
      <button type="button" className="rounded px-1.5 py-0.5 text-white/50 hover:bg-white/5" onClick={onCancel}>
        Cancel
      </button>
    </div>
  );
}

function HistoryRow({ conversation: c, topic }: { conversation: Conversation; topic: string }) {
  const router = useRouter();
  const active = useStore((s) => s.activeConversation === c.id);
  const unread = useStore((s) => !!s.unread[c.id]);
  const [mode, setMode] = useState<"view" | "rename" | "delete">("view");
  const [menu, setMenu] = useState<false | "main" | "move">(false);

  const open = () => {
    void openConversation(c.id);
    const here = window.location.pathname;
    if (here !== "/" && here !== "/chat") router.push("/");
  };

  if (mode === "rename")
    return (
      <InlineRename
        initial={c.title}
        label="Conversation title"
        onDone={(title) => {
          setMode("view");
          if (title && title !== c.title) renameConversation(c.id, title).catch((err) => notifyError("Couldn't rename", err));
        }}
      />
    );

  if (mode === "delete")
    return (
      <ConfirmRow
        text={`Delete “${c.title}”?`}
        onConfirm={() => {
          setMode("view");
          deleteConversation(c.id).catch((err) => notifyError("Couldn't delete", err));
        }}
        onCancel={() => setMode("view")}
      />
    );

  return (
    <div
      className={cn(
        "group relative flex items-center rounded-lg transition-colors",
        active ? "bg-white/[0.07] text-white" : "text-white/55 hover:bg-white/[0.04] hover:text-white/90",
      )}
    >
      <button type="button" onClick={open} className="flex min-w-0 flex-1 items-center gap-2 py-1.5 pr-1 pl-2 text-left text-[12.5px]" title={c.title}>
        <span className="min-w-0 flex-1 truncate">{c.title}</span>
        {unread && !active && <span className="size-1.5 shrink-0 rounded-full bg-[#7c9cff] shadow-[0_0_6px_#7c9cff]" aria-label="unread" />}
      </button>
      <Popover open={!!menu} onOpenChange={(o) => setMenu(o ? "main" : false)}>
        <PopoverTrigger
          aria-label="Chat options"
          className={cn(
            "mr-1 shrink-0 rounded p-1 text-white/40 opacity-0 transition-opacity group-focus-within:opacity-100 group-hover:opacity-100 hover:bg-white/[0.08] hover:text-white/85 data-[popup-open]:opacity-100",
          )}
        >
          <MoreHorizontal className="size-3" />
        </PopoverTrigger>
        <PopoverContent side="right" align="start" className="w-52 p-1">
          {menu === "move" ? (
            <>
              <button
                type="button"
                onClick={() => setMenu("main")}
                className="mb-0.5 flex w-full items-center gap-1 rounded-md px-1.5 py-1 font-mono text-[10px] tracking-widest text-white/40 uppercase hover:text-white/70"
              >
                <ChevronLeft className="size-3" /> Move to…
              </button>
              <TopicPicker
                current={topic}
                onPick={(t) => {
                  setMenu(false);
                  if (t === topic) return;
                  setFolderOpen(t, true);
                  moveConversation(c.id, t).catch((err) => notifyError("Couldn't move the chat", err));
                }}
              />
            </>
          ) : (
            <>
              <MenuItem icon={Pencil} label="Rename" onClick={() => (setMenu(false), setMode("rename"))} />
              <MenuItem
                icon={ArrowRightLeft}
                label="Move to…"
                onClick={() => setMenu("move")}
                trailing={<ChevronRight className="size-3 text-white/30" />}
              />
              <MenuItem icon={Trash2} label="Delete" danger onClick={() => (setMenu(false), setMode("delete"))} />
            </>
          )}
        </PopoverContent>
      </Popover>
    </div>
  );
}
