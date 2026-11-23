import { describe, expect, it } from "vitest";
import { availableActions, canDecide, canPay, nextApprovalRole, queuesFor } from "./actions";
import type { Identity, Role } from "./identity";
import type { Expense, Status } from "./types";

const who = (user: string, ...roles: Role[]): Identity => ({ user, roles: roles.length ? roles : ["employee"] });
const alice = who("alice"), bob = who("bob", "manager"), carol = who("carol", "finance"), dan = who("dan", "cfo");

function exp(over: Partial<Expense> = {}): Expense {
  return {
    id: "e1", owner: "alice", status: "draft" as Status, vendor: "V", date: "2026-11-10", amount: "10", currency: "USD",
    base_amount: "10", base_currency: "USD", fx_rate: "1", levels: [], approvals: [], flags: [],
    created_at: "2026-11-10T10:00:00+00:00", updated_at: "2026-11-10T10:00:00+00:00", ...over,
  };
}
const approval = (approver: string, level = 1) => ({ approver, level, role: "manager", ts: "2026-11-11T00:00:00+00:00" });
const submitted = (over: Partial<Expense> = {}) => exp({ status: "submitted", levels: ["manager"], ...over });

describe("the owner's actions", () => {
  it("can submit or void a draft, recall a submitted expense, and resubmit or void a rejected one", () => {
    expect(availableActions(exp(), alice)).toEqual(["submit", "void"]);
    expect(availableActions(submitted(), alice)).toEqual(["recall"]);
    expect(availableActions(exp({ status: "rejected", levels: ["manager"] }), alice)).toEqual(["resubmit", "void"]);
  });
  it("gets nothing once an expense is approved, scheduled, paid or void", () => {
    for (const status of ["approved", "scheduled", "paid", "void"] as Status[]) expect(availableActions(exp({ status }), alice)).toEqual([]);
  });
  it("is not offered someone else's expense", () => {
    expect(availableActions(exp(), bob)).toEqual([]);
  });
});

describe("approving", () => {
  it("is offered to the right role, in order", () => {
    const e = submitted({ levels: ["manager", "finance", "cfo"] });
    expect(nextApprovalRole(e)).toBe("manager");
    expect(canDecide(e, bob)).toBe(true);
    expect(canDecide(e, carol)).toBe(false); // finance cannot jump the manager step
    const afterManager = { ...e, approvals: [approval("bob")] };
    expect(nextApprovalRole(afterManager)).toBe("finance");
    expect(canDecide(afterManager, carol)).toBe(true);
    expect(canDecide(afterManager, bob)).toBe(false);
  });
  it("is never offered for your own expense, or twice on the same expense", () => {
    const boss = who("alice", "employee", "manager");
    expect(canDecide(submitted(), boss)).toBe(false);
    const both = who("bob", "manager", "finance");
    expect(canDecide(submitted({ levels: ["manager", "finance"], approvals: [approval("bob")] }), both)).toBe(false);
  });
  it("is allowed for an admin at any level, and when segregation is switched off", () => {
    expect(canDecide(submitted({ levels: ["cfo"] }), who("root", "admin"))).toBe(true);
    expect(canDecide(submitted(), who("alice", "manager"), false)).toBe(true);
  });
  it("is not offered when nothing is waiting or nobody is named", () => {
    expect(nextApprovalRole(exp())).toBeNull();
    expect(nextApprovalRole(submitted({ levels: ["manager"], approvals: [approval("bob")] }))).toBeNull();
    expect(canDecide(submitted(), who("", "manager"))).toBe(false);
    expect(availableActions(submitted(), who("  ", "manager"))).toEqual([]);
  });
  it("offers approve and reject together", () => {
    expect(availableActions(submitted(), bob)).toEqual(["approve", "reject"]);
  });
});

