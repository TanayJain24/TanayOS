"use client";

// Animated detail layers for chat themes (lib/themes.ts `fx`). Everything here is CSS transforms/opacity,
// one SVG, or one small Canvas2D loop at ~30fps — cheap on an M1. Respects useEffects():
//   off → nothing · subtle → static (or a single slow, low-contrast motion) · full → everything.

import { useEffect, useRef } from "react";
import { motion } from "framer-motion";
import { useEffects } from "@/lib/effects";
import { isAgentActive, useStore } from "@/lib/store";
import type { ChatTheme } from "@/lib/themes";

/** Keyframes shared by the chat effects (React 19 hoists + dedupes `<style href precedence>`). */
export const FX_CSS = `
@keyframes tos-sweep { 0% { -webkit-mask-position: 160% 0; mask-position: 160% 0; } 32%, 100% { -webkit-mask-position: -60% 0; mask-position: -60% 0; } }
@keyframes tos-streak { 0% { transform: translateX(110vw) scaleX(.6); opacity: 0; } 12% { opacity: 1; } 100% { transform: translateX(-60vw) scaleX(1.4); opacity: 0; } }
@keyframes tos-caustic-a { 0% { transform: translate3d(0,0,0) rotate(0deg) scale(1.15); } 100% { transform: translate3d(-6%,4%,0) rotate(8deg) scale(1.25); } }
@keyframes tos-caustic-b { 0% { transform: translate3d(0,0,0) rotate(0deg) scale(1.2); } 100% { transform: translate3d(5%,-3%,0) rotate(-10deg) scale(1.1); } }
@keyframes tos-rays { 0%,100% { transform: rotate(-4deg); opacity: .55; } 50% { transform: rotate(4deg); opacity: .9; } }
@keyframes tos-scan { 0% { transform: translateY(-30vh); } 100% { transform: translateY(110vh); } }
@keyframes tos-shimmer { 0% { transform: translateX(-120%); } 100% { transform: translateX(220%); } }
@keyframes tos-spin { to { transform: rotate(360deg); } }
@keyframes tos-rise { 0% { transform: translateY(3px); opacity: 0; } 25% { opacity: 1; } 100% { transform: translateY(-7px); opacity: 0; } }
@keyframes tos-glint { 0%, 70% { transform: translateX(-140%); } 100% { transform: translateX(140%); } }
@keyframes tos-blink { 50% { opacity: 0; } }
@media (prefers-reduced-motion: reduce) {
  .tos-anim { animation: none !important; }
}
`;

export function FxStyles() {
  return (
    <style href="tanayos-chat-fx" precedence="default">
      {FX_CSS}
    </style>
  );
}

export function ThemeFx({ theme, topicId }: { theme: ChatTheme; topicId: string }) {
  const fx = useEffects();
  if (!fx.on || !theme.fx) return null;
  switch (theme.fx) {
    case "pantheon":
      return theme.image?.fit === "watermark" ? <PantheonSweep src={theme.image.src} size={theme.image.size ?? 280} animate={fx.on} /> : null;
    case "racing":
      return <RacingStreaks topicId={topicId} full={fx.full} />;
    case "underwater":
      return <Underwater full={fx.full} />;
    case "grid":
      return <GridScan full={fx.full} />;
    case "track":
      return <TrackLine full={fx.full} />;
  }
}

/* ---------------------------------- Pantheon ---------------------------------- */

/** A brighter copy of the watermark, revealed by a soft diagonal band that crosses it every ~8s. */
function PantheonSweep({ src, size, animate }: { src: string; size: number; animate: boolean }) {
  const mask = "linear-gradient(105deg, transparent 38%, #000 50%, transparent 62%)";
  return (
    // eslint-disable-next-line @next/next/no-img-element
    <img
      src={src}
      alt=""
      draggable={false}
      className="tos-anim pointer-events-none absolute top-1/2 left-1/2 max-w-[60%] -translate-x-1/2 -translate-y-[58%] select-none"
      style={{
        width: size,
        opacity: 0.32,
        WebkitMaskImage: mask,
        maskImage: mask,
        WebkitMaskSize: "250% 100%",
        maskSize: "250% 100%",
        WebkitMaskRepeat: "no-repeat",
        maskRepeat: "no-repeat",
        animation: animate ? "tos-sweep 8s cubic-bezier(.45,.05,.35,1) 1.2s infinite both" : undefined,
        filter: "brightness(1.25) saturate(0.9)",
      }}
    />
  );
}

/* ---------------------------------- Racing AI ---------------------------------- */

const STREAKS = [
  { top: 14, w: 38, dur: 1.9, delay: 0, o: 0.5 },
  { top: 27, w: 22, dur: 1.4, delay: 0.7, o: 0.35 },
  { top: 41, w: 46, dur: 2.3, delay: 1.3, o: 0.45 },
  { top: 56, w: 18, dur: 1.2, delay: 0.3, o: 0.3 },
  { top: 68, w: 34, dur: 1.8, delay: 1.9, o: 0.4 },
  { top: 79, w: 26, dur: 1.5, delay: 1.1, o: 0.35 },
  { top: 90, w: 42, dur: 2.1, delay: 0.5, o: 0.3 },
];

