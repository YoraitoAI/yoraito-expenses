import { describe, expect, it } from "vitest";
import { canOpen } from "./access";

describe("canOpen", () => {
  it("offers budgets from manager upward and reimbursements to those who pay", () => {
    expect(canOpen("#/budgets", ["employee"])).toBe(false);
    for (const r of ["manager", "finance", "cfo", "admin"]) expect(canOpen("#/budgets", ["employee", r])).toBe(true);
    for (const r of ["employee", "manager"]) expect(canOpen("#/reimbursements", ["employee", r])).toBe(false);
    for (const r of ["finance", "cfo", "admin"]) expect(canOpen("#/reimbursements", ["employee", r])).toBe(true);
  });
  it("offers everything else to everyone", () => {
    for (const href of ["#/", "#/queue", "#/activity", "#/proposals", "#/delegation", "#/reports", "#/categories"]) {
      expect(canOpen(href, ["employee"])).toBe(true);
    }
  });
});
