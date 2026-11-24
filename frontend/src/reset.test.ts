import { afterEach, describe, expect, it, vi } from "vitest";
import { completeReset, requestReset, resetAvailable, resetFromHash } from "./auth";

afterEach(() => vi.unstubAllGlobals());

const respond = (status: number, body: unknown) => new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });

describe("reset links", () => {
  it("reads the secret from the address, and only from a reset address", () => {
    expect(resetFromHash("#/reset?token=yxr_abc-DEF_123")).toBe("yxr_abc-DEF_123");
    expect(resetFromHash("#/reset")).toBe("");
    for (const other of ["", "#/", "#/expenses/1", "#/resetx", "#/reset?token=", "#/reset?token=a b", "#/reset?token=x&y=1", "#/reset?other=1"]) {
      expect(resetFromHash(other), other).toBeNull();
    }
  });

  it("is offered only when the daemon says it is set up", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => respond(200, { mode: "users", reset: true })));
    expect(await resetAvailable()).toBe(true);
    vi.stubGlobal("fetch", vi.fn(async () => respond(200, { mode: "users", reset: "yes" })));
    expect(await resetAvailable()).toBe(false);
    vi.stubGlobal("fetch", vi.fn(async () => respond(200, { mode: "users" })));
    expect(await resetAvailable()).toBe(false);
    vi.stubGlobal("fetch", vi.fn(async () => { throw new Error("down"); }));
    expect(await resetAvailable()).toBe(false);
  });

  it("asks with the trimmed name and shows the daemon's answer as it came", async () => {
    const fetchMock = vi.fn(async () => respond(200, { ok: true, message: "If that account can be reset by email, a link is on its way." }));
    vi.stubGlobal("fetch", fetchMock);
    expect(await requestReset("  alice ")).toContain("a link is on its way");
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("/api/auth/reset/request");
    expect(JSON.parse(String(init.body))).toEqual({ user: "alice" });
  });

  it("sends the secret in the body, never in the address, and surfaces a refusal", async () => {
    const fetchMock = vi.fn(async () => respond(400, { error: "This link has expired or has already been used.", code: "invalid_reset" }));
    vi.stubGlobal("fetch", fetchMock);
    await expect(completeReset("yxr_secret", "a long new password")).rejects.toMatchObject({ code: "invalid_reset" });
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("/api/auth/reset/complete");
    expect(url).not.toContain("yxr_secret");
    expect(JSON.parse(String(init.body))).toEqual({ token: "yxr_secret", password: "a long new password" });
  });
});
