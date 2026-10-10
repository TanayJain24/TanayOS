"use client";

import { useMemo } from "react";
import { AnimatePresence, motion, useReducedMotion } from "framer-motion";
import { useStore } from "@/lib/store";
import { chatTheme, type ChatTheme } from "@/lib/themes";
import type { TopicInfo } from "@/lib/topics";
import { cn } from "@/lib/utils";
import { useCurrentTopic } from "./topic-picker";
import { FxStyles, ThemeFx } from "./theme-fx";

export function useThemeFor(topic: TopicInfo): ChatTheme {
  const project = useStore((s) => s.projects.find((p) => p.id === topic.id) ?? null);
  return useMemo(() => chatTheme(topic, project), [topic, project]);
}

/** Theme of the open chat's topic. */
export function useChatTheme(): ChatTheme {
  return useThemeFor(useCurrentTopic());
}

/** Fills its (relative) parent behind the content; crossfades when the theme changes. */
export function ThemeBackdrop({ theme, topicId }: { theme: ChatTheme; topicId?: string }) {
  const reduced = useReducedMotion();
  return (
    <div aria-hidden className="pointer-events-none absolute inset-0 -z-10 overflow-hidden bg-[#07080b]">
      <FxStyles />
      <AnimatePresence initial={false}>
        <motion.div
          key={theme.key}
          className="absolute inset-0"
          style={{ background: theme.base }}
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
          exit={{ opacity: 0 }}
          transition={{ duration: reduced ? 0 : 0.45, ease: "easeOut" }}
        >
          {theme.image?.fit === "cover" && (
            <div
              className="absolute -inset-6 bg-cover bg-center"
              style={{
                backgroundImage: `url(${theme.image.src})`,
                filter: `blur(${theme.image.blur ?? 8}px) saturate(1.1)`,
                opacity: theme.image.opacity ?? 1,
              }}
            />
          )}
          {theme.image?.fit === "watermark" && (
            // the source is small: show it at a fixed size, never stretched to cover
            // eslint-disable-next-line @next/next/no-img-element
            <img
              src={theme.image.src}
              alt=""
              className="absolute top-1/2 left-1/2 max-w-[60%] -translate-x-1/2 -translate-y-[58%] select-none"
              style={{
                width: theme.image.size ?? 280,
                opacity: theme.image.opacity ?? 0.08,
                ...(theme.image.invert ? { filter: "invert(1) hue-rotate(180deg)", mixBlendMode: "screen" as const } : {}),
              }}
              draggable={false}
            />
          )}
          <div className="absolute inset-0" style={{ background: theme.overlay }} />
          <ThemeFx theme={theme} topicId={topicId ?? theme.key.split(":")[0]} />
        </motion.div>
      </AnimatePresence>
    </div>
  );
}

/** Tiny badge for a topic folder: a thumbnail of its themed background, else its colored dot. */
export function ThemeBadge({ topic, className }: { topic: TopicInfo; className?: string }) {
  const theme = useThemeFor(topic);
  if (!theme.image)
    return (
      <span
        className={cn("size-2 shrink-0 rounded-full", className)}
        style={{ background: topic.color, boxShadow: `0 0 6px ${topic.color}66` }}
      />
    );
  return (
    <span
      className={cn("size-3.5 shrink-0 rounded-[4px] bg-cover bg-center ring-1 ring-white/15", className)}
      style={{ backgroundImage: `url(${theme.image.src})`, backgroundColor: theme.base }}
    />
  );
}
