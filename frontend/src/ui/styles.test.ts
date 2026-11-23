import { describe, expect, it } from "vitest";
import { fieldLook, input, inputBase } from "./styles";

const count = (classes: string, prefix: string) => classes.split(/\s+/).filter((c) => c.startsWith(prefix)).length;

describe("field looks", () => {
  // Two background classes on one element are decided by the order they appear in the stylesheet, not the markup:
  // an early version stacked a plain white background with the highlighter and the highlighter never showed.
  it.each(Object.entries(fieldLook))("%s sets exactly one background and one text colour", (_name, look) => {
    const all = `${inputBase} ${look}`;
    expect(count(all, "bg-"), all).toBe(1);
    expect(count(all, "text-ink") + count(all, "text-mark-ink"), all).toBe(1);
  });
  it("keeps the colourless base free of backgrounds and borders colours", () => {
    expect(count(inputBase, "bg-")).toBe(0);
    expect(inputBase).not.toMatch(/border-(rule|action|transparent)/);
  });
  it("makes the default input the plain look", () => {
    expect(input).toBe(`${inputBase} ${fieldLook.plain}`);
  });
  it("makes the suggested look the highlighter and the edited look the person's blue edge", () => {
    expect(fieldLook.suggested).toContain("bg-mark");
    expect(fieldLook.edited).toContain("border-action");
  });
});
