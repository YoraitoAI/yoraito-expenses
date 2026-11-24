import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { parseRoute } from "./route";

// A page that is built and tested but not connected is invisible to every other test. These read the real source, so a bad
// merge that drops a route, a page or a navigation entry fails here.
const read = (name: string) => readFileSync(new URL(`./${name}`, import.meta.url), "utf8");
const routeSource = read("route.ts");
const appSource = read("App.tsx");
const PAGES = [...new Set([...routeSource.matchAll(/page: "([a-z]+)"/g)].map((m) => m[1]))];

describe("every page is connected", () => {
  it("finds the pages", () => {
    expect(PAGES).toEqual(expect.arrayContaining(["list", "new", "queue", "trips", "cards", "mailbox", "accounting", "account", "users", "expense"]));
  });
  it("has a route that opens it", () => {
    for (const page of PAGES.filter((p) => !["list", "expense"].includes(p))) {
      expect(parseRoute(`#/${page}`).page, page).toBe(page);
    }
  });
  it("is drawn by the app", () => {
    for (const page of PAGES.filter((p) => p !== "list")) {
      expect(appSource, `App.tsx draws no "${page}" page`).toContain(`route.page === "${page}"`);
    }
  });
  it("is reachable from the navigation, where it has a link at all", () => {
    for (const page of ["trips", "cards", "mailbox", "accounting", "users", "queue", "reports"]) {
      expect(appSource, `no navigation link to #/${page}`).toContain(`href: "#/${page}"`);
    }
  });
  it("shows a stored receipt on the capture page, which the Inbox links to", () => {
    expect(parseRoute(`#/new?receipt=${"a".repeat(64)}`)).toEqual({ page: "new", receipt: "a".repeat(64) });
    expect(appSource).toContain("receipt={route.receipt}");
  });
});
