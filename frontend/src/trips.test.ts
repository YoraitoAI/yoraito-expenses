import { describe, expect, it } from "vitest";
import { type Trip, awaitingDecision, budgetLine, dateRange, outsideTrip, tripTone, tripsForExpenses } from "./trips";

const trip = (over: Partial<Trip> = {}): Trip => ({
  trip_id: "t1", owner: "alice", name: "Berlin", destination: "Berlin", start: "2026-12-01", end: "2026-12-05", purpose: "", budget: "300",
  status: "approved", decided_by: null, decision_comment: "", summary: { spent: "120.00", expense_count: 1, budget: "300.00", remaining: "180.00", over_budget: false }, ...over,
});

describe("which trips an expense can go on", () => {
  it("are the person's own approved ones", () => {
    const all = [trip(), trip({ trip_id: "t2", owner: "bob" }), trip({ trip_id: "t3", status: "requested" }), trip({ trip_id: "t4", status: "cancelled" })];
    expect(tripsForExpenses(all, "alice").map((t) => t.trip_id)).toEqual(["t1"]);
  });
});

describe("trips waiting for a decision", () => {
  it("are requested trips that are not the person's own", () => {
    const all = [trip({ status: "requested" }), trip({ trip_id: "t2", owner: "bob", status: "requested" }), trip({ trip_id: "t3", owner: "bob" })];
    expect(awaitingDecision(all, "alice").map((t) => t.trip_id)).toEqual(["t2"]);
  });
});

describe("what a trip shows", () => {
  it("says the budget plainly, including when it is over", () => {
    expect(budgetLine(trip().summary, "USD")).toBe("Spent 120.00 of 300.00 USD (180.00 left)");
    expect(budgetLine({ spent: "80.00", expense_count: 1, budget: null, remaining: null, over_budget: false }, "USD")).toBe("Spent 80.00 USD");
    expect(budgetLine({ spent: "320.00", expense_count: 2, budget: "300.00", remaining: "-20.00", over_budget: true }, "USD")).toBe("Spent 320.00 of 300.00 USD: over budget by 20.00");
  });
  it("shows a one-day trip as one date", () => {
    expect(dateRange("2026-12-01", "2026-12-01")).toBe("2026-12-01");
    expect(dateRange("2026-12-01", "2026-12-05")).toBe("2026-12-01 to 2026-12-05");
  });
  it("colours each status", () => {
    expect(["approved", "requested", "rejected", "cancelled"].map((s) => tripTone(s as Trip["status"]))).toEqual(["ok", "warn", "bad", "quiet"]);
  });
});

describe("an expense date against a trip", () => {
  it("is fine within a week of the trip and flagged beyond it, matching the daemon's rule", () => {
    expect(outsideTrip(trip(), "2026-12-02")).toBe(false);
    expect(outsideTrip(trip(), "2026-12-12")).toBe(false); // 7 days after the last day
    expect(outsideTrip(trip(), "2026-12-13")).toBe(true);
    expect(outsideTrip(trip(), "2026-11-24")).toBe(false); // 7 days before the first day
    expect(outsideTrip(trip(), "2026-11-23")).toBe(true);
  });
  it("says nothing when no trip or no date is chosen yet", () => {
    expect(outsideTrip(undefined, "2026-12-02")).toBe(false);
    expect(outsideTrip(trip(), "")).toBe(false);
  });
});
