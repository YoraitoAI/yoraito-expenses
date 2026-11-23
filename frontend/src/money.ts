// Exact decimal arithmetic for display. Amounts are decimal strings and never pass through a JavaScript number;
// a percentage is the one thing that needs a division, so it is done on whole integers (BigInt) and only the final
// ratio, which is for drawing a bar, becomes a number.

const DECIMAL = /^(-?)(\d+)(?:\.(\d+))?$/;
const PLACES = 6;

/** The amount as a whole number of millionths, or null if it is not a plain decimal or has more precision than that. */
export function toUnits(amount: string): bigint | null {
  const m = DECIMAL.exec(amount.trim());
  if (!m) return null;
  const [, sign, whole, fraction = ""] = m;
  if (fraction.length > PLACES) return null; // refuse to approximate
  const value = BigInt(whole + fraction.padEnd(PLACES, "0"));
  return sign ? -value : value;
}

/** ``part`` as a percentage of ``total`` (two decimals), or null if either is unreadable or the total is not positive. */
export function sharePercent(part: string, total: string): number | null {
  const p = toUnits(part);
  const t = toUnits(total);
  if (p === null || t === null || t <= 0n) return null;
  return Number((p * 10000n) / t) / 100;
}
