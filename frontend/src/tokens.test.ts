import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";

// Reads the real stylesheet, so the check cannot drift from what ships.
const css = readFileSync(new URL("./index.css", import.meta.url), "utf8");

function block(source: string): Record<string, string> {
  const out: Record<string, string> = {};
  for (const m of source.matchAll(/--([a-z-]+):\s*(#[0-9a-fA-F]{6})\s*;/g)) out[m[1]] = m[2];
  return out;
}
const lightSource = css.slice(css.indexOf(":root {"), css.indexOf("@media (prefers-color-scheme: dark)"));
const darkSource = css.slice(css.indexOf("@media (prefers-color-scheme: dark)"), css.indexOf("html {"));
const THEMES = { light: block(lightSource), dark: block(darkSource) };

function luminance(hex: string): number {
  const channel = (i: number) => {
    const c = parseInt(hex.slice(1 + i * 2, 3 + i * 2), 16) / 255;
    return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
  };
  return 0.2126 * channel(0) + 0.7152 * channel(1) + 0.0722 * channel(2);
}
export function contrast(a: string, b: string): number {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (hi + 0.05) / (lo + 0.05);
}

// [text token, background token, why it matters]. WCAG AA needs 4.5:1 for text.
const TEXT_PAIRS: [string, string, string][] = [
  ["ink", "ground", "body text on the page"],
  ["ink", "surface", "body text in cards and tables"],
  ["muted", "ground", "secondary text on the page"],
  ["muted", "surface", "secondary text in cards"],
  ["muted", "faint", "secondary text on tinted areas"],
  ["action", "surface", "links and the active nav item"],
  ["action", "ground", "links on the page"],
  ["action", "action-soft", "the active nav item and 'submitted' pills"],
  ["action-ink", "action", "text on primary buttons"],
  ["mark-ink", "mark", "text in a suggested (highlighted) field"],
  ["ok", "ok-soft", "'approved' pills"],
  ["warn", "warn-soft", "flag pills"],
  ["bad", "bad-soft", "'rejected' pills"],
  ["warn", "surface", "flag text in tables"],
  ["bad", "surface", "error text"],
  ["ok", "surface", "positive text"],
];

describe.each(Object.keys(THEMES) as (keyof typeof THEMES)[])("%s theme", (theme) => {
  const t = THEMES[theme];
  it("defines every token the other theme defines", () => {
    expect(Object.keys(t).sort()).toEqual(Object.keys(THEMES.light).sort());
  });
  it.each(TEXT_PAIRS)("%s on %s is readable (%s)", (fg, bg) => {
    expect(contrast(t[fg], t[bg]), `${fg} ${t[fg]} on ${bg} ${t[bg]}`).toBeGreaterThanOrEqual(4.5);
  });
  it("keeps the state colours of the limit meter visible against its track (3:1 for graphics)", () => {
    for (const fill of ["ok", "warn", "bad", "action"]) expect(contrast(t[fill], t.faint), fill).toBeGreaterThanOrEqual(3);
  });
});

describe("contrast helper", () => {
  it("matches known values", () => {
    expect(contrast("#000000", "#ffffff")).toBeCloseTo(21, 0);
    expect(contrast("#777777", "#ffffff")).toBeCloseTo(4.48, 1);
  });
});
