import { describe, expect, it } from "vitest";
import { identityHeaders, loadIdentity, saveIdentity } from "./identity";

const store = (initial?: string) => {
  let value = initial ?? null;
  return { getItem: () => value, setItem: (_: string, v: string) => void (value = v), read: () => value };
};

describe("identityHeaders", () => {
  it("sends the user and roles", () => {
    expect(identityHeaders({ user: " alice ", roles: ["manager", "finance"] })).toEqual({
      "X-Yoraito-User": "alice",
      "X-Yoraito-Roles": "manager,finance",
    });
  });
  it("sends nothing until a user is named, so no request pretends to be someone", () => {
    expect(identityHeaders({ user: "", roles: ["admin"] })).toEqual({});
    expect(identityHeaders({ user: "   ", roles: ["admin"] })).toEqual({});
  });
});

describe("loadIdentity", () => {
  it("starts empty as a plain employee", () => {
    expect(loadIdentity(store())).toEqual({ user: "", roles: ["employee"] });
  });
  it("round-trips what was saved", () => {
    const s = store();
    saveIdentity({ user: "carol", roles: ["finance"] }, s);
    expect(loadIdentity(s)).toEqual({ user: "carol", roles: ["finance"] });
  });
  it("drops unknown roles and never ends up with none", () => {
    expect(loadIdentity(store('{"user":"x","roles":["wizard","cfo"]}')).roles).toEqual(["cfo"]);
    expect(loadIdentity(store('{"user":"x","roles":["wizard"]}')).roles).toEqual(["employee"]);
  });
  it("survives corrupt or unavailable storage", () => {
    expect(loadIdentity(store("not json"))).toEqual({ user: "", roles: ["employee"] });
    expect(loadIdentity(store('{"user":42}'))).toEqual({ user: "", roles: ["employee"] });
    const broken = { getItem: () => { throw new Error("blocked"); } };
    expect(loadIdentity(broken)).toEqual({ user: "", roles: ["employee"] });
    expect(() => saveIdentity({ user: "a", roles: ["employee"] }, { setItem: () => { throw new Error("blocked"); } })).not.toThrow();
  });
});
