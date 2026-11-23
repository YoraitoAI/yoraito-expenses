import { describe, expect, it } from "vitest";
import { describeError } from "./api";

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
