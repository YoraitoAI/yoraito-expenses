import { describe, expect, it } from "vitest";
import { type Category, buildTree, categoryPayload, effectiveGl, emptyCategoryForm, significantLength, validateCategory, validateRule, wouldLoop } from "./categories";

const cat = (category_id: string, name: string, parent_id: string | null = null): Category => ({
  category_id, name, parent_id, gl_account_code: null, limit_amount: null,
});
const CATS = [cat("travel", "Travel"), cat("flights", "Flights", "travel"), cat("hotels", "Hotels", "travel"), cat("meals", "Meals")];
const form = (over = {}) => ({ ...emptyCategoryForm(), category_id: "taxi", name: "Taxi", ...over });

describe("wouldLoop", () => {
  it("catches a category being its own parent", () => expect(wouldLoop(CATS, "travel", "travel")).toBe(true));
  it("catches a longer loop", () => {
    expect(wouldLoop(CATS, "travel", "flights")).toBe(true); // travel -> flights -> travel
    expect(wouldLoop(CATS, "meals", "flights")).toBe(false);
  });
  it("allows no parent and ordinary parents", () => {
    expect(wouldLoop(CATS, "taxi", null)).toBe(false);
    expect(wouldLoop(CATS, "taxi", "travel")).toBe(false);
  });
  it("terminates on data that already loops", () => {
    const bad = [cat("a", "A", "b"), cat("b", "B", "a")];
    expect(wouldLoop(bad, "c", "a")).toBe(true);
  });
});

describe("validateCategory", () => {
  it("accepts a good category", () => expect(validateCategory(form(), CATS, false)).toEqual({}));
  it("restricts ids the way the daemon does", () => {
    for (const id of ["", "Taxi", "has space", "-lead", "x".repeat(65), "a/b"]) expect(validateCategory(form({ category_id: id }), CATS, false).category_id, id).toBeDefined();
    for (const id of ["a", "0cars", "taxi_cabs", "a-b", "x".repeat(64)]) expect(validateCategory(form({ category_id: id }), CATS, false).category_id, id).toBeUndefined();
  });
  it("refuses a duplicate id when adding but allows it when editing", () => {
    expect(validateCategory(form({ category_id: "travel" }), CATS, false).category_id).toContain("already exists");
    expect(validateCategory(form({ category_id: "travel" }), CATS, true).category_id).toBeUndefined();
  });
  it("needs a name and a plain positive limit", () => {
    expect(validateCategory(form({ name: "  " }), CATS, false).name).toBeDefined();
    for (const limit of ["0", "-5", "1,000", "abc"]) expect(validateCategory(form({ limit_amount: limit }), CATS, false).limit_amount, limit).toBeDefined();
    expect(validateCategory(form({ limit_amount: "250.00" }), CATS, false).limit_amount).toBeUndefined();
    expect(validateCategory(form({ limit_amount: "" }), CATS, false).limit_amount).toBeUndefined();
  });
  it("needs a parent that exists and does not loop", () => {
    expect(validateCategory(form({ parent_id: "nope" }), CATS, false).parent_id).toContain("does not exist");
    expect(validateCategory(form({ category_id: "travel", parent_id: "flights" }), CATS, true).parent_id).toContain("loop");
    expect(validateCategory(form({ category_id: "travel", parent_id: "travel" }), CATS, true).parent_id).toBeDefined();
  });
});

describe("categoryPayload", () => {
  it("sends only what was filled in, as exact strings", () => {
    expect(categoryPayload(form())).toEqual({ category_id: "taxi", name: "Taxi" });
    expect(categoryPayload(form({ parent_id: "travel", gl_account_code: " 6200 ", limit_amount: "250.00" }))).toEqual({
      category_id: "taxi", name: "Taxi", parent_id: "travel", gl_account_code: "6200", limit_amount: "250.00",
    });
  });
});

describe("buildTree", () => {
  it("puts parents before children, indented, siblings by name", () => {
    expect(buildTree(CATS).map((r) => `${"-".repeat(r.depth)}${r.category.category_id}`)).toEqual(["meals", "travel", "-flights", "-hotels"]);
  });
  it("treats a child of a missing parent as a root", () => {
    expect(buildTree([cat("orphan", "Orphan", "gone")]).map((r) => r.depth)).toEqual([0]);
  });
  it("cannot hang on a loop and neither hides nor repeats a category", () => {
    const rows = buildTree([cat("a", "A", "b"), cat("b", "B", "a"), cat("c", "C")]);
    expect(rows.map((r) => r.category.category_id).sort()).toEqual(["a", "b", "c"]);
    expect(new Set(rows.map((r) => r.category.category_id)).size).toBe(3);
  });
  it("is empty for no categories", () => expect(buildTree([])).toEqual([]));
});

describe("vendor rules", () => {
  it("counts letters and digits only, including non-English ones", () => {
    expect(significantLength("a b.c")).toBe(3);
    expect(significantLength(" . ")).toBe(0);
    expect(significantLength("Café")).toBe(4);
    expect(significantLength("東京タクシー")).toBe(6);
  });
  it("needs a specific pattern and a category", () => {
    for (const p of ["", "ab", " . ", "a b"]) expect(validateRule(p, "travel").pattern, p).toBeDefined();
    expect(validateRule("uber", "travel")).toEqual({});
    expect(validateRule("uber", "").category_id).toBeDefined();
  });
});

describe("effectiveGl", () => {
  const coded = (id: string, name: string, parent: string | null, code: string | null): Category => ({ ...cat(id, name, parent), gl_account_code: code });
  const chart = [coded("travel", "Travel", null, "6200"), coded("taxi", "Taxi", "travel", null), coded("air", "Air", "travel", "6210"), coded("misc", "Misc", null, null)];
  it("is the category's own code, with no source", () => {
    expect(effectiveGl(chart, "air")).toEqual({ code: "6210", from: null });
    expect(effectiveGl(chart, "travel")).toEqual({ code: "6200", from: null });
  });
  it("is the nearest parent's code, saying whose it is", () => {
    expect(effectiveGl(chart, "taxi")).toEqual({ code: "6200", from: chart[0] });
  });
  it("is nothing for an uncoded branch or an unknown category", () => {
    expect(effectiveGl(chart, "misc")).toBeNull();
    expect(effectiveGl(chart, "nope")).toBeNull();
  });
  it("cannot hang on a loop", () => {
    const loop = [coded("a", "A", "b", null), coded("b", "B", "a", null)];
    expect(effectiveGl(loop, "a")).toBeNull();
  });
});

describe("GL account code validation", () => {
  const errs = (code: string) => validateCategory(form({ gl_account_code: code }), CATS, false).gl_account_code;
  it("accepts account numbers and blank", () => {
    for (const ok of ["", "  ", "6200", "6200.10", "6200-100", "EXP:TRAVEL", "5000/01"]) expect(errs(ok), ok).toBeUndefined();
  });
  it("refuses what the daemon refuses, including anything a spreadsheet would run as a formula", () => {
    for (const bad of ["=1+1", "-5", "+1", "@sum", "62 00", "6200;", "x".repeat(33)]) expect(errs(bad), bad).toBeTruthy();
  });
});
