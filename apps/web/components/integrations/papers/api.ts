// Papers REST client (/api/integrations/papers): research papers summarized by Gemini, read status, notes.

import { API_URL } from "@/lib/config";

export type PaperStatus = "summarizing" | "summarized" | "read" | "failed";

export interface Paper {
  id: string;
  url: string;
  pdf_url: string;
  key: string;
  title: string;
  authors: string[];
  year: number | null;
  venue: string | null;
  tldr: string;
  summary_md: string;
  tags: string[];
  status: PaperStatus;
  error: string | null;
  note: string;
  pdf_path: string | null;
  has_pdf: boolean;
  model: string | null;
  added_at: string;
  summarized_at: string | null;
  read_at: string | null;
  /** How technical the summary is: 0 Beginner … 4 Expert (null = written before depth levels existed). */
  level: number | null;
}

export interface PaperList {
  papers: Paper[];
  tags: [string, number][];
  counts: Record<PaperStatus, number>;
  /** Per topic: papers marked read and the depth level that earns. */
  depth: Record<string, { read: number; level: number }>;
  levels: string[];
  thresholds: number[];
}

export const LEVEL_NAMES = ["Beginner", "Familiar", "Intermediate", "Advanced", "Expert"];

export interface PaperQA {
  id: string;
  paper_id: string;
  question: string;
  answer: string;
  model: string | null;
  created_at: string;
}

export const MAX_NOTE = 500;
export const MAX_QUESTION = 2000;

const BASE = `${API_URL}/api/integrations/papers`;

async function call<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${BASE}${path}`, {
    ...init,
    headers: init?.body ? { "content-type": "application/json" } : undefined,
  });
  if (!res.ok) {
    let detail = `HTTP ${res.status}`;
    try {
      const j = (await res.json()) as { detail?: unknown };
      if (typeof j.detail === "string") detail = j.detail;
    } catch {
      /* ignore */
    }
    throw new Error(detail);
  }
  return (await res.json()) as T;
}

export const papersApi = {
  list: () => call<PaperList>(""),
  add: (url: string) => call<{ paper: Paper; existing: boolean }>("", { method: "POST", body: JSON.stringify({ url }) }),
  patch: (id: string, body: { note?: string; tags?: string[]; read?: boolean }) =>
    call<Paper>(`/${id}`, { method: "PATCH", body: JSON.stringify(body) }),
  retry: (id: string) => call<Paper>(`/${id}/retry`, { method: "POST" }),
  /** A PDF the user downloaded themselves; with `url` it fills in that paper (e.g. one that failed with HTTP 403). */
  upload: async (file: File, url?: string) => {
    const qs = new URLSearchParams({ filename: file.name, ...(url ? { url } : {}) });
    const res = await fetch(`${BASE}/upload?${qs}`, { method: "POST", body: file, headers: { "content-type": "application/pdf" } });
    if (!res.ok) {
      let detail = `HTTP ${res.status}`;
      try {
        const j = (await res.json()) as { detail?: unknown };
        if (typeof j.detail === "string") detail = j.detail;
      } catch {
        /* ignore */
      }
      throw new Error(detail);
    }
    return (await res.json()) as { paper: Paper; existing: boolean };
  },
  resummarize: (id: string) => call<Paper>(`/${id}/resummarize`, { method: "POST" }),
  get: (id: string) => call<Paper>(`/${id}`),
  qa: (id: string) => call<{ items: PaperQA[] }>(`/${id}/qa`),
  ask: (id: string, question: string) => call<PaperQA>(`/${id}/qa`, { method: "POST", body: JSON.stringify({ question }) }),
  deleteQa: (id: string, qid: string) => call<{ ok: boolean }>(`/${id}/qa/${qid}`, { method: "DELETE" }),
  remove: (id: string) => call<{ ok: boolean }>(`/${id}`, { method: "DELETE" }),
  pdfUrl: (id: string) => `${BASE}/${id}/pdf`,
};

/** When a paper "happened" for the timeline: read date, else summary date, else added date. */
export const paperDate = (p: Paper) => p.read_at ?? p.summarized_at ?? p.added_at;

export function paperMeta(p: Paper): string {
  const who = p.authors.length ? p.authors[0] + (p.authors.length > 1 ? " et al." : "") : "";
  return [who, p.venue ?? "", p.year ? String(p.year) : ""].filter(Boolean).join(" · ");
}
