import { describe, expect, it } from "vitest";
import { SCOPE_TEXT, expiryText, lastUsedText, mcpSetting } from "./tokens";

const DAY = 86400;

describe("token text", () => {
  it("says when a token expires", () => {
    expect(expiryText(1000 + 12 * DAY, 1000)).toBe("expires in 12 days");
    expect(expiryText(1000 + DAY / 2, 1000)).toBe("expires today");
    expect(expiryText(1000, 1000)).toBe("expired");
    expect(expiryText(500, 1000)).toBe("expired");
  });
  it("says when it was last used, or that it never was", () => {
    expect(lastUsedText(null, 1000)).toBe("never used");
    expect(lastUsedText(1000, 1000 + 100)).toBe("used today");
    expect(lastUsedText(1000, 1000 + DAY)).toBe("used yesterday");
    expect(lastUsedText(1000, 1000 + 5 * DAY)).toBe("used 5 days ago");
  });
  it("builds the setting for an AI client from the secret", () => {
    expect(mcpSetting("yxp_abc")).toBe("YORAITO_EXPENSES_TOKEN=yxp_abc");
  });
  it("describes every scope in plain words, and calls propose the one for an AI client", () => {
    expect(Object.keys(SCOPE_TEXT)).toEqual(["read", "propose", "full"]);
    expect(SCOPE_TEXT.propose.help).toMatch(/AI client/);
    expect(SCOPE_TEXT.read.help).toMatch(/Cannot change anything/);
  });
});
