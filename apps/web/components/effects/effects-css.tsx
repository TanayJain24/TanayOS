"use client";

// Keyframes shared by the agent effects (moons, breathing glow, typing caret). Rendered as a React 19
// hoisted <style href> so it's injected once however many components include it. Kept here (not in
// globals.css) so the effects stay self-contained.

import { useSyncExternalStore } from "react";

const CSS = `
@keyframes tos-orbit { from { transform: rotate(0deg) } to { transform: rotate(360deg) } }
@keyframes tos-breathe { 0%,100% { opacity: .38; transform: scale(.94) } 50% { opacity: 1; transform: scale(1.07) } }
@keyframes tos-breathe-soft { 0%,100% { opacity: .62; transform: scale(.98) } 50% { opacity: .95; transform: scale(1.03) } }
@keyframes tos-flash { 0% { opacity: 0; transform: scale(.85) } 18% { opacity: 1 } 100% { opacity: 0; transform: scale(1.55) } }
@keyframes tos-caret { 0%,49% { opacity: 1 } 50%,100% { opacity: 0 } }
@keyframes tos-twinkle { 0%,100% { opacity: .75 } 50% { opacity: 1 } }
.tos-orbit { animation: tos-orbit var(--tos-dur, 8s) linear infinite; animation-delay: var(--tos-delay, 0s) }
.tos-breathe { animation: tos-breathe var(--tos-dur, 2.4s) ease-in-out infinite }
.tos-breathe-soft { animation: tos-breathe-soft var(--tos-dur, 3.2s) ease-in-out infinite }
.tos-flash { animation: tos-flash .9s cubic-bezier(.2,.7,.3,1) forwards }
.tos-caret { animation: tos-caret 1s steps(1) infinite }
.tos-twinkle { animation: tos-twinkle 1.6s ease-in-out infinite }
.tos-paused, .tos-paused * { animation-play-state: paused !important }
@media (prefers-reduced-motion: reduce) {
  .tos-orbit, .tos-breathe, .tos-breathe-soft, .tos-twinkle { animation: none }
}
`;

export function EffectsStyles() {
  return (
    <style href="tanayos-agent-effects" precedence="default">
      {CSS}
    </style>
  );
}

const subscribe = (cb: () => void) => {
  document.addEventListener("visibilitychange", cb);
  return () => document.removeEventListener("visibilitychange", cb);
};

/** False while the tab is hidden: effects pause their loops / CSS animations. */
export function usePageVisible(): boolean {
  return useSyncExternalStore(
    subscribe,
    () => document.visibilityState !== "hidden",
    () => true,
  );
}
