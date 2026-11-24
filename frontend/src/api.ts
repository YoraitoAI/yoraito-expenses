import { type Identity, identityHeaders } from "./identity";

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message);
  }
}

/** Turn a failed response into a message a person can act on. */
export function describeError(status: number, body: { error?: unknown; detail?: unknown } | null, fallback: string): string {
  if (status === 401) return "You are not signed in. Run `yoraito-expenses open` to get a sign-in link.";
  const message = body?.error ?? body?.detail;
  return typeof message === "string" ? message : fallback;
}

/** A string body is JSON. A FormData body must not get a Content-Type: the browser adds one with its boundary. */
export function requestHeaders(identity: Identity, body?: BodyInit | null): Record<string, string> {
  return {
    Accept: "application/json",
    ...(typeof body === "string" ? { "Content-Type": "application/json" } : {}),
    ...identityHeaders(identity),
  };
}

/** Tell the app that this call came back unauthenticated, or that the account must change its password first, so it can
 * drop back to the sign-in page (or the forced change). The app only acts on it when per-user sign-in is on. */
function announceAuth(status: number, body: { code?: unknown } | null): void {
  if (status === 401 || (status === 403 && (body?.code === "password_change_required" || body?.code === "mfa_enrolment_required"))) {
    window.dispatchEvent(new Event("yoraito:signed-out"));
  }
}

export async function api<T>(path: string, identity: Identity, init: RequestInit = {}): Promise<T> {
  const response = await fetch(path, {
    ...init,
    credentials: "same-origin",
    headers: requestHeaders(identity, init.body),
  });
  if (!response.ok) {
    let body = null;
    try {
      body = await response.json();
    } catch {
      /* not JSON */
    }
    announceAuth(response.status, body);
    throw new ApiError(response.status, describeError(response.status, body, response.statusText || "Request failed"));
  }
  return response.json() as Promise<T>;
}

/** Fetch a file with the person's identity headers (a plain link cannot send them) and hand it to the browser to save. */
export async function download(path: string, identity: Identity, filename: string): Promise<void> {
  const response = await fetch(path, { credentials: "same-origin", headers: requestHeaders(identity) });
  if (!response.ok) {
    let body = null;
    try {
      body = await response.json();
    } catch {
      /* not JSON */
    }
    announceAuth(response.status, body);
    throw new ApiError(response.status, describeError(response.status, body, response.statusText || "Download failed"));
  }
  const url = URL.createObjectURL(await response.blob());
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 10_000);
}
