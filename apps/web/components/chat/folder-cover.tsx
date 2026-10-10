"use client";

// Tiny monochrome (white) covers for sidebar topic folders (18px): Pantheon temple with a glint, a racing car
// with turning wheels, the Purdue ROV locomotive blowing bubbles, a TanayOS orbit, a Racing Generations track
// loop, a chat bubble for General, and the first letter in a thin ring for everything else. Pure SVG + CSS
// transforms; static when effects are off/subtle (unless it's the open topic).

import { useId } from "react";
import { MessageCircle } from "lucide-react";
import { useEffects } from "@/lib/effects";
import { themeFxOf } from "@/lib/themes";
import type { TopicInfo } from "@/lib/topics";
import { cn } from "@/lib/utils";
import { FxStyles } from "./theme-fx";

type Cover = "pantheon" | "car" | "rov" | "orbit" | "track";

const COVER: Partial<Record<string, Cover>> = {
  pantheon: "pantheon",
  racing: "car",
  underwater: "rov",
  grid: "orbit",
  track: "track",
};

/** Near-white ink at a few strengths. */
const W = "rgb(255 255 255 / 0.88)";
const W2 = "rgb(255 255 255 / 0.55)";
const W3 = "rgb(255 255 255 / 0.28)";

export function FolderCover({ topic, className, active }: { topic: TopicInfo; className?: string; active?: boolean }) {
  const fx = useEffects();
  const clip = `fc${useId().replace(/[^a-zA-Z0-9_-]/g, "")}`;
  const fxName = themeFxOf(topic.id);
  const cover = fxName ? COVER[fxName] : undefined;
  const box = cn(
    "relative inline-flex size-[18px] shrink-0 items-center justify-center transition-opacity",
    active ? "opacity-100" : "opacity-85",
    className,
  );

  if (!cover) {
    if (topic.kind === "general")
      return (
        <span aria-hidden className={box}>
          <MessageCircle className="size-full text-white/80" strokeWidth={1.7} />
        </span>
      );
    const letter = (topic.title.trim()[0] ?? "?").toUpperCase();
    return (
      <span aria-hidden className={box}>
        <span className="flex size-full items-center justify-center rounded-full border border-white/45 text-[9.5px] leading-none font-semibold text-white/90">
          {letter}
        </span>
      </span>
    );
  }

  const anim = fx.full || (fx.on && active);
  const a = (css: string) => (anim ? css : undefined);
  return (
    <span aria-hidden className={box}>
      <FxStyles />
      {cover === "pantheon" && (
        <svg viewBox="0 0 14 14" className="size-full">
          <clipPath id={clip}>
            <path d="M2.2 5 7 2.4 11.8 5Z" />
            <rect x="2.4" y="5.5" width="9.2" height=".7" />
            {[3.3, 5.5, 7.7, 9.9].map((x) => (
              <rect key={x} x={x - 0.45} y="6.6" width=".9" height="4.4" />
            ))}
            <rect x="2" y="11.3" width="10" height=".9" />
          </clipPath>
          <linearGradient id={`${clip}g`} x1="0" y1="0" x2="1" y2=".25">
            <stop offset=".35" stopColor="#fff" stopOpacity="0" />
            <stop offset=".5" stopColor="#fff" stopOpacity=".95" />
            <stop offset=".65" stopColor="#fff" stopOpacity="0" />
          </linearGradient>
          <g clipPath={`url(#${clip})`}>
            <rect width="14" height="14" fill={W} />
            {/* a soft light band crossing the temple now and then */}
            <rect
              className="tos-anim"
              x="0"
              y="0"
              width="14"
              height="14"
              fill={`url(#${clip}g)`}
              style={{
                transformBox: "fill-box",
                transform: "translateX(-140%)",
                animation: a("tos-glint 6s ease-in-out 1s infinite"),
              }}
            />
          </g>
          <path d="M2.2 5 7 2.4 11.8 5Z" fill="none" stroke="#fff" strokeWidth=".3" opacity=".5" />
        </svg>
      )}
      {cover === "car" && (
        // side profile, nose to the right
        <svg viewBox="0 0 18 18" className="size-full" fill="none" stroke={W} strokeWidth="1.25" strokeLinecap="round" strokeLinejoin="round">
          <path d="M3.3 12.6H2.1v-2.4c0-.6.4-1.1 1-1.2l2.2-.5 2-2.1c.4-.4.9-.6 1.4-.6h2.9c.6 0 1.1.3 1.4.7l1.5 2 1.3.4c.6.2 1 .7 1 1.3v2.4h-1.3M11.3 12.6H6.7" />
          <path d="M5.7 8.5h7.9M9.4 6.1v2.4" stroke={W2} strokeWidth="1" />
          {[5, 13].map((cx) => (
            <g key={cx} className="tos-anim" style={{ transformOrigin: `${cx}px 12.6px`, animation: a("tos-spin 1.1s linear infinite") }}>
              <circle cx={cx} cy="12.6" r="1.65" />
              <path d={`M${cx} 11.6v2`} stroke={W2} strokeWidth=".8" />
            </g>
          ))}
        </svg>
      )}
      {cover === "rov" && (
        // the Purdue ROV mark: a locomotive face-on, smokestack puffing bubbles
        <span className="relative size-full">
          <svg viewBox="0 0 18 18" className="absolute inset-0 size-full" fill="none" stroke={W} strokeLinejoin="round">
            <path d="M7 5.2h4l-.7 1.9H7.7Z" fill={W} stroke="none" />
            <circle cx="9" cy="10.6" r="3.5" strokeWidth="1.2" />
            <circle cx="9" cy="10.6" r=".9" fill={W} stroke="none" />
            <path d="M9 7.6v2.1M6.4 12.1l1.8-1M11.6 12.1l-1.8-1" stroke={W2} strokeWidth=".9" />
            <path d="M4.6 14.9h8.8l-1.2 1.6H5.8Z" strokeWidth=".9" />
            <path d="M7.4 15v1.4M9 15v1.4M10.6 15v1.4" stroke={W2} strokeWidth=".7" />
          </svg>
          {[
            { l: 7.2, s: 2, d: 0, t: 2.2, y: 2.4 },
            { l: 9.6, s: 1.5, d: 0.8, t: 1.8, y: 0.9 },
            { l: 8.4, s: 1.2, d: 1.5, t: 2.6, y: 0 },
          ].map((b, i) => (
            <span
              key={i}
              className="tos-anim absolute rounded-full border"
              style={{
                left: b.l,
                top: anim ? 3 : b.y,
                width: b.s,
                height: b.s,
                borderColor: W,
                borderWidth: 0.8,
                opacity: anim ? 0 : 0.85,
                animation: a(`tos-rise ${b.t}s ease-in ${b.d}s infinite`),
              }}
            />
          ))}
        </span>
      )}
      {cover === "orbit" && (
        <svg viewBox="0 0 14 14" className="size-full">
          <circle cx="7" cy="7" r="5" fill="none" stroke={W2} strokeWidth=".75" />
          <circle cx="7" cy="7" r="1.8" fill={W} />
          <g className="tos-anim" style={{ transformOrigin: "7px 7px", animation: a("tos-spin 3.2s linear infinite") }}>
            <circle cx="12" cy="7" r="1.15" fill="#fff" />
          </g>
        </svg>
      )}
      {cover === "track" && (
        <svg viewBox="0 0 14 14" className="size-full">
          <path d="M3 10 H9 C12 10 12 6 9.5 6 C7.5 6 7.5 3.5 5 3.5 C2 3.5 1.5 8 3 10Z" fill="none" stroke={W3} strokeWidth="1.1" />
          <path d="M3 10 H9 C12 10 12 6 9.5 6 C7.5 6 7.5 3.5 5 3.5 C2 3.5 1.5 8 3 10Z" fill="none" stroke={W2} strokeWidth=".5" strokeDasharray=".8 .8" />
          <circle r="1.15" fill="#fff" cx={anim ? 0 : 3} cy={anim ? 0 : 10}>
            {anim && <animateMotion dur="3s" repeatCount="indefinite" path="M3 10 H9 C12 10 12 6 9.5 6 C7.5 6 7.5 3.5 5 3.5 C2 3.5 1.5 8 3 10Z" />}
          </circle>
        </svg>
      )}
    </span>
  );
}
