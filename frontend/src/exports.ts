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

/**
 * The printable PDF report for what the list is showing. Receipts are everyone's, so they are asked for only by someone
 * who may see them (finance or admin); anyone else gets the list and totals without them, which the daemon allows.
 */
export function pdfUrl(status: string, id: Identity): string {
  const query = new URLSearchParams();
  if (status) query.set("status", status);
  if (!canExportEvidence(id)) query.set("receipts", "0");
  const q = query.toString();
  return q ? `/api/exports/report.pdf?${q}` : "/api/exports/report.pdf";
}

/** Only finance (or admin) is offered the pack: it holds every employee's receipts. The daemon refuses anyone else too. */
export function canExportEvidence(id: Identity): boolean {
  return id.user.trim() !== "" && id.roles.some((r) => r === "finance" || r === "admin");
}
