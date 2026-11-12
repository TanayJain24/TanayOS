"use client";

// Left sidebar: the nav (same pill look the bottom bar had), "+ New topic" and a flat list of topics — each
// row IS that topic's single chat (one per project, General, and the user's own topics; archived projects in
// a collapsed group). Classes are subtopics in an expandable "Classes" group (graduation cap; each class a
// monogram + its single chat; "+ Add class"). Collapsible to icons on desktop; a slide-over on narrow screens.

import { Suspense, useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { AnimatePresence, motion } from "framer-motion";
import {
  Activity,
  Archive,
  BookOpen,
  Bot,
  Check,
  ChevronRight,
  Cpu,
  Eraser,
  FolderOpen,
  FolderPlus,
  House,
  ListChecks,
  MoreHorizontal,
  Orbit,
  PanelLeftClose,
  PanelLeftOpen,
  Pencil,
  Settings,
  SlidersHorizontal,
  Trash2,
  X,
  CalendarDays,
  GraduationCap,
  NotebookText,
  Plug,
  Stethoscope,
} from "lucide-react";
import { clearTopicChat, createTopic, deleteTopic, openTopic, renameTopic, startNewTopic } from "@/lib/actions";
import { notifyError } from "@/lib/notify";
import { useStore } from "@/lib/store";
import { CLASSES_GROUP, orderTopics, topicActivity, type TopicInfo } from "@/lib/topics";
import { useNow } from "@/lib/use-now";
import { cn } from "@/lib/utils";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { useTopics } from "@/components/chat/topic-picker";
import { FolderCover } from "@/components/chat/folder-cover";
import { useFolderPulse } from "@/components/chat/route-flight";
import { Logo } from "./logo";
import { useRailItems } from "./project-rail";
import { AddClassButton, AddClassForm } from "@/components/integrations/classes/add-class-form";
import { ClassMonogram, ClassesGroupIcon } from "@/components/integrations/classes/class-icons";
import { ClassesLayer } from "@/components/integrations/classes/class-settings-launcher";
import { monogramOf, openClassSettings, useClassesStore } from "@/components/integrations/classes/use-classes";

const ITEMS = [
  { href: "/", label: "Home", icon: House },
  { href: "/projects", label: "Projects", icon: Orbit },
  { href: "/agents", label: "Agents", icon: Bot },
  { href: "/tasks", label: "Tasks", icon: ListChecks },
  { href: "/calendar", label: "Calendar", icon: CalendarDays },
  { href: "/deadlines", label: "Deadlines", icon: GraduationCap },
  { href: "/summary", label: "Summary", icon: NotebookText },
  { href: "/papers", label: "Papers", icon: BookOpen },
  { href: "/models", label: "Models", icon: Cpu },
  { href: "/files", label: "Files", icon: FolderOpen },
  { href: "/activity", label: "Activity", icon: Activity },
  { href: "/integrations", label: "Integrations", icon: Plug },
  { href: "/doctor", label: "Doctor", icon: Stethoscope },
  { href: "/settings", label: "Settings", icon: Settings },
];

const COLLAPSED_KEY = "tanayos.sidebar.collapsed";
const FOLDERS_KEY = "tanayos.sidebar.folders";

export function Sidebar() {
  const collapsed = useStore((s) => s.sidebarCollapsed);
  const open = useStore((s) => s.sidebarOpen);
  const set = useStore((s) => s.set);

  // per-viewer convenience: remember collapsed/expanded (sidebar and the Archived group)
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
      <ClassesLayer />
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
    <div data-sidebar-body={onClose ? "sheet" : collapsed ? "collapsed" : "expanded"} className="flex h-full flex-col gap-3 p-3">
      <div data-shell="sidebar-head" className={cn("flex h-8 items-center", collapsed ? "justify-center" : "justify-between pl-1.5")}>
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

      <NewTopicButton collapsed={collapsed} />

      {!collapsed && <TopicList />}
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

function NewTopicButton({ collapsed }: { collapsed: boolean }) {
  if (collapsed)
    return (
      <div className="flex justify-center">
        <IconButton label="New topic" onClick={startNewTopic} side="right">
          <FolderPlus className="size-4" />
        </IconButton>
      </div>
    );
  return (
    <button
      type="button"
      onClick={startNewTopic}
      className="flex items-center gap-2 rounded-xl border border-white/[0.08] px-3 py-2 text-xs text-white/75 transition-colors hover:border-white/15 hover:bg-white/[0.04] hover:text-white"
    >
      <FolderPlus className="size-4" /> New topic
    </button>
  );
}

/* ------------------------------ topics (one chat each) ------------------------------ */

interface Row {
  topic: TopicInfo;
  /** Last message time (ISO), "" when the chat is empty. */
  updated: string;
  messages: number;
  ids: string[];
  attention: boolean;
  unread: boolean;
}

function setGroupOpen(id: string, open: boolean) {
  const next = { ...useStore.getState().folderOpen, [id]: open };
  useStore.getState().set({ folderOpen: next });
  try {
    localStorage.setItem(FOLDERS_KEY, JSON.stringify(next));
  } catch {
    /* storage unavailable */
  }
}

/** Every topic as one row: projects (most recent activity first), General, then the user's own topics; archived last. */
function useRows(): Row[] {
  const conversations = useStore((s) => s.conversations);
  const projects = useStore((s) => s.projects);
  const topics = useStore((s) => s.topics);
  const topicChats = useStore((s) => s.topicChats);
  const active = useStore((s) => s.activeConversation);
  const unread = useStore((s) => s.unread);
  const all = useTopics();
  const rail = useRailItems();
  return useMemo(() => {
    const st = { conversations, projects, topics, topicChats };
    const needsYou = new Set(rail.filter((r) => r.attention.length).map((r) => r.project.id));
    return orderTopics(all, st).map((topic): Row => {
      const act = topicActivity(topic.id, st);
      return {
        topic,
        ...act,
        attention: needsYou.has(topic.id),
        unread: act.ids.some((id) => unread[id] && id !== active),
      };
    });
  }, [conversations, projects, topics, topicChats, active, unread, all, rail]);
}

function TopicList() {
  const rows = useRows();
  const creating = useStore((s) => s.creatingTopic);
  const set = useStore((s) => s.set);
  const live = rows.filter((r) => !r.topic.archived && r.topic.kind !== "class");
  const classRows = rows.filter((r) => r.topic.kind === "class");
  const archived = rows.filter((r) => r.topic.archived);
  // the Classes group sits right after General (projects first, then General, Classes, your own topics)
  const at = live.findIndex((r) => r.topic.kind === "general") + 1 || live.length;

  return (
    <div className="-mx-1 flex min-h-0 flex-1 flex-col overflow-y-auto px-1">
      <div className="flex items-center justify-between px-2 pb-1">
        <span className="font-mono text-[10px] tracking-widest text-white/30 uppercase">Topics</span>
      </div>
      {creating && <NewTopicInput onDone={() => set({ creatingTopic: false })} />}
      <div className="space-y-0.5 pb-3">
        {live.slice(0, at).map((r) => (
          <TopicRow key={r.topic.id} row={r} />
        ))}
        <ClassesGroup rows={classRows} />
        {live.slice(at).map((r) => (
          <TopicRow key={r.topic.id} row={r} />
        ))}
        {archived.length > 0 && <ArchivedGroup rows={archived} />}
      </div>
    </div>
  );
}

const ARCHIVED_GROUP = "__archived";

/** Archived projects' chats, tucked into one group at the bottom (collapsed by default, remembered). */
function ArchivedGroup({ rows }: { rows: Row[] }) {
  const holdsActive = useStore((s) => rows.some((r) => !!s.activeConversation && r.ids.includes(s.activeConversation)));
  const open = useStore((s) => s.folderOpen[ARCHIVED_GROUP] ?? false);
  return (
    <div className="mt-2 border-t border-white/[0.05] pt-2">
      <button
        type="button"
        onClick={() => setGroupOpen(ARCHIVED_GROUP, !open)}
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
        <span className="shrink-0 font-mono text-[10px] text-white/20 tabular-nums">{rows.length}</span>
      </button>
      <AnimatePresence initial={false}>
        {open && (
          <motion.div
            initial={{ height: 0, opacity: 0 }}
            animate={{ height: "auto", opacity: 1 }}
            exit={{ height: 0, opacity: 0 }}
            transition={{ duration: 0.2, ease: "easeOut" }}
            className="space-y-0.5 overflow-hidden pl-2 opacity-70 saturate-50 transition-[filter,opacity] hover:opacity-100 hover:saturate-100"
          >
            {rows.map((r) => (
              <TopicRow key={r.topic.id} row={r} />
            ))}
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  );
}

/** "Classes": an expandable group (open by default, remembered) of class subtopics — each opens its one chat. */
function ClassesGroup({ rows }: { rows: Row[] }) {
  const holdsActive = useStore((s) => rows.some((r) => !!s.activeConversation && r.ids.includes(s.activeConversation)));
  const open = useStore((s) => s.folderOpen[CLASSES_GROUP] ?? true);
  const classes = useClassesStore((s) => s.classes);
  const [adding, setAdding] = useState(false);
  const unread = rows.some((r) => r.unread);
  const attention = rows.some((r) => r.attention);
  return (
    <div data-topic-group={CLASSES_GROUP}>
      <button
        type="button"
        onClick={() => setGroupOpen(CLASSES_GROUP, !open)}
        aria-expanded={open}
        className={cn(
          "flex w-full items-center gap-2 rounded-lg py-1.5 pr-2 pl-2 text-left text-[12.5px] text-white/65 transition-colors hover:bg-white/[0.04] hover:text-white/90",
          holdsActive && !open && "bg-white/[0.07] text-white",
        )}
      >
        <ClassesGroupIcon active={holdsActive} />
        <span className="min-w-0 flex-1 truncate">Classes</span>
        {!open && attention && <span className="size-1.5 shrink-0 rounded-full bg-[#facc15] shadow-[0_0_6px_#facc15]" aria-label="needs you" />}
        {!open && unread && <span className="size-1.5 shrink-0 rounded-full bg-[#7c9cff] shadow-[0_0_6px_#7c9cff]" aria-label="unread" />}
        <span className="shrink-0 font-mono text-[10px] text-white/20 tabular-nums">{rows.length || ""}</span>
        <motion.span className="flex shrink-0" initial={false} animate={{ rotate: open ? 90 : 0 }} transition={{ type: "spring", stiffness: 600, damping: 30 }}>
          <ChevronRight className="size-3 text-white/25" />
        </motion.span>
      </button>
      <AnimatePresence initial={false}>
        {open && (
          <motion.div
            initial={{ height: 0, opacity: 0 }}
            animate={{ height: "auto", opacity: 1 }}
            exit={{ height: 0, opacity: 0 }}
            transition={{ duration: 0.2, ease: "easeOut" }}
            className="relative ml-[17px] space-y-0.5 overflow-hidden border-l border-white/[0.07] pl-1.5"
          >
            {rows.map((r) => (
              <TopicRow
                key={r.topic.id}
                row={r}
                icon={(active) => <ClassMonogram text={monogramOf(r.topic.id, classes)} active={active} />}
                extraMenu={(close) => (
                  <MenuItem icon={SlidersHorizontal} label="Class settings" onClick={() => (close(), openClassSettings(r.topic.id))} />
                )}
              />
            ))}
            {adding ? <AddClassForm onDone={() => setAdding(false)} /> : <AddClassButton onClick={() => setAdding(true)} />}
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  );
}

function NewTopicInput({ onDone }: { onDone: () => void }) {
  const router = useRouter();
  const [draft, setDraft] = useState("");
  const done = useRef(false);
  const commit = () => {
    if (done.current) return;
    done.current = true;
    onDone();
    const title = draft.trim();
    if (!title) return;
    createTopic(title)
      .then(() => {
        const here = window.location.pathname;
        if (here !== "/" && here !== "/chat") router.push("/");
      })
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

/** "2m", "3h", "Yesterday"-ish short time for a row. */
function shortTime(iso: string, now: number): string {
  if (!iso || !now) return "";
  const diff = Math.max(0, now - new Date(iso).getTime());
  const m = Math.floor(diff / 60_000);
  if (m < 1) return "now";
  if (m < 60) return `${m}m`;
  const h = Math.floor(m / 60);
  if (h < 24) return `${h}h`;
  const d = Math.floor(h / 24);
  if (d < 7) return `${d}d`;
  return new Date(iso).toLocaleDateString(undefined, { month: "short", day: "numeric" });
}

/** One topic = one chat: click opens it. ⋯ → Clear chat; custom topics also Rename / Delete. `icon` / `extraMenu`
 *  customize subtopic rows (classes: monogram + "Class settings"). */
function TopicRow({
  row: r,
  icon,
  extraMenu,
}: {
  row: Row;
  icon?: (active: boolean) => React.ReactNode;
  extraMenu?: (close: () => void) => React.ReactNode;
}) {
  const router = useRouter();
  const now = useNow();
  const [mode, setMode] = useState<"view" | "rename" | "delete" | "clear">("view");
  const [menu, setMenu] = useState(false);
  const isActive = useStore((s) => (s.activeConversation ? r.ids.includes(s.activeConversation) : s.draftTopic === r.topic.id));
  const custom = r.topic.kind === "custom";
  const pulse = useFolderPulse(r.topic.id);

  const open = () => {
    void openTopic(r.topic.id);
    const here = window.location.pathname;
    if (here !== "/" && here !== "/chat") router.push("/");
  };

  if (mode === "rename")
    return (
      <InlineRename
        initial={r.topic.title}
        label="Topic name"
        onDone={(title) => {
          setMode("view");
          if (title && title !== r.topic.title) renameTopic(r.topic.id, title).catch((err) => notifyError("Couldn't rename the topic", err));
        }}
      />
    );

  if (mode === "delete")
    return (
      <ConfirmRow
        text={`Delete “${r.topic.title}”? This deletes the topic and its chat.`}
        action="Delete"
        onConfirm={() => {
          setMode("view");
          deleteTopic(r.topic.id).catch((err) => notifyError("Couldn't delete the topic", err));
        }}
        onCancel={() => setMode("view")}
      />
    );

  if (mode === "clear")
    return (
      <ConfirmRow
        text={`Clear the ${r.topic.title} chat? ${r.messages ? `All ${r.messages} messages are` : "Its messages are"} deleted; the topic stays.`}
        action="Clear"
        onConfirm={() => {
          setMode("view");
          clearTopicChat(r.topic.id).catch((err) => notifyError("Couldn't clear the chat", err));
        }}
        onCancel={() => setMode("view")}
      />
    );

  return (
    <div
      data-topic-folder={r.topic.id}
      className={cn(
        "group/row relative flex items-center rounded-lg transition-colors",
        isActive ? "bg-white/[0.07] text-white" : "text-white/65 hover:bg-white/[0.04] hover:text-white/90",
      )}
    >
      <AnimatePresence>
        {pulse > 0 && (
          // an exchange just landed here (routing animation): a ring + glow in the topic's color
          <motion.span
            key={pulse}
            aria-hidden
            className="pointer-events-none absolute inset-0 rounded-lg"
            style={{ boxShadow: `inset 0 0 0 1px ${r.topic.color}aa, 0 0 18px -2px ${r.topic.color}88`, background: `${r.topic.color}14` }}
            initial={{ opacity: 0, scale: 0.96 }}
            animate={{ opacity: [0, 1, 0], scale: [0.96, 1.02, 1] }}
            transition={{ duration: 0.9, ease: "easeOut" }}
          />
        )}
      </AnimatePresence>
      <button
        type="button"
        onClick={open}
        aria-current={isActive ? "page" : undefined}
        className="flex min-w-0 flex-1 items-center gap-2 py-1.5 pr-2 pl-2 text-left text-[12.5px] group-focus-within/row:pr-7 group-hover/row:pr-7"
        title={r.topic.title}
      >
        <motion.span
          key={pulse}
          className="flex shrink-0"
          initial={pulse ? { scale: 1.6 } : false}
          animate={{ scale: 1 }}
          transition={{ type: "spring", stiffness: 500, damping: 14 }}
        >
          {icon ? icon(isActive) : <FolderCover topic={r.topic} active={isActive} />}
        </motion.span>
        <span className={cn("min-w-0 flex-1 truncate", r.topic.kind === "general" && !isActive && "text-white/55")}>{r.topic.title}</span>
        {r.attention && <span className="size-1.5 shrink-0 rounded-full bg-[#facc15] shadow-[0_0_6px_#facc15]" aria-label="needs you" title="Needs you" />}
        {r.unread && !isActive && <span className="size-1.5 shrink-0 rounded-full bg-[#7c9cff] shadow-[0_0_6px_#7c9cff]" aria-label="unread" />}
        {r.updated && (
          <span className="shrink-0 font-mono text-[10px] text-white/25 tabular-nums group-focus-within/row:hidden group-hover/row:hidden">
            {shortTime(r.updated, now)}
          </span>
        )}
      </button>
      <Popover open={menu} onOpenChange={setMenu}>
        <PopoverTrigger
          aria-label={`${r.topic.title} options`}
          className="absolute top-1/2 right-1 -translate-y-1/2 rounded p-1 text-white/40 opacity-0 transition-opacity group-focus-within/row:opacity-100 group-hover/row:opacity-100 hover:bg-white/[0.08] hover:text-white/85 focus-visible:opacity-100 data-[popup-open]:opacity-100"
        >
          <MoreHorizontal className="size-3" />
        </PopoverTrigger>
        <PopoverContent side="right" align="start" className="w-44 p-1">
          {extraMenu?.(() => setMenu(false))}
          <MenuItem icon={Eraser} label="Clear chat" danger onClick={() => (setMenu(false), setMode("clear"))} />
          {custom && (
            <>
              <MenuItem icon={Pencil} label="Rename" onClick={() => (setMenu(false), setMode("rename"))} />
              <MenuItem icon={Trash2} label="Delete topic" danger onClick={() => (setMenu(false), setMode("delete"))} />
            </>
          )}
        </PopoverContent>
      </Popover>
    </div>
  );
}

function MenuItem({
  icon: Icon,
  label,
  onClick,
  danger,
}: {
  icon: React.ComponentType<{ className?: string }>;
  label: string;
  onClick: () => void;
  danger?: boolean;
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

function ConfirmRow({ text, action, onConfirm, onCancel }: { text: string; action: string; onConfirm: () => void; onCancel: () => void }) {
  return (
    <div className="rounded-lg border border-[#f87171]/25 bg-[#f87171]/[0.06] px-2 py-1.5 text-[12px]">
      <p className="text-white/70">{text}</p>
      <div className="mt-1 flex justify-end gap-1">
        <button type="button" className="rounded px-1.5 py-0.5 text-white/50 hover:bg-white/5" onClick={onCancel}>
          Cancel
        </button>
        <button type="button" autoFocus className="rounded px-1.5 py-0.5 text-[#fca5a5] hover:bg-[#f87171]/15" onClick={onConfirm}>
          {action}
        </button>
      </div>
    </div>
  );
}
