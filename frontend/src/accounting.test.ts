import { describe, expect, it } from "vitest";
import { FORMAT_TEXT, downloadName, skippedText, waitingText } from "./accounting";
import { canOpen } from "./access";
import { parseRoute } from "./route";

describe("accounting text", () => {
  it("says what is waiting, with the right plurals", () => {
    expect(waitingText({ count: 0, total: "0" }, "USD")).toMatch(/Nothing is waiting/);
    expect(waitingText({ count: 1, total: "40.50" }, "USD")).toBe("1 approved expense (40.50 USD) will go into the next journal.");
    expect(waitingText({ count: 3, total: "120.00" }, "USD")).toContain("3 approved expenses");
  });
  it("explains that an uncoded expense is held back rather than guessed", () => {
    expect(skippedText(1)).toMatch(/^1 approved expense cannot be exported yet/);
    expect(skippedText(2)).toMatch(/^2 approved expenses cannot be exported yet/);
    expect(skippedText(2)).toMatch(/never posted to a guessed account/);
  });
  it("names a download after its journal and format, QuickBooks as .iif", () => {
    expect(downloadName({ journal_id: "journal-1", format: "xero" })).toBe("journal-1-xero.csv");
    expect(downloadName({ journal_id: "journal-1", format: "quickbooks" })).toBe("journal-1-quickbooks.iif");
    expect(Object.keys(FORMAT_TEXT)).toEqual(["csv", "xero", "quickbooks"]);
  });
});

describe("accounting access and route", () => {
  it("is offered to finance, the CFO and admins only", () => {
    expect(canOpen("#/accounting", ["employee"])).toBe(false);
    expect(canOpen("#/accounting", ["manager"])).toBe(false);
    expect(canOpen("#/accounting", ["employee", "finance"])).toBe(true);
    expect(canOpen("#/accounting", ["admin"])).toBe(true);
  });
  it("has a route", () => {
    expect(parseRoute("#/accounting")).toEqual({ page: "accounting" });
    expect(parseRoute("#/accounting/")).toEqual({ page: "accounting" });
  });
});
