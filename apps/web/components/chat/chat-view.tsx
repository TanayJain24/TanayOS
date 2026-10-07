"use client";

import { sendChat } from "@/lib/actions";
import { useStore } from "@/lib/store";
import { ProjectStrip } from "@/components/home/project-strip";
import { ChatComposer } from "./chat-composer";
import { MessageList } from "./message-list";

const SUGGESTIONS = ["/status", "What's running on Pantheon?", "/usage", "Fix the lesson card overflow on mobile in pantheon"];
const COLUMN = "mx-auto w-full max-w-[760px] px-4 sm:px-6";

/** Chat-first home: project strip on top, the conversation in a centered column, composer pinned at the bottom. */
export function ChatView() {
  const empty = useStore((s) => s.chat.length === 0 && !s.chatPending);
  const pending = useStore((s) => s.chatPending);
  return (
    <div className="flex h-[calc(100dvh-3.5rem)] min-h-[420px] flex-col">
      <ProjectStrip />
      {empty ? (
        <div className={`${COLUMN} flex flex-1 flex-col items-center justify-center gap-4 text-center`}>
          <p className="text-xl font-medium tracking-tight text-white/80">What are we working on?</p>
          <div className="flex flex-wrap justify-center gap-2">
            {SUGGESTIONS.map((s) => (
              <button
                key={s}
                type="button"
                disabled={pending}
                onClick={() => void sendChat(s)}
                className="rounded-full border border-white/[0.08] px-3 py-1 font-mono text-[11px] text-white/40 transition-colors hover:border-white/15 hover:text-white/75"
              >
                {s}
              </button>
            ))}
          </div>
        </div>
      ) : (
        <MessageList className="min-h-0 flex-1" innerClassName={`${COLUMN} py-6`} />
      )}
      <div className={`${COLUMN} shrink-0 pt-2 pb-4`}>
        <ChatComposer hero autoFocus />
        <p className="mt-2 hidden text-center font-mono text-[10px] text-white/25 sm:block">
          enter to send · shift+enter newline · paste or drop images · / for commands
        </p>
      </div>
    </div>
  );
}
