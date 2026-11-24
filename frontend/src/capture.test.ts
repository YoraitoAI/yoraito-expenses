import { describe, expect, it } from "vitest";
import { type AssistResult, type Scan, assistWarning, edited, emptyForm, mergeAssist, pageNote, pickCategory, prefill, toPayload, validate } from "./capture";

const SCAN: Scan = {
  suggestion: {
    total: { value: "8.91", confidence: "high", alternatives: ["8.97", "8.91"] },
    date: { value: "2026-11-14", confidence: "medium", note: "day/month order is ambiguous on the receipt" },
    vendor: { value: "BLUE BOTTLE CAFE", confidence: "high" },
    currency: { value: null, confidence: "low" },
  },
};
const NOW = new Date("2026-11-20T12:00:00Z");
const good = () => ({ ...emptyForm(), vendor: "Cafe", date: "2026-11-14", amount: "8.91", currency: "USD" });

describe("prefill", () => {
  it("fills the form from the scan and keeps OCR's confidence for each field", () => {
    const p = prefill(SCAN, null, "USD");
    expect(p.values).toMatchObject({ vendor: "BLUE BOTTLE CAFE", date: "2026-11-14", amount: "8.91" });
    expect(p.confidence).toEqual({ amount: "high", date: "medium", vendor: "high" });
    expect(p.notes.date).toContain("ambiguous");
  });
  it("offers the other readings but not the one already chosen", () => {
    expect(prefill(SCAN, null, "USD").alternatives.amount).toEqual(["8.97"]);
  });
  it("assumes the base currency when OCR found none, with no confidence badge", () => {
    const p = prefill(SCAN, null, "EUR");
    expect(p.values.currency).toBe("EUR");
    expect(p.confidence.currency).toBeUndefined();
  });
  it("uses a category suggestion and says why", () => {
    const p = prefill(SCAN, { category_id: "meals", confidence: "high", reason: "vendor rule: 'blue bottle'" }, "USD");
    expect(p.values.category_id).toBe("meals");
    expect(p.confidence.category_id).toBe("high");
    expect(p.notes.category_id).toContain("vendor rule");
  });
  it("gives a blank form with the base currency when there is no scan (manual entry or a failed scan)", () => {
    const p = prefill(null, null, "USD");
    expect(p.values).toEqual({ ...emptyForm(), currency: "USD" });
    expect(p.confidence).toEqual({});
  });
});

describe("validate", () => {
  it("accepts a good form", () => {
    expect(validate(good(), "USD", NOW)).toEqual({});
  });
  it("requires a vendor", () => {
    expect(validate({ ...good(), vendor: "  " }, "USD", NOW).vendor).toBeDefined();
  });
  it("rejects impossible, malformed and future dates", () => {
    for (const date of ["", "2026-02-30", "2026-13-01", "14/11/2026", "2026-1-5", "yesterday"]) {
      expect(validate({ ...good(), date }, "USD", NOW).date, date).toBeDefined();
    }
    expect(validate({ ...good(), date: "2026-11-21" }, "USD", NOW).date).toContain("future");
    expect(validate({ ...good(), date: "2026-11-20" }, "USD", NOW).date).toBeUndefined(); // today is fine
    expect(validate({ ...good(), date: "2028-02-29" }, "USD", new Date("2030-01-01Z")).date).toBeUndefined(); // leap day
  });
  it("accepts only plain positive decimals, so a thousands comma is never misread", () => {
    for (const amount of ["", "0", "0.00", "-5", "1,50", "1,234.50", ".5", "5.", "1e3", "abc", "8.9.1"]) {
      expect(validate({ ...good(), amount }, "USD", NOW).amount, amount).toBeDefined();
    }
    for (const amount of ["8.91", "1234567.50", "0.01", " 42 "]) {
      expect(validate({ ...good(), amount }, "USD", NOW).amount, amount).toBeUndefined();
    }
  });
  it("needs a 3-letter currency", () => {
    for (const currency of ["", "US", "DOLLARS", "U$D", "12 "]) expect(validate({ ...good(), currency }, "USD", NOW).currency).toBeDefined();
  });
  it("needs an exchange rate only for a foreign currency", () => {
    expect(validate({ ...good(), currency: "eur" }, "USD", NOW).fx_rate).toContain("1 EUR");
    expect(validate({ ...good(), currency: "EUR", fx_rate: "0" }, "USD", NOW).fx_rate).toBeDefined();
    expect(validate({ ...good(), currency: "EUR", fx_rate: "1.0825" }, "USD", NOW).fx_rate).toBeUndefined();
    expect(validate({ ...good(), currency: "usd" }, "USD", NOW).fx_rate).toBeUndefined();
  });
});

describe("toPayload", () => {
  it("sends exact strings, upper-cases the currency and omits empty optional fields", () => {
    expect(toPayload({ ...good(), currency: "usd", vendor: " Cafe " }, "USD", null)).toEqual({
      vendor: "Cafe", date: "2026-11-14", amount: "8.91", currency: "USD",
    });
  });
  it("includes the receipt hash, optional fields and, for a foreign currency, the rate", () => {
    const form = { ...good(), currency: "EUR", fx_rate: "1.0825", category_id: "meals", department: "eng" };
    expect(toPayload(form, "USD", "ab".repeat(32))).toEqual({
      vendor: "Cafe", date: "2026-11-14", amount: "8.91", currency: "EUR", fx_rate: "1.0825",
      category_id: "meals", department: "eng", receipt_sha256: "ab".repeat(32),
    });
  });
  it("never sends a rate for the base currency, even if one was typed earlier", () => {
    expect(toPayload({ ...good(), fx_rate: "9.9" }, "USD", null).fx_rate).toBeUndefined();
  });
  it("keeps large and precise amounts exactly as typed", () => {
    expect(toPayload({ ...good(), amount: "12345678901234567.8901" }, "USD", null).amount).toBe("12345678901234567.8901");
  });
});

