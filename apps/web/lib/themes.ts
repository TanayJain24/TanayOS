// Per-topic chat themes: what sits behind the messages column when a chat in that topic is open.
// A project's config may provide `theme: {background, accent}` (background = CSS color or image URL/path);
// otherwise the defaults below apply. Every theme is dark — bubbles/composer use translucent dark surfaces on top.

import type { Project } from "./types";
import type { TopicInfo } from "./topics";

export interface ChatTheme {
  /** Stable key for crossfades. */
  key: string;
  mode: "dark";
  /** Solid base color. */
  base: string;
  /** Background image: `cover` = full-bleed (blurred + darkened), `watermark` = centered at a fixed size, faint. */
  image?: {
    src: string;
    fit: "cover" | "watermark";
    blur?: number;
    opacity?: number;
    size?: number;
    /** A logo on a white background: invert it (white → black, linework → light, hue kept) and screen-blend it so the black vanishes. */
    invert?: boolean;
  };
  /** CSS background layered on top (gradients: darkening, tint, vignette). */
  overlay: string;
  accent: string;
  /** True when an image sits behind the text: surfaces get translucent + blurred. */
  rich: boolean;
  /**
   * Animated layer drawn over the backdrop (components/chat/theme-fx.tsx). Every one is cheap (CSS / one small
   * canvas) and respects the effects level: off → nothing, subtle → static or very slow.
   */
  fx?: ThemeFx;
}

/**
 * pantheon: light sweep across the column watermark · racing: motion-blur streaks while an agent runs ·
 * underwater: caustic light + drifting particles · grid: dark grid + faint scanline · track: a racing line that draws itself.
 */
export type ThemeFx = "pantheon" | "racing" | "underwater" | "grid" | "track";

const BASE = "#07080b";
const VIGNETTE = "radial-gradient(ellipse at center, transparent 45%, rgb(0 0 0 / 0.55) 100%)";

/** Built-in themes by topic id. */
const DEFAULTS: Record<string, Omit<ChatTheme, "key">> = {
  pantheon: {
    mode: "dark",
    base: "#061336", // the logo's navy (sampled), so the watermark's square edges disappear
    image: { src: "/themes/pantheon.png", fit: "watermark", opacity: 0.09, size: 300 },
    overlay: `${VIGNETTE}, linear-gradient(180deg, rgb(6 19 54 / 0) 60%, rgb(3 9 28 / 0.6) 100%)`,
    accent: "#e8e4d8",
    rich: true,
    fx: "pantheon",
  },
  "racing-ai": {
    mode: "dark",
    base: "#0a0606",
    image: { src: "/themes/racing-ai.png", fit: "cover", blur: 5, opacity: 1 },
    overlay: `linear-gradient(180deg, rgb(8 6 6 / 0.48) 0%, rgb(8 6 6 / 0.6) 55%, rgb(8 6 6 / 0.78) 100%), ${VIGNETTE}`,
    accent: "#ff4d4d",
    rich: true,
    fx: "racing",
  },
  rov: {
    mode: "dark",
    base: "#03141a", // deep teal / black
    // Purdue ROV logo (black + gold on white): inverted + screen-blended so only the light linework shows
    image: { src: "/themes/rov.png", fit: "watermark", opacity: 0.15, size: 300, invert: true },
    overlay:
      "radial-gradient(ellipse 90% 60% at 50% -15%, rgb(92 225 200 / 0.22), transparent 70%), " +
      "linear-gradient(180deg, rgb(4 52 60 / 0.55) 0%, rgb(2 26 34 / 0.2) 45%, rgb(1 8 14 / 0.85) 100%), " +
      VIGNETTE,
    accent: "#CFB991", // Purdue gold
    rich: true,
    fx: "underwater",
  },
  tanayos: {
    mode: "dark",
    base: "#06070a",
    overlay: `radial-gradient(ellipse 70% 50% at 50% -10%, rgb(201 201 214 / 0.07), transparent 70%), ${VIGNETTE}`,
    accent: "#c9c9d6",
    rich: false,
    fx: "grid",
  },
  "racing-generations": {
    mode: "dark",
    base: "#0b0904",
    overlay: `radial-gradient(ellipse 80% 55% at 50% -10%, rgb(255 195 92 / 0.12), transparent 70%), ${VIGNETTE}`,
    accent: "#ffc35c",
    rich: false,
    fx: "track",
  },
};

/** Aliases: a project id that should look like one of the built-ins (config ids vary between machines). */
const ALIASES: Record<string, string> = {
  "purdue-rov": "rov",
  "purdue_rov": "rov",
  tanay_os: "tanayos",
  "tanay-os": "tanayos",
  racing_generations: "racing-generations",
  "racing-gens": "racing-generations",
  racing_ai: "racing-ai",
};

const isImage = (v: string) => /^(\/|https?:|data:image\/)/.test(v) || /\.(png|jpe?g|webp|avif|gif|svg)(\?|$)/i.test(v);
const hexA = (hex: string, a: number) => {
  const h = hex.replace("#", "");
  if (!/^[0-9a-f]{6}$/i.test(h)) return `rgb(124 156 255 / ${a})`;
  return `rgb(${parseInt(h.slice(0, 2), 16)} ${parseInt(h.slice(2, 4), 16)} ${parseInt(h.slice(4, 6), 16)} / ${a})`;
};

/** The default dark look, tinted with the topic's color. */
function tinted(topic: TopicInfo): Omit<ChatTheme, "key"> {
  const strength = topic.kind === "general" ? 0.05 : 0.11;
  return {
    mode: "dark",
    base: BASE,
    overlay: `radial-gradient(ellipse 80% 55% at 50% -10%, ${hexA(topic.color, strength)}, transparent 70%)`,
    accent: topic.color,
    rich: false,
  };
}

export function chatTheme(topic: TopicInfo, project?: Project | null): ChatTheme {
  const fromConfig = project?.theme;
  let theme = DEFAULTS[ALIASES[topic.id] ?? topic.id] ?? tinted(topic);
  if (fromConfig?.background) {
    const bg = fromConfig.background;
    theme = isImage(bg)
      ? {
          mode: "dark",
          base: BASE,
          image: { src: bg, fit: "cover", blur: 8, opacity: 1 },
          overlay: `linear-gradient(180deg, rgb(7 8 11 / 0.74), rgb(7 8 11 / 0.86)), ${VIGNETTE}`,
          accent: theme.accent,
          rich: true,
          fx: theme.fx === "pantheon" ? undefined : theme.fx,
        }
      : { ...theme, base: bg, image: undefined, overlay: VIGNETTE };
  }
  if (fromConfig?.accent) theme = { ...theme, accent: fromConfig.accent };
  return { ...theme, key: `${topic.id}:${theme.image?.src ?? theme.base}` };
}

/** A built-in logo to use as a topic's small sidebar cover (alias-aware). */
export function coverLogoOf(topicId: string): { src: string; invert: boolean; base: string } | undefined {
  const t = DEFAULTS[ALIASES[topicId] ?? topicId];
  return t?.image?.invert ? { src: t.image.src, invert: true, base: t.base } : undefined;
}

/** Built-in look for a topic id (alias-aware), for folder covers etc. */
export function themeFxOf(topicId: string): ThemeFx | undefined {
  return DEFAULTS[ALIASES[topicId] ?? topicId]?.fx;
}
