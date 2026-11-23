import { describe, expect, it } from "vitest";
import { type EvidenceScan, evidenceFor } from "./evidence";
import real from "./fixtures/scan-synthetic.json";

const REAL = real as unknown as EvidenceScan; // real output of both engines on a test receipt

describe("evidenceFor, with real engine output", () => {
  const found = evidenceFor(REAL);
  const byField = Object.fromEntries(found.map((e) => [e.field, e]));

  it("finds the line each field was read from", () => {
    expect(byField.vendor.text).toContain("BLUE BOTTLE");
    expect(byField.date.text).toContain("2026-11-14");
    expect(byField.amount.text).toContain("8.91");
  });
  it("draws inside the receipt, in percent", () => {
    for (const e of found) {
      const { left, top, width, height } = e.rect;
      expect(left).toBeGreaterThanOrEqual(0);
      expect(top).toBeGreaterThanOrEqual(0);
      expect(width).toBeGreaterThan(0);
      expect(height).toBeGreaterThan(0);
      expect(left + width).toBeLessThanOrEqual(100.01);
      expect(top + height).toBeLessThanOrEqual(100.01);
    }
  });
  it("puts the vendor above the date above the total, as on the receipt", () => {
    expect(byField.vendor.rect.top).toBeLessThan(byField.date.rect.top);
    expect(byField.date.rect.top).toBeLessThan(byField.amount.rect.top);
  });
  it("names the engine it used", () => {
    expect(["tesseract", "rapidocr"]).toContain(byField.amount.engine);
  });
});

const small: EvidenceScan = {
  image: { width: 1000, height: 500 },
  engines: {
    a: { lines: [{ text: "SHOP", box: [100, 50, 300, 100] }, { text: "  ", box: [0, 0, 1, 1] }, { text: "TOTAL 9.50", box: [100, 300, 900, 350] }] },
    b: { lines: [{ text: "SH0P", box: [110, 55, 310, 105] }, { text: "TOTAL 9.50", box: [110, 310, 910, 360] }] },
  },
  extractions: { a: { vendor: [{ value: "SHOP", line: 0 }], total: [{ value: "9.50", line: 1 }] }, b: { vendor: [{ value: "SH0P", line: 0 }], total: [{ value: "9.50", line: 1 }] } },
  suggestion: { vendor: { value: "SHOP", agreed_by: ["a"] }, total: { value: "9.50", agreed_by: ["a", "b"] } },
};

describe("evidenceFor, on a small known scan", () => {
  it("converts pixel boxes to percent of the image", () => {
    const vendor = evidenceFor(small).find((e) => e.field === "vendor")!;
    expect(vendor.rect).toEqual({ left: 10, top: 10, width: 20, height: 10 });
  });
  it("counts lines the way the daemon does: blank lines are skipped before indexing", () => {
    const amount = evidenceFor(small).find((e) => e.field === "amount")!;
    expect(amount.text).toBe("TOTAL 9.50");
    expect(amount.rect.top).toBe(60); // engine a: its second non-empty line, y0 = 300 of 500
  });
  it("uses an engine that agreed with the suggestion, not just any", () => {
    expect(evidenceFor(small).find((e) => e.field === "vendor")!.engine).toBe("a"); // b read SH0P, a different value
  });
  it("falls back to the next agreeing engine when the first has no usable box", () => {
    const noBox = structuredClone(small);
    noBox.engines!.a.lines[2].box = null;
    const amount = evidenceFor(noBox).find((e) => e.field === "amount")!;
    expect(amount.engine).toBe("b");
    expect(amount.rect.left).toBe(11);
  });
  it("leaves out a field nobody could place, rather than guessing", () => {
    const none = structuredClone(small);
    none.suggestion!.vendor = { value: "SOMETHING ELSE", agreed_by: ["a"] };
    expect(evidenceFor(none).map((e) => e.field)).toEqual(["amount"]);
  });
  it("leaves out a field with no suggestion", () => {
    const empty = structuredClone(small);
    empty.suggestion!.vendor = { value: null };
    expect(evidenceFor(empty).some((e) => e.field === "vendor")).toBe(false);
  });
});

describe("evidenceFor, when it cannot be drawn correctly", () => {
  it("draws nothing for a scan without an image size (cached before it was recorded)", () => {
    const old = structuredClone(small);
    delete old.image;
    expect(evidenceFor(old)).toEqual([]);
    expect(evidenceFor({ ...small, image: { width: 0, height: 0 } })).toEqual([]);
  });
  it("draws nothing for no scan at all", () => {
    expect(evidenceFor(null)).toEqual([]);
    expect(evidenceFor(undefined)).toEqual([]);
  });
  it("clamps a box that spills over the edge instead of drawing outside the receipt", () => {
    const spill = structuredClone(small);
    spill.engines!.a.lines[0].box = [900, 450, 1100, 550];
    const vendor = evidenceFor(spill).find((e) => e.field === "vendor")!;
    expect(vendor.rect.left + vendor.rect.width).toBeLessThanOrEqual(100.01);
    expect(vendor.rect.top + vendor.rect.height).toBeLessThanOrEqual(100.01);
    expect(vendor.rect).toEqual({ left: 90, top: 90, width: 10, height: 10 }); // the part inside the image
  });
  it("draws nothing for a box wholly outside the image", () => {
    const outside = structuredClone(small);
    outside.engines!.a.lines[0].box = [1200, 600, 1400, 700];
    expect(evidenceFor(outside).some((e) => e.field === "vendor" && e.engine === "a")).toBe(false);
  });
});
