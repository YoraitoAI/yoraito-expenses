import { describe, expect, it } from "vitest";
import { exportUrl } from "./exports";

describe("exportUrl", () => {
  it("exports everything when no status is chosen", () => {
    expect(exportUrl("")).toBe("/api/exports/expenses.csv");
  });
  it("carries the status filter, escaped", () => {
    expect(exportUrl("paid")).toBe("/api/exports/expenses.csv?status=paid");
    expect(exportUrl("a&b")).toBe("/api/exports/expenses.csv?status=a%26b");
  });
});
