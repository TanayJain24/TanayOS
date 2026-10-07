"use client";

import { useStore } from "@/lib/store";
import { ChatComposer } from "./chat-composer";
import { MessageList } from "./message-list";

const SUGGESTIONS = ["/status", "What's running on Pantheon?", "/usage", "Fix the lesson card overflow on mobile in pantheon"];

export function ChatView() {
  const empty = useStore((s) => s.chat.length === 0 && !s.chatPending);
  return (
    <div className="mx-auto flex h-[calc(100dvh-3.5rem-5rem)] w-full max-w-3xl flex-col px-5">
      <div className="flex items-center justify-between pt-6 pb-3">
        <div className="label">conversation · default</div>
      </div>
      {empty ? (
        <div className="flex flex-1 flex-col items-center justify-center gap-4 text-center">
          <p className="text-lg text-white/70">What are we working on?</p>
          <div className="flex flex-wrap justify-center gap-2">
            {SUGGESTIONS.map((s) => (
              <span key={s} className="rounded-full border border-white/[0.08] px-3 py-1 font-mono text-[11px] text-white/40">
                {s}
              </span>
            ))}
          </div>
        </div>
      ) : (
        <MessageList className="flex-1 py-4 pr-1" />
      )}
      <div className="pt-3 pb-4">
        <ChatComposer autoFocus />
        <p className="mt-2 text-center font-mono text-[10px] text-white/25">
          enter to send · shift+enter newline · paste or drop images · slash commands run deterministically
        </p>
      </div>
    </div>
  );
}
