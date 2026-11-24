import { afterEach, describe, expect, it, vi } from "vitest";
import { AuthFailure, type SessionUser, changePassword, codeKind, completeCode, getMe, getMode, groupSecret, isAdmin, login, logout, mfaDisable, mfaEnable, mfaNewRecoveryCodes, mfaSetup, passwordProblem, recoveryCodesText, toIdentity, waitText } from "./auth";

const user = (over: Partial<SessionUser> = {}): SessionUser => ({
  user_id: "alice", display_name: "Alice", roles: ["employee"], disabled: false, must_change_password: false,
  mfa_enabled: false, mfa_required: false, recovery_codes_remaining: 0, ...over,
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
    expect(await login("  alice ", "correct horse battery staple")).toEqual({ kind: "user", user: user() });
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

describe("two-factor sign-in", () => {
  it("tells the password step apart from a finished sign-in", async () => {
    vi.stubGlobal("fetch", () => respond(200, { mfa_required: true, challenge: "tok-123" }));
    expect(await login("alice", "correct horse battery staple")).toEqual({ kind: "code", challenge: "tok-123" });
  });

  it("sends the code once, in a POST body with the challenge, never in the URL", async () => {
    const seen: { url: string; init: RequestInit }[] = [];
    vi.stubGlobal("fetch", (url: string, init: RequestInit) => {
      seen.push({ url, init });
      return respond(200, { user: user({ mfa_enabled: true }) });
    });
    expect((await completeCode("tok-123", "123456")).mfa_enabled).toBe(true);
    expect(seen[0].url).toBe("/api/auth/mfa");
    expect(JSON.parse(seen[0].init.body as string)).toEqual({ challenge: "tok-123", code: "123456" });
  });

  it("surfaces a wrong code, an expired challenge and a lock-out with the daemon's words", async () => {
    vi.stubGlobal("fetch", () => respond(401, { error: "That code is not right.", code: "invalid_code" }));
    await expect(completeCode("t", "000000")).rejects.toMatchObject({ code: "invalid_code", message: "That code is not right." });
    vi.stubGlobal("fetch", () => respond(401, { error: "That sign-in timed out.", code: "challenge_expired" }));
    await expect(completeCode("t", "000000")).rejects.toMatchObject({ code: "challenge_expired" });
    vi.stubGlobal("fetch", () => respond(429, { error: "Too many failed attempts.", code: "locked" }, { "Retry-After": "900" }));
    await expect(completeCode("t", "000000")).rejects.toMatchObject({ code: "locked", retryAfter: 900 });
  });

  it("manages setup, enabling, recovery codes and turning it off", async () => {
    const calls: { url: string; body: unknown }[] = [];
    vi.stubGlobal("fetch", (url: string, init: RequestInit) => {
      calls.push({ url, body: init.body ? JSON.parse(init.body as string) : null });
      if (url.endsWith("/setup")) return respond(200, { secret: "ABCD", uri: "otpauth://x", issuer: "Y" });
      if (url.endsWith("/enable")) return respond(200, { recovery_codes: ["AAAAA-BBBBB"], user: user({ mfa_enabled: true }) });
      if (url.endsWith("/recovery")) return respond(200, { recovery_codes: ["CCCCC-DDDDD"] });
      return respond(200, { user: user() });
    });
    expect((await mfaSetup()).secret).toBe("ABCD");
    expect((await mfaEnable("123456")).recovery_codes).toEqual(["AAAAA-BBBBB"]);
    expect((await mfaNewRecoveryCodes("pw", "123456")).recovery_codes).toEqual(["CCCCC-DDDDD"]);
    expect((await mfaDisable("pw", "123456")).user.mfa_enabled).toBe(false);
    expect(calls.map((c) => c.url)).toEqual(["/api/auth/mfa/setup", "/api/auth/mfa/enable", "/api/auth/mfa/recovery", "/api/auth/mfa/disable"]);
    expect(calls[3].body).toEqual({ password: "pw", code: "123456" });
  });
});

describe("two-factor helpers", () => {
  it("groups the secret in fours for reading and typing", () => {
    expect(groupSecret("ABCDEFGHIJKLMNOP")).toBe("ABCD EFGH IJKL MNOP");
    expect(groupSecret("ABCD EFGH")).toBe("ABCD EFGH");
    expect(groupSecret("ABCDEF")).toBe("ABCD EF");
  });
  it("tells an app code from a recovery code from neither", () => {
    expect(codeKind("123456")).toBe("app");
    expect(codeKind("123 456")).toBe("app");
    expect(codeKind(" 123456 ")).toBe("app");
    expect(codeKind("ABCDE-FGHJK")).toBe("recovery");
    expect(codeKind("abcde fghjk")).toBe("recovery");
    expect(codeKind("ABCDEFGHJK")).toBe("recovery");
    for (const bad of ["", "12345", "1234567", "ABCDE-FGHJ", "ABCDE-FGHJKL", "12 34", "ab#de-fghjk"]) expect(codeKind(bad), bad).toBeNull();
  });
  it("makes the recovery codes into a small text file", () => {
    const text = recoveryCodesText(["AAAAA-BBBBB", "CCCCC-DDDDD"], "alice");
    expect(text).toMatch(/^Recovery codes for alice/);
    expect(text).toContain("AAAAA-BBBBB\nCCCCC-DDDDD");
    expect(text).toMatch(/works once/);
  });
});
