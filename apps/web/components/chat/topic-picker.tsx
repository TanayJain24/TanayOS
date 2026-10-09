"use client";

import { useMemo } from "react";
import { Check } from "lucide-react";
import { useStore } from "@/lib/store";
import { allTopics, topicInfo, topicOf, type TopicInfo } from "@/lib/topics";
import { cn } from "@/lib/utils";

export function TopicDot({ color, className }: { color: string; className?: string }) {
  return <span className={cn("size-2 shrink-0 rounded-full", className)} style={{ background: color, boxShadow: `0 0 6px ${color}66` }} />;
}

export function useTopics(): TopicInfo[] {
  const projects = useStore((s) => s.projects);
  const topics = useStore((s) => s.topics);
  return useMemo(() => allTopics(projects, topics), [projects, topics]);
}

/** Topic of the open chat, or of the "New chat" about to be created. */
export function useCurrentTopic(): TopicInfo {
  const projects = useStore((s) => s.projects);
  const topics = useStore((s) => s.topics);
  const id = useStore((s) => {
    if (!s.activeConversation) return s.draftTopic;
    return topicOf(
      s.conversations.find((c) => c.id === s.activeConversation),
      s.projects,
      s.topics,
    );
  });
  return useMemo(() => topicInfo(id, projects, topics), [id, projects, topics]);
}

/** A list of every topic (projects, General, custom) to move a chat into. */
export function TopicPicker({ current, onPick, className }: { current: string; onPick: (id: string) => void; className?: string }) {
  const all = useTopics();
  return (
    <div className={cn("max-h-72 overflow-y-auto", className)} role="listbox" aria-label="Topics">
      {all.map((t) => (
        <button
          key={t.id}
          type="button"
          role="option"
          aria-selected={t.id === current}
          onClick={() => onPick(t.id)}
          className="flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left text-[12.5px] text-white/75 transition-colors hover:bg-white/[0.06] hover:text-white"
        >
          <TopicDot color={t.color} />
          <span className="min-w-0 flex-1 truncate">{t.title}</span>
          {t.id === current && <Check className="size-3.5 text-white/50" />}
        </button>
      ))}
    </div>
  );
}
