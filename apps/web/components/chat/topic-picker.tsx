"use client";

import { useMemo } from "react";
import { Archive, Check } from "lucide-react";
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
  const live = all.filter((t) => !t.archived);
  const archived = all.filter((t) => t.archived);
  const row = (t: TopicInfo) => (
    <button
      key={t.id}
      type="button"
      role="option"
      aria-selected={t.id === current}
      onClick={() => onPick(t.id)}
      className={cn(
        "flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left text-[12.5px] transition-colors hover:bg-white/[0.06] hover:text-white",
        t.archived ? "text-white/45" : "text-white/75",
      )}
    >
      <TopicDot color={t.color} className={t.archived ? "opacity-50" : undefined} />
      <span className="min-w-0 flex-1 truncate">{t.title}</span>
      {t.id === current && <Check className="size-3.5 text-white/50" />}
    </button>
  );
  return (
    <div className={cn("max-h-72 overflow-y-auto", className)} role="listbox" aria-label="Topics">
      {live.map(row)}
      {archived.length > 0 && (
        <>
          <div className="mt-1 flex items-center gap-1.5 border-t border-white/[0.06] px-2 pt-2 pb-1 font-mono text-[10px] tracking-widest text-white/30 uppercase">
            <Archive className="size-3" /> Archived
          </div>
          {archived.map(row)}
        </>
      )}
    </div>
  );
}
