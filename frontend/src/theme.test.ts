import { readdirSync, readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";

// A fixed palette colour (bg-white, text-slate-500, ...) looks right in one theme and wrong in the other: a white box
// on a dark page, grey text that vanishes. Every colour in a component must come from a design token (src/index.css),
// which has a light and a dark value. This reads the real source so a new component cannot quietly regress dark mode.
const dir = new URL("./components/", import.meta.url);
const files = [
  ...readdirSync(dir).filter((f) => f.endsWith(".tsx")).map((f) => [`components/${f}`, readFileSync(new URL(f, dir), "utf8")] as const),
  ["App.tsx", readFileSync(new URL("./App.tsx", import.meta.url), "utf8")] as const,
  ...readdirSync(new URL("./ui/", import.meta.url)).filter((f) => f.endsWith(".ts") || f.endsWith(".tsx")).filter((f) => !f.endsWith(".test.ts"))
    .map((f) => [`ui/${f}`, readFileSync(new URL(`./ui/${f}`, import.meta.url), "utf8")] as const),
];

const FIXED = /(?<![\w-])(?:bg|text|border|ring|from|to|via|fill|stroke)-(?:slate|gray|zinc|neutral|stone|red|orange|amber|yellow|lime|green|emerald|teal|cyan|sky|blue|indigo|violet|purple|fuchsia|pink|rose)-\d{2,3}\b|(?<![\w-])(?:bg|text|border)-(?:white|black)\b/g;

describe("theme", () => {
  it("found the sources it is meant to check", () => {
    expect(files.length).toBeGreaterThan(10);
  });
  it.each(files)("%s uses only design tokens for colour", (name, source) => {
    expect([...source.matchAll(FIXED)].map((m) => m[0]), name).toEqual([]);
  });
  it("would catch a fixed colour", () => {
    expect("rounded bg-white text-slate-500".match(FIXED)).toEqual(["bg-white", "text-slate-500"]);
    expect("bg-surface text-muted border-rule bg-action-soft".match(FIXED)).toBeNull();
  });
});
