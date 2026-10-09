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
  image?: { src: string; fit: "cover" | "watermark"; blur?: number; opacity?: number; size?: number };
  /** CSS background layered on top (gradients: darkening, tint, vignette). */
  overlay: string;
  accent: string;
  /** True when an image sits behind the text: surfaces get translucent + blurred. */
  rich: boolean;
}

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
  },
  "racing-ai": {
    mode: "dark",
    base: "#0a0606",
    image: { src: "/themes/racing-ai.png", fit: "cover", blur: 5, opacity: 1 },
    overlay: `linear-gradient(180deg, rgb(8 6 6 / 0.48) 0%, rgb(8 6 6 / 0.6) 55%, rgb(8 6 6 / 0.78) 100%), ${VIGNETTE}`,
    accent: "#ff4d4d",
    rich: true,
  },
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
  let theme = DEFAULTS[topic.id] ?? tinted(topic);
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
        }
      : { ...theme, base: bg, image: undefined, overlay: VIGNETTE };
  }
  if (fromConfig?.accent) theme = { ...theme, accent: fromConfig.accent };
  return { ...theme, key: `${topic.id}:${theme.image?.src ?? theme.base}` };
}
