import { describe, expect, it } from "vitest";
import type { SessionUser } from "./auth";
import { managerChoices, myManagerText, reportsToText } from "./teams";

const user = (id: string, roles: SessionUser["roles"], over: Partial<SessionUser> = {}): SessionUser => ({
  user_id: id, display_name: id, roles, disabled: false, must_change_password: false, mfa_enabled: false, mfa_required: false,
  recovery_codes_remaining: 0, ...over,
});

describe("who can be a manager", () => {
  const all = [user("ann", ["employee"]), user("mgr", ["employee", "manager"]), user("fin", ["employee", "finance"]), user("old", ["employee", "manager"], { disabled: true }), user("root", ["employee", "admin"])];
  it("is an enabled account that can approve, and never the person themselves", () => {
    expect(managerChoices(all, "ann").map((u) => u.user_id)).toEqual(["mgr", "fin", "root"]);
    expect(managerChoices(all, "mgr").map((u) => u.user_id)).toEqual(["fin", "root"]);
  });
});

describe("reporting line text", () => {
  it("names the manager, or says there is none", () => {
    expect(reportsToText("mgr")).toBe("reports to mgr");
    expect(reportsToText(null)).toBe("no manager assigned");
    expect(reportsToText(undefined)).toBe("no manager assigned");
  });
  it("tells a person who sees their expenses", () => {
    expect(myManagerText("mgr")).toMatch(/Your manager is mgr/);
    expect(myManagerText(null)).toMatch(/any manager can see and approve/);
  });
});
