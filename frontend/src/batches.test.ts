import { describe, expect, it } from "vitest";
import { type Batch, canPayBatch, owed } from "./batches";
import type { Identity, Role } from "./identity";

const who = (user: string, ...roles: Role[]): Identity => ({ user, roles });
const batch = (over: Partial<Batch> = {}): Batch => ({
  batch_id: "b1", created_by: "carol", created_at: "2026-11-20T10:00:00+00:00", method: "ach", scheduled_date: "2026-11-30",
  currency: "USD", total: "30.00",
  lines: [
    { expense_id: "e1", owner: "alice", vendor: "A", base_amount: "10.00", status: "scheduled" },
    { expense_id: "e2", owner: "dan", vendor: "B", base_amount: "20.00", status: "paid" },
  ],
  payouts: [{ owner: "dan", count: 1, total: "20.00" }, { owner: "alice", count: 1, total: "10.00" }],
  paid_count: 1, status: "partly_paid", ...over,
});

describe("owed", () => {
  it("counts only what is still scheduled", () => {
    expect(owed(batch())).toBe(1);
    expect(owed(batch({ lines: [] }))).toBe(0);
  });
});

describe("canPayBatch", () => {
  const paidUp = batch({ lines: batch().lines.map((l) => ({ ...l, status: "paid" })), status: "paid", paid_count: 2 });
  it("is offered to finance and admin", () => {
    expect(canPayBatch(batch(), who("carol", "finance"))).toBe(true);
    expect(canPayBatch(batch(), who("root", "admin"))).toBe(true);
  });
  it("is not offered to others, to nobody, or once everything is paid", () => {
    expect(canPayBatch(batch(), who("bob", "manager"))).toBe(false);
    expect(canPayBatch(batch(), who("  ", "finance"))).toBe(false);
    expect(canPayBatch(paidUp, who("carol", "finance"))).toBe(false);
  });
  it("is not offered to someone the batch pays, unless segregation is off", () => {
    expect(canPayBatch(batch(), who("alice", "finance"))).toBe(false);
    expect(canPayBatch(batch(), who("alice", "finance"), false)).toBe(true);
  });
});