/** Motion-blur streaks behind the chat while the project has a running agent. */
function RacingStreaks({ topicId, full }: { topicId: string; full: boolean }) {
  const running = useStore((s) => s.agents.some((a) => a.project_id === topicId && isAgentActive(a)));
  if (!running) return null;
  const list = full ? STREAKS : STREAKS.filter((_, i) => i % 2 === 0);
  return (
    <motion.div className="absolute inset-0 overflow-hidden" initial={{ opacity: 0 }} animate={{ opacity: 1 }} transition={{ duration: 0.8 }}>
      {list.map((s, i) => (
        <span
          key={i}
          className="tos-anim absolute left-0 h-px rounded-full"
          style={{
            top: `${s.top}%`,
            width: `${s.w}vw`,
            opacity: s.o * (full ? 1 : 0.6),
            background: "linear-gradient(90deg, transparent, rgb(255 120 100 / 0.9) 30%, rgb(255 255 255 / 0.85) 70%, transparent)",
            filter: "blur(0.6px)",
            boxShadow: "0 0 8px rgb(255 77 77 / 0.6)",
            animation: `tos-streak ${s.dur * (full ? 1 : 1.8)}s linear ${s.delay}s infinite both`,
          }}
        />
      ))}
      <div className="absolute inset-0" style={{ background: "linear-gradient(90deg, rgb(255 60 60 / 0.06), transparent 30%, transparent 70%, rgb(255 60 60 / 0.05))" }} />
    </motion.div>
  );
}

/* ---------------------------------- Purdue ROV ---------------------------------- */

const CAUSTIC =
  "radial-gradient(closest-side, rgb(160 255 236 / 0.55), transparent 70%) 0 0 / 180px 140px, " +
  "radial-gradient(closest-side, rgb(120 240 220 / 0.45), transparent 70%) 90px 70px / 220px 170px";

function Underwater({ full }: { full: boolean }) {
  return (
    <div className="absolute inset-0 overflow-hidden">
      {/* god rays from the surface */}
      <div
        className="tos-anim absolute -top-[10%] left-1/2 h-[90%] w-[140%] -translate-x-1/2 origin-top"
        style={{
          background:
            "repeating-conic-gradient(from 160deg at 50% 0%, rgb(140 255 230 / 0.05) 0deg 3deg, transparent 3deg 9deg, rgb(140 255 230 / 0.035) 9deg 11deg, transparent 11deg 18deg)",
          WebkitMaskImage: "linear-gradient(180deg, #000 0%, transparent 85%)",
          maskImage: "linear-gradient(180deg, #000 0%, transparent 85%)",
          animation: full ? "tos-rays 14s ease-in-out infinite" : undefined,
        }}
      />
      {/* caustic light ripples: two blurred dot lattices drifting against each other */}
      <div className="absolute inset-0 mix-blend-screen" style={{ opacity: full ? 0.12 : 0.07, WebkitMaskImage: "linear-gradient(180deg, #000, transparent 75%)", maskImage: "linear-gradient(180deg, #000, transparent 75%)" }}>
        <div className="tos-anim absolute -inset-[20%]" style={{ background: CAUSTIC, filter: "blur(10px)", animation: full ? "tos-caustic-a 18s ease-in-out infinite alternate" : undefined }} />
        <div className="tos-anim absolute -inset-[20%]" style={{ background: CAUSTIC, filter: "blur(14px)", animation: full ? "tos-caustic-b 23s ease-in-out infinite alternate" : undefined }} />
      </div>
      {full && <Particles />}
    </div>
  );
}

/** Drifting marine-snow particles: one canvas, ~40 dots, 30fps, paused when hidden. */
function Particles() {
  const ref = useRef<HTMLCanvasElement>(null);
  useEffect(() => {
    const canvas = ref.current;
    const ctx = canvas?.getContext("2d");
    if (!canvas || !ctx) return;
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    let w = 0;
    let h = 0;
    const resize = () => {
      w = canvas.clientWidth;
      h = canvas.clientHeight;
      canvas.width = Math.max(1, Math.floor(w * dpr));
      canvas.height = Math.max(1, Math.floor(h * dpr));
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    };
    resize();
    const ro = new ResizeObserver(resize);
    ro.observe(canvas);
    const n = 42;
    const ps = Array.from({ length: n }, () => ({
      x: Math.random(),
      y: Math.random(),
      r: 0.5 + Math.random() * 1.6,
      vy: 0.004 + Math.random() * 0.012,
      ph: Math.random() * Math.PI * 2,
      a: 0.15 + Math.random() * 0.4,
    }));
    let raf = 0;
    let last = 0;
    const tick = (t: number) => {
      raf = requestAnimationFrame(tick);
      if (t - last < 33) return; // ~30fps is plenty for slow drift
      const dt = Math.min(0.1, (t - last) / 1000);
      last = t;
      ctx.clearRect(0, 0, w, h);
      for (const p of ps) {
        p.y -= p.vy * dt;
        p.ph += dt * 0.6;
        if (p.y < -0.02) {
          p.y = 1.02;
          p.x = Math.random();
        }
        const x = (p.x + Math.sin(p.ph) * 0.008) * w;
        const y = p.y * h;
        ctx.globalAlpha = p.a * Math.min(1, (1 - p.y) * 4, p.y * 6);
        ctx.fillStyle = "#bff8ec";
        ctx.beginPath();
        ctx.arc(x, y, p.r, 0, Math.PI * 2);
        ctx.fill();
      }
    };
    raf = requestAnimationFrame(tick);
    return () => {
      cancelAnimationFrame(raf);
      ro.disconnect();
    };
  }, []);
  return <canvas ref={ref} className="absolute inset-0 size-full" aria-hidden />;
}

