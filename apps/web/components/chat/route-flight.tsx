"use client";

// Routing animation: when TanayOS files an exchange into another topic chat (a new move chip), a ghost of the
// user's bubble flies from where it was to that topic's folder in the sidebar, the folder pulses on arrival
// and "whoosh" plays. Undo flies it back from the folder to the composer. Watches the store, so it covers
// auto-moves, "Move there" suggestions, and Undo from the chip or the toast without touching lib/actions.

import { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { AnimatePresence, motion } from "framer-motion";
import { useEffectsStore, useMounted } from "@/lib/effects";
import { play } from "@/lib/sound";
import { useStore, type MoveChip } from "@/lib/store";
import { topicInfo } from "@/lib/topics";
import type { ChatMessage } from "@/lib/types";

const PULSE = "tanayos:folder-pulse";

export function pulseFolder(topic: string) {
  window.dispatchEvent(new CustomEvent(PULSE, { detail: { topic } }));
}

/** Nonce that bumps whenever this topic's folder should pulse (sidebar). */
export function useFolderPulse(topic: string): number {
  const [n, setN] = useState(0);
  useEffect(() => {
    const on = (e: Event) => {
      if ((e as CustomEvent<{ topic: string }>).detail?.topic === topic) setN((x) => x + 1);
    };
    window.addEventListener(PULSE, on);
    return () => window.removeEventListener(PULSE, on);
  }, [topic]);
  return n;
}

interface Box {
  x: number;
  y: number;
  w: number;
  h: number;
}
interface Flight {
  id: number;
  text: string;
  from: Box;
  to: Box;
  color: string;
  topic: string;
  back: boolean;
  full: boolean;
}

const visible = (el: Element | null): el is HTMLElement => {
  if (!el) return false;
  const r = el.getBoundingClientRect();
  return r.width > 0 && r.height > 0 && r.bottom > 0 && r.top < window.innerHeight && r.right > 0 && r.left < window.innerWidth;
};
const boxOf = (el: Element): Box => {
  const r = el.getBoundingClientRect();
  return { x: r.left, y: r.top, w: r.width, h: r.height };
};

function folderBox(topic: string): Box {
  const folder = [...document.querySelectorAll(`[data-topic-folder="${CSS.escape(topic)}"]`)].find(visible);
  if (folder) return boxOf(folder);
  const side = [...document.querySelectorAll("[data-sidebar-root]")].find(visible);
  if (side) {
    const b = boxOf(side);
    return { x: b.x + b.w / 2 - 10, y: b.y + Math.min(260, b.h / 3), w: 20, h: 20 };
  }
  return { x: -30, y: window.innerHeight * 0.35, w: 20, h: 20 };
}

function sourceBubble(): { box: Box; text: string } | null {
  const root = document.querySelector("[data-chat-root]") ?? document;
  const bubbles = [...root.querySelectorAll('[data-chat-bubble="user"]')].filter(visible);
  const last = bubbles[bubbles.length - 1];
  if (last) return { box: boxOf(last), text: last.textContent ?? "" };
  const composer = root.querySelector("[data-chat-composer]");
  if (visible(composer)) {
    const b = boxOf(composer);
    return { box: { x: b.x + b.w - 260, y: b.y, w: 240, h: 40 }, text: "" };
  }
  return null;
}

function composerBox(): Box {
  const c = [...document.querySelectorAll("[data-chat-composer]")].find(visible);
  if (c) {
    const b = boxOf(c);
    return { x: b.x + b.w - 260, y: b.y - 50, w: 240, h: 40 };
  }
  return { x: window.innerWidth / 2 - 120, y: window.innerHeight - 140, w: 240, h: 40 };
}

/** The user message of an exchange (by id, else the user message right before the reply). */
function exchangeText(chat: ChatMessage[], chip: MoveChip, replyId: string): string {
  if (chip.userId) {
    const u = chat.find((m) => m.id === chip.userId);
    if (u) return u.content;
  }
  const i = chat.findIndex((m) => m.id === replyId);
  for (let j = i - 1; j >= 0; j--) if (chat[j].role === "user") return chat[j].content;
  return "";
}

const effectsLevel = () => {
  const l = useEffectsStore.getState().level;
  const reduced = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
  return reduced && l === "full" ? "subtle" : l;
};

export function RouteFlightLayer() {
  const [flights, setFlights] = useState<Flight[]>([]);
  const mounted = useMounted();

  useEffect(() => {
    let undo: { chip: MoveChip; text: string; at: number } | null = null;
    let seq = 0;
    const launch = (f: Omit<Flight, "id" | "full">) => {
      const level = effectsLevel();
      if (level === "off") {
        if (!f.back) pulseFolder(f.topic);
        return;
      }
      setFlights((list) => [...list, { ...f, id: ++seq, full: level === "full" }]);
    };
    return useStore.subscribe((s, prev) => {
      if (s.moveChips !== prev.moveChips) {
        for (const [id, chip] of Object.entries(s.moveChips)) {
          if (prev.moveChips[id]) continue;
          // runs synchronously inside the store update: the old chat is still on screen
          const src = sourceBubble();
          const color = topicInfo(chip.topic, s.projects, s.topics).color;
          play("whoosh");
          if (src) launch({ text: src.text || exchangeText(prev.chat, chip, id), from: src.box, to: folderBox(chip.topic), color, topic: chip.topic, back: false });
          else pulseFolder(chip.topic);
        }
        for (const [id, chip] of Object.entries(prev.moveChips)) {
          if (!s.moveChips[id]) undo = { chip, text: exchangeText(prev.chat, chip, id), at: Date.now() };
        }
      }
      // Undo = the chip disappears and the user is taken back to the chat they sent it from ("Keep here" stays put)
      if (undo && s.activeConversation !== prev.activeConversation) {
        const u = undo;
        undo = null;
        if (s.activeConversation === u.chip.from && Date.now() - u.at < 6000) {
          play("whoosh");
          const color = topicInfo(u.chip.topic, s.projects, s.topics).color;
          launch({ text: u.text, from: folderBox(u.chip.topic), to: composerBox(), color, topic: u.chip.topic, back: true });
        }
      }
    });
  }, []);

  if (!mounted) return null;
  return createPortal(
    <div aria-hidden className="pointer-events-none fixed inset-0 z-[80]">
      <AnimatePresence>
        {flights.map((f) => (
          <Ghost
            key={f.id}
            flight={f}
            onDone={() => {
              setFlights((list) => list.filter((x) => x.id !== f.id));
              if (!f.back) pulseFolder(f.topic);
            }}
          />
        ))}
      </AnimatePresence>
    </div>,
    document.body,
  );
}

function Ghost({ flight: f, onDone }: { flight: Flight; onDone: () => void }) {
  const w = Math.min(Math.max(f.from.w, f.back ? 160 : 60), 420);
  const h = Math.min(Math.max(f.from.h, 34), 120);
  // centre-to-centre, scaling around the centre
  const fx0 = f.from.x + f.from.w / 2 - w / 2;
  const fy0 = f.from.y + f.from.h / 2 - h / 2;
  const tx = f.to.x + f.to.w / 2 - w / 2;
  const ty = f.to.y + f.to.h / 2 - h / 2;
  const small = Math.max(0.08, Math.min(0.2, 22 / w));
  const lift = Math.min(160, Math.abs(fx0 - tx) * 0.25 + 40);
  const midX = fx0 + (tx - fx0) * 0.45;
  const midY = Math.min(fy0, ty) - lift;
  const out = !f.back;
  const anim = f.full
    ? {
        x: [fx0, midX, tx],
        y: [fy0, midY, ty],
        scale: out ? [1, 0.62, small] : [small, 0.62, 1],
        opacity: out ? [1, 0.95, 0.15] : [0.3, 1, 0.85],
        rotate: out ? [0, -4, -10] : [-10, -4, 0],
      }
    : { x: [fx0, tx], y: [fy0, ty], scale: out ? [1, small] : [small, 1], opacity: out ? [0.9, 0] : [0.4, 0.8] };
  const done = useRef(false);
  return (
    <motion.div
      className="absolute top-0 left-0 overflow-hidden rounded-2xl rounded-br-md border px-3.5 py-2 text-sm text-white/90"
      style={{
        width: w,
        height: h,
        background: "rgb(13 15 22 / 0.92)",
        borderColor: `${f.color}66`,
        boxShadow: `0 0 0 1px ${f.color}22, 0 12px 40px -8px ${f.color}88`,
        transformOrigin: "50% 50%",
        willChange: "transform, opacity",
      }}
      initial={false}
      animate={anim}
      exit={{ opacity: 0 }}
      transition={{ duration: f.full ? 0.78 : 0.45, ease: [0.55, 0.05, 0.3, 1], times: f.full ? [0, 0.45, 1] : undefined }}
      onAnimationComplete={() => {
        if (done.current) return;
        done.current = true;
        onDone();
      }}
    >
      <span className="line-clamp-3 whitespace-pre-wrap">{f.text}</span>
    </motion.div>
  );
}
