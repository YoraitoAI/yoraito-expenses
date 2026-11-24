// Trips: requested and approved before the money is spent, then expenses go on them.

export type TripStatus = "requested" | "approved" | "rejected" | "cancelled";

export interface TripSummary {
  spent: string;
  expense_count: number;
  budget: string | null;
  remaining: string | null;
  over_budget: boolean;
  draft_count?: number;
  draft_total?: string;
}

export interface Trip {
  trip_id: string;
  owner: string;
  name: string;
  destination: string;
  start: string;
  end: string;
  purpose: string;
  budget: string | null;
  status: TripStatus;
  decided_by: string | null;
  decision_comment: string;
  summary: TripSummary;
}

export const STATUS_TEXT: Record<TripStatus, string> = {
  requested: "Waiting for approval",
  approved: "Approved",
  rejected: "Not approved",
  cancelled: "Cancelled",
};

export const WINDOW_DAYS = 7; // how far from the trip an expense may be dated and still belong to it (the daemon enforces it)

export function tripTone(status: TripStatus): "ok" | "warn" | "bad" | "quiet" {
  return status === "approved" ? "ok" : status === "requested" ? "warn" : status === "rejected" ? "bad" : "quiet";
}

/** Trips an expense could go on: the person's own, approved. */
export function tripsForExpenses(trips: Trip[], user: string): Trip[] {
  return trips.filter((t) => t.owner === user && t.status === "approved");
}

/** Trips waiting on a decision from someone other than the traveller. */
export function awaitingDecision(trips: Trip[], user: string): Trip[] {
  return trips.filter((t) => t.status === "requested" && t.owner !== user);
}

export function dateRange(start: string, end: string): string {
  return start === end ? start : `${start} to ${end}`;
}

/** "Spent 120 of 300 (180 left)", or "Spent 120" with no budget, or "Over budget by 20". */
export function budgetLine(s: TripSummary, currency: string): string {
  if (s.budget === null) return `Spent ${s.spent} ${currency}`;
  if (s.over_budget) return `Spent ${s.spent} of ${s.budget} ${currency}: over budget by ${(Number(s.spent) - Number(s.budget)).toFixed(2)}`;
  return `Spent ${s.spent} of ${s.budget} ${currency} (${s.remaining} left)`;
}

/** What the expense form needs to know about a trip's dates, so a date outside them is explained before saving. */
export function outsideTrip(trip: Trip | undefined, expenseDate: string): boolean {
  if (!trip || !expenseDate) return false;
  const day = (s: string) => Date.parse(s + "T00:00:00Z");
  const slack = WINDOW_DAYS * 86400000;
  return day(expenseDate) < day(trip.start) - slack || day(expenseDate) > day(trip.end) + slack;
}
