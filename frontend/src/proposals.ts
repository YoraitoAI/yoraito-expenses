// The proposals inbox: changes an AI client suggested (through the MCP server) that wait for a person to approve them.
// A proposal changes nothing by itself; only the person it is for (or an admin) can approve it, and approving creates or
// edits a *draft* in their name. It never submits, approves or pays anything, so it cannot skip a control.

import { groupDigits } from "./format";
import type { Identity } from "./identity";

export interface Proposal {
  proposal_id: string;
  action: string;
  payload: Record<string, string>;
  summary: string;
  on_behalf_of: string;
  proposed_by: string; // "proposal:<who suggested it>"
  status: "pending" | "approved" | "rejected";
  created_at: string;
  decided_by: string | null;
  decided_at: string | null;
  comment: string | null;
  result: { expense_id?: string } | null;
}

/** "proposal:mcp" is an AI client called mcp; anything else is shown as it is. */
export function proposerLabel(actor: string): string {
  const name = actor.startsWith("proposal:") ? actor.slice("proposal:".length) : actor;
  return name === "mcp" ? "an AI client (mcp)" : name || "unknown";
}

export interface Described {
  headline: string;
  /** What approving will do, in words. */
  effect: string;
  rows: [label: string, value: string][];
  expenseId?: string;
}

const FIELD_LABEL: Record<string, string> = {
  vendor: "Vendor", date: "Date", category_id: "Category", description: "Description", department: "Department", project_id: "Project",
};

export function describeProposal(p: Pick<Proposal, "action" | "payload">): Described {
  const pay = p.payload;
  if (p.action === "create_expense") {
    const rows: [string, string][] = [
      ["Vendor", pay.vendor ?? ""],
      ["Amount", `${groupDigits(pay.amount ?? "")} ${(pay.currency ?? "").toUpperCase()}`.trim()],
      ["Date", pay.date ?? ""],
    ];
    for (const key of ["category_id", "description", "department", "project_id"]) if (pay[key]) rows.push([FIELD_LABEL[key], pay[key]]);
    if (pay.fx_rate) rows.push(["Exchange rate", pay.fx_rate]);
    return {
      headline: `Create a draft expense for ${pay.vendor ?? "a vendor"}`,
      effect: "Approving creates a draft in your name. You still choose when to submit it, and it still goes through every approval level.",
      rows,
    };
  }
  if (p.action === "update_draft") {
    const rows: [string, string][] = Object.entries(pay).filter(([k]) => k !== "expense_id").map(([k, v]) => [FIELD_LABEL[k] ?? k, v]);
    return {
      headline: "Change a draft expense",
      effect: "Approving changes these fields on your draft. It only works while the expense is still a draft that you own.",
      rows,
      expenseId: pay.expense_id,
    };
  }
  return { headline: `Unknown request (${p.action})`, effect: "This version cannot show what it would do, so approve nothing you cannot read.", rows: Object.entries(pay) };
}

/** The proposals this person may decide: their own, or all of them for an admin. Newest first. */
export function forUser(proposals: Proposal[], identity: Identity): Proposal[] {
  const user = identity.user.trim();
  if (!user) return [];
  const isAdmin = identity.roles.includes("admin");
  return proposals.filter((p) => isAdmin || p.on_behalf_of === user).sort((a, b) => b.created_at.localeCompare(a.created_at));
}

export const pendingFor = (proposals: Proposal[], identity: Identity) => forUser(proposals, identity).filter((p) => p.status === "pending");
