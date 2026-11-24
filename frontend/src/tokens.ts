// Personal access tokens: a credential you give a program (an AI client, a script) so it can act as you, with less power.
import { AuthFailure, call, failure } from "./auth";

export type TokenScope = "read" | "propose" | "full";

export interface AccessToken {
  id: string;
  name: string;
  scope: TokenScope;
  created: number;
  expires: number;
  last_used: number | null;
  expired: boolean;
}

export interface TokenList {
  tokens: AccessToken[];
  scopes: TokenScope[];
  max_days: number;
  default_days: number;
  full_allowed: boolean;
}

export const SCOPE_TEXT: Record<TokenScope, { name: string; help: string }> = {
  read: { name: "Read only", help: "Can look at what you can see. Cannot change anything." },
  propose: { name: "Read and propose", help: "Can look, and suggest expenses or changes. Nothing happens until you approve it. The right choice for an AI client." },
  full: { name: "Full access", help: "Can do anything you can do on the web, except manage tokens, your password, two-factor sign-in or accounts." },
};

export const NEVER_NOTE = "A token can never create tokens, change your password, touch two-factor sign-in or manage accounts. Changing your password, or an administrator resetting it, ends all your tokens.";

const DAY = 86400;

/** "expires in 12 days", "expires today", or "expired" for a token. Times are seconds since 1970. */
export function expiryText(expires: number, now: number): string {
  if (expires <= now) return "expired";
  const days = Math.ceil((expires - now) / DAY);
  return days <= 1 ? "expires today" : `expires in ${days} days`;
}

export function lastUsedText(lastUsed: number | null, now: number): string {
  if (lastUsed === null) return "never used";
  const days = Math.floor((now - lastUsed) / DAY);
  return days <= 0 ? "used today" : days === 1 ? "used yesterday" : `used ${days} days ago`;
}

/** The line to give an AI client's configuration. The secret is shown once, so it is built from the value just returned. */
export function mcpSetting(secret: string): string {
  return `YORAITO_EXPENSES_TOKEN=${secret}`;
}

async function json<T>(path: string, init: RequestInit, fallback: string): Promise<T> {
  const response = await call(path, init);
  if (!response.ok) throw await failure(response, fallback);
  return (await response.json()) as T;
}

export const listTokens = () => json<TokenList>("/api/auth/tokens", {}, "Could not load your tokens.");
export const createToken = (name: string, scope: TokenScope, days: number) =>
  json<{ token: string; record: AccessToken }>("/api/auth/tokens", { method: "POST", body: JSON.stringify({ name, scope, days }) }, "Could not create the token.");
export const revokeToken = (id: string) => json<{ revoked: string }>(`/api/auth/tokens/${encodeURIComponent(id)}/revoke`, { method: "POST" }, "Could not revoke the token.");
export { AuthFailure };