/* ---------------------------------- TanayOS ---------------------------------- */

function GridScan({ full }: { full: boolean }) {
  const mask = "radial-gradient(ellipse 75% 70% at 50% 35%, #000 30%, transparent 85%)";
  return (
    <div className="absolute inset-0 overflow-hidden">
      <div
        className="absolute inset-0"
        style={{
          backgroundImage:
            "linear-gradient(rgb(201 201 214 / 0.06) 1px, transparent 1px), linear-gradient(90deg, rgb(201 201 214 / 0.06) 1px, transparent 1px)",
          backgroundSize: "36px 36px",
          backgroundPosition: "center top",
          WebkitMaskImage: mask,
          maskImage: mask,
        }}
      />
      {/* faint CRT lines */}
      <div className="absolute inset-0 opacity-40" style={{ backgroundImage: "repeating-linear-gradient(180deg, rgb(255 255 255 / 0.018) 0 1px, transparent 1px 3px)" }} />
      {full && (
        <div
          className="tos-anim absolute inset-x-0 top-0 h-[22vh]"
          style={{
            background: "linear-gradient(180deg, transparent, rgb(201 201 214 / 0.035) 70%, rgb(201 201 214 / 0.08) 100%)",
            animation: "tos-scan 9s linear infinite",
          }}
        />
      )}
    </div>
  );
}

/* ------------------------------ Racing Generations ------------------------------ */

// A stylised circuit in a 1000×600 box: long straight, hairpin, chicane, sweeper.
const TRACK =
  "M120 470 L640 470 C760 470 860 430 880 340 C895 270 850 220 780 225 C700 230 690 300 620 305 C560 310 540 260 500 240 " +
  "C430 205 360 250 300 225 C240 200 250 130 190 120 C120 110 80 170 85 250 C90 330 60 400 120 470 Z";

function TrackLine({ full }: { full: boolean }) {
  return (
    <svg className="absolute inset-0 size-full" viewBox="0 0 1000 600" preserveAspectRatio="xMidYMid slice" aria-hidden>
      <defs>
        <linearGradient id="tos-track" x1="0" x2="1" y1="0" y2="0">
          <stop offset="0" stopColor="#ffc35c" stopOpacity="0.05" />
          <stop offset="0.5" stopColor="#ffc35c" stopOpacity="0.42" />
          <stop offset="1" stopColor="#ff8a5c" stopOpacity="0.08" />
        </linearGradient>
        <filter id="tos-track-glow" x="-10%" y="-10%" width="120%" height="120%">
          <feGaussianBlur stdDeviation="3" />
        </filter>
      </defs>
      <path d={TRACK} fill="none" stroke="rgb(255 255 255 / 0.025)" strokeWidth="26" strokeLinejoin="round" />
      <motion.path
        d={TRACK}
        fill="none"
        stroke="url(#tos-track)"
        strokeWidth="2"
        initial={{ pathLength: full ? 0 : 1 }}
        animate={{ pathLength: 1 }}
        transition={{ duration: 2.8, ease: [0.65, 0, 0.35, 1] }}
      />
      <path d={TRACK} fill="none" stroke="rgb(255 255 255 / 0.05)" strokeWidth="1" strokeDasharray="2 14" />
      {full && (
        <motion.g initial={{ opacity: 0 }} animate={{ opacity: 1 }} transition={{ delay: 2.8, duration: 0.6 }}>
          <circle r="9" fill="#ffc35c" opacity="0.35" filter="url(#tos-track-glow)">
            <animateMotion dur="16s" begin="2.8s" repeatCount="indefinite" path={TRACK} rotate="auto" />
          </circle>
          <circle r="2.4" fill="#ffe2a8">
            <animateMotion dur="16s" begin="2.8s" repeatCount="indefinite" path={TRACK} rotate="auto" />
          </circle>
        </motion.g>
      )}
    </svg>
  );
}
