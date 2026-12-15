/**
 * Client session. The refresh token lives in an httpOnly cookie managed by the
 * /api/session/* route handlers; only the short-lived access token is kept, in memory.
 */
export type SessionMode = "live" | "demo";
export type Role = "owner" | "admin" | "accountant" | "staff" | "auditor";

interface SessionPayload {
  mode: SessionMode;
  access_token?: string;
  expires_in?: number;
}

let mode: SessionMode | null = null;
let accessToken: string | null = null;
let expiresAt = 0;
let pending: Promise<SessionMode | null> | null = null;
const listeners = new Set<() => void>();

function apply(payload: SessionPayload) {
  mode = payload.mode;
  accessToken = payload.access_token ?? null;
  expiresAt = payload.expires_in ? Date.now() + payload.expires_in * 1000 : 0;
  listeners.forEach((fn) => fn());
}

export function onSessionChange(fn: () => void): () => void {
  listeners.add(fn);
  return () => listeners.delete(fn);
}

export function getMode(): SessionMode | null {
  return mode;
}

/** Ask the server for a fresh access token (or demo mode). Concurrent callers share one call. */
export function refreshSession(): Promise<SessionMode | null> {
  pending ??= fetch("/api/session/refresh", { method: "POST", credentials: "same-origin" })
    .then(async (response) => {
      if (!response.ok) {
        mode = null;
        accessToken = null;
        return null;
      }
      const payload = (await response.json()) as SessionPayload;
      apply(payload);
      return payload.mode;
    })
    .catch(() => null)
    .finally(() => {
      pending = null;
    });
  return pending;
}

/** A valid access token, refreshed 30s before it expires. */
export async function getAccessToken(): Promise<string | null> {
  if (mode === "demo") return null;
  if (accessToken && Date.now() < expiresAt - 30_000) return accessToken;
  await refreshSession();
  return accessToken;
}

export class AuthError extends Error {
  constructor(
    message: string,
    readonly status: number,
  ) {
    super(message);
  }
}

async function post(path: string, body?: unknown): Promise<SessionPayload> {
  let response: Response;
  try {
    response = await fetch(path, {
      method: "POST",
      credentials: "same-origin",
      headers: body ? { "content-type": "application/json" } : undefined,
      body: body ? JSON.stringify(body) : undefined,
    });
  } catch {
    throw new AuthError("We couldn't reach CashBridge. Check your connection and try again.", 0);
  }
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    const detail = typeof data.detail === "string" ? data.detail : null;
    if (response.status === 401) throw new AuthError("That email and password don't match an account.", 401);
    throw new AuthError(detail ?? "Sign-in is unavailable right now. Try again in a minute.", response.status);
  }
  return data as SessionPayload;
}

export async function login(email: string, password: string): Promise<void> {
  apply(await post("/api/session/login", { email, password }));
}

export async function startDemo(): Promise<void> {
  apply(await post("/api/session/demo"));
}

export async function logout(): Promise<void> {
  const token = accessToken;
  await fetch("/api/session/logout", {
    method: "POST",
    credentials: "same-origin",
    headers: token ? { authorization: `Bearer ${token}` } : undefined,
  }).catch(() => null);
  if (mode === "demo") await fetch("/api/session/demo", { method: "DELETE" }).catch(() => null);
  mode = null;
  accessToken = null;
  listeners.forEach((fn) => fn());
}

// Role helpers. Hide what a role can't use; the API enforces the same rules.
const OWNER_LEVEL: Role[] = ["owner", "admin"];
const FINANCE: Role[] = ["owner", "admin", "accountant"];

export const can = {
  manageSettings: (role: Role | null) => !!role && OWNER_LEVEL.includes(role),
  destroy: (role: Role | null) => !!role && OWNER_LEVEL.includes(role),
  simulate: (role: Role | null) => !!role && FINANCE.includes(role),
  finance: (role: Role | null) => !!role && FINANCE.includes(role),
  write: (role: Role | null) => !!role && role !== "auditor",
  readAudit: (role: Role | null) => !!role && ["owner", "admin", "auditor"].includes(role),
};

export const ROLE_LABEL: Record<Role, string> = {
  owner: "Owner",
  admin: "Finance manager",
  accountant: "Accountant",
  staff: "Staff",
  auditor: "Auditor",
};
