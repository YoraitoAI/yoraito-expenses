// The receipts mailbox ledger: what came in by email, and what happened to each message.

export interface MailEntry {
  uid: number;
  message_id: string;
  from: string;
  subject: string;
  date: string;
  user: string | null;
  outcome: string;
  receipts: string[];
  from_body?: boolean;
  error?: string;
}

export interface MailboxLedger {
  enabled: boolean;
  last_error?: string;
  entries: MailEntry[];
}

const WORDS: Record<string, string> = {
  stored: "Receipt saved",
  "already-seen": "Already received",
  "rejected-unknown-sender": "Not accepted: sender is not on the list",
  "rejected-unauthenticated": "Not accepted: sender could not be verified",
  "no-receipt-attached": "No receipt found in the message",
  "unusable-attachment": "Attachment was not a receipt file",
  "too-large": "Message was too large",
  error: "Could not be read",
};

/** A plain-language outcome. An outcome this version does not know is shown as it is, not hidden. */
export function outcomeText(outcome: string): string {
  return WORDS[outcome] ?? outcome;
}

/** Good news, nothing-to-do, or something to look at, for the colour of the label. */
export function outcomeTone(outcome: string): "ok" | "quiet" | "warn" {
  if (outcome === "stored") return "ok";
  if (outcome === "already-seen") return "quiet";
  return "warn";
}

export function receiptLink(sha: string): string {
  return `#/new?receipt=${sha}`;
}
