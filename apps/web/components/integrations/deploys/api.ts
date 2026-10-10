// Deploys REST client (/api/integrations/deploys) with an in-browser mock for ?mock=1 demo mode.

import { API_URL, mockEnabled } from "@/lib/config";

export type NotifyKey = "pushes_by_others" | "merges" | "deploy_failures" | "all_deploys";

export interface DeploySettings {
  notify: Record<NotifyKey, boolean>;
  repos: Record<string, string>;
  branches: Record<string, string[]>;
  vercel_team: string;
}

export interface GitCommit {
  sha: string;
  author: string;
  subject: string;
  date: string;
}

export interface GitBranch {
  name: string;
  upstream: string | null;
  ahead: number;
  behind: number;
  gone: boolean;
  current: boolean;
}

export interface GitSnapshot {
  is_repo: boolean;
  project_id?: string;
  name?: string;
  branch?: string | null;
  upstream?: string | null;
  ahead?: number;
  behind?: number;
  changed_files?: number;
  untracked?: number;
  unpushed?: GitCommit[];
  branches?: GitBranch[];
  summary?: string[];
  computed_at: string;
  last_fetch_at: string | null;
  fetch_error: string | null;
}

export type DeployState = "success" | "failure" | "error" | "inactive" | "pending" | "queued" | "in_progress" | string;

export interface Deploy {
  id: number;
  repo: string;
  environment: string;
  env: string; // "production" | "preview" | other
  production: boolean;
  sha: string;
  short_sha: string;
  branch: string | null;
  creator: string | null;
  author: string | null;
  state: DeployState;
  url: string | null;
  log_url: string | null;
  description: string | null;
  error: string | null;
  created_at: string;
  finished_at: string | null;
}

export interface PushCommit {
  sha: string;
  author: string;
  message: string;
  date: string | null;
  mine: boolean;
}

export interface Push {
  id: number;
  repo: string;
  branch: string;
  before_sha: string | null;
  head_sha: string;
  count: number;
  more: boolean;
  authors: string[];
  by_others: boolean;
  commits: PushCommit[];
  merge_pr: number | null;
  detected_at: string;
}

export interface Merge {
  repo: string;
  number: number;
  title: string;
  author: string | null;
  merged_by: string | null;
  base: string;
  merged_at: string;
  url: string | null;
}

export interface HeadCheck {
  repo: string;
  branch: string;
  sha: string;
  state: "success" | "failure" | "pending" | null;
  summary: { name: string; state: string; url: string | null; kind: string }[];
  updated_at: string;
}

export interface DeployAlert {
  kind: "deploy_failed";
  message: string;
  created_at: string;
  url: string | null;
  sha: string | null;
  author: string | null;
}

export interface ProjectDeploys {
  project_id: string;
  name: string;
  repo: string | null;
  repo_source: "settings" | "project" | "origin" | "none" | "disabled";
  repo_url: string | null;
  default_branch: string | null;
  watched_branches: string[];
  heads: Record<string, string>;
  git: GitSnapshot | null;
  deploys: Deploy[];
  pushes: Push[];
  merges: Merge[];
  checks: HeadCheck[];
  alerts: DeployAlert[];
  error: string | null;
  last_poll_at: string | null;
}

export interface TrackedRepo {
  project_id: string;
  name: string;
  repo: string | null;
  source: ProjectDeploys["repo_source"];
  archived: boolean;
  is_git: boolean;
  branches: string[];
  error: string | null;
  alerts: number;
}

export interface DeploysStatus {
  gh: { installed: boolean; authed: boolean; login: string | null };
  rate: { limit?: number; remaining?: number; reset?: number; used?: number };
  requests: number;
  not_modified: number;
  settings: DeploySettings;
  vercel_token: boolean;
  repos: TrackedRepo[];
  last_poll_at: string | null;
  last_git_at: string | null;
  recent_notifications: { kind: string; project_id: string; message: string; url: string; ts: string }[];
}

export const NOTIFY_TOGGLES: { key: NotifyKey; label: string; hint: string }[] = [
  { key: "pushes_by_others", label: "Pushes by others", hint: "Someone else pushed to main / staging" },
  { key: "merges", label: "PR merges", hint: "A PR you didn't merge landed in main / staging" },
  { key: "deploy_failures", label: "Deploy failures", hint: "Failed deploys, failing checks, and recoveries" },
  { key: "all_deploys", label: "All deploys", hint: "Every finished deploy, including successes" },
];

const BASE = `${API_URL}/api/integrations/deploys`;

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

