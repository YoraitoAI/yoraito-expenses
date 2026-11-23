import { describe, expect, it } from "vitest";
import { EMPTY_MILEAGE, type MileageForm, toMileagePayload, validateMileage } from "./mileage";

const ok = (over: Partial<MileageForm> = {}): MileageForm => ({ ...EMPTY_MILEAGE("2026-11-10"), origin: "Office", destination: "Client", distance: "12.5", ...over });

describe("validateMileage", () => {
  it("accepts a complete claim", () => {
    expect(validateMileage(ok())).toEqual({});
  });
  it("asks for both ends of the trip", () => {
    expect(Object.keys(validateMileage(ok({ origin: " ", destination: "" })))).toEqual(["origin", "destination"]);
  });
  it("refuses distances that are not a positive number", () => {
    for (const distance of ["", "0", "0.0", "-3", "abc", "1e3", "1,5"]) expect(validateMileage(ok({ distance })).distance, distance).toBeTruthy();
  });
  it("allows the limit but not past it", () => {
    expect(validateMileage(ok({ distance: "10000" })).distance).toBeUndefined();
    expect(validateMileage(ok({ distance: "10000.01" })).distance).toMatch(/at most 10000/);
  });
  it("needs a date", () => {
    expect(validateMileage(ok({ date: "" })).date).toBeTruthy();
  });
});

describe("toMileagePayload", () => {
  it("trims text and sends the distance as the typed decimal, never a number", () => {
    expect(toMileagePayload(ok({ origin: " A ", distance: " 12.50 ", roundTrip: true, purpose: " visit " }))).toEqual({
      origin: "A", destination: "Client", distance: "12.50", date: "2026-11-10", round_trip: true, purpose: "visit",
    });
  });
});
