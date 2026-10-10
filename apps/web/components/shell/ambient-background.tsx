"use client";

// A slow, very low-contrast gradient mesh behind the whole app. Its palette follows the local time of day:
// cool blue mornings, neutral middays, warm amber evenings, deep navy nights. Canvas2D at a tiny resolution
// (the browser upscales it, which blurs it for free), ~24fps, paused while the tab is hidden.
// full: drifting · subtle: a still frame (re-tinted every minute) · off: nothing (flat background).

import { useEffect, useRef } from "react";
import { useEffects } from "@/lib/effects";

type RGB = [number, number, number];
interface Palette {
  blobs: [RGB, RGB, RGB, RGB];
  strength: number; // overall alpha multiplier
}

// keyframes by hour of day; interpolated in between
const KEYS: { h: number; p: Palette }[] = [
  { h: 0, p: { blobs: [[40, 62, 150], [24, 44, 120], [70, 50, 160], [26, 70, 140]], strength: 0.85 } }, // night: deep navy
  { h: 5, p: { blobs: [[46, 70, 160], [30, 54, 130], [76, 60, 170], [30, 84, 150]], strength: 0.85 } },
  { h: 8, p: { blobs: [[70, 120, 210], [40, 140, 190], [96, 110, 220], [50, 90, 170]], strength: 0.75 } }, // morning: cool blue
  { h: 13, p: { blobs: [[120, 130, 150], [90, 110, 140], [140, 140, 155], [100, 120, 135]], strength: 0.55 } }, // midday: neutral
  { h: 18, p: { blobs: [[210, 130, 60], [180, 90, 60], [220, 160, 80], [150, 80, 90]], strength: 0.7 } }, // evening: warm amber
  { h: 21, p: { blobs: [[110, 64, 150], [46, 56, 150], [170, 96, 80], [36, 60, 140]], strength: 0.8 } },
  { h: 24, p: { blobs: [[40, 62, 150], [24, 44, 120], [70, 50, 160], [26, 70, 140]], strength: 0.85 } },
];

const lerp = (a: number, b: number, t: number) => a + (b - a) * t;

function paletteAt(date: Date): Palette {
  const h = date.getHours() + date.getMinutes() / 60;
  let i = 0;
  while (i < KEYS.length - 2 && KEYS[i + 1].h <= h) i++;
  const a = KEYS[i];
  const b = KEYS[i + 1];
  const raw = (h - a.h) / (b.h - a.h);
  const t = raw * raw * (3 - 2 * raw); // smoothstep
  return {
    blobs: a.p.blobs.map((c, k) => c.map((v, j) => Math.round(lerp(v, b.p.blobs[k][j], t))) as RGB) as Palette["blobs"],
    strength: lerp(a.p.strength, b.p.strength, t),
  };
}

// blob paths: center + orbit radius + speed + phase, in canvas-relative units
const BLOBS = [
  { x: 0.22, y: 0.18, rx: 0.12, ry: 0.08, sp: 0.021, ph: 0, r: 0.62, a: 0.26 },
  { x: 0.8, y: 0.3, rx: 0.1, ry: 0.12, sp: 0.017, ph: 2.1, r: 0.55, a: 0.22 },
  { x: 0.55, y: 0.85, rx: 0.14, ry: 0.07, sp: 0.013, ph: 4.2, r: 0.7, a: 0.2 },
  { x: 0.1, y: 0.75, rx: 0.08, ry: 0.1, sp: 0.019, ph: 1.3, r: 0.5, a: 0.17 },
];

const SCALE = 1 / 10; // canvas pixels per CSS pixel
const FRAME_MS = 1000 / 24;

export function AmbientBackground() {
  const ref = useRef<HTMLCanvasElement>(null);
  const { level } = useEffects();

  useEffect(() => {
    const canvas = ref.current;
    if (!canvas || level === "off") return;
    const ctx = canvas.getContext("2d", { alpha: true });
    if (!ctx) return;

    let pal = paletteAt(new Date());
    let raf = 0;
    let last = 0;
    const start = performance.now() - Math.random() * 60_000;

    const resize = () => {
      canvas.width = Math.max(32, Math.round(window.innerWidth * SCALE));
      canvas.height = Math.max(24, Math.round(window.innerHeight * SCALE));
      draw(last || performance.now());
    };

    function draw(now: number) {
      if (!ctx || !canvas) return;
      const w = canvas.width;
      const h = canvas.height;
      const s = Math.max(w, h);
      const t = level === "full" ? (now - start) / 1000 : 0;
      ctx.clearRect(0, 0, w, h);
      ctx.globalCompositeOperation = "lighter";
      BLOBS.forEach((b, i) => {
        const cx = (b.x + Math.cos(t * b.sp * 2 * Math.PI * 0.25 + b.ph) * b.rx) * w;
        const cy = (b.y + Math.sin(t * b.sp * 2 * Math.PI * 0.2 + b.ph * 1.3) * b.ry) * h;
        const breathe = 1 + Math.sin(t * 0.05 + b.ph) * 0.08;
        const r = b.r * s * breathe;
        const [cr, cg, cb] = pal.blobs[i];
        const alpha = b.a * pal.strength;
        const g = ctx.createRadialGradient(cx, cy, 0, cx, cy, r);
        g.addColorStop(0, `rgba(${cr},${cg},${cb},${alpha})`);
        g.addColorStop(0.45, `rgba(${cr},${cg},${cb},${alpha * 0.45})`);
        g.addColorStop(1, `rgba(${cr},${cg},${cb},0)`);
        ctx.fillStyle = g;
        ctx.fillRect(0, 0, w, h);
      });
      ctx.globalCompositeOperation = "source-over";
    }

    const loop = (now: number) => {
      raf = requestAnimationFrame(loop);
      if (now - last < FRAME_MS) return;
      last = now;
      draw(now);
    };
    const run = () => {
      cancelAnimationFrame(raf);
      if (level === "full" && !document.hidden) raf = requestAnimationFrame(loop);
    };
    const onVis = () => {
      if (document.hidden) cancelAnimationFrame(raf);
      else run();
    };

    resize();
    run();
    const retint = window.setInterval(() => {
      pal = paletteAt(new Date());
      if (level !== "full") draw(performance.now());
    }, 60_000);
    window.addEventListener("resize", resize);
    document.addEventListener("visibilitychange", onVis);
    return () => {
      cancelAnimationFrame(raf);
      window.clearInterval(retint);
      window.removeEventListener("resize", resize);
      document.removeEventListener("visibilitychange", onVis);
    };
  }, [level]);

  if (level === "off") return null;
  return (
    <canvas
      ref={ref}
      aria-hidden
      className="pointer-events-none fixed inset-0 h-full w-full"
      style={{ zIndex: -2, opacity: level === "full" ? 1 : 0.8 }}
    />
  );
}
