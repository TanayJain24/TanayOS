"use client";

// Micro-celebrations: a tiny particle burst around a button (verify ✓/✗) and a short Pantheon-colored
// confetti shower (promote to production). Both no-op when effects are off; burst shrinks on "subtle".

import { useCallback, useState } from "react";
import { AnimatePresence, motion } from "framer-motion";
import { useEffectsStore } from "@/lib/effects";

const level = () => {
  const l = useEffectsStore.getState().level;
  const reduced = typeof window !== "undefined" && window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
  return reduced && l === "full" ? "subtle" : l;
};

/** `const [burst, fire] = useBurst()` → render `{burst}` inside a `relative` element, call `fire("#4ade80")`. */
export function useBurst(): [React.ReactNode, (color: string) => void] {
  const [b, setB] = useState<{ id: number; color: string; n: number } | null>(null);
  const fire = useCallback((color: string) => {
    const l = level();
    if (l === "off") return;
    const id = Date.now();
    setB({ id, color, n: l === "full" ? 10 : 5 });
    setTimeout(() => setB((cur) => (cur?.id === id ? null : cur)), 750);
  }, []);
  const node = (
    <span aria-hidden className="pointer-events-none absolute inset-0 overflow-visible">
      <AnimatePresence>
        {b && (
          <motion.span key={b.id} className="absolute top-1/2 left-1/2" exit={{ opacity: 0 }}>
            <motion.span
              className="absolute -top-3 -left-3 size-6 rounded-full border"
              style={{ borderColor: b.color }}
              initial={{ scale: 0.4, opacity: 0.9 }}
              animate={{ scale: 1.8, opacity: 0 }}
              transition={{ duration: 0.45, ease: "easeOut" }}
            />
            {Array.from({ length: b.n }, (_, i) => {
              const ang = (i / b.n) * Math.PI * 2 + (b.id % 7) * 0.2;
              const dist = 14 + ((i * 7) % 3) * 5;
              return (
                <motion.span
                  key={i}
                  className="absolute -top-[2px] -left-[2px] size-1 rounded-full"
                  style={{ background: b.color, boxShadow: `0 0 6px ${b.color}` }}
                  initial={{ x: 0, y: 0, opacity: 1, scale: 1 }}
                  animate={{ x: Math.cos(ang) * dist, y: Math.sin(ang) * dist, opacity: 0, scale: 0.4 }}
                  transition={{ duration: 0.5 + (i % 3) * 0.08, ease: [0.2, 0.7, 0.3, 1] }}
                />
              );
            })}
          </motion.span>
        )}
      </AnimatePresence>
    </span>
  );
  return [node, fire];
}

const PANTHEON = ["#e8e4d8", "#c9b37e", "#7c9cff", "#f5f1e6", "#3557b7", "#d4af37"];

/** ~1.5s of confetti from the top of the viewport in Pantheon's marble/gold/navy-blue. One canvas, removed after. */
export function celebrate(colors: string[] = PANTHEON) {
  if (typeof document === "undefined") return;
  const l = level();
  if (l === "off") return;
  const canvas = document.createElement("canvas");
  const dpr = Math.min(window.devicePixelRatio || 1, 2);
  const w = window.innerWidth;
  const h = window.innerHeight;
  canvas.width = w * dpr;
  canvas.height = h * dpr;
  Object.assign(canvas.style, { position: "fixed", inset: "0", width: "100vw", height: "100vh", pointerEvents: "none", zIndex: "90" });
  document.body.appendChild(canvas);
  const ctx = canvas.getContext("2d");
  if (!ctx) return canvas.remove();
  ctx.scale(dpr, dpr);
  const n = l === "full" ? 120 : 40;
  const ps = Array.from({ length: n }, (_, i) => {
    const fromLeft = i % 2 === 0;
    return {
      x: fromLeft ? w * 0.18 : w * 0.82,
      y: h * 0.32,
      vx: (fromLeft ? 1 : -1) * (2 + Math.random() * 6) + (Math.random() - 0.5) * 3,
      vy: -(6 + Math.random() * 9),
      r: Math.random() * Math.PI,
      vr: (Math.random() - 0.5) * 0.4,
      s: 4 + Math.random() * 5,
      c: colors[i % colors.length],
      shape: i % 3,
    };
  });
  const start = performance.now();
  const life = 1600;
  const frame = (t: number) => {
    const k = (t - start) / life;
    ctx.clearRect(0, 0, w, h);
    if (k >= 1) {
      canvas.remove();
      return;
    }
    ctx.globalAlpha = k > 0.7 ? 1 - (k - 0.7) / 0.3 : 1;
    for (const p of ps) {
      p.vy += 0.32;
      p.vx *= 0.985;
      p.vy *= 0.985;
      p.x += p.vx;
      p.y += p.vy;
      p.r += p.vr;
      ctx.save();
      ctx.translate(p.x, p.y);
      ctx.rotate(p.r);
      ctx.fillStyle = p.c;
      if (p.shape === 0) ctx.fillRect(-p.s / 2, -p.s / 4, p.s, p.s / 2);
      else if (p.shape === 1) {
        ctx.beginPath();
        ctx.arc(0, 0, p.s / 3, 0, Math.PI * 2);
        ctx.fill();
      } else {
        ctx.scale(1, Math.cos(p.r * 3));
        ctx.fillRect(-p.s / 2, -p.s / 2, p.s, p.s);
      }
      ctx.restore();
    }
    requestAnimationFrame(frame);
  };
  requestAnimationFrame(frame);
}
