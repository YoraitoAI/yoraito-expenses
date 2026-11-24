// Per-user sign-in, client side. The daemon is the authority on who someone is and what they may do; this module only talks
// to it and turns the answers into something the screens can use. Passwords are sent once, in a POST body over the same
// origin, and are never kept: not in state beyond the form, not in storage, not in a URL.

import { type Identity, ROLES, type Role } from "./identity";

export interface SessionUser {
  user_id: string;
  display_name: string;
  roles: Role[];
  disabled: boolean;
  must_change_password: boolean;
}

/** A sign-in or account call the daemon refused, with a stable code and (for a lock-out) how long to wait. */
export class AuthFailure extends Error {
  constructor(
    public code: string,
    message: string,
    public retryAfter: number | null = null,
  ) {
    super(message);
  }
}

export type AuthMode = "headers" | "users";

/** Fired when any call comes back unauthenticated, so the app can drop back to the sign-in page. */
export const SIGNED_OUT_EVENT = "yoraito:signed-out";

async function call(path: string, init: RequestInit = {}): Promise<Response> {
  return fetch(path, {
    ...init,
    credentials: "same-origin",
    headers: { Accept: "application/json", ...(init.body ? { "Content-Type": "application/json" } : {}) },
  });
}

async function failure(response: Response, fallback: string): Promise<AuthFailure> {
  let body: { error?: unknown; code?: unknown } | null = null;
  try {
    body = await response.json();
  } catch {
    /* not JSON */
  }
  const retry = Number(response.headers.get("Retry-After"));
  return new AuthFailure(typeof body?.code === "string" ? body.code : `http_${response.status}`, typeof body?.error === "string" ? body.error : fallback, Number.isFinite(retry) && retry > 0 ? retry : null);
}

/** How people are identified on this install. If the daemon cannot be reached, assume the older headers mode (the app then shows its own errors). */
export async function getMode(): Promise<AuthMode> {
  try {
    const response = await call("/api/auth/mode");
    const body = (await response.json()) as { mode?: string };
    return body.mode === "users" ? "users" : "headers";
  } catch {
    return "headers";
  }
}

/** The signed-in account, or null if nobody is (or the session ended). */
export async function getMe(): Promise<SessionUser | null> {
  const response = await call("/api/me");
  if (response.status === 401) return null;
  if (!response.ok) throw await failure(response, "Could not check who is signed in.");
  return ((await response.json()) as { user: SessionUser }).user;
}

export async function login(user: string, password: string): Promise<SessionUser> {
  const response = await call("/api/auth/login", { method: "POST", body: JSON.stringify({ user: user.trim(), password }) });
  if (!response.ok) throw await failure(response, "Could not sign in.");
  return ((await response.json()) as { user: SessionUser }).user;
}

export async function logout(): Promise<void> {
  await call("/api/auth/logout", { method: "POST" });
}

export async function changePassword(current: string, next: string): Promise<SessionUser> {
  const response = await call("/api/auth/password", { method: "POST", body: JSON.stringify({ current, new: next }) });
  if (!response.ok) throw await failure(response, "Could not change the password.");
  return ((await response.json()) as { user: SessionUser }).user;
}

/** The screens' notion of "who is acting": the account's own id and roles (never typed in by the person). */
export function toIdentity(user: SessionUser): Identity {
  return { user: user.user_id, roles: user.roles.filter((r): r is Role => (ROLES as readonly string[]).includes(r)) };
}

export const MIN_PASSWORD = 12;
export const MAX_PASSWORD = 256;

/**
 * What is wrong with a new password that the browser can tell without asking, or null. The daemon checks the rest (common
 * passwords, sequences, the account name) and its message is shown if it refuses. Length, not composition rules (NIST 800-63B).
 */
export function passwordProblem(next: string, confirm: string, userId = ""): string | null {
  if (next.length < MIN_PASSWORD) return `Use at least ${MIN_PASSWORD} characters. A few unrelated words make a good password.`;
  if (next.length > MAX_PASSWORD) return `Use at most ${MAX_PASSWORD} characters.`;
  if (userId.length >= 4 && next.toLowerCase().includes(userId.toLowerCase())) return "The password must not contain the account name.";
  if (next !== confirm) return "The two passwords do not match.";
  return null;
}

/** "Try again in 3 minutes" for a lock-out, from the seconds the daemon asked us to wait. */
export function waitText(seconds: number | null): string {
  if (!seconds) return "";
  const minutes = Math.max(1, Math.ceil(seconds / 60));
  return minutes >= 120 ? `Try again in ${Math.ceil(minutes / 60)} hours.` : `Try again in ${minutes} minute${minutes === 1 ? "" : "s"}.`;
}

export const isAdmin = (user: SessionUser | null): boolean => !!user && user.roles.includes("admin");
