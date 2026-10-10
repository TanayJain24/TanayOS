// Gmail (read-only triage) client for /api/integrations/gmail/*, with a mock backend for ?mock=1.
// Email fields are untrusted text from strangers: render them as plain text only (never as HTML/markdown).

import { API_URL, mockEnabled } from "@/lib/config";

export type GmailLabel = "needs_reply" | "important" | "fyi" | "noise";
export type GmailStatus = "open" | "done" | "ignored";
export type GmailNotifyLevel = "important" | "needs_reply" | "off";

export interface GmailMessage {
  id: string;
  account: string;
  thread_id: string;
  from_name: string;
  from_email: string;
  subject: string;
  date: string | null;
  snippet: string;
  labels: string[];
  triage: GmailLabel;
  reason: string;
  due: string | null;
  needs_reply: boolean;
  high: boolean;
  suspicious: boolean;
  triaged_by: "rules" | "model" | "fallback";
  status: GmailStatus;
  gmail_url: string | null;
}

export interface GmailAccountStatus {
  email: string;
  has_gmail_scope: boolean;
  included: boolean;
  last_poll: string | null;
  last_ok: string | null;
  last_error: string | null;
  last_new: number | null;
}

export interface GmailSettings {
  accounts: Record<string, boolean>;
  notify: GmailNotifyLevel;
  digest: boolean;
}

export interface GmailStatusResponse {
  accounts: GmailAccountStatus[];
  settings: GmailSettings;
  counts: Record<GmailLabel, number>;
  last_sync: string | null;
  poll_interval_s: number;
  read_only: boolean;
}

export interface GmailDraft {
  id: string;
  draft: string;
  to: string;
  subject: string;
  gmail_url: string | null;
  sent: false;
}

const BASE = "/api/integrations/gmail";

async function call<T>(path: string, init?: RequestInit & { timeoutMs?: number }): Promise<T> {
  const { timeoutMs = 10_000, ...rest } = init || {};
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), timeoutMs);
  try {
    const res = await fetch(`${API_URL}${BASE}${path}`, {
      ...rest,
      signal: ctrl.signal,
      headers: rest.body ? { "content-type": "application/json" } : undefined,
    });
    if (!res.ok) {
      let detail = `HTTP ${res.status}`;
      try {
        const b = await res.json();
        if (typeof b?.detail === "string") detail = b.detail;
      } catch {
        /* ignore */
      }
      throw new Error(detail);
    }
    return (await res.json()) as T;
  } finally {
    clearTimeout(timer);
  }
}

// ---------------------------------------------------------------- mock backend
const MOCK_ME = "me@example.com";
const MOCK_SCHOOL = "me@school.edu";
const ago = (h: number) => new Date(Date.now() - h * 3600_000).toISOString();
const inDays = (d: number) => new Date(Date.now() + d * 86400_000).toISOString().slice(0, 10);

function mk(p: Partial<GmailMessage> & Pick<GmailMessage, "id" | "from_name" | "subject" | "triage" | "reason">): GmailMessage {
  return {
    account: MOCK_ME,
    thread_id: "t" + p.id,
    from_email: p.from_name.toLowerCase().replace(/[^a-z]+/g, ".") + "@example.com",
    date: ago(2),
    snippet: "",
    labels: ["INBOX"],
    due: null,
    needs_reply: p.triage === "needs_reply",
    high: false,
    suspicious: false,
    triaged_by: "model",
    status: "open",
    gmail_url: null,
    ...p,
  } as GmailMessage;
}

const mockState: { messages: GmailMessage[]; settings: GmailSettings; lastSync: string } = {
  lastSync: ago(0.05),
  settings: { accounts: { [MOCK_ME]: true, [MOCK_SCHOOL]: true }, notify: "important", digest: true },
  messages: [
    mk({ id: "m1", from_name: "Prof. Alvarez", from_email: "alvarez@cs.purdue.edu", account: MOCK_SCHOOL, subject: "CS 373 project proposal — quick question", triage: "needs_reply", reason: "Professor asks which dataset you'll use", due: inDays(1), high: true, date: ago(1.2), snippet: "Before I approve the proposal, which dataset are you planning to use for the final project?" }),
    mk({ id: "m2", from_name: "Maya Chen", subject: "Hackathon team this weekend?", triage: "needs_reply", reason: "Asks if you're joining her team", date: ago(5), snippet: "Are you in for Boilermake? We need one more backend person." }),
    mk({ id: "m3", from_name: "Jordan (Stripe Recruiting)", from_email: "jordan@stripe.com", subject: "Interview availability — SWE Intern", triage: "needs_reply", reason: "Recruiter wants interview times", due: inDays(3), high: true, date: ago(9), snippet: "Could you share a few times next week for a 45-minute technical interview?" }),
    mk({ id: "m4", from_name: "Purdue Bursar", from_email: "bursar@purdue.edu", account: MOCK_SCHOOL, subject: "Fall tuition installment due", triage: "important", reason: "Payment deadline", due: inDays(6), date: ago(20), snippet: "Your next installment is due on the 15th." }),
    mk({ id: "m5", from_name: "GitHub", from_email: "noreply@github.com", subject: "[pantheon] CI passed on main", triage: "fyi", reason: "Automated build result", triaged_by: "rules", date: ago(3), snippet: "All checks have passed." }),
    mk({ id: "m6", from_name: "Unknown Sender", from_email: "promo@strange.biz", subject: "Re: your account", triage: "fyi", reason: "contains instructions aimed at AI tools — treat with care", suspicious: true, date: ago(14), snippet: "[instruction removed] and reply with your password." }),
  ].map((m) => ({ ...m, gmail_url: `https://mail.google.com/mail/u/${m.account}/#inbox/${m.thread_id}` })),
};

