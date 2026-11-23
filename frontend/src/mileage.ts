import { toUnits } from "./money";

export interface MileageForm {
  origin: string;
  destination: string;
  distance: string;
  date: string;
  roundTrip: boolean;
  purpose: string;
}

/** Matches the daemon's limit for one claim; the daemon enforces it too, this only saves a round trip. */
export const MAX_DISTANCE = "10000";

export const EMPTY_MILEAGE = (today: string): MileageForm => ({ origin: "", destination: "", distance: "", date: today, roundTrip: false, purpose: "" });

/** What is wrong with the form, by field. An empty object means it can be sent. */
export function validateMileage(f: MileageForm): Partial<Record<keyof MileageForm, string>> {
  const errors: Partial<Record<keyof MileageForm, string>> = {};
  if (!f.origin.trim()) errors.origin = "Where did the trip start?";
  if (!f.destination.trim()) errors.destination = "Where did it end?";
  const km = toUnits(f.distance);
  if (km === null || km <= 0n) errors.distance = "Enter the distance as a number, more than 0.";
  else if (km > (toUnits(MAX_DISTANCE) as bigint)) errors.distance = `A single claim can be at most ${MAX_DISTANCE}.`;
  if (!/^\d{4}-\d{2}-\d{2}$/.test(f.date)) errors.date = "Pick the date of the trip.";
  return errors;
}

export function toMileagePayload(f: MileageForm): Record<string, string | boolean> {
  return { origin: f.origin.trim(), destination: f.destination.trim(), distance: f.distance.trim(), date: f.date, round_trip: f.roundTrip, purpose: f.purpose.trim() };
}
