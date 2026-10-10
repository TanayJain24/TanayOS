"use client";

// Live activity trail: while an agent runs, tiny particles stream off the project circle's rim and arc
// down into a small floating chip naming the file Claude is touching. Canvas2D, ~20 live particles,
// stops when the tab is hidden. "full" effects only (callers check; this also checks).

import { useEffect, useRef } from "react";
import { AnimatePresence, motion } from "framer-motion";
import { FileCode2, FilePen, Sparkles } from "lucide-react";
import { useEffects } from "@/lib/effects";
import { EffectsStyles, usePageVisible } from "./effects-css";

const CHIP_H = 20;

interface P {
  sx: number;
  sy: number;
  cx: number;
  cy: number;
  tx: number;
  ty: number;
  t: number;
  life: number;
  r: number;
}

/**
 * Renders a chip row (in flow, below the circle) plus a canvas that reaches back up over the circle.
 * Place it directly under a circle of `circleSize`, `gap` px below it.
 */
export function ActivityTrail({
  color,
  file,
  label,
  editing,
  circleSize,
  gap = 10,
}: {
  color: string;
  file: string | null;
  /** shown instead of a file name when Claude isn't touching a specific file ("exploring", "editing"…) */
  label: string;
  editing: boolean;
  circleSize: number;
  gap?: number;
}) {
  const fx = useEffects();
  const visible = usePageVisible();
  const wrap = useRef<HTMLDivElement>(null);
  const canvas = useRef<HTMLCanvasElement>(null);
  const chip = useRef<HTMLDivElement>(null);
  const run = fx.full && visible;

  useEffect(() => {
    const el = canvas.current;
    const box = wrap.current;
    if (!run || !el || !box) return;
    const ctx = el.getContext("2d");
    if (!ctx) return;
    const dpr = Math.min(2, window.devicePixelRatio || 1);
    let w = 0;
    let h = 0;
    const resize = () => {
      w = box.clientWidth;
      h = circleSize + gap + CHIP_H + 6;
      el.width = Math.round(w * dpr);
      el.height = Math.round(h * dpr);
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    };
    resize();
    const ro = new ResizeObserver(resize);
    ro.observe(box);

    const ps: P[] = [];
    let raf = 0;
    let last = performance.now();
    let acc = 0;
    const spawn = () => {
      const cx = w / 2;
      const cy = circleSize / 2;
      const R = circleSize / 2 + 3;
      // emit from the lower ~200° of the rim so the stream pours downward
      const a = Math.PI * (-0.08 + Math.random() * 1.16);
      const sx = cx + Math.cos(a) * R;
      const sy = cy + Math.sin(a) * R;
      const cw = chip.current?.offsetWidth ?? 60;
      const tx = cx + (Math.random() - 0.5) * cw * 0.55;
      const ty = circleSize + gap + 3;
      ps.push({
        sx,
        sy,
        // bow outward first, then curl into the chip
        cx: sx + (sx - cx) * 0.55,
        cy: Math.max(sy, ty - 6),
        tx,
        ty,
        t: 0,
        life: 0.85 + Math.random() * 0.6,
        r: 0.55 + Math.random() * 0.85,
      });
    };

    const frame = (now: number) => {
      const dt = Math.min(0.05, (now - last) / 1000);
      last = now;
      acc += dt;
      while (acc > 0.075) {
        acc -= 0.075;
        if (ps.length < 26) spawn();
      }
      ctx.clearRect(0, 0, w, h);
      ctx.globalCompositeOperation = "lighter";
      for (let i = ps.length - 1; i >= 0; i--) {
        const p = ps[i];
        p.t += dt / p.life;
        if (p.t >= 1) {
          ps.splice(i, 1);
          continue;
        }
        const t = p.t * p.t * (3 - 2 * p.t); // ease in-out along the curve
        const u = 1 - t;
        const x = u * u * p.sx + 2 * u * t * p.cx + t * t * p.tx;
        const y = u * u * p.sy + 2 * u * t * p.cy + t * t * p.ty;
        const alpha = Math.sin(Math.PI * p.t);
        ctx.globalAlpha = alpha * 0.22;
        ctx.fillStyle = color;
        ctx.beginPath();
        ctx.arc(x, y, p.r * 3, 0, Math.PI * 2);
        ctx.fill();
        ctx.globalAlpha = alpha * 0.95;
        ctx.beginPath();
        ctx.arc(x, y, p.r, 0, Math.PI * 2);
        ctx.fill();
      }
      ctx.globalAlpha = 1;
      raf = requestAnimationFrame(frame);
    };
    raf = requestAnimationFrame(frame);
    return () => {
      cancelAnimationFrame(raf);
      ro.disconnect();
      ctx.clearRect(0, 0, w, h);
    };
  }, [run, color, circleSize, gap]);

  if (!fx.full) return null;
  const Icon = !file ? Sparkles : editing ? FilePen : FileCode2;
  const text = file ?? label;
  return (
    <div ref={wrap} className="pointer-events-none relative flex w-full justify-center" style={{ marginTop: gap, height: CHIP_H }}>
      <EffectsStyles />
      <canvas
        ref={canvas}
        aria-hidden
        className="absolute left-0 w-full"
        style={{
          top: -(circleSize + gap),
          height: circleSize + gap + CHIP_H + 6,
        }}
      />
      <AnimatePresence mode="popLayout" initial={false}>
        <motion.div
          key={text}
          ref={chip}
          initial={{ opacity: 0, y: -6, scale: 0.85, filter: "blur(3px)" }}
          animate={{ opacity: 1, y: 0, scale: 1, filter: "blur(0px)" }}
          exit={{ opacity: 0, y: 4, scale: 0.9, filter: "blur(2px)" }}
          transition={{ type: "spring", stiffness: 480, damping: 32 }}
          className="relative flex h-5 max-w-[92%] items-center gap-1 rounded-full border bg-[#0b0d12]/90 px-1.5 font-mono text-[9.5px] text-white/80 backdrop-blur-sm"
          style={{
            borderColor: `${color}55`,
            boxShadow: `0 0 12px -3px ${color}aa, inset 0 0 8px -4px ${color}`,
          }}
          title={file ?? undefined}
        >
          <Icon className="size-2.5 shrink-0" style={{ color }} />
          <span className={file ? "truncate" : "truncate text-white/55"}>{text}</span>
        </motion.div>
      </AnimatePresence>
    </div>
  );
}
