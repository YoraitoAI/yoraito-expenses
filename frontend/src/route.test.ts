import { describe, expect, it } from "vitest";
import { parseRoute } from "./route";

describe("reimbursements route", () => {
  it("opens the batches page", () => {
    expect(parseRoute("#/reimbursements")).toEqual({ page: "reimbursements" });
    expect(parseRoute("#/reimbursements/")).toEqual({ page: "reimbursements" });
    expect(parseRoute("#/reimbursement")).toEqual({ page: "list" });
  });
});

describe("mileage route", () => {
  it("opens the mileage page", () => {
    expect(parseRoute("#/mileage")).toEqual({ page: "mileage" });
    expect(parseRoute("#/mileage/")).toEqual({ page: "mileage" });
    expect(parseRoute("#/mileages")).toEqual({ page: "list" });
  });
});

describe("delegation route", () => {
  it("opens the delegation page", () => {
    expect(parseRoute("#/delegation")).toEqual({ page: "delegation" });
    expect(parseRoute("#/delegation/")).toEqual({ page: "delegation" });
    expect(parseRoute("#/delegations")).toEqual({ page: "list" });
  });
});

describe("activity route", () => {
  it("opens the activity page", () => {
    expect(parseRoute("#/activity")).toEqual({ page: "activity" });
    expect(parseRoute("#/activity/")).toEqual({ page: "activity" });
    expect(parseRoute("#/activities")).toEqual({ page: "list" });
  });
});

describe("account routes", () => {
  it("opens the account and users pages", () => {
    expect(parseRoute("#/account")).toEqual({ page: "account" });
    expect(parseRoute("#/account/")).toEqual({ page: "account" });
    expect(parseRoute("#/users")).toEqual({ page: "users" });
    expect(parseRoute("#/users/")).toEqual({ page: "users" });
    expect(parseRoute("#/accounts")).toEqual({ page: "list" });
    expect(parseRoute("#/user")).toEqual({ page: "list" });
  });
});

describe("parseRoute", () => {
  it("shows the list by default", () => {
    for (const hash of ["", "#", "#/", "#/other", "#/expenses", "#/expenses/"]) expect(parseRoute(hash)).toEqual({ page: "list" });
  });
  it("opens the new-expense page", () => {
    expect(parseRoute("#/new")).toEqual({ page: "new" });
    expect(parseRoute("#/new/")).toEqual({ page: "new" });
    expect(parseRoute("#/newer")).toEqual({ page: "list" });
  });
  it("opens the approvals queue", () => {
    expect(parseRoute("#/queue")).toEqual({ page: "queue" });
    expect(parseRoute("#/queue/")).toEqual({ page: "queue" });
    expect(parseRoute("#/queues")).toEqual({ page: "list" });
  });
  it("opens budgets and reports", () => {
    expect(parseRoute("#/budgets")).toEqual({ page: "budgets" });
    expect(parseRoute("#/reports/")).toEqual({ page: "reports" });
    expect(parseRoute("#/report")).toEqual({ page: "list" });
  });
  it("opens categories", () => {
    expect(parseRoute("#/categories")).toEqual({ page: "categories" });
    expect(parseRoute("#/categories/")).toEqual({ page: "categories" });
    expect(parseRoute("#/category")).toEqual({ page: "list" });
  });
  it("opens the proposals inbox", () => {
    expect(parseRoute("#/proposals")).toEqual({ page: "proposals" });
    expect(parseRoute("#/proposals/")).toEqual({ page: "proposals" });
    expect(parseRoute("#/proposal")).toEqual({ page: "list" });
  });
  it("opens an expense by id", () => {
    expect(parseRoute("#/expenses/abc-123")).toEqual({ page: "expense", id: "abc-123" });
    expect(parseRoute("#/expenses/a%20b")).toEqual({ page: "expense", id: "a b" });
  });
  it("ignores trailing path or query and survives a malformed escape", () => {
    expect(parseRoute("#/expenses/abc?x=1")).toEqual({ page: "expense", id: "abc" });
    expect(parseRoute("#/expenses/%E0%A4%A")).toEqual({ page: "list" });
  });
});

describe("mailbox routes", () => {
  const sha = "a".repeat(64);
  it("opens the inbox, and a new expense from a stored receipt", () => {
    expect(parseRoute("#/mailbox")).toEqual({ page: "mailbox" });
    expect(parseRoute("#/new")).toEqual({ page: "new" });
    expect(parseRoute(`#/new?receipt=${sha}`)).toEqual({ page: "new", receipt: sha });
  });
  it("ignores a receipt that is not a sha-256, so nothing odd reaches an API path", () => {
    expect(parseRoute("#/new?receipt=../../etc")).toEqual({ page: "list" });
    expect(parseRoute(`#/new?receipt=${sha}x`)).toEqual({ page: "list" });
  });
});