describe("paying", () => {
  const approved = exp({ status: "approved", levels: ["manager"], approvals: [approval("bob")] });
  it("lets finance schedule an approved expense and pay a scheduled one", () => {
    expect(availableActions(approved, carol)).toEqual(["schedule"]);
    expect(availableActions({ ...approved, status: "scheduled" }, carol)).toEqual(["pay"]);
  });
  it("does not let anyone else", () => {
    for (const person of [alice, bob, dan]) expect(canPay(approved, person)).toBe(false);
  });
  it("never lets the payer be the owner or an approver", () => {
    const owner = who("alice", "finance");
    expect(canPay(approved, owner)).toBe(false);
    expect(canPay(approved, who("bob", "manager", "finance"))).toBe(false);
    expect(canPay(approved, owner, false)).toBe(true);
  });
  it("lets an admin pay (as the daemon does), but not their own expense", () => {
    expect(canPay(approved, who("root", "admin"))).toBe(true);
    expect(canPay(approved, who("alice", "admin"))).toBe(false); // the owner, so segregation still applies
  });
});

describe("queuesFor", () => {
  const list = [
    submitted({ id: "new", created_at: "2026-11-12T00:00:00+00:00" }),
    submitted({ id: "old", created_at: "2026-11-01T00:00:00+00:00" }),
    submitted({ id: "mine", owner: "bob" }),
    exp({ id: "ok", status: "approved", levels: ["manager"], approvals: [approval("bob")] }),
    exp({ id: "sch", status: "scheduled", levels: ["manager"], approvals: [approval("bob")] }),
    exp({ id: "paid", status: "paid" }),
  ];
  it("lists what waits for a manager, oldest first, without their own", () => {
    expect(queuesFor(list, bob).toApprove.map((e) => e.id)).toEqual(["old", "new"]);
    expect(queuesFor(list, bob).toSchedule).toEqual([]);
  });
  it("lists what waits for finance", () => {
    const q = queuesFor(list, carol);
    expect(q.toSchedule.map((e) => e.id)).toEqual(["ok"]);
    expect(q.toPay.map((e) => e.id)).toEqual(["sch"]);
    expect(q.toApprove).toEqual([]);
  });
  it("is empty for an employee and for nobody", () => {
    expect(queuesFor(list, alice)).toEqual({ toApprove: [], toSchedule: [], toPay: [] });
    expect(queuesFor(list, who("", "manager", "finance"))).toEqual({ toApprove: [], toSchedule: [], toPay: [] });
  });
});

describe("delegated approval", () => {
  const erin = (...d: { role: string; delegator: string }[]): Identity => ({ user: "erin", roles: ["employee"], delegated: d });
  const forBob = { role: "manager", delegator: "bob" };
  it("lets a delegate decide a step needing the delegated role", () => {
    expect(canDecide(submitted(), erin(forBob))).toBe(true);
    expect(availableActions(submitted(), erin(forBob))).toEqual(["approve", "reject"]);
  });
  it("does not cover another role, nor someone with no delegation", () => {
    expect(canDecide(submitted({ levels: ["finance"] }), erin(forBob))).toBe(false);
    expect(canDecide(submitted(), erin())).toBe(false);
  });
  it("never lets the delegate decide the delegator's own expense, or one the delegator already approved", () => {
    expect(canDecide(submitted({ owner: "bob" }), erin(forBob))).toBe(false);
    expect(canDecide(submitted({ levels: ["manager", "manager"], approvals: [approval("bob")] }), erin(forBob))).toBe(false);
  });
  it("still keeps the delegate from their own expense", () => {
    expect(canDecide(submitted({ owner: "erin" }), erin(forBob))).toBe(false);
  });
  it("counts the person a proxy acted for as having approved", () => {
    const proxied = submitted({ levels: ["manager", "finance"], approvals: [{ ...approval("erin"), on_behalf_of: "bob" }] });
    expect(canDecide(proxied, who("bob", "manager", "finance"))).toBe(false); // bob's authority was already used
    expect(canPay(exp({ status: "approved", approvals: [{ ...approval("erin"), on_behalf_of: "bob" }] }), who("bob", "finance"))).toBe(false);
    expect(canPay(exp({ status: "approved", approvals: [{ ...approval("erin"), on_behalf_of: "bob" }] }), carol)).toBe(true);
  });
  it("without segregation of duties a delegation applies as is", () => {
    expect(canDecide(submitted({ owner: "bob" }), erin(forBob), false)).toBe(true);
  });
});
