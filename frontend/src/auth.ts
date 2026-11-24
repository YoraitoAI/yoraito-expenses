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
  mfa_enabled: boolean;
  /** Their roles require two-factor sign-in, so until it is set up they can do nothing else. */
  mfa_required: boolean;
  recovery_codes_remaining: number;
  /** Who this person reports to; a manager sees and approves their team's expenses. */
  manager?: string | null;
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

export async function call(path: string, init: RequestInit = {}): Promise<Response> {
  return fetch(path, {
    ...init,
    credentials: "same-origin",
    headers: { Accept: "application/json", ...(init.body ? { "Content-Type": "application/json" } : {}) },
  });
}

export async function failure(response: Response, fallback: string): Promise<AuthFailure> {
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

/** Whether this install can email password-reset links (an administrator set up email and the app's public address). */
export async function resetAvailable(): Promise<boolean> {
  try {
    const body = (await (await call("/api/auth/mode")).json()) as { reset?: unknown };
    return body.reset === true;
  } catch {
    return false;
  }
}

/** The reset secret in an address like `#/reset?token=yxr_...`, "" for `#/reset` alone, or null if it is some other address. */
export function resetFromHash(hash: string): string | null {
  const m = /^#\/reset(?:\?token=([A-Za-z0-9_-]{1,200}))?$/.exec(hash);
  return m ? (m[1] ?? "") : null;
}

/** Ask for a reset link. The answer is the same whether or not the account exists, and is shown as it came. */
export async function requestReset(user: string): Promise<string> {
  const response = await call("/api/auth/reset/request", { method: "POST", body: JSON.stringify({ user: user.trim() }) });
  if (!response.ok) throw await failure(response, "Could not ask for a reset link.");
  return ((await response.json()) as { message: string }).message;
}

/** Choose a new password with the secret from the emailed link. Does not sign anyone in. */
export async function completeReset(token: string, password: string): Promise<void> {
  const response = await call("/api/auth/reset/complete", { method: "POST", body: JSON.stringify({ token, password }) });
  if (!response.ok) throw await failure(response, "Could not set the new password.");
}

/** The signed-in account, or null if nobody is (or the session ended). */
export async function getMe(): Promise<SessionUser | null> {
  const response = await call("/api/me");
  if (response.status === 401) return null;
  if (!response.ok) throw await failure(response, "Could not check who is signed in.");
  return ((await response.json()) as { user: SessionUser }).user;
}

/** The password step: either signed in, or the password was right and a code is still needed (with the token to send it with). */
export type LoginResult = { kind: "user"; user: SessionUser } | { kind: "code"; challenge: string };

export async function login(user: string, password: string): Promise<LoginResult> {
  const response = await call("/api/auth/login", { method: "POST", body: JSON.stringify({ user: user.trim(), password }) });
  if (!response.ok) throw await failure(response, "Could not sign in.");
  const body = (await response.json()) as { user?: SessionUser; mfa_required?: boolean; challenge?: string };
  if (body.mfa_required && body.challenge) return { kind: "code", challenge: body.challenge };
  return { kind: "user", user: body.user as SessionUser };
}

/** The second step: a code from the authenticator app, or a recovery code, with the token from the password step. */
export async function completeCode(challenge: string, code: string): Promise<SessionUser> {
  const response = await call("/api/auth/mfa", { method: "POST", body: JSON.stringify({ challenge, code }) });
  if (!response.ok) throw await failure(response, "Could not check that code.");
  return ((await response.json()) as { user: SessionUser }).user;
}

export interface MfaSetup {
  secret: string;
  uri: string;
  issuer: string;
}

async function post<T>(path: string, body: object | null, fallback: string): Promise<T> {
  const response = await call(path, { method: "POST", body: body ? JSON.stringify(body) : undefined });
  if (!response.ok) throw await failure(response, fallback);
  return (await response.json()) as T;
}

/** Start enrolling: a new secret to add to an authenticator app. */
export const mfaSetup = () => post<MfaSetup>("/api/auth/mfa/setup", null, "Could not start two-factor setup.");
/** Finish enrolling with a code from the app. The recovery codes come back once, here, and are never shown again. */
export const mfaEnable = (code: string) => post<{ recovery_codes: string[]; user: SessionUser }>("/api/auth/mfa/enable", { code }, "Could not turn on two-factor sign-in.");
export const mfaDisable = (password: string, code: string) => post<{ user: SessionUser }>("/api/auth/mfa/disable", { password, code }, "Could not turn off two-factor sign-in.");
export const mfaNewRecoveryCodes = (password: string, code: string) => post<{ recovery_codes: string[] }>("/api/auth/mfa/recovery", { password, code }, "Could not make new recovery codes.");

/** The secret in groups of four, the way it is easiest to read and type into an app ("ABCD EFGH ..."). */
export function groupSecret(secret: string): string {
  return secret.replace(/\s+/g, "").replace(/(.{4})/g, "$1 ").trim();
}

/** What kind of code this looks like, so the form can say what is wrong before asking the server: a 6-digit app code, a
 * recovery code (10 letters and digits, with or without the dash), or neither. */
export function codeKind(text: string): "app" | "recovery" | null {
  const compact = text.replace(/[\s-]/g, "");
  if (/^\d{6}$/.test(compact)) return "app";
  if (/^[A-Za-z0-9]{10}$/.test(compact)) return "recovery";
  return null;
}

/** The recovery codes as a text file's contents, for saving or printing. */
export function recoveryCodesText(codes: string[], account: string): string {
  return `Recovery codes for ${account}\nEach works once. Keep them somewhere safe, apart from your phone.\n\n${codes.join("\n")}\n`;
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