describe("pageNote", () => {
  it("says nothing for an image or a single page", () => {
    expect(pageNote(undefined)).toBeNull();
    expect(pageNote(0)).toBeNull();
    expect(pageNote(1)).toBeNull();
  });
  it("warns that the other pages were not read, with the right count", () => {
    expect(pageNote(2)).toContain("2 pages");
    expect(pageNote(2)).toContain("the other page yourself");
    expect(pageNote(5)).toContain("the other 4 pages");
    expect(pageNote(5)).toContain("Only page 1 was read");
  });
});

describe("edited", () => {
  it("is true only when the value differs from the suggestion", () => {
    const suggested = { ...emptyForm(), vendor: "BLUE BOTTLE CAFE" };
    expect(edited("vendor", "BLUE BOTTLE CAFE ", suggested)).toBe(false);
    expect(edited("vendor", "Blue Bottle", suggested)).toBe(true);
    expect(edited("description", "client coffee", suggested)).toBe(true);
    expect(edited("description", "", suggested)).toBe(false);
  });
});

describe("AI help", () => {
  const ai = (over: Partial<AssistResult["suggestion"]> = {}): AssistResult => ({
    suggestion: {
      total: { value: "10.58", confidence: "low", note: "Read by the AI model" },
      vendor: { value: "Blue Bottle Coffee", confidence: "low", note: "Read by the AI model" },
      ...over,
    },
    category_suggestion: { category_id: "meals", confidence: "low", reason: "model" },
    dropped: [],
  });
  const ocr = (suggestion: Scan["suggestion"]): Scan => ({ suggestion, pages: 1 });

  it("changes nothing without a result", () => {
    const scan = ocr({ total: { value: "5", confidence: "high" } });
    expect(mergeAssist(scan, null)).toBe(scan);
    expect(mergeAssist(null, null)).toBeNull();
  });
  it("fills the gaps OCR left, as low confidence", () => {
    const merged = mergeAssist(ocr({ date: { value: "2026-11-14", confidence: "high" } }), ai())!;
    expect(merged.suggestion.total).toMatchObject({ value: "10.58", confidence: "low" });
    expect(merged.suggestion.vendor?.value).toBe("Blue Bottle Coffee");
    expect(merged.suggestion.date?.value).toBe("2026-11-14");
  });
  it("works when OCR failed completely", () => {
    expect(mergeAssist(null, ai())!.suggestion.total?.value).toBe("10.58");
  });
  it("never replaces what OCR read: a disagreement becomes an alternative with a note", () => {
    const merged = mergeAssist(ocr({ total: { value: "10.58", confidence: "high" }, vendor: { value: "BLUE BOTTLE", confidence: "medium" } }), ai({ total: { value: "99999.99", confidence: "low" } }))!;
    expect(merged.suggestion.total).toMatchObject({ value: "10.58", confidence: "high", alternatives: ["99999.99"] });
    expect(merged.suggestion.total?.note).toMatch(/AI model read "99999.99" instead/);
    expect(merged.suggestion.vendor).toMatchObject({ value: "BLUE BOTTLE", confidence: "medium", alternatives: ["Blue Bottle Coffee"] });
  });
  it("adds nothing when the model agrees with OCR, ignoring case and spacing", () => {
    const scan = ocr({ vendor: { value: "blue bottle coffee ", confidence: "high" } });
    expect(mergeAssist(scan, ai())!.suggestion.vendor).toEqual(scan.suggestion.vendor);
  });
  it("does not repeat an alternative that is already offered", () => {
    const scan = ocr({ total: { value: "10.58", confidence: "medium", alternatives: ["99999.99"] } });
    expect(mergeAssist(scan, ai({ total: { value: "99999.99", confidence: "low" } }))!.suggestion.total?.alternatives).toEqual(["99999.99"]);
  });
  it("does not mutate the scan it was given", () => {
    const scan = ocr({ total: { value: "10.58", confidence: "high" } });
    const before = JSON.stringify(scan);
    mergeAssist(scan, ai({ total: { value: "7", confidence: "low" } }));
    expect(JSON.stringify(scan)).toBe(before);
  });
  it("prefers the daemon's own category and falls back to the model's", () => {
    const own = { category_id: "travel", confidence: "high" as const, reason: "rule" };
    expect(pickCategory(own, ai())).toBe(own);
    expect(pickCategory(null, ai())?.category_id).toBe("meals");
    expect(pickCategory(undefined, null)).toBeNull();
  });
  it("tells the person where the text goes, truthfully for local and cloud", () => {
    expect(assistWarning(null)).toBeNull();
    expect(assistWarning({ mode: "local", model: "qwen2.5:3b", local: true })).toMatch(/runs on this computer.*does not leave it/);
    expect(assistWarning({ mode: "cloud", model: "gpt-x", local: false })).toMatch(/never the image.*cloud provider/);
  });
});

describe("trip on the expense form", () => {
  it("is sent only when one is chosen", () => {
    expect(toPayload({ ...good(), trip_id: "trip-abc" }, "USD", null).trip_id).toBe("trip-abc");
    expect("trip_id" in toPayload(good(), "USD", null)).toBe(false);
  });
});