// ------------------------------------------------------------------ mock (demo mode only)
const ago = (min: number) => new Date(Date.now() - min * 60_000).toISOString();

let mockSettings: DeploySettings = {
  notify: { pushes_by_others: true, merges: true, deploy_failures: true, all_deploys: false },
  repos: {},
  branches: {},
  vercel_team: "",
};
let mockVercel = false;

function mockDeploys(): Deploy[] {
  const base = { repo: "pantheon-team/pantheon-web", creator: "vercel[bot]", description: null, error: null };
  return [
    { ...base, id: 6, environment: "Preview", env: "preview", production: false, sha: "d5c0548aa", short_sha: "d5c0548", branch: "staging", author: "teammate-2", state: "failure", url: "https://pantheon-web-preview.vercel.app", log_url: "https://vercel.com", created_at: ago(14), finished_at: ago(12), error: "Command \"npm run build\" exited with 1" },
    { ...base, id: 5, environment: "Production", env: "production", production: true, sha: "589acb4bb", short_sha: "589acb4", branch: "main", author: "TanayJain24", state: "success", url: "https://pantheon-web-preview.vercel.app", log_url: null, created_at: ago(120), finished_at: ago(118) },
    { ...base, id: 4, environment: "Production", env: "production", production: true, sha: "c6604dd11", short_sha: "c6604dd", branch: "main", author: "TanayJain24", state: "success", url: "https://pantheon-web-preview.vercel.app", log_url: null, created_at: ago(255), finished_at: ago(252) },
    { ...base, id: 3, environment: "Production", env: "production", production: true, sha: "c344db4cc", short_sha: "c344db4", branch: "main", author: "teammate-2", state: "failure", url: "https://pantheon-web-preview.vercel.app", log_url: "https://vercel.com", created_at: ago(282), finished_at: ago(280) },
    { ...base, id: 2, environment: "Preview", env: "preview", production: false, sha: "e11aa00ff", short_sha: "e11aa00", branch: "staging", author: "teammate-3", state: "in_progress", url: null, log_url: null, created_at: ago(1), finished_at: null },
  ];
}

function mockProject(id: string): ProjectDeploys {
  const pantheon = id === "pantheon";
  return {
    project_id: id,
    name: pantheon ? "Pantheon" : id,
    repo: pantheon ? "pantheon-team/pantheon-web" : `TanayJain24/${id}`,
    repo_source: "origin",
    repo_url: pantheon ? "https://github.com/pantheon-team/pantheon-web" : `https://github.com/TanayJain24/${id}`,
    default_branch: "main",
    watched_branches: pantheon ? ["main", "staging"] : ["main"],
    heads: { main: "589acb4bb", staging: "d5c0548aa" },
    git: {
      is_repo: true,
      branch: "staging",
      upstream: "origin/staging",
      ahead: 2,
      behind: 3,
      changed_files: 4,
      untracked: 1,
      unpushed: [
        { sha: "a1b2c3d", author: "Tanay Jain", subject: "Drills: keep scroll position on submit", date: ago(40) },
        { sha: "e4f5a6b", author: "Tanay Jain", subject: "Fix header bell unread dot", date: ago(75) },
      ],
      branches: [
        { name: "staging", upstream: "origin/staging", ahead: 2, behind: 3, gone: false, current: true },
        { name: "main", upstream: "origin/main", ahead: 0, behind: 18, gone: false, current: false },
      ],
      summary: ["4 uncommitted changes", "2 unpushed commits · behind origin/staging by 3 on staging"],
      computed_at: ago(1),
      last_fetch_at: ago(6),
      fetch_error: null,
    },
    deploys: pantheon ? mockDeploys() : [],
    pushes: pantheon
      ? [
          { id: 2, repo: "pantheon-team/pantheon-web", branch: "staging", before_sha: "9f9f9f9", head_sha: "d5c0548aa", count: 3, more: false, authors: ["teammate-2"], by_others: true, merge_pr: null, detected_at: ago(15), commits: [{ sha: "d5c0548aa", author: "teammate-2", message: "Listing cards layout", date: ago(16), mine: false }] },
          { id: 1, repo: "pantheon-team/pantheon-web", branch: "main", before_sha: "c6604dd11", head_sha: "589acb4bb", count: 1, more: false, authors: ["TanayJain24"], by_others: false, merge_pr: null, detected_at: ago(121), commits: [{ sha: "589acb4bb", author: "TanayJain24", message: "Practice partners: renumber the migration", date: ago(122), mine: true }] },
        ]
      : [],
    merges: pantheon
      ? [{ repo: "pantheon-team/pantheon-web", number: 204, title: "Settings page cleanup", author: "teammate-3", merged_by: "teammate-1", base: "staging", merged_at: ago(600), url: "https://github.com" }]
      : [],
    checks: pantheon
      ? [
          { repo: "pantheon-team/pantheon-web", branch: "main", sha: "589acb4bb", state: "success", summary: [{ name: "checks", state: "success", url: null, kind: "check" }], updated_at: ago(3) },
          { repo: "pantheon-team/pantheon-web", branch: "staging", sha: "d5c0548aa", state: "failure", summary: [{ name: "Vercel", state: "failure", url: null, kind: "status" }], updated_at: ago(3) },
        ]
      : [],
    alerts: [],
    error: null,
    last_poll_at: ago(1),
  };
}

