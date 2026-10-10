"use client";

// Tiny animated covers for sidebar topic folders (14px): Pantheon columns with a glint, a spinning racing tire,
// ROV bubbles, a TanayOS orbit, a Racing Generations track loop. Pure SVG + CSS transforms; static when
// effects are off/subtle. Other topics keep their theme badge (thumbnail or colored dot).

import { useEffects } from "@/lib/effects";
import { coverLogoOf, themeFxOf } from "@/lib/themes";
import type { TopicInfo } from "@/lib/topics";
import { cn } from "@/lib/utils";
import { ThemeBadge } from "./chat-theme";
import { FxStyles } from "./theme-fx";

type Cover = "pantheon" | "tire" | "bubbles" | "orbit" | "track";

const COVER: Partial<Record<string, Cover>> = {
  pantheon: "pantheon",
  racing: "tire",
  underwater: "bubbles",
  grid: "orbit",
  track: "track",
};

export function FolderCover({ topic, className, active }: { topic: TopicInfo; className?: string; active?: boolean }) {
  const fx = useEffects();
  const fxName = themeFxOf(topic.id);
  const cover = fxName ? COVER[fxName] : undefined;
  const logo = coverLogoOf(topic.id);
  if (logo)
    return (
      <span
        aria-hidden
        className={cn("relative inline-flex size-3.5 shrink-0 overflow-hidden rounded-[4px] ring-1 ring-white/15", className)}
        style={{ background: logo.base }}
      >
        {/* eslint-disable-next-line @next/next/no-img-element */}
        <img
          src={logo.src}
          alt=""
          draggable={false}
          className="size-full scale-[1.15] object-contain"
          style={logo.invert ? { filter: "invert(1) hue-rotate(180deg)", mixBlendMode: "screen" } : undefined}
        />
      </span>
    );
  if (!cover) return <ThemeBadge topic={topic} className={className} />;
  const anim = fx.full || (fx.on && active);
  const a = (css: string) => (anim ? css : undefined);
  const c = topic.color;
  return (
    <span
      aria-hidden
      className={cn("relative inline-flex size-3.5 shrink-0 items-center justify-center overflow-hidden rounded-[4px] ring-1 ring-white/10", className)}
      style={{ background: cover === "pantheon" ? "#061336" : cover === "bubbles" ? "#032a30" : "#0d0e13" }}
    >
      <FxStyles />
      {cover === "pantheon" && (
        <>
          <svg viewBox="0 0 14 14" className="size-full">
            <path d="M2.2 5 7 2.4 11.8 5Z" fill="#e8e4d8" opacity=".9" />
            <rect x="2.4" y="5.5" width="9.2" height=".7" fill="#e8e4d8" opacity=".8" />
            {[3.3, 5.5, 7.7, 9.9].map((x) => (
              <rect key={x} x={x - 0.45} y="6.6" width=".9" height="4.4" fill="#e8e4d8" opacity=".75" />
            ))}
            <rect x="2" y="11.3" width="10" height=".9" fill="#e8e4d8" opacity=".85" />
          </svg>
          <span
            className="tos-anim absolute inset-0"
            style={{
              background: "linear-gradient(105deg, transparent 35%, rgb(255 255 255 / 0.55) 50%, transparent 65%)",
              transform: "translateX(-140%)",
              animation: a("tos-glint 6s ease-in-out 1s infinite"),
            }}
          />
        </>
      )}
      {cover === "tire" && (
        <svg viewBox="0 0 14 14" className="tos-anim size-full" style={{ animation: a("tos-spin 1.6s linear infinite") }}>
          <circle cx="7" cy="7" r="5.6" fill="#16171c" stroke="#2a2b31" strokeWidth=".8" />
          <circle cx="7" cy="7" r="5.6" fill="none" stroke="#3a3b42" strokeWidth="1" strokeDasharray="1.1 1.1" />
          <circle cx="7" cy="7" r="2.9" fill="#9aa0aa" />
          {[0, 72, 144, 216, 288].map((d) => (
            <rect key={d} x="6.6" y="4.4" width=".8" height="2.4" fill={c} transform={`rotate(${d} 7 7)`} />
          ))}
          <circle cx="7" cy="7" r=".8" fill="#16171c" />
        </svg>
      )}
      {cover === "bubbles" && (
        <>
          <span className="absolute inset-x-0 bottom-0 h-1/2" style={{ background: `linear-gradient(0deg, ${c}55, transparent)` }} />
          {[
            { l: 3, s: 2.2, d: 0, t: 2.2 },
            { l: 7, s: 1.6, d: 0.8, t: 1.8 },
            { l: 9.6, s: 2.6, d: 1.5, t: 2.6 },
          ].map((b, i) => (
            <span
              key={i}
              className="tos-anim absolute rounded-full border"
              style={{
                left: b.l,
                bottom: 2,
                width: b.s,
                height: b.s,
                borderColor: `${c}cc`,
                opacity: anim ? 0 : 0.8,
                transform: anim ? undefined : `translateY(-${i * 2}px)`,
                animation: a(`tos-rise ${b.t}s ease-in ${b.d}s infinite`),
              }}
            />
          ))}
        </>
      )}
      {cover === "orbit" && (
        <svg viewBox="0 0 14 14" className="size-full">
          <ellipse cx="7" cy="7" rx="5" ry="5" fill="none" stroke="rgb(255 255 255 / 0.18)" strokeWidth=".6" />
          <circle cx="7" cy="7" r="1.7" fill={c} />
          <g className="tos-anim" style={{ transformOrigin: "7px 7px", animation: a("tos-spin 3.2s linear infinite") }}>
            <circle cx="12" cy="7" r="1.1" fill="#fff" />
          </g>
        </svg>
      )}
      {cover === "track" && (
        <svg viewBox="0 0 14 14" className="size-full">
          <path d="M3 10 H9 C12 10 12 6 9.5 6 C7.5 6 7.5 3.5 5 3.5 C2 3.5 1.5 8 3 10Z" fill="none" stroke={`${c}99`} strokeWidth="1" />
          <circle r="1.1" fill="#fff" cx={anim ? 0 : 3} cy={anim ? 0 : 10}>
            {anim && <animateMotion dur="3s" repeatCount="indefinite" path="M3 10 H9 C12 10 12 6 9.5 6 C7.5 6 7.5 3.5 5 3.5 C2 3.5 1.5 8 3 10Z" />}
          </circle>
        </svg>
      )}
    </span>
  );
}
