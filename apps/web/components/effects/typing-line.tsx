"use client";

// The current step typed out char-by-char in monospace with a blinking cursor. A new step re-types;
// "off" / reduced motion / a hidden tab show the full text at once.

import { useEffect, useState } from "react";
import { useEffects } from "@/lib/effects";
import { cn } from "@/lib/utils";
import { EffectsStyles, usePageVisible } from "./effects-css";

export function TypingLine({
  text,
  color,
  className,
  speed = 26,
  caret = true,
}: {
  text: string;
  color?: string;
  className?: string;
  /** ms per character */
  speed?: number;
  caret?: boolean;
}) {
  const fx = useEffects();
  const visible = usePageVisible();
  const animate = fx.on && !fx.reduced && visible;
  const [shown, setShown] = useState({ text, n: animate ? 0 : text.length });
  if (shown.text !== text) setShown({ text, n: animate ? 0 : text.length });

  const n = animate ? shown.n : text.length;
  useEffect(() => {
    if (!animate || n >= text.length) return;
    // type a little faster for long lines so every step finishes in ~1s
    const step = Math.max(1, Math.ceil(text.length / 40));
    const t = setTimeout(() => setShown((s) => (s.text === text ? { text, n: Math.min(text.length, s.n + step) } : s)), speed);
    return () => clearTimeout(t);
  }, [animate, n, text, speed]);

  return (
    <span className={cn("flex min-w-0 items-center font-mono", className)} title={text}>
      <span className="min-w-0 truncate">{text.slice(0, n)}</span>
      {caret && fx.on && (
        <>
          <EffectsStyles />
          <span
            aria-hidden
            className={cn("ml-px inline-block h-[1.05em] w-[0.5em] shrink-0 rounded-[1px]", !fx.reduced && "tos-caret", !visible && "tos-paused")}
            style={{ background: color ?? "currentColor", opacity: 0.8 }}
          />
        </>
      )}
    </span>
  );
}
