import { useMemo, useState } from "react";
import { type Confidence, type Field, type FormValues, type Prefill, edited, toPayload, validate } from "../capture";
import type { Category } from "../types";

const BADGE: Record<Confidence, string> = {
  high: "bg-emerald-100 text-emerald-800",
  medium: "bg-amber-100 text-amber-800",
  low: "bg-red-100 text-red-800",
};

interface Props {
  prefill: Prefill;
  baseCurrency: string;
  categories: Category[];
  receiptSha256: string | null;
  busy: boolean;
  onSubmit: (payload: Record<string, string>, thenSubmit: boolean) => void;
}

export function ReceiptForm({ prefill, baseCurrency, categories, receiptSha256, busy, onSubmit }: Props) {
  const [form, setForm] = useState<FormValues>(prefill.values);
  const [shown, setShown] = useState(false); // show errors only after a first attempt
  const errors = useMemo(() => validate(form, baseCurrency), [form, baseCurrency]);
  const foreign = form.currency.trim().length === 3 && form.currency.trim().toUpperCase() !== baseCurrency.toUpperCase();
  const set = (field: Field, value: string) => setForm((f) => ({ ...f, [field]: value }));

  const go = (thenSubmit: boolean) => {
    setShown(true);
    if (Object.keys(errors).length === 0) onSubmit(toPayload(form, baseCurrency, receiptSha256), thenSubmit);
  };

  const label = (field: Field, text: string) => {
    const confidence = prefill.confidence[field];
    const changed = confidence !== undefined && edited(field, form[field], prefill.values);
    return (
      <span className="mb-1 flex flex-wrap items-center gap-2 text-sm text-slate-600">
        {text}
        {confidence && !changed && (
          <span className={`rounded px-1.5 py-0.5 text-xs ${BADGE[confidence]}`}>suggested · {confidence}</span>
        )}
        {changed && <span className="rounded bg-sky-100 px-1.5 py-0.5 text-xs text-sky-800">edited by you</span>}
      </span>
    );
  };
  const input = "w-full rounded border border-slate-300 px-2 py-1.5 text-sm";
  const err = (field: Field) => shown && errors[field] && <p className="mt-1 text-xs text-red-700">{errors[field]}</p>;
  const note = (field: Field) => prefill.notes[field] && <p className="mt-1 text-xs text-slate-500">{prefill.notes[field]}</p>;
  const alternatives = (field: Field) =>
    (prefill.alternatives[field] ?? []).length > 0 && (
      <p className="mt-1 text-xs text-slate-500">
        Also read as:{" "}
        {prefill.alternatives[field]!.map((a) => (
          <button key={a} type="button" className="mr-2 text-blue-700 underline" onClick={() => set(field, a)}>
            {a}
          </button>
        ))}
      </p>
    );

  return (
    <form
      className="space-y-4"
      onSubmit={(e) => {
        e.preventDefault();
        go(false);
      }}
    >
      <label className="block">
        {label("vendor", "Vendor")}
        <input className={input} value={form.vendor} onChange={(e) => set("vendor", e.target.value)} />
        {err("vendor")}
      </label>
      <div className="grid grid-cols-2 gap-4">
        <label className="block">
          {label("date", "Date")}
          <input className={input} placeholder="YYYY-MM-DD" value={form.date} onChange={(e) => set("date", e.target.value)} />
          {note("date")}
          {err("date")}
        </label>
        <label className="block">
          {label("category_id", "Category")}
          {categories.length > 0 ? (
            <select className={input} value={form.category_id} onChange={(e) => set("category_id", e.target.value)}>
              <option value="">—</option>
              {categories.map((c) => (
                <option key={c.category_id} value={c.category_id}>
                  {c.name}
                </option>
              ))}
            </select>
          ) : (
            <input className={input} value={form.category_id} onChange={(e) => set("category_id", e.target.value)} />
          )}
          {note("category_id")}
        </label>
      </div>
      <div className="grid grid-cols-2 gap-4">
        <label className="block">
          {label("amount", "Amount")}
          <input className={`${input} tabular-nums`} inputMode="decimal" value={form.amount} onChange={(e) => set("amount", e.target.value)} />
          {alternatives("amount")}
          {err("amount")}
        </label>
        <label className="block">
          {label("currency", "Currency")}
          <input className={`${input} uppercase`} maxLength={3} value={form.currency} onChange={(e) => set("currency", e.target.value)} />
          {err("currency")}
        </label>
      </div>
      {foreign && (
        <label className="block">
          {label("fx_rate", `Exchange rate (1 ${form.currency.trim().toUpperCase()} = ? ${baseCurrency})`)}
          <input className={`${input} tabular-nums`} inputMode="decimal" value={form.fx_rate} onChange={(e) => set("fx_rate", e.target.value)} />
          <p className="mt-1 text-xs text-slate-500">Kept with the expense, so later rate changes never alter it.</p>
          {err("fx_rate")}
        </label>
      )}
      <label className="block">
        {label("description", "Description")}
        <input className={input} value={form.description} onChange={(e) => set("description", e.target.value)} />
      </label>
      <div className="grid grid-cols-2 gap-4">
        <label className="block">
          {label("department", "Department")}
          <input className={input} value={form.department} onChange={(e) => set("department", e.target.value)} />
        </label>
        <label className="block">
          {label("project_id", "Project")}
          <input className={input} value={form.project_id} onChange={(e) => set("project_id", e.target.value)} />
        </label>
      </div>
      <div className="flex gap-3 pt-2">
        <button type="submit" disabled={busy} className="rounded border border-slate-300 bg-white px-4 py-2 text-sm disabled:opacity-50">
          Save as draft
        </button>
        <button type="button" disabled={busy} onClick={() => go(true)} className="rounded bg-blue-700 px-4 py-2 text-sm text-white disabled:opacity-50">
          Save and submit for approval
        </button>
      </div>
    </form>
  );
}
