// Teams: who reports to whom. A manager sees and approves their own team's expenses.

import type { SessionUser } from "./auth";

const APPROVING = ["manager", "finance", "cfo", "admin"];

/** Accounts that can be someone's manager: enabled, able to approve, and not the person themselves. */
export function managerChoices(users: SessionUser[], person: string): SessionUser[] {
  return users.filter((u) => u.user_id !== person && !u.disabled && u.roles.some((r) => APPROVING.includes(r)));
}

/** How a person's reporting line reads in the list. */
export function reportsToText(manager: string | null | undefined): string {
  return manager ? `reports to ${manager}` : "no manager assigned";
}

/** What the Account page tells someone about who sees and decides their expenses. */
export function myManagerText(manager: string | null | undefined): string {
  return manager
    ? `Your manager is ${manager}. They (and anyone above them) see your submitted expenses and take the manager step.`
    : "You have no manager assigned, so any manager can see and approve your submitted expenses.";
}
