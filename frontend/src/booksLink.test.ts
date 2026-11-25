import { describe, expect, it } from "vitest";
import { type BooksAccount, type BooksCheck, checkText, glChoices, providerName, syncedText } from "./accounting";

const chart: BooksAccount[] = [
  { code: "2100", name: "Employee Reimbursements Payable", type: "CURRLIAB", is_expense: false },
  { code: "6400", name: "Meals and Entertainment", type: "EXPENSE", is_expense: true },
  { code: "6530", name: "Fuel and Vehicle", type: "EXPENSE", is_expense: true },
];

const check = (booked: number, different: number, missing: number): BooksCheck => ({ provider: "xero", booked, different, missing, entries: [] });

describe("checking the books", () => {
  it("says all booked only when every expense is", () => {
    expect(checkText(check(3, 0, 0))).toBe("All 3 expenses are booked in Xero.");
    expect(checkText(check(1, 0, 0))).toBe("All 1 expense is booked in Xero.");
  });
  it("says what is not, in plain words, and never calls a difference 'missing'", () => {
    expect(checkText(check(1, 1, 1))).toBe("1 of 3 booked in Xero, 1 found but not as exported, 1 not found yet.");
    expect(checkText(check(0, 0, 2))).toBe("0 of 2 booked in Xero, 2 not found yet.");
    expect(checkText(check(0, 0, 0))).toBe("Nothing to check.");
  });
  it("names providers, and falls back to the raw name", () => {
    expect(providerName("xero")).toBe("Xero");
    expect(providerName("sage")).toBe("sage");
  });
});

describe("choosing a GL account from the books", () => {
  it("offers expense accounts first, each as code and name", () => {
    expect(glChoices(chart, "").map((c) => c.label)).toEqual(["6400 · Meals and Entertainment", "6530 · Fuel and Vehicle", "2100 · Employee Reimbursements Payable"]);
  });
  it("keeps a code that is not in the books visible, marked, instead of silently dropping it", () => {
    const choices = glChoices(chart, "9999");
    expect(choices[0]).toEqual({ code: "9999", label: "9999 · not in your books" });
    expect(glChoices(chart, "6400").some((c) => c.label.includes("not in your books"))).toBe(false);
  });
});

describe("when the chart was read", () => {
  it("says so before it has been read", () => expect(syncedText(null)).toBe("chart not read yet"));
  it("shows the time once it has", () => expect(syncedText(1_764_000_000)).toMatch(/^chart read /));
});
