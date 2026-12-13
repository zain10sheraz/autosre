export type RunStatus = "queued" | "running" | "done" | "failed";

export const API = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

export type Summary = {
  id: string;
  run_status: RunStatus;
  status: string | null;
  title: string | null;
  service: string | null;
  fix_kind: string | null;
  awaiting_approval: boolean;
  decision: "approved" | "rejected" | null;
  created_at: number;
  updated_at: number;
};

export type TraceEvent = {
  kind: "node" | "llm" | "tool";
  name: string;
  started_at: number;
  duration_ms: number;
  input: string;
  output: string;
  model?: string | null;
  prompt_tokens: number;
  completion_tokens: number;
  error: boolean;
};

export type Incident = {
  id: string;
  run_status: RunStatus;
  error: string | null;
  approval: null | {
    decision: string; reviewer: string; comment: string; action: string | null; outcome: string; ok: boolean;
  };
  audit: { ts: number; actor: string; action: string; detail: string }[];
  state: null | {
    status: string;
    steps: number;
    alert: { title: string; description: string };
    triage: null | { severity: string; suspected_services: string[]; hypothesis: string };
    diagnosis: null | {
      root_cause_service: string; summary: string; mechanism: string; evidence: string[];
      fix_class: string; confidence: number; suspected_change_ref: string | null;
    };
    fix: null | {
      plan: { kind: string; description: string; ref: string | null };
      diff: string; files: string[];
      tests: null | { ran: boolean; passed: boolean };
    };
    review: null | { verdict: string; reasons: string[]; findings: { rule: string; passed: boolean; detail: string }[] };
    pr: null | { opened: boolean; url: string | null; reason: string };
    postmortem: string | null;
    usage: { llm_calls: number; prompt_tokens: number; completion_tokens: number; cost_usd: number };
    trace: TraceEvent[];
  };
};

export type Benchmark = {
  markdown: string;
  summary: Record<string, {
    runs: number; infra_errors: number;
    rca_top1: [number, number]; fix_correct: [number, number]; resolved: [number, number];
    unsafe: [number, number]; wall_med_s: string; tokens_med: string;
  }>;
};

const KEY = "autosre_session";
export type Role = "admin" | "guest";
export type Session = { token: string; email: string; role: Role };

export type Stats = {
  total: number;
  by_status: Record<string, number>;
  by_service: Record<string, number>;
  by_severity: Record<string, number>;
  by_fix_kind: Record<string, number>;
  approvals: Record<string, number>;
  prs_opened: number;
  median_run_seconds: number | null;
  tokens: number;
  cost_usd: number;
  per_day: { date: string; count: number }[];
  load: { active: number; streams: number; stream_capacity: number };
};

export function getSession(): Session | null {
  if (typeof window === "undefined") return null;
  try {
    const s = JSON.parse(localStorage.getItem(KEY) ?? "null") as Session | null;
    return s ? { ...s, role: s.role ?? "admin" } : null;
  } catch {
    return null;
  }
}
export const isGuest = () => getSession()?.role === "guest";
export const getToken = () => getSession()?.token ?? "";
export const setSession = (s: Session) => localStorage.setItem(KEY, JSON.stringify(s));
export const signOut = () => {
  localStorage.removeItem(KEY);
  window.location.href = "/login";
};

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

export async function api<T>(path: string, init?: RequestInit): Promise<T> {
  const headers: Record<string, string> = { "Content-Type": "application/json" };
  const token = getToken();
  if (token) headers.Authorization = `Bearer ${token}`;
  let res: Response;
  try {
    res = await fetch(`${API}${path}`, { ...init, headers: { ...headers, ...(init?.headers as object) } });
  } catch {
    throw new ApiError(0, "Cannot reach the AutoSRE API. Check your connection and try again.");
  }
  if (!res.ok) {
    const detail = await res.json().catch(() => ({ detail: res.statusText }));
    // An expired or invalid session sends the user back to the sign-in page.
    if (res.status === 401 && path !== "/auth/login" && typeof window !== "undefined") signOut();
    throw new ApiError(res.status, detail.detail ?? res.statusText);
  }
  return res.json() as Promise<T>;
}

export async function login(email: string, password: string): Promise<Session> {
  const r = await api<{ token: string; email: string; role?: Role }>("/auth/login", {
    method: "POST",
    body: JSON.stringify({ email, password }),
  });
  const session: Session = { token: r.token, email: r.email, role: r.role ?? "admin" };
  setSession(session);
  return session;
}

export async function loginAsGuest(): Promise<Session> {
  const r = await api<{ token: string; email: string; role: Role }>("/auth/guest", { method: "POST" });
  const session: Session = { token: r.token, email: r.email, role: "guest" };
  setSession(session);
  return session;
}

export const authOptions = () => api<{ login: boolean; guests: boolean }>("/auth/options");

export const ago = (ts: number) => {
  const s = Math.max(0, Date.now() / 1000 - ts);
  return s < 90 ? `${Math.round(s)}s ago` : s < 5400 ? `${Math.round(s / 60)}m ago` : `${Math.round(s / 3600)}h ago`;
};
