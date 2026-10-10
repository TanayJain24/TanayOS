"use client";

// Live constellation: projects as planets in a slowly rotating pseudo-3D starfield (Canvas2D, perspective
// projection, depth-sorted). Planet size follows recent activity (last_activity + running agents), color is
// the project's, and projects that need the user glow in their attention color. Drag to rotate, scroll to
// zoom, click a planet to open the project. "subtle": no auto-rotation / twinkle (drawn on demand).
// The loop stops while the tab is hidden.

import { useEffect, useMemo, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import Link from "next/link";
import { AnimatePresence, motion } from "framer-motion";
import { useStore, isAgentActive } from "@/lib/store";
import { ATTENTION } from "@/lib/attention";
import { PROJECT_STATUS_COLOR, relTime } from "@/lib/format";
import { useNow } from "@/lib/use-now";
import { useEffects } from "@/lib/effects";
import { play } from "@/lib/sound";
import { useRailItems, type RailItem } from "@/components/shell/project-rail";

interface Planet {
  id: string;
  name: string;
  color: string;
  rgb: [number, number, number];
  attn: string | null; // attention color
  attnShort: string | null;
  agents: number;
  failing: boolean;
  lastMs: number;
  // world position on the ring
  wx: number;
  wy: number;
  wz: number;
}

interface Projected {
  id: string;
  sx: number;
  sy: number;
  r: number;
  depth: number;
}

function hexRgb(hex: string): [number, number, number] {
  const h = hex.replace("#", "");
  const full = h.length === 3 ? h.split("").map((c) => c + c).join("") : h.slice(0, 6);
  const n = parseInt(full, 16);
  if (!Number.isFinite(n)) return [201, 201, 214];
  return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
}
const rgba = (c: [number, number, number], a: number) => `rgba(${c[0]},${c[1]},${c[2]},${a.toFixed(3)})`;
const mix = (c: [number, number, number], d: [number, number, number], t: number): [number, number, number] => [
  Math.round(c[0] + (d[0] - c[0]) * t),
  Math.round(c[1] + (d[1] - c[1]) * t),
  Math.round(c[2] + (d[2] - c[2]) * t),
];
const WHITE: [number, number, number] = [255, 255, 255];
const VOID: [number, number, number] = [7, 8, 11];
const CORE: [number, number, number] = [124, 156, 255];

// seeded RNG so the starfield is stable between mounts
function rng(seed: number) {
  let s = seed >>> 0;
  return () => {
    s = (s * 1664525 + 1013904223) >>> 0;
    return s / 4294967296;
  };
}

interface Star {
  x: number;
  y: number;
  z: number;
  size: number;
  base: number;
  speed: number;
  phase: number;
  tint: [number, number, number];
}

function makeStars(n: number): Star[] {
  const r = rng(7);
  const tints: [number, number, number][] = [WHITE, WHITE, WHITE, [190, 205, 255], [255, 228, 200]];
  return Array.from({ length: n }, () => {
    // uniform on a sphere shell
    const u = r() * 2 - 1;
    const th = r() * Math.PI * 2;
    const rad = 7 + r() * 5;
    const k = Math.sqrt(1 - u * u);
    return {
      x: rad * k * Math.cos(th),
      y: rad * u,
      z: rad * k * Math.sin(th),
      size: 0.35 + r() ** 3 * 1.3,
      base: 0.15 + r() * 0.55,
      speed: 0.4 + r() * 1.6,
      phase: r() * Math.PI * 2,
      tint: tints[Math.floor(r() * tints.length)],
    };
  });
}

function layoutPlanets(items: RailItem[], order: string[]): Planet[] {
  const byId = new Map(items.map((x) => [x.project.id, x]));
  const list = order.map((id) => byId.get(id)).filter((x): x is RailItem => !!x);
  const n = Math.max(list.length, 1);
  return list.map((x, i) => {
    const a = (i / n) * Math.PI * 2;
    const ringR = i % 2 ? 1.12 : 0.92; // alternate radii for depth
    const attn = x.attention[0];
    return {
      id: x.project.id,
      name: x.project.name,
      color: x.color,
      rgb: hexRgb(x.color),
      attn: attn ? ATTENTION[attn.kind].color : x.failing ? "#fb923c" : null,
      attnShort: attn ? ATTENTION[attn.kind].short : x.failing ? "Blocked" : null,
      agents: x.agents,
      failing: x.failing,
      lastMs: x.project.last_activity ? Date.parse(x.project.last_activity) : NaN,
      wx: Math.cos(a) * ringR,
      wy: Math.sin(i * 2.399) * 0.16,
      wz: Math.sin(a) * ringR,
    };
  });
}

/** World radius from activity: recent activity and running agents make a planet bigger. */
function planetRadius(p: Planet, now: number) {
  const ageH = Number.isFinite(p.lastMs) ? Math.max(0, (now - p.lastMs) / 3_600_000) : 72;
  const recency = Math.exp(-ageH / 8);
  return 0.055 + 0.045 * recency + 0.02 * Math.min(p.agents, 3) + (p.attn ? 0.008 : 0);
}

export function Constellation() {
  // archived projects live in the "Archived" list under the constellation, not in the sky
  const all = useRailItems();
  const items = useMemo(() => all.filter((x) => !x.archived), [all]);
  const allProjects = useStore((s) => s.projects);
  const projects = useMemo(() => allProjects.filter((p) => p.status !== "ARCHIVED"), [allProjects]);
  const mode = useStore((s) => s.mode);
  const agentsRunning = useStore((s) => s.agents.filter(isAgentActive).length);
  const { full, level } = useEffects();
  const router = useRouter();

  const wrapRef = useRef<HTMLDivElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const tipRef = useRef<HTMLDivElement>(null);
  const [hoverId, setHoverId] = useState<string | null>(null);

  const order = useMemo(() => projects.map((p) => p.id), [projects]);
  const planets = useMemo(() => layoutPlanets(items, order), [items, order]);

  // mutable scene state shared with the render loop
  const scene = useRef({
    planets: [] as Planet[],
    running: 0,
    hover: null as string | null,
    yaw: 0.6,
    pitch: 0.42,
    dist: 3.4,
    vyaw: 0,
    vpitch: 0,
    dragging: false,
    t: 0,
    born: 0,
    proj: [] as Projected[],
    redraw: () => {},
  });

  useEffect(() => {
    scene.current.planets = planets;
    scene.current.running = agentsRunning;
    scene.current.redraw();
  }, [planets, agentsRunning]);

  useEffect(() => {
    scene.current.hover = hoverId;
    scene.current.redraw();
  }, [hoverId]);

  useEffect(() => {
    const canvas = canvasRef.current;
    const wrap = wrapRef.current;
    if (!canvas || !wrap) return;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;
    const S = scene.current;
    const animate = level === "full";
    const stars = makeStars(animate ? 320 : 220);
    const font = getComputedStyle(document.body).fontFamily || "system-ui, sans-serif";
    const monoVar = getComputedStyle(document.documentElement).getPropertyValue("--font-geist-mono").trim();
    const mono = monoVar ? `${monoVar}, ui-monospace, monospace` : "ui-monospace, monospace";
    let w = 0;
    let h = 0;
    let dpr = 1;
    let raf = 0;
    let last = 0;
    let pending = false;
    S.born = animate ? 0 : -10;

    const resize = () => {
      const r = wrap.getBoundingClientRect();
      w = Math.max(1, r.width);
      h = Math.max(1, r.height);
      dpr = Math.min(2, window.devicePixelRatio || 1);
      canvas.width = Math.round(w * dpr);
      canvas.height = Math.round(h * dpr);
      canvas.style.width = `${w}px`;
      canvas.style.height = `${h}px`;
    };

    const draw = () => {
      const now = Date.now();
      const t = S.t;
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.clearRect(0, 0, w, h);
      const cx = w / 2;
      const cy = h / 2 - 12;
      // scale so the ring fits horizontally and vertically (with label room)
      const s0 = Math.min((w * 0.36) / 1.15, (h * 0.3) / (1.15 * Math.sin(S.pitch) + 0.35));
      const f = s0 * 3.4;
      const cyw = Math.cos(S.yaw);
      const syw = Math.sin(S.yaw);
      const cp = Math.cos(S.pitch);
      const sp = Math.sin(S.pitch);
      const project = (x: number, y: number, z: number) => {
        const x1 = x * cyw - z * syw;
        const z1 = x * syw + z * cyw;
        const y2 = y * cp - z1 * sp;
        const z2 = y * sp + z1 * cp;
        const zc = z2 + S.dist;
        const k = f / Math.max(0.05, zc);
        return { sx: cx + x1 * k, sy: cy + y2 * k, k, zc };
      };

      // nebula wash
      const neb = ctx.createRadialGradient(cx, cy, 0, cx, cy, Math.max(w, h) * 0.6);
      neb.addColorStop(0, "rgba(124,156,255,0.055)");
      neb.addColorStop(0.45, "rgba(140,110,255,0.022)");
      neb.addColorStop(1, "rgba(0,0,0,0)");
      ctx.fillStyle = neb;
      ctx.fillRect(0, 0, w, h);

      // background stars (rotate at a fraction of the camera so they feel distant)
      const sy0 = Math.cos(S.yaw * 0.35);
      const sy1 = Math.sin(S.yaw * 0.35);
      for (const st of stars) {
        const x1 = st.x * sy0 - st.z * sy1;
        const z1 = st.x * sy1 + st.z * sy0;
        const y2 = st.y * cp - z1 * sp;
        const z2 = st.y * sp + z1 * cp;
        const zc = z2 + 3.4;
        if (zc < 0.5) continue;
        const k = (f * 0.55) / zc;
        const px = cx + x1 * k;
        const py = cy + y2 * k;
        if (px < -2 || py < -2 || px > w + 2 || py > h + 2) continue;
        const tw = animate ? 0.55 + 0.45 * Math.sin(t * st.speed + st.phase) : 0.8;
        const a = st.base * tw;
        ctx.fillStyle = rgba(st.tint, a);
        const sz = st.size * Math.min(1.6, 6 / zc);
        if (sz < 0.9) ctx.fillRect(px, py, sz * 1.4, sz * 1.4);
        else {
          ctx.beginPath();
          ctx.arc(px, py, sz, 0, Math.PI * 2);
          ctx.fill();
        }
      }

      const intro = animate ? Math.min(1, Math.max(0, (t - S.born) / 1.6)) : 1;
      const ease = 1 - (1 - intro) ** 3;

      // orbit guide ellipse
      ctx.beginPath();
      for (let i = 0; i <= 96; i++) {
        const a = (i / 96) * Math.PI * 2;
        const p = project(Math.cos(a) * 1.02 * ease, 0, Math.sin(a) * 1.02 * ease);
        if (i) ctx.lineTo(p.sx, p.sy);
        else ctx.moveTo(p.sx, p.sy);
      }
      ctx.strokeStyle = "rgba(255,255,255,0.045)";
      ctx.setLineDash([2, 6]);
      ctx.lineWidth = 1;
      ctx.stroke();
      ctx.setLineDash([]);

      const core = project(0, 0, 0);
      const proj = S.planets.map((p) => {
        const q = project(p.wx * ease, p.wy * ease, p.wz * ease);
        return { p, ...q, r: Math.max(2.5, planetRadius(p, now) * q.k) };
      });
      const hover = S.hover;

      // connection lines: core spokes + ring neighbours; light up around the hovered planet
      ctx.lineWidth = 1;
      proj.forEach((a, i) => {
        const lit = hover === a.p.id;
        const dimmed = hover && !lit;
        const g = ctx.createLinearGradient(core.sx, core.sy, a.sx, a.sy);
        g.addColorStop(0, rgba(CORE, lit ? 0.5 : 0.1));
        g.addColorStop(1, rgba(a.p.rgb, lit ? 0.75 : dimmed ? 0.06 : a.p.agents ? 0.22 : 0.1));
        ctx.strokeStyle = g;
        ctx.lineWidth = lit ? 1.4 : 1;
        ctx.beginPath();
        ctx.moveTo(core.sx, core.sy);
        ctx.lineTo(a.sx, a.sy);
        ctx.stroke();
        if (proj.length > 2) {
          const b = proj[(i + 1) % proj.length];
          const on = hover === a.p.id || hover === b.p.id;
          const g2 = ctx.createLinearGradient(a.sx, a.sy, b.sx, b.sy);
          g2.addColorStop(0, rgba(a.p.rgb, on ? 0.45 : 0.06));
          g2.addColorStop(1, rgba(b.p.rgb, on ? 0.45 : 0.06));
          ctx.strokeStyle = g2;
          ctx.lineWidth = 1;
          ctx.beginPath();
          ctx.moveTo(a.sx, a.sy);
          ctx.lineTo(b.sx, b.sy);
          ctx.stroke();
        }
        // data pulse travelling out to planets with running agents
        if (animate && a.p.agents > 0) {
          for (let j = 0; j < Math.min(a.p.agents, 2); j++) {
            const u = (t * 0.45 + j * 0.5 + i * 0.17) % 1;
            const px = core.sx + (a.sx - core.sx) * u;
            const py = core.sy + (a.sy - core.sy) * u;
            const pg = ctx.createRadialGradient(px, py, 0, px, py, 5);
            pg.addColorStop(0, rgba(mix(a.p.rgb, WHITE, 0.5), 0.9 * Math.sin(u * Math.PI)));
            pg.addColorStop(1, rgba(a.p.rgb, 0));
            ctx.fillStyle = pg;
            ctx.fillRect(px - 5, py - 5, 10, 10);
          }
        }
      });

      // depth-sorted bodies: far first (the core sorts in with the planets)
      type Body = { kind: "core"; zc: number } | { kind: "planet"; zc: number; q: (typeof proj)[number] };
      const bodies: Body[] = [{ kind: "core", zc: core.zc }, ...proj.map((q) => ({ kind: "planet" as const, zc: q.zc, q }))];
      bodies.sort((a, b) => b.zc - a.zc);

      const out: Projected[] = [];
      for (const b of bodies) {
        if (b.kind === "core") {
          const cr = 0.11 * core.k;
          const pulse = animate && S.running ? 1 + 0.08 * Math.sin(t * 2) : 1;
          const halo = ctx.createRadialGradient(core.sx, core.sy, 0, core.sx, core.sy, cr * 4.5 * pulse);
          halo.addColorStop(0, rgba(CORE, S.running ? 0.32 : 0.2));
          halo.addColorStop(0.4, rgba(CORE, 0.07));
          halo.addColorStop(1, rgba(CORE, 0));
          ctx.fillStyle = halo;
          ctx.beginPath();
          ctx.arc(core.sx, core.sy, cr * 4.5 * pulse, 0, Math.PI * 2);
          ctx.fill();
          const body = ctx.createRadialGradient(core.sx - cr * 0.3, core.sy - cr * 0.3, 0, core.sx, core.sy, cr);
          body.addColorStop(0, "rgba(255,255,255,0.95)");
          body.addColorStop(0.35, rgba(mix(CORE, WHITE, 0.4), 0.9));
          body.addColorStop(1, rgba(CORE, 0.55));
          ctx.fillStyle = body;
          ctx.beginPath();
          ctx.arc(core.sx, core.sy, cr, 0, Math.PI * 2);
          ctx.fill();
          continue;
        }
        const { p, sx, sy, r, zc } = b.q;
        const depthA = Math.max(0.35, Math.min(1, 1.55 - (zc - S.dist) * 0.6)) * ease;
        const isHover = hover === p.id;
        const dim = !!hover && !isHover;
        const alpha = depthA * (dim ? 0.55 : 1);

        // attention glow (pulsing), else a soft activity glow
        const glowColor = p.attn ? hexRgb(p.attn) : p.rgb;
        const gStrength = p.attn ? 0.42 : p.agents ? 0.26 : isHover ? 0.22 : 0.08;
        const breathe = animate && (p.attn || p.agents) ? 0.75 + 0.25 * Math.sin(t * 2.2 + sx * 0.01) : 1;
        const gr = r * (p.attn ? 3.6 : 2.8) * (animate && p.attn ? 0.95 + 0.08 * Math.sin(t * 2.2) : 1);
        const glow = ctx.createRadialGradient(sx, sy, r * 0.6, sx, sy, gr);
        glow.addColorStop(0, rgba(glowColor, gStrength * breathe * alpha));
        glow.addColorStop(1, rgba(glowColor, 0));
        ctx.fillStyle = glow;
        ctx.beginPath();
        ctx.arc(sx, sy, gr, 0, Math.PI * 2);
        ctx.fill();

        // ring for running agents (back half)
        const ringTilt = -0.38;
        if (p.agents > 0) {
          ctx.strokeStyle = rgba(p.rgb, 0.35 * alpha);
          ctx.lineWidth = Math.max(1, r * 0.12);
          ctx.beginPath();
          ctx.ellipse(sx, sy, r * 1.75, r * 0.5, ringTilt, Math.PI, Math.PI * 2);
          ctx.stroke();
        }

        // lit sphere: highlight faces the core
        let lx = core.sx - sx;
        let ly = core.sy - sy;
        const ll = Math.hypot(lx, ly) || 1;
        lx /= ll;
        ly /= ll;
        const hx = sx + (lx * 0.42 - 0.12) * r;
        const hy = sy + (ly * 0.42 - 0.22) * r;
        const body = ctx.createRadialGradient(hx, hy, r * 0.05, sx, sy, r * 1.05);
        body.addColorStop(0, rgba(mix(p.rgb, WHITE, 0.55), alpha));
        body.addColorStop(0.45, rgba(p.rgb, alpha * 0.95));
        body.addColorStop(1, rgba(mix(p.rgb, VOID, 0.82), alpha));
        ctx.fillStyle = body;
        ctx.beginPath();
        ctx.arc(sx, sy, r, 0, Math.PI * 2);
        ctx.fill();
        // atmosphere rim
        ctx.strokeStyle = rgba(p.attn ? hexRgb(p.attn) : mix(p.rgb, WHITE, 0.3), (isHover ? 0.9 : 0.35) * alpha);
        ctx.lineWidth = isHover ? 1.5 : 1;
        ctx.beginPath();
        ctx.arc(sx, sy, r + 0.5, 0, Math.PI * 2);
        ctx.stroke();

        // ring front half + moons (one per running agent)
        if (p.agents > 0) {
          ctx.strokeStyle = rgba(mix(p.rgb, WHITE, 0.2), 0.6 * alpha);
          ctx.lineWidth = Math.max(1, r * 0.12);
          ctx.beginPath();
          ctx.ellipse(sx, sy, r * 1.75, r * 0.5, ringTilt, 0, Math.PI);
          ctx.stroke();
          for (let j = 0; j < Math.min(p.agents, 4); j++) {
            const a = (animate ? t * 1.1 : 0.8) + (j * Math.PI * 2) / Math.min(p.agents, 4);
            const ex = r * 1.75 * Math.cos(a);
            const ey = r * 0.5 * Math.sin(a);
            const mx = sx + ex * Math.cos(ringTilt) - ey * Math.sin(ringTilt);
            const my = sy + ex * Math.sin(ringTilt) + ey * Math.cos(ringTilt);
            if (Math.sin(a) < 0 && Math.hypot(mx - sx, my - sy) < r) continue; // behind the planet
            ctx.fillStyle = rgba(mix(p.rgb, WHITE, 0.7), alpha);
            ctx.beginPath();
            ctx.arc(mx, my, Math.max(1.4, r * 0.13), 0, Math.PI * 2);
            ctx.fill();
          }
        }

        // labels
        const la = Math.max(0.25, alpha) * (dim ? 0.6 : 1);
        ctx.textAlign = "center";
        ctx.textBaseline = "top";
        ctx.font = `${isHover ? 500 : 400} 12.5px ${font}`;
        ctx.fillStyle = `rgba(255,255,255,${(isHover ? 0.95 : 0.78) * la})`;
        const ly0 = sy + r * (p.agents ? 1.05 : 1) + 9;
        ctx.fillText(p.name, sx, ly0);
        ctx.font = `10px ${mono}`;
        if (p.attnShort && p.attn) {
          ctx.fillStyle = rgba(hexRgb(p.attn), 0.95 * la);
          ctx.fillText(p.attnShort.toLowerCase(), sx, ly0 + 16);
        } else if (p.agents) {
          ctx.fillStyle = rgba(p.rgb, 0.8 * la);
          ctx.fillText(`${p.agents} running`, sx, ly0 + 16);
        } else if (Number.isFinite(p.lastMs)) {
          ctx.fillStyle = `rgba(255,255,255,${0.3 * la})`;
          ctx.fillText(relTime(new Date(p.lastMs).toISOString(), now), sx, ly0 + 16);
        }

        out.push({ id: p.id, sx, sy, r, depth: zc });
        if (isHover && tipRef.current) {
          tipRef.current.style.transform = `translate(${Math.round(sx)}px, ${Math.round(sy - r - 14)}px)`;
        }
      }
      S.proj = out;
    };

    const frame = (ts: number) => {
      raf = 0;
      const dt = last ? Math.min(0.05, (ts - last) / 1000) : 0;
      last = ts;
      S.t += dt;
      if (!S.dragging) {
        if (animate) S.yaw += dt * 0.045 + S.vyaw;
        else S.yaw += S.vyaw;
        S.pitch = Math.max(0.08, Math.min(1.15, S.pitch + S.vpitch));
        S.vyaw *= 0.92;
        S.vpitch *= 0.92;
        if (Math.abs(S.vyaw) < 1e-5) S.vyaw = 0;
        if (Math.abs(S.vpitch) < 1e-5) S.vpitch = 0;
      }
      draw();
      if (document.visibilityState === "visible" && (animate || S.vyaw || S.vpitch)) raf = requestAnimationFrame(frame);
      else last = 0;
    };
    const kick = () => {
      if (!raf && document.visibilityState === "visible") raf = requestAnimationFrame(frame);
    };
    // on-demand redraw (subtle mode, data changes)
    S.redraw = () => {
      if (pending) return;
      pending = true;
      requestAnimationFrame(() => {
        pending = false;
        if (!raf) draw();
      });
    };

    resize();
    draw();
    kick();

    const ro = new ResizeObserver(() => {
      resize();
      draw();
    });
    ro.observe(wrap);
    const onVis = () => {
      if (document.visibilityState === "visible") {
        last = 0;
        kick();
      } else if (raf) {
        cancelAnimationFrame(raf);
        raf = 0;
      }
    };
    document.addEventListener("visibilitychange", onVis);

    // interaction
    let down: { x: number; y: number; moved: boolean; id: number } | null = null;
    const hit = (x: number, y: number) => {
      let best: Projected | null = null;
      for (const p of S.proj) {
        // last drawn = nearest, so later entries win ties
        if (Math.hypot(p.sx - x, p.sy - y) <= Math.max(p.r + 6, 14)) best = p;
      }
      return best?.id ?? null;
    };
    const local = (e: PointerEvent | WheelEvent) => {
      const r = canvas.getBoundingClientRect();
      return { x: e.clientX - r.left, y: e.clientY - r.top };
    };
    const onDown = (e: PointerEvent) => {
      const { x, y } = local(e);
      down = { x, y, moved: false, id: e.pointerId };
    };
    const onMove = (e: PointerEvent) => {
      const { x, y } = local(e);
      if (down && e.buttons) {
        const dx = x - down.x;
        const dy = y - down.y;
        if (!down.moved && Math.hypot(dx, dy) > 4) {
          down.moved = true;
          S.dragging = true;
          canvas.setPointerCapture(down.id);
          S.hover = null;
          setHoverId(null);
        }
        if (down.moved) {
          S.yaw += dx * 0.006;
          S.pitch = Math.max(0.08, Math.min(1.15, S.pitch + dy * 0.004));
          S.vyaw = dx * 0.006 * 0.6;
          S.vpitch = dy * 0.004 * 0.3;
          down.x = x;
          down.y = y;
          if (!animate) S.redraw();
        }
        return;
      }
      const id = hit(x, y);
      canvas.style.cursor = id ? "pointer" : "grab";
      if (id !== S.hover) {
        if (id) play("tick");
        S.hover = id;
        setHoverId(id);
      }
    };
    const onUp = (e: PointerEvent) => {
      const wasDrag = down?.moved;
      down = null;
      S.dragging = false;
      if (canvas.hasPointerCapture(e.pointerId)) canvas.releasePointerCapture(e.pointerId);
      if (wasDrag) {
        last = 0;
        kick();
        return;
      }
      const { x, y } = local(e);
      const id = hit(x, y);
      if (id) {
        play("pop");
        router.push(`/projects/${id}`);
      }
    };
    const onLeave = () => {
      if (!S.dragging) {
        S.hover = null;
        setHoverId(null);
      }
    };
    const onWheel = (e: WheelEvent) => {
      e.preventDefault();
      S.dist = Math.max(2.1, Math.min(6.5, S.dist * Math.exp(e.deltaY * 0.0012)));
      if (!raf) S.redraw();
    };
    canvas.addEventListener("pointerdown", onDown);
    canvas.addEventListener("pointermove", onMove);
    canvas.addEventListener("pointerup", onUp);
    canvas.addEventListener("pointercancel", onUp);
    canvas.addEventListener("pointerleave", onLeave);
    canvas.addEventListener("wheel", onWheel, { passive: false });

    return () => {
      if (raf) cancelAnimationFrame(raf);
      ro.disconnect();
      document.removeEventListener("visibilitychange", onVis);
      canvas.removeEventListener("pointerdown", onDown);
      canvas.removeEventListener("pointermove", onMove);
      canvas.removeEventListener("pointerup", onUp);
      canvas.removeEventListener("pointercancel", onUp);
      canvas.removeEventListener("pointerleave", onLeave);
      canvas.removeEventListener("wheel", onWheel);
      S.redraw = () => {};
    };
  }, [level, router]);

  const hovered = hoverId ? items.find((x) => x.project.id === hoverId) : undefined;

  return (
    <div ref={wrapRef} className="relative h-full w-full overflow-hidden">
      <canvas ref={canvasRef} className="absolute inset-0 block touch-none select-none" style={{ cursor: "grab" }} aria-hidden />

      {/* keyboard / screen reader access to the same planets */}
      <ul className="sr-only">
        {projects.map((p) => (
          <li key={p.id}>
            <Link href={`/projects/${p.id}`}>{p.name}</Link>
          </li>
        ))}
      </ul>

      <div ref={tipRef} className="pointer-events-none absolute top-0 left-0 z-20">
        <AnimatePresence>{hovered && <PlanetCard key={hovered.project.id} item={hovered} animate={full} />}</AnimatePresence>
      </div>

      {!projects.length && mode !== "connecting" && (
        <div className="absolute inset-x-0 bottom-6 text-center text-sm text-white/35">
          {allProjects.length ? "Every project is archived." : "No projects registered yet."}
        </div>
      )}
      <div className="pointer-events-none absolute bottom-3 left-4 font-mono text-[10px] tracking-wide text-white/20">
        drag to rotate · scroll to zoom · click a planet
      </div>
    </div>
  );
}

function PlanetCard({ item, animate }: { item: RailItem; animate: boolean }) {
  const now = useNow();
  const p = item.project;
  const a = item.attention[0];
  return (
    <motion.div
      initial={animate ? { opacity: 0, y: 4, scale: 0.97 } : false}
      animate={{ opacity: 1, y: 0, scale: 1 }}
      exit={{ opacity: 0, transition: { duration: 0.08 } }}
      transition={{ duration: 0.14 }}
      className="absolute bottom-0 left-0 w-60 -translate-x-1/2 rounded-xl border border-white/10 bg-[#0f1117]/92 p-3 shadow-2xl backdrop-blur"
    >
      <div className="flex items-center gap-2">
        <span className="size-2 rounded-full" style={{ background: item.color, boxShadow: `0 0 8px ${item.color}` }} />
        <span className="truncate text-sm text-white">{p.name}</span>
        <span className="ml-auto font-mono text-[10px]" style={{ color: PROJECT_STATUS_COLOR[p.status] }}>
          {p.status.toLowerCase()}
        </span>
      </div>
      {p.description && <p className="mt-1.5 line-clamp-2 text-[11.5px] leading-snug text-white/45">{p.description}</p>}
      {a && (
        <div className="mt-2 rounded-md border px-2 py-1 text-[11px] leading-snug" style={{ borderColor: `${ATTENTION[a.kind].color}33`, color: ATTENTION[a.kind].color }}>
          <span className="font-medium">{ATTENTION[a.kind].label}</span>
          <span className="line-clamp-2 text-white/55">{a.message}</span>
        </div>
      )}
      <div className="mt-2 flex items-center gap-2 font-mono text-[10.5px] text-white/40">
        <span style={item.agents ? { color: item.color } : undefined}>
          {item.agents} agent{item.agents === 1 ? "" : "s"}
          {item.percent != null ? ` · ${Math.round(item.percent)}%` : ""}
        </span>
        <span>·</span>
        <span>{p.active_tasks} tasks</span>
        <span className="ml-auto">{relTime(p.last_activity, now)}</span>
      </div>
    </motion.div>
  );
}
