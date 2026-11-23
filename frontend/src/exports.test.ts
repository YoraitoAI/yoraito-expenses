import { describe, expect, it } from "vitest";
import { canExportEvidence, evidenceUrl, exportUrl } from "./exports";
import type { Identity, Role } from "./identity";

describe("exportUrl", () => {
  it("exports everything when no status is chosen", () => {
    expect(exportUrl("")).toBe("/api/exports/expenses.csv");
  });
  it("offers the same file as an Excel workbook, with the same filter", () => {
    expect(exportUrl("", "xlsx")).toBe("/api/exports/expenses.xlsx");
    expect(exportUrl("paid", "xlsx")).toBe("/api/exports/expenses.xlsx?status=paid");
  });
  it("carries the status filter, escaped", () => {
    expect(exportUrl("paid")).toBe("/api/exports/expenses.csv?status=paid");
    expect(exportUrl("a&b")).toBe("/api/exports/expenses.csv?status=a%26b");
  });
});

describe("evidence pack", () => {
  const who = (user: string, ...roles: Role[]): Identity => ({ user, roles });
  it("links to the pack with the same filter", () => {
    expect(evidenceUrl("")).toBe("/api/exports/evidence.zip");
    expect(evidenceUrl("paid")).toBe("/api/exports/evidence.zip?status=paid");
  });
  it("is offered to finance and admin only", () => {
    expect(canExportEvidence(who("carol", "finance"))).toBe(true);
    expect(canExportEvidence(who("root", "admin"))).toBe(true);
    expect(canExportEvidence(who("bob", "manager"))).toBe(false);
    expect(canExportEvidence(who("alice", "employee"))).toBe(false);
    expect(canExportEvidence(who(" ", "finance"))).toBe(false);
  });
});
