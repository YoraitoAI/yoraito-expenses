import { describe, expect, it } from "vitest";
import { STATUSES } from "../types";
import { STATUS_LOOK, TONE_CLASS } from "./status";

describe("status looks", () => {
  it("gives every status a tone and an icon, so none is told apart by colour alone", () => {
    for (const status of STATUSES) {
      const look = STATUS_LOOK[status];
      expect(look, status).toBeDefined();
      expect(look.icon, status).toBeTruthy();
      expect(TONE_CLASS[look.tone], status).toBeTruthy();
    }
  });
  it("tells statuses that share a colour apart by icon where the meaning differs", () => {
    // Same blue: submitted waits on a person, scheduled waits on a date.
    expect(STATUS_LOOK.submitted.tone).toBe(STATUS_LOOK.scheduled.tone);
    expect(STATUS_LOOK.submitted.icon).not.toBe(STATUS_LOOK.scheduled.icon);
    // Same grey: draft is open, void is closed.
    expect(STATUS_LOOK.draft.tone).toBe(STATUS_LOOK.void.tone);
    expect(STATUS_LOOK.draft.icon).not.toBe(STATUS_LOOK.void.icon);
  });
  it("covers exactly the statuses the daemon can return", () => {
    expect(Object.keys(STATUS_LOOK).sort()).toEqual([...STATUSES].sort());
  });
});
