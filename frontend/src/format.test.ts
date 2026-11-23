import { describe, expect, it } from "vitest";
import { formatDate, formatMoney, groupDigits, roleLabel } from "./format";

describe("groupDigits", () => {
  it("groups thousands and keeps the fraction exactly", () => {
    expect(groupDigits("1234567.50")).toBe("1,234,567.50");
    expect(groupDigits("1000")).toBe("1,000");
    expect(groupDigits("999")).toBe("999");
    expect(groupDigits("0.5")).toBe("0.5");
  });
  it("handles negatives", () => {
    expect(groupDigits("-1234.5")).toBe("-1,234.5");
  });
  it("never goes through a float: precision beyond 2^53 survives", () => {
    expect(groupDigits("12345678901234567.8901")).toBe("12,345,678,901,234,567.8901");
    expect(groupDigits("0.1000000000000000055")).toBe("0.1000000000000000055");
    expect(groupDigits("36500000.0000")).toBe("36,500,000.0000");
  });
  it("shows anything that is not a plain decimal exactly as received", () => {
    for (const odd of ["", "abc", "1e9", "1,234", "1.2.3", "NaN"]) expect(groupDigits(odd)).toBe(odd);
  });
});

describe("roleLabel", () => {
  it("writes the cfo role as an acronym and the others as words", () => {
    expect(roleLabel("cfo")).toBe("CFO");
    expect(roleLabel("manager")).toBe("Manager");
    expect(roleLabel("finance")).toBe("Finance");
    expect(roleLabel("")).toBe("");
  });
});

describe("formatMoney and formatDate", () => {
  it("joins amount and currency", () => {
    expect(formatMoney("108.25", "USD")).toBe("108.25 USD");
    expect(formatMoney("45000", "IDR")).toBe("45,000 IDR");
  });
  it("trims a timestamp to its date and tolerates missing values", () => {
    expect(formatDate("2026-11-14T10:20:30+00:00")).toBe("2026-11-14");
    expect(formatDate(null)).toBe("");
    expect(formatDate(undefined)).toBe("");
  });
});
