"use client";

// A faint light that follows the mouse over the app background (it sits behind content, so it only shows through
// the transparent areas). One rAF per pointer move at most, no React renders while moving. Hidden on touch
// devices, when the pointer leaves the window, and when effects are off.

import { useEffect, useRef } from "react";
import { useEffects } from "@/lib/effects";

export function CursorGlow() {
  const ref = useRef<HTMLDivElement>(null);
  const { level } = useEffects();

  useEffect(() => {
    const el = ref.current;
    if (!el || level === "off") return;
    if (!window.matchMedia("(hover: hover) and (pointer: fine)").matches) return;
    let raf = 0;
    let x = 0;
    let y = 0;
    const apply = () => {
      raf = 0;
      el.style.transform = `translate3d(${x}px, ${y}px, 0)`;
    };
    const onMove = (e: PointerEvent) => {
      if (e.pointerType === "touch") return;
      x = e.clientX;
      y = e.clientY;
      el.style.opacity = "1";
      if (!raf) raf = requestAnimationFrame(apply);
    };
    const hide = () => {
      el.style.opacity = "0";
    };
    const onOut = (e: MouseEvent) => {
      if (!e.relatedTarget) hide();
    };
    window.addEventListener("pointermove", onMove, { passive: true });
    document.addEventListener("mouseout", onOut);
    window.addEventListener("blur", hide);
    return () => {
      cancelAnimationFrame(raf);
      window.removeEventListener("pointermove", onMove);
      document.removeEventListener("mouseout", onOut);
      window.removeEventListener("blur", hide);
    };
  }, [level]);

  if (level === "off") return null;
  const size = level === "full" ? 560 : 420;
  return (
    <div aria-hidden className="pointer-events-none fixed top-0 left-0" style={{ zIndex: -1 }}>
      <div
        ref={ref}
        className="absolute top-0 left-0 opacity-0 transition-opacity duration-500 will-change-transform"
        style={{ width: 0, height: 0 }}
      >
        <div
          className="absolute rounded-full"
          style={{
            width: size,
            height: size,
            left: -size / 2,
            top: -size / 2,
            background: `radial-gradient(circle, rgb(150 170 255 / ${level === "full" ? 0.07 : 0.045}), rgb(150 170 255 / 0.02) 40%, transparent 68%)`,
          }}
        />
      </div>
    </div>
  );
}