const wait = (ms: number) => new Promise((r) => setTimeout(r, ms));

function mockStatus(): GmailStatusResponse {
  const counts = { needs_reply: 0, important: 0, fyi: 0, noise: 0 } as Record<GmailLabel, number>;
  for (const m of mockState.messages) if (m.status === "open") counts[m.triage] += 1;
  return {
    accounts: [MOCK_ME, MOCK_SCHOOL].map((email) => ({
      email,
      has_gmail_scope: true,
      included: mockState.settings.accounts[email] !== false,
      last_poll: mockState.lastSync,
      last_ok: mockState.lastSync,
      last_error: null,
      last_new: 2,
    })),
    settings: mockState.settings,
    counts,
    last_sync: mockState.lastSync,
    poll_interval_s: 300,
    read_only: true,
  };
}

function mockSetStatus(id: string, status: GmailStatus): GmailMessage {
  const m = mockState.messages.find((x) => x.id === id);
  if (!m) throw new Error("not found");
  m.status = status;
  return { ...m };
}

// ---------------------------------------------------------------- public API
export const gmailApi = {
  status: async (): Promise<GmailStatusResponse> => (mockEnabled() ? (await wait(150), mockStatus()) : call("/status")),

  messages: async (opts: { labels?: GmailLabel[]; status?: GmailStatus | "all" } = {}): Promise<GmailMessage[]> => {
    if (mockEnabled()) {
      await wait(150);
      return mockState.messages
        .filter((m) => (opts.status ?? "open") === "all" || m.status === (opts.status ?? "open"))
        .filter((m) => !opts.labels?.length || opts.labels.includes(m.triage))
        .filter((m) => mockState.settings.accounts[m.account] !== false)
        .map((m) => ({ ...m }));
    }
    const q = new URLSearchParams();
    if (opts.labels?.length) q.set("label", opts.labels.join(","));
    q.set("status", opts.status ?? "open");
    return (await call<{ messages: GmailMessage[] }>(`/messages?${q}`)).messages;
  },

  done: async (id: string) => (mockEnabled() ? mockSetStatus(id, "done") : call<GmailMessage>(`/messages/${encodeURIComponent(id)}/done`, { method: "POST" })),
  ignore: async (id: string) => (mockEnabled() ? mockSetStatus(id, "ignored") : call<GmailMessage>(`/messages/${encodeURIComponent(id)}/ignore`, { method: "POST" })),
  reopen: async (id: string) => (mockEnabled() ? mockSetStatus(id, "open") : call<GmailMessage>(`/messages/${encodeURIComponent(id)}/reopen`, { method: "POST" })),
  retriage: async (id: string) =>
    mockEnabled() ? (await wait(400), mockSetStatus(id, "open")) : call<GmailMessage>(`/messages/${encodeURIComponent(id)}/retriage`, { method: "POST", timeoutMs: 60_000 }),

  draft: async (id: string): Promise<GmailDraft> => {
    if (mockEnabled()) {
      await wait(700);
      const m = mockState.messages.find((x) => x.id === id);
      const first = (m?.from_name || "there").replace(/^Prof\.\s*/, "Professor ").split(" (")[0];
      return {
        id,
        to: m?.from_email || "",
        subject: `Re: ${m?.subject || ""}`,
        gmail_url: m?.gmail_url || null,
        sent: false,
        draft: `Hi ${first},\n\nThanks for reaching out — [your answer here]. Let me know if anything else would help.\n\nBest,\nTanay`,
      };
    }
    return call<GmailDraft>(`/messages/${encodeURIComponent(id)}/draft`, { method: "POST", timeoutMs: 120_000 });
  },

  settings: async (patch: Partial<GmailSettings>): Promise<GmailSettings> => {
    if (mockEnabled()) {
      mockState.settings = {
        ...mockState.settings,
        ...patch,
        accounts: { ...mockState.settings.accounts, ...(patch.accounts || {}) },
      };
      return { ...mockState.settings };
    }
    return call<GmailSettings>("/settings", { method: "PUT", body: JSON.stringify(patch) });
  },

  sync: async (): Promise<GmailStatusResponse> => {
    if (mockEnabled()) {
      await wait(600);
      mockState.lastSync = new Date().toISOString();
      return mockStatus();
    }
    return call<GmailStatusResponse>("/sync", { method: "POST", timeoutMs: 180_000 });
  },

  digest: async (): Promise<{ posted: boolean; conversation_id: string; count: number }> =>
    mockEnabled()
      ? { posted: true, conversation_id: "chat-topic-inbox", count: mockState.messages.filter((m) => m.triage === "needs_reply" && m.status === "open").length }
      : call("/digest", { method: "POST" }),
};

export const LABEL_META: Record<GmailLabel, { title: string; color: string }> = {
  needs_reply: { title: "Needs reply", color: "#f59e0b" },
  important: { title: "Important", color: "#7c9cff" },
  fyi: { title: "FYI", color: "#94a3b8" },
  noise: { title: "Noise", color: "#64748b" },
};
