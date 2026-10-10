"use client";

import { Fragment, useEffect, useMemo, useRef } from "react";
import { motion } from "framer-motion";
import { CornerDownRight } from "lucide-react";
import { keepMove, undoMove } from "@/lib/actions";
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
  const scrollRef = useRef<HTMLDivElement>(null);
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

  useEffect(() => {
    const el = scrollRef.current;
    if (el) el.scrollTo({ top: el.scrollHeight, behavior: "smooth" });
  }, [chat.length, pending]);

  return (
    <div ref={scrollRef} className={cn("overflow-y-auto", className)}>
      <div className={cn("space-y-4", innerClassName)}>
        {visible.map((m, i) => (
          <Fragment key={m.id}>
            {chipAt.has(start + i) && <MoveChip replyId={chipAt.get(start + i)!} />}
            <MessageItem message={m} prompt={precedingPrompt(chat, start + i)} compact={compact} />
          </Fragment>
        ))}
        {pending && <Thinking />}
      </div>
    </div>
  );
}
