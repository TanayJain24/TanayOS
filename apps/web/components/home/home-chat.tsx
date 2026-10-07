"use client";

import { useState } from "react";
import Link from "next/link";
import { ChevronDown, Maximize2 } from "lucide-react";
import { useStore } from "@/lib/store";
import { cn } from "@/lib/utils";
import { ChatComposer } from "@/components/chat/chat-composer";
import { MessageItem } from "@/components/chat/message-item";
import { Thinking } from "@/components/chat/message-list";

/** Last exchange as a compact, collapsible strip above the input. Never overlaps the orbit. */
function LastExchange() {
  const chat = useStore((s) => s.chat);
  const pending = useStore((s) => s.chatPending);
  // Collapsing is remembered per message, so a new reply re-opens the strip automatically.
  const [collapsedFor, setCollapsedFor] = useState<string | null>(null);

  let userIdx = -1;
  for (let i = chat.length - 1; i >= 0; i--) {
    if (chat[i].role === "user") {
      userIdx = i;
      break;
    }
  }
  const user = userIdx >= 0 ? chat[userIdx] : null;
  const reply = chat.slice(userIdx + 1).find((m) => m.role !== "user") ?? (userIdx < 0 ? chat[chat.length - 1] : undefined);
  if (!user && !reply && !pending) return null;

  const key = reply?.id ?? user?.id ?? "pending";
  const collapsed = collapsedFor === key && !pending;

  return (
    <div className="mb-2 rounded-xl border border-white/[0.07] bg-[#0b0d12]/80 backdrop-blur">
      <div className="flex items-center gap-2 px-3 py-1.5">
        <button
          type="button"
          onClick={() => setCollapsedFor(collapsed ? null : key)}
          className="flex min-w-0 flex-1 items-center gap-2 text-left"
          aria-expanded={!collapsed}
        >
          <ChevronDown className={cn("size-3.5 shrink-0 text-white/35 transition-transform", collapsed && "-rotate-90")} />
          <span className="truncate font-mono text-[11px] text-white/45">
            <span className="text-[#7c9cff]">›</span> {user?.content || "last reply"}
          </span>
        </button>
        <Link href="/chat" className="flex shrink-0 items-center gap-1 font-mono text-[10px] text-white/30 transition-colors hover:text-white/70">
          <Maximize2 className="size-3" /> full chat
        </Link>
      </div>
      {!collapsed && (
        <div className="max-h-[min(22vh,220px)] overflow-y-auto border-t border-white/[0.05] px-3 py-2.5">
          {reply ? <MessageItem message={reply} prompt={user?.content} compact /> : pending ? <Thinking /> : null}
        </div>
      )}
    </div>
  );
}

export function HomeChat() {
  return (
    <div>
      <LastExchange />
      <ChatComposer hero />
    </div>
  );
}
