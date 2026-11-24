import { describe, expect, it } from "vitest";
import { type CardLine, importSummary, matchable, needsAttention, visibleLines } from "./cards";

const line = (over: Partial<CardLine>): CardLine => ({
  line_id: "l1", date: "2026-11-20", description: "Cafe", amount: "4.50", currency: "", cardholder: "alice", card_label: "",
  state: "unmatched", expense_id: null, dismissed: null, suggestions: [], missing_receipt: true, ...over,
});

describe("what needs attention", () => {
  it("is a charge with no expense, a suggestion to confirm, or a matched expense with no receipt", () => {
    expect(needsAttention(line({ state: "unmatched" }))).toBe(true);
    expect(needsAttention(line({ state: "suggested" }))).toBe(true);
    expect(needsAttention(line({ state: "matched", missing_receipt: true }))).toBe(true);
    expect(needsAttention(line({ state: "matched", missing_receipt: false }))).toBe(false);
    expect(needsAttention(line({ state: "dismissed", missing_receipt: false }))).toBe(false);
    expect(needsAttention(line({ state: "credit", missing_receipt: false }))).toBe(false);
  });
  it("filters the list, and 'all' shows everything", () => {
    const rows = [line({ line_id: "a" }), line({ line_id: "b", state: "dismissed", missing_receipt: false })];
    expect(visibleLines(rows, "attention").map((l) => l.line_id)).toEqual(["a"]);
    expect(visibleLines(rows, "all")).toHaveLength(2);
  });
});

describe("import summary", () => {
  it("says what was added, what was already there and refunds, with the right plurals", () => {
    expect(importSummary({ imported: 1, already_imported: 0, credits: 0 })).toBe("1 new charge added.");
    expect(importSummary({ imported: 4, already_imported: 2, credits: 1 })).toBe("4 new charges added, 2 already on file, 1 refund.");
  });
});

describe("matchable expenses", () => {
  const ex = [{ id: "e1", owner: "alice", status: "draft" }, { id: "e2", owner: "bob", status: "draft" }, { id: "e3", owner: "alice", status: "void" }, { id: "e4", owner: "alice", status: "submitted" }];
  it("are the cardholder's own, not voided, and not already matched to another charge", () => {
    const rows = [line({ line_id: "x", expense_id: "e4", state: "matched" }), line({})];
    expect(matchable(ex, rows[1], rows).map((e) => e.id)).toEqual(["e1"]);
  });
});
