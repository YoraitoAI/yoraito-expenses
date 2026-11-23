import { useEffect, useState } from "react";
import { api } from "../api";
import type { Identity } from "../identity";
import { EMPTY_MILEAGE, type MileageForm, toMileagePayload, validateMileage } from "../mileage";
import type { Config, Expense } from "../types";
import { btnPrimary, card, input, label, notice } from "../ui/styles";

const today = () => new Date().toISOString().slice(0, 10);

export function MileagePage({ identity }: { identity: Identity }) {
  const [config, setConfig] = useState<Config | null>(null);
  const [form, setForm] = useState<MileageForm>(EMPTY_MILEAGE(today()));
  const [tried, setTried] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => {
    api<Config>("/api/config", identity).then(setConfig).catch((e: Error) => setError(e.message));
  }, []);

  const set = <K extends keyof MileageForm>(key: K, value: MileageForm[K]) => setForm((f) => ({ ...f, [key]: value }));
  const problems = validateMileage(form);
  const unit = config?.mileage_unit ?? "km";
  const notSetUp = config !== null && !(Number(config.mileage_rate) > 0);

  const save = async () => {
    setTried(true);
    if (Object.keys(problems).length > 0) return;
    setBusy(true);
    setError("");
    try {
      const created = await api<Expense>("/api/expenses/mileage", identity, { method: "POST", body: JSON.stringify(toMileagePayload(form)) });
      window.location.hash = `#/expenses/${created.id}`;
    } catch (e) {
      setError((e as Error).message);
      setBusy(false);
    }
  };
  const field = (key: keyof MileageForm) => (tried && problems[key] ? <span className="mt-1 block text-xs text-bad">{problems[key]}</span> : null);

  return (
    <section>
      <a className="text-sm text-action hover:underline" href="#/new">
        ← New expense
      </a>
      <h1 className="mb-1 mt-3 text-2xl font-semibold tracking-tight">Mileage</h1>
      <p className="mb-5 text-sm text-muted">
        Enter the trip. The amount is the distance times the company rate
        {config && !notSetUp ? ` (${config.mileage_rate} ${config.base_currency} per ${unit})` : ""}, worked out when you save, and it is a draft until you submit it.
      </p>
      {!identity.user.trim() && <p className={`mb-4 ${notice.warn}`}>Set who you are acting as (top right) before you add a claim.</p>}
      {notSetUp && <p className={`mb-4 ${notice.warn}`}>Mileage claims are not set up: ask whoever runs this install to set YORAITO_MILEAGE_RATE.</p>}
      {error && <p className={`mb-4 ${notice.error}`}>{error}</p>}
      <div className={`${card} grid gap-4 p-5 sm:grid-cols-2`}>
        <label className={label}>
          From
          <input className={`${input} mt-1`} value={form.origin} onChange={(e) => set("origin", e.target.value)} />
          {field("origin")}
        </label>
        <label className={label}>
          To
          <input className={`${input} mt-1`} value={form.destination} onChange={(e) => set("destination", e.target.value)} />
          {field("destination")}
        </label>
        <label className={label}>
          Distance ({unit})
          <input className={`${input} mt-1`} inputMode="decimal" value={form.distance} onChange={(e) => set("distance", e.target.value)} />
          {field("distance")}
        </label>
        <label className={label}>
          Date
          <input type="date" className={`${input} mt-1`} value={form.date} onChange={(e) => set("date", e.target.value)} />
          {field("date")}
        </label>
        <label className={`${label} sm:col-span-2`}>
          Purpose (optional)
          <input className={`${input} mt-1`} value={form.purpose} onChange={(e) => set("purpose", e.target.value)} />
        </label>
        <label className="flex min-h-[36px] items-center gap-2 text-sm sm:col-span-2">
          <input type="checkbox" checked={form.roundTrip} onChange={(e) => set("roundTrip", e.target.checked)} />
          Round trip (count the distance twice)
        </label>
        <div className="sm:col-span-2">
          <button className={btnPrimary} disabled={busy || notSetUp || !identity.user.trim()} onClick={save}>
            Save as draft
          </button>
        </div>
      </div>
    </section>
  );
}
