"use client";

import { useEffect, useRef } from "react";
import { useStore } from "@/lib/store";
import type { ChatMessage } from "@/lib/types";
import { MessageItem } from "./message-item";
import { cn } from "@/lib/utils";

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
  const scrollRef = useRef<HTMLDivElement>(null);
  const start = limit ? Math.max(0, chat.length - limit) : 0;
  const visible = chat.slice(start);

  useEffect(() => {
    const el = scrollRef.current;
    if (el) el.scrollTo({ top: el.scrollHeight, behavior: "smooth" });
  }, [chat.length, pending]);

  return (
    <div ref={scrollRef} className={cn("overflow-y-auto", className)}>
      <div className={cn("space-y-4", innerClassName)}>
        {visible.map((m, i) => (
          <MessageItem key={m.id} message={m} prompt={precedingPrompt(chat, start + i)} compact={compact} />
        ))}
        {pending && <Thinking />}
      </div>
    </div>
  );
}
