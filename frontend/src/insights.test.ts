import { describe, expect, it } from "vitest";
import { barPercent, budgetPayload, reportQuery, scopeLabel, validateBudget, validateRange } from "./insights";
import { sharePercent, toUnits } from "./money";

const form = (over = {}) => ({ period: "2026-11", amount: "5000", category_id: "", project_id: "", department: "", ...over });

describe("toUnits", () => {
  it("reads plain decimals exactly", () => {
    expect(toUnits("1")).toBe(1_000_000n);
    expect(toUnits("0.0001")).toBe(100n);
    expect(toUnits("1234567.50")).toBe(1_234_567_500_000n);
    expect(toUnits("-2.5")).toBe(-2_500_000n);
  });
  it("is exact beyond the range of a JavaScript number", () => {
    expect(toUnits("12345678901234567.8901")).toBe(12_345_678_901_234_567_890_100n);
  });
  it("refuses what it cannot represent exactly or does not understand", () => {
    for (const bad of ["", "abc", "1,5", "1.2.3", "1e3", "0.1234567"]) expect(toUnits(bad), bad).toBeNull();
  });
});

describe("sharePercent", () => {
  it("divides exact amounts", () => {
    expect(sharePercent("25", "100")).toBe(25);
    expect(sharePercent("1", "3")).toBe(33.33);
    expect(sharePercent("100.10", "300.30")).toBe(33.33);
    expect(sharePercent("360.35", "360.35")).toBe(100);
  });
  it("stays exact where floats drift", () => {
    expect(sharePercent("0.1", "0.3")).toBe(33.33); // 0.1/0.3 in floats is 0.33333333333333337
    expect(sharePercent("12345678901234567.8901", "24691357802469135.7802")).toBe(50);
  });
  it("gives null rather than a wrong number", () => {
    expect(sharePercent("5", "0")).toBeNull();
    expect(sharePercent("5", "-10")).toBeNull();
    expect(sharePercent("x", "10")).toBeNull();
  });
});

describe("validateBudget", () => {
  it("accepts a year, a quarter or a month", () => {
    for (const period of ["2026", "2026-Q4", "2026-11", " 2026-01 "]) expect(validateBudget(form({ period })), period).toEqual({});
  });
  it("refuses anything else", () => {
    for (const period of ["", "26", "2026-13", "2026-00", "2026-Q5", "2026-1", "Q4-2026", "November"]) {
      expect(validateBudget(form({ period })).period, period).toBeDefined();
    }
  });
  it("needs a plain positive amount", () => {
    for (const amount of ["", "0", "-5", "1,000", "5k", ".5"]) expect(validateBudget(form({ amount })).amount, amount).toBeDefined();
    expect(validateBudget(form({ amount: "5000.00" })).amount).toBeUndefined();
  });
});

describe("budgetPayload and scopeLabel", () => {
  it("sends only the scopes that were filled in", () => {
    expect(budgetPayload(form())).toEqual({ period: "2026-11", amount: "5000" });
    expect(budgetPayload(form({ category_id: " travel ", department: "eng" }))).toEqual({
      period: "2026-11", amount: "5000", category_id: "travel", department: "eng",
    });
  });
  it("describes a budget's scope in words", () => {
    expect(scopeLabel({ category_id: null, project_id: null, department: null })).toBe("everything");
    expect(scopeLabel({ category_id: "travel", project_id: null, department: "eng" })).toBe("category travel, department eng");
  });
});

describe("barPercent", () => {
  it("clamps for drawing and tolerates junk", () => {
    expect(barPercent("83.00")).toBe(83);
    expect(barPercent("117.00")).toBe(100);
    expect(barPercent("0")).toBe(0);
    for (const odd of ["", "abc", "-5", "NaN"]) expect(barPercent(odd)).toBe(0);
  });
});

describe("validateRange and reportQuery", () => {
  it("accepts empty ends and real, ordered dates", () => {
    expect(validateRange("", "")).toBeNull();
    expect(validateRange("2026-11-01", "")).toBeNull();
    expect(validateRange("2026-11-01", "2026-11-30")).toBeNull();
    expect(validateRange("2026-11-20", "2026-11-20")).toBeNull();
  });
  it("refuses impossible or reversed dates", () => {
    expect(validateRange("2026-02-30", "")).toContain("start");
    expect(validateRange("", "soon")).toContain("end");
    expect(validateRange("2026-12-01", "2026-01-01")).toContain("after");
  });
  it("builds the query, leaving out empty dates", () => {
    expect(reportQuery({ groupBy: "vendor", start: "", end: "", statuses: [] })).toBe("group_by=vendor");
    expect(reportQuery({ groupBy: "month", start: "2026-11-01", end: "2026-11-30", statuses: ["approved", "paid"] })).toBe(
      "group_by=month&start=2026-11-01&end=2026-11-30&statuses=approved%2Cpaid",
    );
  });
});
