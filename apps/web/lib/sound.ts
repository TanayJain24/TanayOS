"use client";

// Tiny synthesized sounds (Web Audio, no audio files). Silent unless the user turned Sounds on in
// Settings. Browsers only allow audio after a user gesture; calls before that are dropped quietly.

import { useEffectsStore } from "./effects";

export type SoundName =
  | "chime" // task done
  | "pop" // verify ✓ / small confirm
  | "thud" // verify ✗ / error
  | "tick" // UI tick (palette move)
  | "boot" // startup sequence
  | "whoosh" // message moved to another chat
  | "marble" // Pantheon theme accent
  | "rev" // Racing theme accent (engine rev)
  | "celebrate"; // promote to production

let ctx: AudioContext | null = null;

function audio(): AudioContext | null {
  if (typeof window === "undefined") return null;
  try {
    ctx ??= new (window.AudioContext || (window as unknown as { webkitAudioContext: typeof AudioContext }).webkitAudioContext)();
    if (ctx.state === "suspended") void ctx.resume();
    return ctx;
  } catch {
    return null;
  }
}

function tone(a: AudioContext, freq: number, start: number, dur: number, type: OscillatorType, gain: number, glideTo?: number) {
  const o = a.createOscillator();
  const g = a.createGain();
  o.type = type;
  o.frequency.setValueAtTime(freq, start);
  if (glideTo) o.frequency.exponentialRampToValueAtTime(glideTo, start + dur);
  g.gain.setValueAtTime(0.0001, start);
  g.gain.exponentialRampToValueAtTime(gain, start + 0.01);
  g.gain.exponentialRampToValueAtTime(0.0001, start + dur);
  o.connect(g).connect(a.destination);
  o.start(start);
  o.stop(start + dur + 0.02);
}

function noise(a: AudioContext, start: number, dur: number, gain: number, from: number, to: number) {
  const len = Math.max(1, Math.floor(a.sampleRate * dur));
  const buf = a.createBuffer(1, len, a.sampleRate);
  const d = buf.getChannelData(0);
  for (let i = 0; i < len; i++) d[i] = Math.random() * 2 - 1;
  const src = a.createBufferSource();
  src.buffer = buf;
  const f = a.createBiquadFilter();
  f.type = "bandpass";
  f.frequency.setValueAtTime(from, start);
  f.frequency.exponentialRampToValueAtTime(to, start + dur);
  const g = a.createGain();
  g.gain.setValueAtTime(gain, start);
  g.gain.exponentialRampToValueAtTime(0.0001, start + dur);
  src.connect(f).connect(g).connect(a.destination);
  src.start(start);
}

/** Play a named sound if Sounds are enabled. Safe to call anywhere (no-ops on the server). */
export function play(name: SoundName) {
  if (!useEffectsStore.getState().sound) return;
  const a = audio();
  if (!a) return;
  const t = a.currentTime + 0.005;
  switch (name) {
    case "chime":
      tone(a, 880, t, 0.5, "sine", 0.08);
      tone(a, 1320, t + 0.09, 0.6, "sine", 0.06);
      break;
    case "pop":
      tone(a, 600, t, 0.12, "triangle", 0.08, 900);
      break;
    case "thud":
      tone(a, 160, t, 0.18, "sine", 0.12, 90);
      break;
    case "tick":
      tone(a, 1800, t, 0.03, "square", 0.015);
      break;
    case "boot":
      [220, 330, 440, 660].forEach((f, i) => tone(a, f, t + i * 0.07, 0.25, "sine", 0.05));
      break;
    case "whoosh":
      noise(a, t, 0.35, 0.08, 400, 3000);
      break;
    case "marble":
      tone(a, 1046, t, 0.35, "sine", 0.06);
      tone(a, 2093, t, 0.12, "triangle", 0.02);
      break;
    case "rev":
      tone(a, 70, t, 0.6, "sawtooth", 0.04, 210);
      noise(a, t, 0.5, 0.03, 200, 900);
      break;
    case "celebrate":
      [523, 659, 784, 1046].forEach((f, i) => tone(a, f, t + i * 0.09, 0.4, "sine", 0.06));
      break;
  }
}
