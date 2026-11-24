import { describe, expect, it } from "vitest";
import { outcomeText, outcomeTone, receiptLink } from "./mailbox";

describe("mailbox outcomes", () => {
  it("says each outcome in plain words and shows an unknown one as it is", () => {
    expect(outcomeText("stored")).toBe("Receipt saved");
    expect(outcomeText("rejected-unknown-sender")).toMatch(/sender is not on the list/);
    expect(outcomeText("something-new")).toBe("something-new");
  });
  it("marks only a saved receipt as good, and a duplicate as quiet", () => {
    expect(outcomeTone("stored")).toBe("ok");
    expect(outcomeTone("already-seen")).toBe("quiet");
    expect(outcomeTone("rejected-unauthenticated")).toBe("warn");
  });
  it("links a receipt to a new expense", () => {
    expect(receiptLink("ab")).toBe("#/new?receipt=ab");
  });
});