function mockStatus(): DeploysStatus {
  return {
    gh: { installed: true, authed: true, login: "TanayJain24" },
    rate: { limit: 5000, remaining: 4931, reset: Math.floor(Date.now() / 1000) + 2400, used: 69 },
    requests: 212,
    not_modified: 167,
    settings: mockSettings,
    vercel_token: mockVercel,
    repos: [
      { project_id: "pantheon", name: "Pantheon", repo: "pantheon-team/pantheon-web", source: "origin", archived: false, is_git: true, branches: ["main", "staging"], error: null, alerts: 0 },
      { project_id: "racing-ai", name: "Racing AI", repo: "TanayJain24/evo-racing-sim", source: "origin", archived: false, is_git: true, branches: ["main"], error: null, alerts: 0 },
      { project_id: "tanayos", name: "TanayOS", repo: "TanayJain24/TanayOS", source: "origin", archived: false, is_git: true, branches: ["main"], error: null, alerts: 0 },
      { project_id: "rov", name: "Purdue ROV", repo: null, source: "none", archived: false, is_git: false, branches: [], error: null, alerts: 0 },
    ],
    last_poll_at: ago(1),
    last_git_at: ago(1),
    recent_notifications: [
      { kind: "push", project_id: "pantheon", message: "Pantheon: teammate-2 pushed 3 commits to staging — “Listing cards layout”", url: "", ts: ago(15) },
    ],
  };
}

// ------------------------------------------------------------------ client
export const deploysApi = {
  isMock: () => mockEnabled(),
  status: async (): Promise<DeploysStatus> => (mockEnabled() ? mockStatus() : call<DeploysStatus>("/status")),
  project: async (id: string): Promise<ProjectDeploys> =>
    mockEnabled() ? mockProject(id) : call<ProjectDeploys>(`/projects/${encodeURIComponent(id)}`),
  updateSettings: async (patch: Partial<DeploySettings> | Record<string, unknown>): Promise<DeploySettings> => {
    if (mockEnabled()) {
      const p = patch as Partial<DeploySettings>;
      mockSettings = {
        ...mockSettings,
        ...p,
        notify: { ...mockSettings.notify, ...(p.notify || {}) },
        repos: { ...mockSettings.repos, ...(p.repos || {}) },
      };
      return mockSettings;
    }
    return call<DeploySettings>("/settings", { method: "PUT", body: JSON.stringify(patch) });
  },
  setVercelToken: async (token: string): Promise<{ vercel_token: boolean }> => {
    if (mockEnabled()) return { vercel_token: (mockVercel = true) };
    return call("/vercel-token", { method: "PUT", body: JSON.stringify({ token }) });
  },
  clearVercelToken: async (): Promise<{ vercel_token: boolean }> => {
    if (mockEnabled()) return { vercel_token: (mockVercel = false) };
    return call("/vercel-token", { method: "DELETE" });
  },
  refresh: async (fetchRemote = false): Promise<{ ok: boolean; throttled?: boolean }> => {
    if (mockEnabled()) return { ok: true };
    return call("/refresh", { method: "POST", body: JSON.stringify({ fetch: fetchRemote }) });
  },
};

export function stateTone(state: DeployState | null | undefined): { color: string; label: string } {
  switch (state) {
    case "success":
      return { color: "#4ade80", label: "ready" };
    case "inactive":
      return { color: "#4ade80", label: "superseded" };
    case "failure":
    case "error":
      return { color: "#f87171", label: "failed" };
    case "in_progress":
      return { color: "#93c5fd", label: "building" };
    case "queued":
    case "pending":
      return { color: "#facc15", label: state };
    default:
      return { color: "#a1a1aa", label: state || "unknown" };
  }
}
