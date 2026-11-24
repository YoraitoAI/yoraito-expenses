import jsQR from "jsqr";
import { describe, expect, it } from "vitest";
import { qrModules, qrPath } from "./components/QrCode";

const URI = "otpauth://totp/Yoraito:alice?secret=JBSWY3DPEHPK3PXP&issuer=Yoraito&algorithm=SHA1&digits=6&period=30";

/** Draw the code the way a screen does (dark on white, 8 pixels a module, with the quiet zone) and read it back as a phone would. */
function scan(rows: boolean[][]): string | null {
  const quiet = 4, px = 8, n = rows.length + quiet * 2, w = n * px;
  const data = new Uint8ClampedArray(w * w * 4).fill(255);
  rows.forEach((row, y) => row.forEach((dark, x) => {
    if (!dark) return;
    for (let dy = 0; dy < px; dy++) for (let dx = 0; dx < px; dx++) {
      const i = (((y + quiet) * px + dy) * w + (x + quiet) * px + dx) * 4;
      data[i] = data[i + 1] = data[i + 2] = 0;
    }
  }));
  return jsQR(data, w, w)?.data ?? null;
}

describe("the two-factor QR code", () => {
  it("reads back as exactly the otpauth link, secret included", () => {
    const rows = qrModules(URI);
    expect(rows).not.toBeNull();
    expect(scan(rows!)).toBe(URI);
  });

  it("is a square grid and different links give different codes", () => {
    const a = qrModules(URI)!, b = qrModules(URI.replace("alice", "bob"))!;
    expect(a.every((r) => r.length === a.length)).toBe(true);
    expect(JSON.stringify(a)).not.toBe(JSON.stringify(b));
    expect(scan(b)).toContain("Yoraito:bob");
  });

  it("keeps a 4-module quiet zone, so the drawing has no dark module at its edge", () => {
    const rows = qrModules(URI)!;
    const { d, size } = qrPath(rows);
    expect(size).toBe(rows.length + 8);
    const xs = [...d.matchAll(/M(\d+) (\d+)h/g)].map((m) => [Number(m[1]), Number(m[2])]);
    expect(Math.min(...xs.map((p) => p[0]), ...xs.map((p) => p[1]))).toBe(4);
    expect(Math.max(...xs.map((p) => p[0]), ...xs.map((p) => p[1]))).toBe(size - 5);
  });

  it("draws nothing for text that cannot be encoded rather than crashing the setup", () => {
    expect(qrModules("x".repeat(5000))).toBeNull();
  });
});
