import type { Identity } from "./identity";

/** The spreadsheet download for what the list is showing: the status filter carries over, so the file matches the screen. */
export function exportUrl(status: string, format: "csv" | "xlsx" = "csv"): string {
  const base = `/api/exports/expenses.${format}`;
  return status ? `${base}?status=${encodeURIComponent(status)}` : base;
}

/** The evidence pack for what the list is showing. */
export function evidenceUrl(status: string): string {
  return status ? `/api/exports/evidence.zip?status=${encodeURIComponent(status)}` : "/api/exports/evidence.zip";
}

/** Only finance (or admin) is offered the pack: it holds every employee's receipts. The daemon refuses anyone else too. */
export function canExportEvidence(id: Identity): boolean {
  return id.user.trim() !== "" && id.roles.some((r) => r === "finance" || r === "admin");
}
