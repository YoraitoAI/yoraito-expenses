import { describe, expect, it } from "vitest";
import { type ActivityItem, loadSeen, saveSeen, unreadCount } from "./activity";

function memory(initial?: string) {
  let value = initial ?? null;
  return { getItem: () => value, setItem: (_: string, v: string) => void (value = v), peek: () => value };
}
const item = (seq: number): ActivityItem => ({ seq, ts: "2026-11-10T09:00:00+00:00", kind: "paid", expense_id: "e", text: "t" });

describe("seen position", () => {
  it("starts at zero, so everything is new on a first visit", () => {
    expect(loadSeen("alice", memory())).toBe(0);
  });
  it("is remembered per person", () => {
    const m = memory();
    saveSeen("alice", 7, m);
    saveSeen("bob", 3, m);
    expect([loadSeen("alice", m), loadSeen("bob", m), loadSeen("zed", m)]).toEqual([7, 3, 0]);
  });
  it("never moves backwards", () => {
    const m = memory();
    saveSeen("alice", 9, m);
    saveSeen("alice", 4, m);
    expect(loadSeen("alice", m)).toBe(9);
  });
  it("shrugs off corrupt or unusable storage", () => {
    expect(loadSeen("alice", memory("{not json"))).toBe(0);
    expect(loadSeen("alice", memory('{"alice":"x"}'))).toBe(0);
    expect(loadSeen("alice", memory('{"alice":-3}'))).toBe(0);
    expect(() =>
      saveSeen("alice", 1, {
        getItem: () => {
          throw new Error("blocked");
        },
        setItem: () => {},
      }),
    ).not.toThrow();
  });
  it("does not record for nobody", () => {
    const m = memory();
    saveSeen("  ", 5, m);
    expect(m.peek()).toBeNull();
  });
});

describe("unreadCount", () => {
  it("counts items past the seen position", () => {
    expect(unreadCount([item(5), item(4), item(2)], 3)).toBe(2);
    expect(unreadCount([item(5)], 5)).toBe(0);
    expect(unreadCount([], 0)).toBe(0);
  });
});
