// The logic behind the capture form, kept free of React so it can be tested: turning an OCR scan into form
// values, checking the form, and building the request. OCR only ever *suggests* (docs/decisions.md D6): every
// field is shown to the person, with how sure the engines were, and nothing is submitted without their say-so.

export const FIELDS = ["vendor", "date", "amount", "currency", "category_id", "description", "department", "project_id", "fx_rate"] as const;
export type Field = (typeof FIELDS)[number];
export type FormValues = Record<Field, string>;
export type Confidence = "high" | "medium" | "low";

export interface Decision {
  value: string | null;
  confidence: Confidence;
  alternatives?: string[];
  note?: string;
}
export interface Scan {
  suggestion: Partial<Record<"total" | "date" | "vendor" | "currency", Decision>>;
  /** Pages in the document (1 for an image). Only the first page of a PDF is read. */
  pages?: number;
}

/** A warning when a PDF has more pages than were read, so nothing on them is silently ignored; null otherwise. */
export function pageNote(pages: number | undefined): string | null {
  if (!pages || pages <= 1) return null;
  return `This PDF has ${pages} pages. Only page 1 was read, so check the other ${pages - 1 === 1 ? "page" : `${pages - 1} pages`} yourself for anything that belongs on this expense.`;
}
export interface CategorySuggestion {
  category_id: string;
  confidence: Confidence;
  reason: string;
}

export interface Prefill {
  values: FormValues;
  confidence: Partial<Record<Field, Confidence>>;
  alternatives: Partial<Record<Field, string[]>>;
  notes: Partial<Record<Field, string>>;
}

export const emptyForm = (): FormValues => ({
  vendor: "", date: "", amount: "", currency: "", category_id: "", description: "", department: "", project_id: "", fx_rate: "",
});

// The form's field -> the OCR suggestion it comes from.
const OCR_SOURCE = { amount: "total", date: "date", vendor: "vendor", currency: "currency" } as const;

export function prefill(scan: Scan | null, category: CategorySuggestion | null, baseCurrency: string): Prefill {
  const out: Prefill = { values: emptyForm(), confidence: {}, alternatives: {}, notes: {} };
  for (const [field, source] of Object.entries(OCR_SOURCE) as [keyof typeof OCR_SOURCE, string][]) {
    const decision = scan?.suggestion?.[source as keyof Scan["suggestion"]];
    if (!decision || decision.value === null || decision.value === undefined) continue;
    out.values[field] = String(decision.value);
    out.confidence[field] = decision.confidence;
    out.alternatives[field] = (decision.alternatives ?? []).map(String).filter((a) => a !== out.values[field]);
    if (decision.note) out.notes[field] = decision.note;
  }
  // OCR found no currency: assume the base currency, with no confidence badge, so it is plainly the person's call.
  if (!out.values.currency) out.values.currency = baseCurrency;
  if (category) {
    out.values.category_id = category.category_id;
    out.confidence.category_id = category.confidence;
    out.notes.category_id = category.reason;
  }
  return out;
}

const DECIMAL = /^\d+(\.\d+)?$/;
export const isPositiveDecimal = (text: string) => DECIMAL.test(text) && /[1-9]/.test(text);

export function isRealDate(text: string): boolean {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(text)) return false;
  const d = new Date(text + "T00:00:00Z");
  return !Number.isNaN(d.getTime()) && d.toISOString().slice(0, 10) === text; // rejects 2026-02-30
}

export type Errors = Partial<Record<Field, string>>;

export function validate(form: FormValues, baseCurrency: string, now: Date = new Date()): Errors {
  const errors: Errors = {};
  if (!form.vendor.trim()) errors.vendor = "Enter the vendor.";
  if (!isRealDate(form.date)) errors.date = "Use a real date, like 2026-11-14.";
  else if (form.date > now.toISOString().slice(0, 10)) errors.date = "The date is in the future.";
  const amount = form.amount.trim();
  if (!isPositiveDecimal(amount)) errors.amount = "Use digits and a dot, like 1234.50, greater than zero.";
  if (!/^[A-Za-z]{3}$/.test(form.currency.trim())) errors.currency = "Use a 3-letter code, like USD.";
  else if (form.currency.trim().toUpperCase() !== baseCurrency.toUpperCase() && !isPositiveDecimal(form.fx_rate.trim())) {
    errors.fx_rate = `Enter the exchange rate to ${baseCurrency} (1 ${form.currency.trim().toUpperCase()} = ? ${baseCurrency}).`;
  }
  return errors;
}

export function toPayload(form: FormValues, baseCurrency: string, receiptSha256: string | null): Record<string, string> {
  const currency = form.currency.trim().toUpperCase();
  const payload: Record<string, string> = {
    vendor: form.vendor.trim(), date: form.date, amount: form.amount.trim(), currency,
  };
  for (const field of ["category_id", "description", "department", "project_id"] as const) {
    if (form[field].trim()) payload[field] = form[field].trim();
  }
  if (currency !== baseCurrency.toUpperCase()) payload.fx_rate = form.fx_rate.trim();
  if (receiptSha256) payload.receipt_sha256 = receiptSha256;
  return payload;
}

/** Fields the person has changed from what OCR suggested (a field with no suggestion counts when filled in). */
export function edited(field: Field, current: string, suggested: FormValues): boolean {
  return current.trim() !== suggested[field].trim();
}
