"use client";

import { Fragment, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { AnimatePresence, motion } from "framer-motion";
import { ArrowDown, CornerDownRight, Loader2 } from "lucide-react";
import { keepMove, loadOlderMessages, undoMove } from "@/lib/actions";
import { useStore } from "@/lib/store";
import { topicInfo } from "@/lib/topics";
import type { ChatMessage } from "@/lib/types";
import { MessageItem } from "./message-item";
import { FolderCover } from "./folder-cover";
import { cn } from "@/lib/utils";

/** "Moved to Racing AI · Undo · Keep here" — sits at the top of an exchange that was filed into this chat. */
function MoveChip({ replyId }: { replyId: string }) {
  const chip = useStore((s) => s.moveChips[replyId]);
  const projects = useStore((s) => s.projects);
  const topics = useStore((s) => s.topics);
  if (!chip) return null;
  const topic = topicInfo(chip.topic, projects, topics);
  return (
    <motion.div initial={{ opacity: 0, y: -4 }} animate={{ opacity: 1, y: 0 }} className="flex justify-center">
      <div className="inline-flex items-center gap-1.5 rounded-full border border-white/[0.1] bg-black/45 py-1 pr-1 pl-2.5 text-[11.5px] text-white/70 backdrop-blur-md">
        <CornerDownRight className="size-3 text-white/40" />
        <span className="flex items-center gap-1.5">
          Moved to <FolderCover topic={topic} className="size-3" /> <span className="text-white/90">{topic.title}</span>
        </span>
        <span className="text-white/20">·</span>
        <button type="button" onClick={() => void undoMove(replyId)} className="rounded-full px-1.5 py-0.5 text-white/80 hover:bg-white/10 hover:text-white">
          Undo
        </button>
        <span className="text-white/20">·</span>
        <button type="button" onClick={() => keepMove(replyId)} className="rounded-full px-1.5 py-0.5 text-white/50 hover:bg-white/10 hover:text-white/85">
          Keep here
        </button>
      </div>
    </motion.div>
  );
}

export function precedingPrompt(chat: ChatMessage[], index: number) {
  for (let i = index - 1; i >= 0; i--) if (chat[i].role === "user") return chat[i].content;
  return "";
}

export function Thinking() {
  return (
    <div className="flex items-center gap-3 pl-0.5">
      <div className="flex gap-1">
        {[0, 1, 2].map((i) => (
          <span key={i} className="size-1.5 animate-pulse rounded-full bg-white/40" style={{ animationDelay: `${i * 150}ms` }} />
        ))}
      </div>
      <span className="font-mono text-[11px] text-white/35">routing…</span>
    </div>
  );
}

/** Local calendar day key of an ISO timestamp. */
const dayKey = (iso: string) => {
  const d = new Date(iso);
  return `${d.getFullYear()}-${d.getMonth()}-${d.getDate()}`;
};

/** "Today", "Yesterday", "Mon Oct 6" (with the year when it isn't this year). */
export function dayLabel(iso: string, now = Date.now()): string {
  const d = new Date(iso);
  const today = new Date(now);
  const yesterday = new Date(now - 86_400_000);
  if (dayKey(iso) === dayKey(today.toISOString())) return "Today";
  if (dayKey(iso) === dayKey(yesterday.toISOString())) return "Yesterday";
  const opts: Intl.DateTimeFormatOptions = { weekday: "short", month: "short", day: "numeric" };
  if (d.getFullYear() !== today.getFullYear()) opts.year = "numeric";
  return d.toLocaleDateString(undefined, opts).replace(/,/g, "");
}

function DateSeparator({ iso }: { iso: string }) {
  return (
    <div className="flex items-center gap-3 py-1" role="separator" aria-label={dayLabel(iso)}>
      <span className="h-px flex-1 bg-white/[0.07]" />
      <span className="rounded-full border border-white/[0.07] bg-black/35 px-2.5 py-0.5 font-mono text-[10.5px] tracking-wide text-white/45 backdrop-blur-md">
        {dayLabel(iso)}
      </span>
      <span className="h-px flex-1 bg-white/[0.07]" />
    </div>
  );
}

/** Start loading the previous page this close (px) to the top. */
const LOAD_AT = 600;
/** Show "Jump to latest" when this far (px) from the bottom. */
const JUMP_AT = 500;

export function MessageList({
  limit,
  compact,
  className,
  innerClassName,
}: {
  limit?: number;
  compact?: boolean;
  className?: string;
  /** Centered column inside the (full-width) scroll area. */
  innerClassName?: string;
}) {
  const chat = useStore((s) => s.chat);
  const pending = useStore((s) => s.chatPending);
  const chips = useStore((s) => s.moveChips);
  const active = useStore((s) => s.activeConversation);
  const hasMore = useStore((s) => s.chatHasMore);
  const loadingOlder = useStore((s) => s.chatLoadingOlder);
  const scrollRef = useRef<HTMLDivElement>(null);
  const [away, setAway] = useState(false);
  const [unseen, setUnseen] = useState(0);
  const start = limit ? Math.max(0, chat.length - limit) : 0;
  const visible = chat.slice(start);
  // message index → reply whose move chip goes right above it (the exchange's user message, else the reply)
  const chipAt = useMemo(() => {
    const out = new Map<number, string>();
    chat.forEach((m, i) => {
      if (!chips[m.id] || chips[m.id].to !== m.conversation_id) return;
      out.set(i > 0 && chat[i - 1].role === "user" ? i - 1 : i, m.id);
    });
    return out;
  }, [chat, chips]);

  // scroll bookkeeping across renders
  const anchor = useRef<{ height: number; top: number } | null>(null);
  const prev = useRef<{ conv: string | null; first?: string; last?: string; len: number }>({ conv: null, len: 0 });
  const lastId = chat[chat.length - 1]?.id;
  const firstId = chat[0]?.id;

  const toBottom = (smooth: boolean) => {
    const el = scrollRef.current;
    if (!el) return;
    // from far up a long history: skip most of the way, then glide the last screen
    if (smooth && el.scrollHeight - el.scrollTop - el.clientHeight > el.clientHeight * 2) el.scrollTop = el.scrollHeight - el.clientHeight * 2;
    el.scrollTo({ top: el.scrollHeight, behavior: smooth ? "smooth" : "auto" });
  };

  const maybeLoadOlder = () => {
    const el = scrollRef.current;
    const st = useStore.getState();
    if (!el || limit || !st.chatHasMore || st.chatLoadingOlder) return;
    if (el.scrollTop > LOAD_AT) return;
    anchor.current = { height: el.scrollHeight, top: el.scrollTop };
    void loadOlderMessages().then((n) => {
      if (!n) anchor.current = null;
    });
  };

  useLayoutEffect(() => {
    const el = scrollRef.current;
    const p = prev.current;
    prev.current = { conv: active, first: firstId, last: lastId, len: chat.length };
    if (!el) return;
    if (p.conv !== active || (!p.len && chat.length)) {
      // opened a topic (or its first page arrived): start at the newest message
      anchor.current = null;
      el.scrollTop = el.scrollHeight;
      setAway(false);
      setUnseen(0);
      requestAnimationFrame(maybeLoadOlder); // a short first page: keep filling
      return;
    }
    if (firstId !== p.first && lastId === p.last && anchor.current) {
      // older page prepended: keep what the user was looking at exactly where it was
      el.scrollTop = anchor.current.top + (el.scrollHeight - anchor.current.height);
      anchor.current = null;
      requestAnimationFrame(maybeLoadOlder);
      return;
    }
    if (lastId !== p.last) {
      const fromBottom = el.scrollHeight - el.scrollTop - el.clientHeight;
      const mine = chat[chat.length - 1]?.role === "user";
      if (mine || fromBottom < JUMP_AT + 200) toBottom(true);
      else setUnseen((n) => n + 1);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [active, firstId, lastId, chat.length]);

  useEffect(() => {
    if (pending && !away) toBottom(true);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [pending]);

  /** "Load earlier messages" click (when scrolling can't trigger it, e.g. keyboard users). */
  const loadNow = () => {
    const el = scrollRef.current;
    if (el) anchor.current = { height: el.scrollHeight, top: el.scrollTop };
    void loadOlderMessages().then((n) => {
      if (!n) anchor.current = null;
    });
  };

  const onScroll = () => {
    const el = scrollRef.current;
    if (!el) return;
    const far = el.scrollHeight - el.scrollTop - el.clientHeight > JUMP_AT;
    setAway(far);
    if (!far) setUnseen(0);
    maybeLoadOlder();
  };

  return (
    <div className={cn("relative flex min-h-0 flex-col", className)}>
      <div ref={scrollRef} onScroll={onScroll} className="min-h-0 flex-1 overflow-y-auto [overflow-anchor:none]">
        <div className={cn("space-y-4", innerClassName)}>
          {!limit && (hasMore || loadingOlder) && (
            <div className="flex h-6 items-center justify-center font-mono text-[10.5px] text-white/35" aria-live="polite">
              {loadingOlder ? (
                <span className="flex items-center gap-1.5">
                  <Loader2 className="size-3 animate-spin" /> Loading earlier messages…
                </span>
              ) : (
                <button type="button" onClick={loadNow} className="rounded-full px-2 py-0.5 hover:bg-white/[0.06] hover:text-white/70">
                  Load earlier messages
                </button>
              )}
            </div>
          )}
          {!limit && !hasMore && chat.length > 0 && (
            <p className="flex h-6 items-center justify-center font-mono text-[10.5px] text-white/25">Beginning of this chat</p>
          )}
          {visible.map((m, i) => (
            <Fragment key={m.id}>
              {!compact && (i === 0 ? true : dayKey(visible[i - 1].created_at) !== dayKey(m.created_at)) && <DateSeparator iso={m.created_at} />}
              {chipAt.has(start + i) && <MoveChip replyId={chipAt.get(start + i)!} />}
              <MessageItem message={m} prompt={precedingPrompt(chat, start + i)} compact={compact} />
            </Fragment>
          ))}
          {pending && <Thinking />}
        </div>
      </div>
      <AnimatePresence>
        {away && (
          <motion.button
            type="button"
            onClick={() => {
              toBottom(true);
              setUnseen(0);
            }}
            initial={{ opacity: 0, y: 8, x: "-50%" }}
            animate={{ opacity: 1, y: 0, x: "-50%" }}
            exit={{ opacity: 0, y: 8, x: "-50%" }}
            transition={{ duration: 0.15 }}
            className="absolute bottom-3 left-1/2 z-10 flex items-center gap-1.5 rounded-full border border-white/[0.12] bg-black/60 py-1.5 pr-3 pl-2.5 text-[12px] text-white/80 shadow-lg backdrop-blur-md hover:border-white/25 hover:text-white"
          >
            <ArrowDown className="size-3.5" />
            Jump to latest
            {unseen > 0 && (
              <span className="rounded-full px-1.5 font-mono text-[10px] text-black" style={{ background: "var(--chat-accent, #7c9cff)" }}>
                {unseen}
              </span>
            )}
          </motion.button>
        )}
      </AnimatePresence>
    </div>
  );
}
