"use client";

import { motion } from "framer-motion";

export function Core({ x, y, running, projects, size }: { x: number; y: number; running: number; projects: number; size: number }) {
  const compact = size < 128;
  return (
    <motion.div
      className="absolute"
      style={{ left: x, top: y, width: size, height: size, marginLeft: -size / 2, marginTop: -size / 2 }}
      initial={{ opacity: 0, scale: 0.85 }}
      animate={{ opacity: 1, scale: 1 }}
      transition={{ duration: 0.6, ease: "easeOut" }}
    >
      {running > 0 && <div
          className="animate-soft-pulse absolute -inset-10 rounded-full"
          style={{ background: "radial-gradient(circle, rgb(124 156 255 / 0.16) 0%, transparent 68%)" }}
        />}
      <svg viewBox="0 0 100 100" className="animate-orbit-slow absolute inset-0 h-full w-full" aria-hidden>
        <circle cx="50" cy="50" r="48" fill="none" stroke="white" strokeOpacity="0.12" strokeDasharray="1 4" />
      </svg>
      <svg viewBox="0 0 100 100" className="absolute inset-0 h-full w-full" aria-hidden>
        <circle cx="50" cy="50" r="40" fill="#0b0d12" stroke="white" strokeOpacity="0.1" />
        <circle cx="50" cy="50" r="40" fill="none" stroke="#7c9cff" strokeOpacity="0.35" strokeDasharray="6 245" strokeLinecap="round" transform="rotate(-90 50 50)" />
      </svg>
      <div className="absolute inset-0 flex flex-col items-center justify-center">
        {size >= 80 && <div className="font-mono text-[9px] tracking-[0.25em] text-white/35 uppercase">core</div>}
        <div className={compact ? "font-mono text-xl text-white tabular-nums" : "font-mono text-3xl font-light text-white tabular-nums"}>{running}</div>
        <div className={size < 80 ? "hidden" : "font-mono text-[9px] tracking-wider whitespace-nowrap text-white/40"}>
          {running === 1 ? "agent" : "agents"}
          {size >= 96 && <> · {projects} proj</>}
        </div>
      </div>
    </motion.div>
  );
}
