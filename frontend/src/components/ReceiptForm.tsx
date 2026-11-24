import { useMemo, useState } from "react";
import { type Confidence, type Field, type FormValues, type Prefill, edited, toPayload, validate } from "../capture";
import type { EvidenceField } from "../evidence";
import type { Category } from "../types";
import { type Trip, outsideTrip } from "../trips";
import { btn, btnPrimary, fieldLook, inputBase } from "../ui/styles";

interface Props {
  prefill: Prefill;
  baseCurrency: string;
  categories: Category[];
  /** The person's approved trips; the choice is shown only when there is one. */
  trips?: Trip[];
  receiptSha256: string | null;
  busy: boolean;
  onSubmit: (payload: Record<string, string>, thenSubmit: boolean) => void;
  /** Tells the receipt which field is being looked at, so its line can be outlined. */
  onFocusField?: (field: EvidenceField | null) => void;
}

const ON_RECEIPT: Partial<Record<Field, EvidenceField>> = { vendor: "vendor", date: "date", amount: "amount" };

export function ReceiptForm({ prefill, baseCurrency, categories, trips = [], receiptSha256, busy, onSubmit, onFocusField }: Props) {
  const [form, setForm] = useState<FormValues>(prefill.values);
  const [shown, setShown] = useState(false); // show errors only after a first attempt
  const errors = useMemo(() => validate(form, baseCurrency), [form, baseCurrency]);
  const foreign = form.currency.trim().length === 3 && form.currency.trim().toUpperCase() !== baseCurrency.toUpperCase();
  const set = (field: Field, value: string) => setForm((f) => ({ ...f, [field]: value }));

  const go = (thenSubmit: boolean) => {
    setShown(true);
    if (Object.keys(errors).length === 0) onSubmit(toPayload(form, baseCurrency, receiptSha256), thenSubmit);
  };

  /** A suggested field is highlighted until the person changes it; then it shows a blue edge, because it is now theirs. */
  const state = (field: Field): "suggested" | "edited" | "plain" => {
    if (prefill.confidence[field] === undefined) return "plain";
    return edited(field, form[field], prefill.values) ? "edited" : "suggested";
  };
  const focus = (field: Field) => ({
    onFocus: () => onFocusField?.(ON_RECEIPT[field] ?? null),
    onBlur: () => onFocusField?.(null),
    onMouseEnter: () => onFocusField?.(ON_RECEIPT[field] ?? null),
    onMouseLeave: () => onFocusField?.(null),
  });

  const label = (field: Field, text: string) => {
    const confidence: Confidence | undefined = prefill.confidence[field];
    const s = state(field);
    return (
      <span className="mb-1 flex flex-wrap items-center gap-2 text-xs text-muted">
        {text}
        {s === "suggested" && <span className="rounded bg-mark px-1.5 py-px text-[11px] font-medium text-mark-ink">suggested · {confidence}</span>}
        {s === "edited" && <span className="rounded bg-action-soft px-1.5 py-px text-[11px] font-medium text-action">edited by you</span>}
      </span>
    );
  };
  const err = (field: Field) => shown && errors[field] && <p className="mt-1 text-xs text-bad">{errors[field]}</p>;
  const note = (field: Field) => prefill.notes[field] && <p className="mt-1 text-xs text-muted">{prefill.notes[field]}</p>;
  const alternatives = (field: Field) =>
    (prefill.alternatives[field] ?? []).length > 0 && (
      <p className="mt-1 text-xs text-muted">
        Also read as:{" "}
        {prefill.alternatives[field]!.map((a) => (
          <button key={a} type="button" className="mr-2 text-action underline" onClick={() => set(field, a)}>
            {a}
          </button>
        ))}
      </p>
    );
  const cls = (field: Field, extra = "") => `${inputBase} ${fieldLook[state(field)]} ${extra}`;

  return (
    <form
      className="space-y-4"
      onSubmit={(e) => {
        e.preventDefault();
        go(false);
      }}
    >
      <label className="block" {...focus("vendor")}>
        {label("vendor", "Vendor")}
        <input className={cls("vendor")} value={form.vendor} onChange={(e) => set("vendor", e.target.value)} />
        {err("vendor")}
      </label>
      <div className="grid gap-4 sm:grid-cols-2">
        <label className="block" {...focus("date")}>
          {label("date", "Date")}
          <input className={cls("date", "tabular-nums")} placeholder="YYYY-MM-DD" value={form.date} onChange={(e) => set("date", e.target.value)} />
          {note("date")}
          {err("date")}
        </label>
        <label className="block">
          {label("category_id", "Category")}
          {categories.length > 0 ? (
            <select className={cls("category_id")} value={form.category_id} onChange={(e) => set("category_id", e.target.value)}>
              <option value="">—</option>
              {categories.map((c) => (
                <option key={c.category_id} value={c.category_id}>
                  {c.name}
                </option>
              ))}
            </select>
          ) : (
            <input className={cls("category_id")} value={form.category_id} onChange={(e) => set("category_id", e.target.value)} />
          )}
          {note("category_id")}
        </label>
      </div>
      <div className="grid gap-4 sm:grid-cols-2">
        <label className="block" {...focus("amount")}>
          {label("amount", "Amount")}
          <input className={cls("amount", "tabular-nums")} inputMode="decimal" value={form.amount} onChange={(e) => set("amount", e.target.value)} />
          {alternatives("amount")}
          {err("amount")}
        </label>
        <label className="block">
          {label("currency", "Currency")}
          <input className={cls("currency", "uppercase")} maxLength={3} value={form.currency} onChange={(e) => set("currency", e.target.value)} />
          {err("currency")}
        </label>
      </div>
      {foreign && (
        <label className="block">
          {label("fx_rate", `Exchange rate (1 ${form.currency.trim().toUpperCase()} = ? ${baseCurrency})`)}
          <input className={cls("fx_rate", "tabular-nums")} inputMode="decimal" value={form.fx_rate} onChange={(e) => set("fx_rate", e.target.value)} />
          <p className="mt-1 text-xs text-muted">Kept with the expense, so later rate changes never alter it.</p>
          {err("fx_rate")}
        </label>
      )}
      <label className="block">
        {label("description", "Description")}
        <input className={cls("description")} value={form.description} onChange={(e) => set("description", e.target.value)} />
      </label>
      <div className="grid gap-4 sm:grid-cols-2">
        <label className="block">
          {label("department", "Department")}
          <input className={cls("department")} value={form.department} onChange={(e) => set("department", e.target.value)} />
        </label>
        <label className="block">
          {label("project_id", "Project")}
          <input className={cls("project_id")} value={form.project_id} onChange={(e) => set("project_id", e.target.value)} />
        </label>
      </div>
      {trips.length > 0 && (
        <label className="block">
          {label("trip_id", "Trip")}
          <select className={cls("trip_id")} value={form.trip_id} onChange={(e) => set("trip_id", e.target.value)}>
            <option value="">Not on a trip</option>
            {trips.map((t) => (
              <option key={t.trip_id} value={t.trip_id}>{`${t.name} · ${t.start} to ${t.end}`}</option>
            ))}
          </select>
          {outsideTrip(trips.find((t) => t.trip_id === form.trip_id), form.date) && (
            <p className="mt-1 text-xs text-bad">This date is more than a week from the trip, so it cannot go on it. Change the date or choose another trip.</p>
          )}
        </label>
      )}
      <div className="flex flex-wrap gap-3 pt-2">
        <button type="submit" disabled={busy} className={btn}>
          Save as draft
        </button>
        <button type="button" disabled={busy} onClick={() => go(true)} className={btnPrimary}>
          Save and submit for approval
        </button>
      </div>
    </form>
  );
}
