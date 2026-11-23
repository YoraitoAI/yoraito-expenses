import { describe, expect, it } from "vitest";
import { type Delegation, type DelegationForm, canRevoke, delegatedTo, rolesToDelegate, validateDelegation } from "./delegations";
import type { Identity, Role } from "./identity";

const who = (user: string, ...roles: Role[]): Identity => ({ user, roles });
const d = (over: Partial<Delegation> = {}): Delegation => ({
  delegation_id: "d1", delegator: "bob", delegate: "erin", role: "manager", start: "2026-11-10", end: "2026-11-17", status: "active", revoked_by: null, ...over,
});

describe("delegatedTo", () => {
  it("lists only authority that is in force and given to this person", () => {
    const list = [d(), d({ delegation_id: "2", status: "upcoming" }), d({ delegation_id: "3", status: "revoked" }), d({ delegation_id: "4", status: "expired" }), d({ delegation_id: "5", delegate: "zed" })];
    expect(delegatedTo(list, "erin")).toEqual([{ role: "manager", delegator: "bob" }]);
    expect(delegatedTo(list, " erin ")).toHaveLength(1);
  });
  it("is empty for nobody", () => {
    expect(delegatedTo([d()], "")).toEqual([]);
  });
});

describe("rolesToDelegate", () => {
  it("offers approving roles the person holds, never admin or employee", () => {
    expect(rolesToDelegate(who("bob", "employee", "manager", "cfo", "admin"))).toEqual(["manager", "cfo"]);
    expect(rolesToDelegate(who("alice", "employee"))).toEqual([]);
  });
});

describe("validateDelegation", () => {
  const ok: DelegationForm = { delegate: "erin", role: "manager", start: "2026-11-10", end: "2026-11-17" };
  const today = "2026-11-10";
  it("accepts a normal absence", () => {
    expect(validateDelegation(ok, "bob", today)).toEqual({});
  });
  it("needs a delegate who is someone else", () => {
    expect(validateDelegation({ ...ok, delegate: " " }, "bob", today).delegate).toBeTruthy();
    expect(validateDelegation({ ...ok, delegate: "bob" }, "bob", today).delegate).toMatch(/yourself/);
  });
  it("needs a role and real dates", () => {
    expect(validateDelegation({ ...ok, role: "" }, "bob", today).role).toBeTruthy();
    expect(validateDelegation({ ...ok, start: "" }, "bob", today).start).toBeTruthy();
    expect(validateDelegation({ ...ok, end: "2026-13-45" }, "bob", today).end).toBeTruthy();
  });
  it("refuses an end before the start, or in the past", () => {
    expect(validateDelegation({ ...ok, end: "2026-11-09" }, "bob", today).end).toMatch(/before/);
    expect(validateDelegation({ start: "2026-11-01", end: "2026-11-05", delegate: "erin", role: "manager" }, "bob", today).end).toMatch(/over/);
  });
  it("allows a single day and exactly 90 days, not 91", () => {
    expect(validateDelegation({ ...ok, end: "2026-11-10" }, "bob", today)).toEqual({});
    expect(validateDelegation({ ...ok, end: "2027-02-07" }, "bob", today)).toEqual({}); // 90 days counting both ends
    expect(validateDelegation({ ...ok, end: "2027-02-08" }, "bob", today).end).toMatch(/90/);
  });
});

describe("canRevoke", () => {
  it("is for the delegator or an admin, while it still does something", () => {
    expect(canRevoke(d(), who("bob", "manager"))).toBe(true);
    expect(canRevoke(d({ status: "upcoming" }), who("bob", "manager"))).toBe(true);
    expect(canRevoke(d(), who("root", "admin"))).toBe(true);
    expect(canRevoke(d(), who("erin"))).toBe(false);
    expect(canRevoke(d({ status: "revoked" }), who("bob", "manager"))).toBe(false);
    expect(canRevoke(d({ status: "expired" }), who("bob", "manager"))).toBe(false);
  });
});
