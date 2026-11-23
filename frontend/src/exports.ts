/** The CSV download for what the list is showing: the status filter carries over, so the file matches the screen. */
export function exportUrl(status: string): string {
  return status ? `/api/exports/expenses.csv?status=${encodeURIComponent(status)}` : "/api/exports/expenses.csv";
}
