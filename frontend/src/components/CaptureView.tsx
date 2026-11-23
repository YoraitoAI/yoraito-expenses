import { useEffect, useState } from "react";
import { api } from "../api";
import { type CategorySuggestion, type Scan, prefill } from "../capture";
import type { Identity } from "../identity";
import type { Category, Config, Expense, UploadResult } from "../types";
import { ReceiptForm } from "./ReceiptForm";

interface ScanResponse {
  status: "processing" | "done" | "failed" | "unknown";
  result?: Scan;
  error?: string;
  category_suggestion?: CategorySuggestion | null;
}

const POLL_MS = 1000;
const GIVE_UP_AFTER = 180; // polls: three minutes

/** Poll the scan until it finishes. Stops when the page is left or the receipt changes. */
function useScan(sha: string | null, identity: Identity): ScanResponse | null {
  const [state, setState] = useState<ScanResponse | null>(null);
  useEffect(() => {
    if (!sha) return setState(null);
    let stopped = false;
    let timer: ReturnType<typeof setTimeout>;
    let tries = 0;
    setState({ status: "processing" });
    const tick = async () => {
      try {
        const r = await api<ScanResponse>(`/api/receipts/${sha}/scan`, identity);
        if (stopped) return;
        if (r.status === "done" || r.status === "failed") return setState(r);
        if (++tries > GIVE_UP_AFTER) return setState({ status: "failed", error: "Reading is taking too long." });
        timer = setTimeout(tick, POLL_MS);
      } catch (e) {
        if (!stopped) setState({ status: "failed", error: (e as Error).message });
      }
    };
    timer = setTimeout(tick, 300);
    return () => {
      stopped = true;
      clearTimeout(timer);
    };
  }, [sha]);
  return state;
}

export function CaptureView({ identity }: { identity: Identity }) {
  const [config, setConfig] = useState<Config | null>(null);
  const [categories, setCategories] = useState<Category[]>([]);
  const [upload, setUpload] = useState<UploadResult | null>(null);
  const [manual, setManual] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const scan = useScan(upload?.sha256 ?? null, identity);

  useEffect(() => {
    api<Config>("/api/config", identity).then(setConfig).catch((e: Error) => setError(e.message));
    api<Category[]>("/api/categories", identity).then(setCategories).catch(() => setCategories([]));
  }, []);

  const send = async (file: File) => {
    setError("");
    if (config && file.size > config.max_receipt_bytes) {
      return setError(`That file is larger than the ${Math.floor(config.max_receipt_bytes / 1024 / 1024)} MB limit.`);
    }
    setUploading(true);
    try {
      const body = new FormData();
      body.append("file", file);
      setUpload(await api<UploadResult>("/api/receipts", identity, { method: "POST", body }));
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setUploading(false);
    }
  };

  const save = async (payload: Record<string, string>, thenSubmit: boolean) => {
    setSaving(true);
    setError("");
    try {
      const created = await api<Expense>("/api/expenses", identity, { method: "POST", body: JSON.stringify(payload) });
      if (thenSubmit) await api<Expense>(`/api/expenses/${created.id}/submit`, identity, { method: "POST" });
      window.location.hash = `#/expenses/${created.id}`;
    } catch (e) {
      setError((e as Error).message);
      setSaving(false);
    }
  };

  const reading = upload !== null && (scan === null || scan.status === "processing" || scan.status === "unknown");
  const ready = config !== null && (manual || (upload !== null && !reading));
  const isImage = upload?.media_type.startsWith("image/");

  return (
    <section>
      <a className="text-sm text-blue-700 hover:underline" href="#/">
        ← All expenses
      </a>
      <h2 className="mt-3 mb-4 text-lg font-semibold">New expense</h2>
      {!identity.user.trim() && (
        <p className="mb-4 rounded bg-amber-50 p-3 text-sm text-amber-900">Enter your user id at the top before you add an expense.</p>
      )}
      {error && <p className="mb-4 rounded bg-red-50 p-3 text-sm text-red-800">{error}</p>}

      {!upload && !manual && (
        <div className="rounded-lg border-2 border-dashed border-slate-300 bg-white p-8 text-center">
          <p className="mb-3 text-sm text-slate-600">Upload a receipt photo or PDF. It is read on this computer and never sent anywhere.</p>
          <input
            type="file"
            className="block w-full max-w-full text-sm"
            accept="image/png,image/jpeg,image/webp,application/pdf"
            disabled={uploading || !identity.user.trim()}
            aria-label="receipt file"
            onChange={(e) => e.target.files?.[0] && send(e.target.files[0])}
          />
          {uploading && <p className="mt-3 text-sm text-slate-500">Uploading…</p>}
          <p className="mt-4 text-sm">
            <button className="text-blue-700 underline" onClick={() => setManual(true)}>
              Enter it without a receipt
            </button>
          </p>
        </div>
      )}

      {upload && upload.duplicates.length > 0 && (
        <div className="mb-4 rounded bg-amber-50 p-3 text-sm text-amber-900">
          This exact receipt is already attached to{" "}
          {upload.duplicates.map((d, i) => (
            <span key={d.expense_id}>
              {i > 0 && ", "}
              <a className="text-blue-700 underline" href={`#/expenses/${d.expense_id}`}>
                expense {d.expense_id.slice(0, 8)}
              </a>
            </span>
          ))}
          . Check you are not claiming it twice.
        </div>
      )}
      {reading && <p className="rounded bg-white p-4 text-sm text-slate-600 shadow-sm">Reading the receipt… this can take several seconds.</p>}
      {scan?.status === "failed" && (
        <p className="mb-4 rounded bg-amber-50 p-3 text-sm text-amber-900">
          The receipt could not be read automatically ({scan.error}). Enter the details by hand; the receipt stays attached.
        </p>
      )}
      {scan?.status === "done" && (
        <p className="mb-4 rounded bg-slate-100 p-3 text-xs text-slate-600">
          These are suggestions. Check every field against the receipt: a "high" reading is usually, not always, right.
        </p>
      )}

      {ready && config && (
        <div className="grid gap-6 md:grid-cols-2">
          {upload && (
            <div className="rounded-lg bg-white p-3 shadow-sm">
              {isImage ? (
                <img src={`/api/receipts/${upload.sha256}/file`} alt="the uploaded receipt" className="w-full rounded" />
              ) : (
                <a className="text-blue-700 underline" href={`/api/receipts/${upload.sha256}/file`} target="_blank" rel="noreferrer">
                  Open the PDF receipt
                </a>
              )}
            </div>
          )}
          <div className={`rounded-lg bg-white p-5 shadow-sm ${upload ? "" : "md:col-span-2"}`}>
            <ReceiptForm
              // a new scan result must reset the form, so it is part of the key
              key={`${upload?.sha256 ?? "manual"}:${scan?.status ?? ""}`}
              prefill={prefill(scan?.status === "done" ? (scan.result ?? null) : null, scan?.category_suggestion ?? null, config.base_currency)}
              baseCurrency={config.base_currency}
              categories={categories}
              receiptSha256={upload?.sha256 ?? null}
              busy={saving || !identity.user.trim()}
              onSubmit={save}
            />
          </div>
        </div>
      )}
    </section>
  );
}
