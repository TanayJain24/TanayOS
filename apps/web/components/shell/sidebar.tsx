"use client";

// Left sidebar: the nav (same pill look the bottom bar had), "+ New chat" and the
// conversation history. Collapsible to icons on desktop; a slide-over on narrow screens.

import { Suspense, useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { AnimatePresence, motion } from "framer-motion";
import {
  Activity,
  Bot,
  Check,
  Cpu,
  FolderOpen,
  House,
  ListChecks,
  Orbit,
  PanelLeftClose,
  PanelLeftOpen,
  Pencil,
  Plus,
  Settings,
  Trash2,
  X,
} from "lucide-react";
import { deleteConversation, newChat, openConversation, renameConversation } from "@/lib/actions";
import { notifyError } from "@/lib/notify";
import { useStore } from "@/lib/store";
import type { Conversation } from "@/lib/types";
import { useNow } from "@/lib/use-now";
import { cn } from "@/lib/utils";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { Logo } from "./logo";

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

export function Sidebar() {
  const collapsed = useStore((s) => s.sidebarCollapsed);
  const open = useStore((s) => s.sidebarOpen);
  const set = useStore((s) => s.set);

  // per-viewer convenience: remember collapsed/expanded
  useEffect(() => {
    try {
      if (localStorage.getItem(COLLAPSED_KEY) === "1") set({ sidebarCollapsed: true });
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

      {!collapsed && <History />}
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

/* ------------------------------ history ------------------------------ */

const GROUPS = ["Today", "Yesterday", "Previous 7 days", "Older"] as const;

function groupOf(iso: string, now: Date): (typeof GROUPS)[number] {
  const start = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
  const t = new Date(iso).getTime();
  if (t >= start) return "Today";
  if (t >= start - 86_400_000) return "Yesterday";
  if (t >= start - 7 * 86_400_000) return "Previous 7 days";
  return "Older";
}

function History() {
  const conversations = useStore((s) => s.conversations);
  // shared clock (0 during prerender), bucketed to the minute so grouping isn't recomputed every second
  const minute = Math.floor(useNow() / 60_000);
  const grouped = useMemo(() => {
    const now = new Date(minute * 60_000);
    const out = new Map<string, Conversation[]>();
    for (const c of conversations) {
      const g = groupOf(c.updated_at, now);
      out.set(g, [...(out.get(g) ?? []), c]);
    }
    return GROUPS.filter((g) => out.has(g)).map((g) => [g, out.get(g)!] as const);
  }, [conversations, minute]);

  return (
    <div className="-mx-1 min-h-0 flex-1 overflow-y-auto px-1">
      {!conversations.length && <p className="px-2 pt-2 text-[11px] text-white/30">No conversations yet.</p>}
      {grouped.map(([label, list]) => (
        <div key={label} className="mb-3">
          <div className="px-2 pb-1 font-mono text-[10px] tracking-widest text-white/30 uppercase">{label}</div>
          {list.map((c) => (
            <HistoryRow key={c.id} conversation={c} />
          ))}
        </div>
      ))}
    </div>
  );
}

function HistoryRow({ conversation: c }: { conversation: Conversation }) {
  const router = useRouter();
  const active = useStore((s) => s.activeConversation === c.id);
  const unread = useStore((s) => !!s.unread[c.id]);
  const [mode, setMode] = useState<"view" | "rename" | "delete">("view");
  const [draft, setDraft] = useState(c.title);
  const inputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (mode === "rename") inputRef.current?.select();
  }, [mode]);

  const open = () => {
    void openConversation(c.id);
    const here = window.location.pathname;
    if (here !== "/" && here !== "/chat") router.push("/");
  };
  const commitRename = () => {
    setMode("view");
    if (draft.trim() && draft.trim() !== c.title) renameConversation(c.id, draft).catch((err) => notifyError("Couldn't rename", err));
  };

  if (mode === "rename")
    return (
      <div className="flex items-center gap-1 rounded-lg bg-white/[0.06] px-2 py-1">
        <input
          ref={inputRef}
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          onBlur={commitRename}
          onKeyDown={(e) => {
            if (e.key === "Enter") commitRename();
            if (e.key === "Escape") {
              setDraft(c.title);
              setMode("view");
            }
          }}
          className="min-w-0 flex-1 bg-transparent text-[12.5px] text-white outline-none"
          aria-label="Conversation title"
        />
        <Check className="size-3.5 text-white/40" />
      </div>
    );

  if (mode === "delete")
    return (
      <div className="flex items-center gap-1.5 rounded-lg border border-[#f87171]/25 bg-[#f87171]/[0.06] px-2 py-1.5 text-[12px]">
        <span className="min-w-0 flex-1 truncate text-white/70">Delete “{c.title}”?</span>
        <button
          type="button"
          className="rounded px-1.5 py-0.5 text-[#fca5a5] hover:bg-[#f87171]/15"
          onClick={() => {
            setMode("view");
            deleteConversation(c.id).catch((err) => notifyError("Couldn't delete", err));
          }}
        >
          Delete
        </button>
        <button type="button" className="rounded px-1.5 py-0.5 text-white/50 hover:bg-white/5" onClick={() => setMode("view")}>
          Cancel
        </button>
      </div>
    );

  return (
    <div
      className={cn(
        "group relative flex items-center rounded-lg transition-colors",
        active ? "bg-white/[0.07] text-white" : "text-white/60 hover:bg-white/[0.04] hover:text-white/90",
      )}
    >
      <button type="button" onClick={open} className="flex min-w-0 flex-1 items-center gap-2 py-1.5 pr-1 pl-2 text-left text-[12.5px]" title={c.title}>
        <span className="min-w-0 flex-1 truncate">{c.title}</span>
        {unread && !active && <span className="size-1.5 shrink-0 rounded-full bg-[#7c9cff] shadow-[0_0_6px_#7c9cff]" aria-label="unread" />}
      </button>
      <div className="flex shrink-0 items-center pr-1 opacity-0 transition-opacity group-focus-within:opacity-100 group-hover:opacity-100">
        <button
          type="button"
          aria-label="Rename"
          title="Rename"
          onClick={() => {
            setDraft(c.title);
            setMode("rename");
          }}
          className="rounded p-1 text-white/40 hover:bg-white/[0.08] hover:text-white/85"
        >
          <Pencil className="size-3" />
        </button>
        <button
          type="button"
          aria-label="Delete"
          title="Delete"
          onClick={() => setMode("delete")}
          className="rounded p-1 text-white/40 hover:bg-[#f87171]/10 hover:text-[#fca5a5]"
        >
          <Trash2 className="size-3" />
        </button>
      </div>
    </div>
  );
}
