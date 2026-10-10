"use client";

// First-load "boot": the logo assembles, then the app shell fades in and the project rail's circles power on one by
// one (CSS in globals.css keyed off <html data-booting>). The inline head script (boot-script.ts) decides whether it
// runs, so the overlay is visible on the very first paint without a flash. Any key or click skips it.

import { useEffect } from "react";
import type { CSSProperties } from "react";
import { play } from "@/lib/sound";
import { BOOT_ATTR } from "./boot-script";

const OUT_AT = 640; // overlay starts fading
const DONE_AT = 1700; // rail stagger finished

export function BootSequence() {
  useEffect(() => {
    const html = document.documentElement;
    if (!html.hasAttribute(BOOT_ATTR)) return;
    play("boot"); // usually dropped: browsers block audio until the first user gesture
    const finish = () => {
      html.removeAttribute(BOOT_ATTR);
      cleanup();
    };
    const out = window.setTimeout(() => html.setAttribute(BOOT_ATTR, "out"), OUT_AT);
    const done = window.setTimeout(finish, DONE_AT);
    const skip = () => finish();
    const cleanup = () => {
      window.clearTimeout(out);
      window.clearTimeout(done);
      window.removeEventListener("keydown", skip, true);
      window.removeEventListener("pointerdown", skip, true);
      window.removeEventListener("wheel", skip, true);
    };
    window.addEventListener("keydown", skip, true);
    window.addEventListener("pointerdown", skip, true);
    window.addEventListener("wheel", skip, true);
    return cleanup;
  }, []);

  return (
    <div className="boot-overlay" aria-hidden>
      <div className="relative flex flex-col items-center gap-5">
        <div className="absolute top-1/2 left-1/2 size-[340px] -translate-x-1/2 -translate-y-[62%] rounded-full bg-[radial-gradient(circle,rgb(124_156_255/0.16),transparent_62%)]" />
        <svg viewBox="0 0 24 24" className="relative size-16 text-white/90">
          <circle
            className="boot-ring"
            style={{ "--len": 63 } as CSSProperties}
            cx="12"
            cy="12"
            r="10"
            fill="none"
            stroke="currentColor"
            strokeOpacity="0.3"
            strokeWidth="0.7"
            transform="rotate(-90 12 12)"
          />
          <circle
            className="boot-ring"
            style={{ "--len": 38, animationDelay: "90ms" } as CSSProperties}
            cx="12"
            cy="12"
            r="6"
            fill="none"
            stroke="currentColor"
            strokeOpacity="0.55"
            strokeWidth="0.7"
            transform="rotate(90 12 12)"
          />
          <circle className="boot-core" cx="12" cy="12" r="2.2" fill="currentColor" />
          <g className="boot-sat">
            <circle cx="20.5" cy="8" r="1.3" fill="#7c9cff" />
            <circle cx="20.5" cy="8" r="2.6" fill="#7c9cff" opacity="0.25" />
          </g>
        </svg>
        <div className="boot-word relative pl-[0.32em] font-mono text-[11px] tracking-[0.32em] text-white/55 uppercase">TanayOS</div>
      </div>
    </div>
  );
}
