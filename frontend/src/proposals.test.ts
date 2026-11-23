import { describe, expect, it } from "vitest";
import type { Identity } from "./identity";
import { type Proposal, describeProposal, forUser, pendingFor, proposerLabel } from "./proposals";

const who = (user: string, ...roles: Identity["roles"]): Identity => ({ user, roles: roles.length ? roles : ["employee"] });
function proposal(over: Partial<Proposal> = {}): Proposal {
  return {
    proposal_id: "proposal-1", action: "create_expense", payload: { amount: "42.50", currency: "usd", vendor: "Cafe Nero", date: "2026-11-10" },
    summary: "Coffee", on_behalf_of: "alice", proposed_by: "proposal:mcp", status: "pending", created_at: "2026-11-20T10:00:00+00:00",
    decided_by: null, decided_at: null, comment: null, result: null, ...over,
  };
}

describe("proposerLabel", () => {
  it("names the AI client and shows anything else as it is", () => {
    expect(proposerLabel("proposal:mcp")).toBe("an AI client (mcp)");
    expect(proposerLabel("proposal:claude")).toBe("claude");
    expect(proposerLabel("alice")).toBe("alice");
    expect(proposerLabel("")).toBe("unknown");
  });
});

describe("describeProposal", () => {
  it("spells out a new draft expense, with the amount grouped but exact", () => {
    const d = describeProposal(proposal({ payload: { amount: "1234567.50", currency: "usd", vendor: "Acme", date: "2026-11-10", category_id: "equipment" } }));
    expect(d.headline).toBe("Create a draft expense for Acme");
    expect(d.rows).toEqual([["Vendor", "Acme"], ["Amount", "1,234,567.50 USD"], ["Date", "2026-11-10"], ["Category", "equipment"]]);
  });
  it("says plainly that approving makes a draft and skips no control", () => {
    const d = describeProposal(proposal());
    expect(d.effect).toContain("draft");
    expect(d.effect).toContain("every approval level");
  });
  it("includes only the optional fields that were given", () => {
    const labels = describeProposal(proposal({ payload: { amount: "5", currency: "EUR", vendor: "V", date: "2026-11-10", fx_rate: "1.0825", department: "eng" } })).rows.map((r) => r[0]);
    expect(labels).toEqual(["Vendor", "Amount", "Date", "Department", "Exchange rate"]);
  });
  it("describes an edit to a draft and links the expense", () => {
    const d = describeProposal(proposal({ action: "update_draft", payload: { expense_id: "e-1", vendor: "Kiosk Ltd", category_id: "meals" } }));
    expect(d.headline).toBe("Change a draft expense");
    expect(d.expenseId).toBe("e-1");
    expect(d.rows).toEqual([["Vendor", "Kiosk Ltd"], ["Category", "meals"]]);
  });
  it("does not pretend to understand an action it does not know", () => {
    const d = describeProposal(proposal({ action: "pay_everyone", payload: { x: "1" } }));
    expect(d.headline).toContain("Unknown request");
    expect(d.effect).toContain("approve nothing you cannot read");
  });
  it("tolerates a payload missing fields without throwing", () => {
    expect(() => describeProposal(proposal({ payload: {} }))).not.toThrow();
  });
});

describe("forUser and pendingFor", () => {
  const all = [
    proposal({ proposal_id: "a", created_at: "2026-11-01T00:00:00+00:00" }),
    proposal({ proposal_id: "b", created_at: "2026-11-05T00:00:00+00:00" }),
    proposal({ proposal_id: "c", on_behalf_of: "bob" }),
    proposal({ proposal_id: "d", status: "approved" }),
  ];
  it("shows a person only the proposals that are theirs, newest first", () => {
    // d (20 Nov) is newest, then b (5 Nov), then a (1 Nov); c belongs to bob.
    expect(forUser(all, who("alice")).map((p) => p.proposal_id)).toEqual(["d", "b", "a"]);
  });
  it("shows nothing to someone with no user id, and nothing of other people's", () => {
    expect(forUser(all, who(""))).toEqual([]);
    expect(forUser(all, who("carol"))).toEqual([]);
  });
  it("shows an admin everything, since an admin can decide any of them", () => {
    expect(forUser(all, who("root", "admin")).length).toBe(4);
  });
  it("counts only what is still pending", () => {
    expect(pendingFor(all, who("alice")).map((p) => p.proposal_id).sort()).toEqual(["a", "b"]);
    expect(pendingFor(all, who("root", "admin")).length).toBe(3);
  });
});
