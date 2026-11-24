import { afterEach, describe, expect, it, vi } from "vitest";
import { AuthFailure, type SessionUser, changePassword, getMe, getMode, isAdmin, login, logout, passwordProblem, toIdentity, waitText } from "./auth";

const user = (over: Partial<SessionUser> = {}): SessionUser => ({
  user_id: "alice", display_name: "Alice", roles: ["employee"], disabled: false, must_change_password: false, ...over,
});

function respond(status: number, body: unknown, headers: Record<string, string> = {}) {
  return Promise.resolve(new Response(typeof body === "string" ? body : JSON.stringify(body), { status, headers }));
}

afterEach(() => vi.unstubAllGlobals());

describe("passwordProblem", () => {
  it("accepts a long passphrase that matches its confirmation", () => {
    expect(passwordProblem("correct horse battery staple", "correct horse battery staple", "alice")).toBeNull();
    expect(passwordProblem("only lowercase words here", "only lowercase words here")).toBeNull(); // no composition rules
  });
  it("asks for length first", () => {
    expect(passwordProblem("short", "short")).toMatch(/at least 12/);
    expect(passwordProblem("elevenchars", "elevenchars")).toMatch(/at least 12/);
  });
  it("refuses an over-long password and one containing the account name", () => {
    expect(passwordProblem("x".repeat(257), "x".repeat(257))).toMatch(/at most 256/);
    expect(passwordProblem("my-ALICE-passphrase!", "my-ALICE-passphrase!", "alice")).toMatch(/account name/);
    expect(passwordProblem("my-al-passphrase!!", "my-al-passphrase!!", "al")).toBeNull(); // a very short name is not worth refusing on
  });
  it("needs the confirmation to match", () => {
    expect(passwordProblem("correct horse battery staple", "correct horse battery stapl")).toMatch(/do not match/);
  });
});

describe("waitText", () => {
  it("says how long, in a person's units", () => {
    expect(waitText(null)).toBe("");
    expect(waitText(30)).toBe("Try again in 1 minute.");
    expect(waitText(15 * 60)).toBe("Try again in 15 minutes.");
    expect(waitText(24 * 3600)).toBe("Try again in 24 hours.");
  });
});

describe("toIdentity and isAdmin", () => {
  it("uses the account's own id and roles, dropping any it does not know", () => {
    expect(toIdentity(user({ roles: ["employee", "manager", "wizard" as never] }))).toEqual({ user: "alice", roles: ["employee", "manager"] });
  });
  it("knows an administrator", () => {
    expect(isAdmin(user({ roles: ["employee", "admin"] }))).toBe(true);
    expect(isAdmin(user())).toBe(false);
    expect(isAdmin(null)).toBe(false);
  });
});

describe("talking to the daemon", () => {
  it("reads the mode, falling back to headers if it cannot be reached or says something else", async () => {
    vi.stubGlobal("fetch", () => respond(200, { mode: "users" }));
    expect(await getMode()).toBe("users");
    vi.stubGlobal("fetch", () => respond(200, { mode: "surprise" }));
    expect(await getMode()).toBe("headers");
    vi.stubGlobal("fetch", () => Promise.reject(new Error("offline")));
    expect(await getMode()).toBe("headers");
  });

  it("returns null for nobody signed in, the account when signed in, and throws on a real error", async () => {
    vi.stubGlobal("fetch", () => respond(401, { error: "Sign in" }));
    expect(await getMe()).toBeNull();
    vi.stubGlobal("fetch", () => respond(200, { user: user() }));
    expect((await getMe())?.user_id).toBe("alice");
    vi.stubGlobal("fetch", () => respond(500, { error: "boom" }));
    await expect(getMe()).rejects.toBeInstanceOf(AuthFailure);
  });

  it("sends the password once, in a POST body to the same origin, never in the URL", async () => {
    const seen: { url: string; init: RequestInit }[] = [];
    vi.stubGlobal("fetch", (url: string, init: RequestInit) => {
      seen.push({ url, init });
      return respond(200, { user: user() });
    });
    await login("  alice ", "correct horse battery staple");
    expect(seen[0].url).toBe("/api/auth/login");
    expect(seen[0].url).not.toMatch(/password|correct/);
    expect(seen[0].init.method).toBe("POST");
    expect(seen[0].init.credentials).toBe("same-origin");
    expect(JSON.parse(seen[0].init.body as string)).toEqual({ user: "alice", password: "correct horse battery staple" });
  });

  it("turns a refusal into a typed failure with the daemon's own words", async () => {
    vi.stubGlobal("fetch", () => respond(401, { error: "That user name and password do not match.", code: "invalid_credentials" }));
    await expect(login("alice", "nope")).rejects.toMatchObject({ code: "invalid_credentials", message: "That user name and password do not match.", retryAfter: null });
  });

  it("carries how long to wait when the name is locked", async () => {
    vi.stubGlobal("fetch", () => respond(429, { error: "Too many failed attempts.", code: "locked" }, { "Retry-After": "900" }));
    await expect(login("alice", "nope")).rejects.toMatchObject({ code: "locked", retryAfter: 900 });
  });

  it("copes with an error that is not JSON", async () => {
    vi.stubGlobal("fetch", () => respond(502, "<html>bad gateway</html>"));
    await expect(login("alice", "x")).rejects.toMatchObject({ code: "http_502", message: "Could not sign in." });
  });

  it("changes a password and signs out", async () => {
    const paths: string[] = [];
    vi.stubGlobal("fetch", (url: string) => {
      paths.push(url);
      return respond(200, { user: user(), signed_out: true });
    });
    expect((await changePassword("old password here", "new password here!")).user_id).toBe("alice");
    await logout();
    expect(paths).toEqual(["/api/auth/password", "/api/auth/logout"]);
  });
});
