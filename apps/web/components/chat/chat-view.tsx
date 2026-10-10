"use client";

import { GmailInboxPanel } from "@/components/integrations/gmail";
import type { CSSProperties } from "react";
import { useEffect, useRef, useState } from "react";
import { ChevronDown } from "lucide-react";
import { openTopic, sendChat } from "@/lib/actions";
import { useStore } from "@/lib/store";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { ChatComposer } from "./chat-composer";
import { play } from "@/lib/sound";
import { ThemeBackdrop, useChatTheme } from "./chat-theme";
import { FolderCover } from "./folder-cover";
import { RouteFlightLayer } from "./route-flight";
import { MessageList } from "./message-list";
import { TopicPicker, useCurrentTopic } from "./topic-picker";

const SUGGESTIONS = ["/status", "What's running on Pantheon?", "/usage", "Fix the lesson card overflow on mobile in pantheon"];
const COLUMN = "mx-auto w-full max-w-[760px] px-4 sm:px-6";

/** The open topic (each topic is one long chat) — follow-ups default to its project. Click to switch topics. */
function TopicPill() {
  const topic = useCurrentTopic();
  const count = useStore((s) => s.conversations.find((c) => c.id === s.activeConversation)?.message_count ?? 0);
  const [open, setOpen] = useState(false);
  return (
    <div className="flex min-w-0 items-center gap-2">
      <Popover open={open} onOpenChange={setOpen}>
        <PopoverTrigger
          aria-label={`Topic: ${topic.title}. Switch topic`}
          className="flex shrink-0 items-center gap-1.5 rounded-full border border-white/[0.1] bg-black/35 py-1 pr-2 pl-1.5 text-[12px] text-white/85 backdrop-blur-md transition-colors hover:border-white/20 hover:bg-black/50"
        >
          <FolderCover topic={topic} active />
          <span className="max-w-[12rem] truncate">{topic.title}</span>
          <ChevronDown className="size-3 text-white/40" />
        </PopoverTrigger>
        <PopoverContent align="start" className="w-64 p-1.5">
          <p className="px-2 pt-1 pb-2 text-[11.5px] leading-snug text-white/55">
            {topic.kind === "project" ? (
              <>
                Follow-ups go to <span className="text-white/85">{topic.title}</span> unless you @mention another project.
              </>
            ) : (
              <>No default project here — @mention one to target it.</>
            )}
          </p>
          <div className="px-2 pb-1 font-mono text-[10px] tracking-widest text-white/35 uppercase">Switch topic</div>
          <TopicPicker
            current={topic.id}
            onPick={(id) => {
              setOpen(false);
              if (id !== topic.id) void openTopic(id);
            }}
          />
        </PopoverContent>
      </Popover>
      {count > 0 && <span className="min-w-0 truncate font-mono text-[11px] text-white/30">{count} messages</span>}
    </div>
  );
}

/** Chat-first home (projects live in the right rail): the conversation in a centered column, composer pinned at the bottom. */
export function ChatView() {
  const empty = useStore((s) => s.chat.length === 0 && !s.chatPending);
  const pending = useStore((s) => s.chatPending);
  const theme = useChatTheme();
  const topic = useCurrentTopic();
  const active = useStore((s) => s.activeConversation);
  // Pantheon: a soft marble chime when you enter one of its chats (not on first load; sounds are opt-in)
  const entered = useRef<string | null | undefined>(undefined);
  useEffect(() => {
    const key = active ?? `draft:${topic.id}`;
    if (entered.current !== undefined && entered.current !== key && theme.fx === "pantheon") play("marble");
    entered.current = key;
  }, [active, topic.id, theme.fx]);
  return (
    <div
      data-chat-root
      className="group/chat relative isolate flex h-[calc(100dvh-3.5rem)] min-h-[420px] flex-col"
      data-themed={theme.rich ? "" : undefined}
      style={{ "--chat-accent": theme.accent } as CSSProperties}
    >
      <ThemeBackdrop theme={theme} topicId={topic.id} />
      <RouteFlightLayer />
      <div className={`${COLUMN} shrink-0 pt-3`}>
        <TopicPill />
      </div>
      {empty ? (
        <div className={`${COLUMN} flex flex-1 flex-col items-center justify-center gap-4 text-center`}>
          <p className="text-xl font-medium tracking-tight text-white/85">
            {topic.kind === "general" ? "What are we working on?" : `Start the ${topic.title} chat`}
          </p>
          <div className="flex flex-wrap justify-center gap-2">
            {SUGGESTIONS.map((s) => (
              <button
                key={s}
                type="button"
                disabled={pending}
                onClick={() => void sendChat(s)}
                className="rounded-full border border-white/[0.08] px-3 py-1 font-mono text-[11px] text-white/45 transition-colors group-data-[themed]/chat:bg-black/35 group-data-[themed]/chat:backdrop-blur-md hover:border-white/15 hover:text-white/80"
              >
                {s}
              </button>
            ))}
          </div>
        </div>
      ) : (
        <MessageList className="min-h-0 flex-1" innerClassName={`${COLUMN} py-6`} />
      )}
      {topic.id === "topic-inbox" && (
        <div className={`${COLUMN} shrink-0 pt-2`}>
          <GmailInboxPanel compact showFyi={false} />
        </div>
      )}
      <div className={`${COLUMN} shrink-0 pt-2 pb-4`} data-chat-composer>
        <ChatComposer hero autoFocus />
        <p className="mt-2 hidden text-center font-mono text-[10px] text-white/30 sm:block">
          enter to send · shift+enter newline · paste or drop images · / for commands
        </p>
      </div>
    </div>
  );
}
