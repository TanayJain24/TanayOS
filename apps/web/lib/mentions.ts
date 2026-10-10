// "@project" mentions in the chat composer: find the token being typed, fuzzy-rank projects, accept a
// suggestion, and list the projects a message already targets. Pure functions (no React).
import type { Project } from "./types";

/** The "@partial" token ending at the caret: "@" at the start or after whitespace. */
export interface MentionToken {
  /** index of the "@" */
  start: number;
  /** index just past the token (the caret, extended over any word chars right after it) */
  end: number;
  query: string;
}

const TOKEN_BEFORE_CARET = /(^|\s)@([\w-]*)$/;

export function mentionAt(text: string, caret: number): MentionToken | null {
  const m = TOKEN_BEFORE_CARET.exec(text.slice(0, caret));
  if (!m) return null;
  const start = m.index + m[1].length;
  const tail = /^[\w-]*/.exec(text.slice(caret))?.[0] ?? "";
  return { start, end: caret + tail.length, query: m[2] };
}

/** Lower = better. null = no match. 0 prefix of id/name/alias, 1 word prefix, 2 substring, 3 subsequence. */
function termScore(term: string, q: string): number | null {
  const t = term.toLowerCase();
  if (t.startsWith(q)) return 0;
  if (t.split(/[\s\-_]+/).some((w) => w.startsWith(q))) return 1;
  if (t.includes(q)) return 2;
  let i = 0;
  for (const ch of t) if (ch === q[i]) i++;
  return i === q.length ? 3 : null;
}

export function mentionScore(p: Project, query: string): number | null {
  const q = query.toLowerCase().replace(/[\s_]+/g, "-");
  if (!q) return 0;
  let best: number | null = null;
  for (const term of [p.id, p.name, ...p.aliases]) {
    const s = termScore(term, q) ?? termScore(term, q.replace(/-/g, " "));
    if (s !== null && (best === null || s < best)) best = s;
  }
  return best;
}

export interface MentionCandidate {
  project: Project;
  /** most urgent attention label, if any ("Ready to push") */
  attention: { label: string; color: string } | null;
  /** attention priority rank (lower = more urgent); Infinity when none */
  rank: number;
}

/** Pill shown on archived projects in the @-list (they're still mentionable, just listed last). */
export const ARCHIVED_MENTION = { label: "Archived", color: "#71717a" } as const;

const archived = (c: MentionCandidate) => c.project.status === "ARCHIVED";

/** Filter + sort: active projects before archived ones; strong matches (prefix) before weak
 *  (substring/subsequence), then attention, recent, A–Z. Archived ones carry an "Archived" label, never attention. */
export function rankMentions(cands: MentionCandidate[], query: string, limit = 8): MentionCandidate[] {
  const scored = cands
    .map((c) => (archived(c) ? { ...c, attention: ARCHIVED_MENTION, rank: Infinity } : c))
    .map((c) => ({ c, s: mentionScore(c.project, query) }))
    .filter((x): x is { c: MentionCandidate; s: number } => x.s !== null);
  scored.sort(
    (a, b) =>
      Number(archived(a.c)) - Number(archived(b.c)) ||
      Number(a.s > 1) - Number(b.s > 1) ||
      a.c.rank - b.c.rank ||
      (b.c.project.last_activity ?? "").localeCompare(a.c.project.last_activity ?? "") ||
      a.c.project.name.localeCompare(b.c.project.name),
  );
  return scored.slice(0, limit).map((x) => x.c);
}

/** Replace the token with "@<id> " and return the new text + caret. */
export function acceptMention(text: string, tok: MentionToken, id: string): { text: string; caret: number } {
  const before = text.slice(0, tok.start) + "@" + id;
  const rest = text.slice(tok.end);
  if (/^\s/.test(rest)) return { text: before + rest, caret: before.length + 1 };
  return { text: before + " " + rest, caret: before.length + 1 };
}

const MENTION_RE = /(^|\s)@([\w-]+)/g;

/** Resolve "@word" (id, name without spaces, or alias) to a project. */
export function resolveMention(word: string, projects: Project[]): Project | undefined {
  const w = word.toLowerCase();
  const loose = (s: string) => s.toLowerCase().replace(/[\s_]+/g, "-");
  return projects.find((p) => p.id === w) ?? projects.find((p) => loose(p.name) === w || p.aliases.some((a) => loose(a) === w));
}

/** Distinct projects mentioned in the text, in order of first mention. */
export function mentionedProjects(text: string, projects: Project[]): Project[] {
  const out: Project[] = [];
  for (const m of text.matchAll(MENTION_RE)) {
    const p = resolveMention(m[2], projects);
    if (p && !out.includes(p)) out.push(p);
  }
  return out;
}

/** Remove every "@word" mention that resolves to this project (and one following space). */
export function removeMention(text: string, project: Project, projects: Project[]): string {
  return text
    .replace(/(^|\s)@([\w-]+)[ \t]?/g, (all, lead: string, word: string) => (resolveMention(word, projects) === project ? lead : all))
    .replace(/^\s+/, "");
}
