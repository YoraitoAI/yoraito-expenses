import { describe, expect, it } from "vitest";
import { describeError, requestHeaders } from "./api";

describe("describeError", () => {
  it("tells a signed-out person how to sign in", () => {
    expect(describeError(401, { error: "install_key_required" }, "x")).toContain("yoraito-expenses open");
  });
  it("uses the daemon's own message when there is one", () => {
    expect(describeError(409, { error: "nobody can approve their own expense" }, "x")).toBe("nobody can approve their own expense");
    expect(describeError(422, { detail: "missing field: amount" }, "x")).toBe("missing field: amount");
  });
  it("falls back when the body has nothing usable", () => {
    expect(describeError(500, null, "Server Error")).toBe("Server Error");
    expect(describeError(500, { error: { nested: true } }, "Server Error")).toBe("Server Error");
  });
});

describe("requestHeaders", () => {
  const alice = { user: "alice", roles: ["employee" as const] };
  it("marks a JSON string body as JSON", () => {
    expect(requestHeaders(alice, '{"a":1}')["Content-Type"]).toBe("application/json");
  });
  it("leaves the content type to the browser for an upload, which needs its own multipart boundary", () => {
    expect(requestHeaders(alice, new FormData())["Content-Type"]).toBeUndefined();
  });
  it("sets no content type without a body, and always carries the identity", () => {
    const h = requestHeaders(alice);
    expect(h["Content-Type"]).toBeUndefined();
    expect(h["X-Yoraito-User"]).toBe("alice");
  });
});
