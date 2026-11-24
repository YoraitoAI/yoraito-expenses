import { useEffect, useMemo, useState } from "react";
import { api } from "../api";
import { type AssistResult, type CategorySuggestion, type Scan, assistWarning, mergeAssist, pageNote, pickCategory, prefill } from "../capture";
import { type EvidenceField, type EvidenceScan, evidenceFor } from "../evidence";
import type { Identity } from "../identity";
import type { Category, Config, Expense, UploadResult } from "../types";
import { type Trip, tripsForExpenses } from "../trips";
import { btn, card, notice } from "../ui/styles";
import { ReceiptEvidence } from "./ReceiptEvidence";
import { ReceiptForm } from "./ReceiptForm";

interface ScanResponse {
  status: "processing" | "done" | "failed" | "unknown";
  result?: Scan & EvidenceScan;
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

export function CaptureView({ identity, receipt }: { identity: Identity; receipt?: string }) {
  const [config, setConfig] = useState<Config | null>(null);
  const [categories, setCategories] = useState<Category[]>([]);
  const [trips, setTrips] = useState<Trip[]>([]);
  const [upload, setUpload] = useState<UploadResult | null>(null);
  const [manual, setManual] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [active, setActive] = useState<EvidenceField | null>(null);
  const scan = useScan(upload?.sha256 ?? null, identity);
  // The AI model's reading, only ever asked for by a click and only when the company turned AI help on.
  const [assist, setAssist] = useState<AssistResult | null>(null);
  const [assisting, setAssisting] = useState(false);

  // Coming from the Inbox: the receipt is already stored, so start from it as if it had just been uploaded.
  useEffect(() => {
    setUpload(null);
    setAssist(null);
    if (!receipt) return;
    api<UploadResult>(`/api/receipts/${receipt}`, identity).then(setUpload).catch((e: Error) => setError(e.message));
  }, [receipt]);

  useEffect(() => {
    api<Config>("/api/config", identity).then(setConfig).catch((e: Error) => setError(e.message));
    api<Category[]>("/api/categories", identity).then(setCategories).catch(() => setCategories([]));
    api<Trip[]>("/api/trips", identity).then((all) => setTrips(tripsForExpenses(all, identity.user))).catch(() => setTrips([]));
  }, []);

  const askAi = async () => {
    if (!upload) return;
    setAssisting(true);
    setError("");
    try {
      setAssist(await api<AssistResult>(`/api/receipts/${upload.sha256}/assist`, identity, { method: "POST" }));
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setAssisting(false);
    }
  };

  const send = async (file: File) => {
    setAssist(null);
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
  const evidence = useMemo(() => (scan?.status === "done" ? evidenceFor(scan.result) : []), [scan]);
  const ocrScan = scan?.status === "done" ? (scan.result ?? null) : null;
  const readScan = useMemo(() => mergeAssist(ocrScan, assist), [ocrScan, assist]);
  const finishedReading = upload !== null && (scan?.status === "done" || scan?.status === "failed");

  return (
    <section>
      <a className="text-sm text-action hover:underline" href="#/">
        ← All expenses
      </a>
      <h1 className="mb-1 mt-3 text-2xl font-semibold tracking-tight">New expense</h1>
      <p className="mb-5 text-sm text-muted">
        Upload a receipt and the fields fill in from it. Anything highlighted was suggested by the machine and is not yours until you confirm or change it.
      </p>
      {!identity.user.trim() && <p className={`mb-4 ${notice.warn}`}>Set who you are acting as (top right) before you add an expense.</p>}
      {error && <p className={`mb-4 ${notice.error}`}>{error}</p>}

      {!upload && !manual && (
        <div className={`${card} border-dashed p-8 text-center`}>
          <p className="mb-4 text-sm text-muted">Upload a receipt photo or PDF. It is read on this computer and never sent anywhere.</p>
          <input
            type="file"
            className="block w-full max-w-full text-sm text-muted file:mr-3 file:min-h-[36px] file:cursor-pointer file:rounded-lg file:border-0 file:bg-action file:px-3.5 file:py-2 file:text-sm file:font-medium file:text-action-ink"
            accept="image/png,image/jpeg,image/webp,application/pdf"
            disabled={uploading || !identity.user.trim()}
            aria-label="receipt file"
            onChange={(e) => e.target.files?.[0] && send(e.target.files[0])}
          />
          {uploading && <p className="mt-3 text-sm text-muted">Uploading…</p>}
          <p className="mt-5 text-sm">
            <button className="inline-flex min-h-[36px] items-center px-2 text-action underline" onClick={() => setManual(true)}>
              Enter it without a receipt
            </button>
          </p>
          <p className="text-sm">
            <a className="inline-flex min-h-[36px] items-center px-2 text-action underline" href="#/mileage">
              Claiming mileage for a drive instead
            </a>
          </p>
        </div>
      )}

      {upload && (upload.hidden_duplicates ?? 0) > 0 && (
        <div className={`mb-4 ${notice.warn}`}>
          This exact receipt is already attached to {upload.hidden_duplicates === 1 ? "another person's expense" : `${upload.hidden_duplicates} other people's expenses`}. Do not
          claim it twice; if it is yours, tell finance.
        </div>
      )}
      {upload && upload.duplicates.length > 0 && (
        <div className={`mb-4 ${notice.warn}`}>
          This exact receipt is already attached to{" "}
          {upload.duplicates.map((d, i) => (
            <span key={d.expense_id}>
              {i > 0 && ", "}
              <a className="underline" href={`#/expenses/${d.expense_id}`}>
                expense {d.expense_id.slice(0, 8)}
              </a>
            </span>
          ))}
          . Check you are not claiming it twice.
        </div>
      )}
      {reading && <p className={`${card} p-4 text-sm text-muted`}>Reading the receipt… this can take several seconds.</p>}
      {scan?.status === "failed" && (
        <p className={`mb-4 ${notice.warn}`}>The receipt could not be read automatically ({scan.error}). Enter the details by hand; the receipt stays attached.</p>
      )}
      {scan?.status === "done" && <p className={`mb-4 ${notice.info}`}>Check every field against the receipt: a "high" reading is usually, not always, right.</p>}
      {scan?.status === "done" && pageNote(scan.result?.pages) && <p className={`mb-4 ${notice.warn}`}>{pageNote(scan.result?.pages)}</p>}

      {config?.ai && finishedReading && !assist && (
        <div className={`mb-4 ${notice.info}`}>
          <p className="mb-2">{assistWarning(config.ai)}</p>
          <button className={btn} disabled={assisting} onClick={askAi}>
            {assisting ? "Asking the AI model…" : "Ask the AI model to read it (refreshes the suggested fields)"}
          </button>
        </div>
      )}
      {assist && (
        <p className={`mb-4 ${notice.info}`}>
          The AI model's reading is added as a suggestion, marked low confidence, and OCR's own reading is kept where they differ.
          {assist.dropped.length > 0 && ` ${assist.dropped.length} value${assist.dropped.length > 1 ? "s were" : " was"} discarded because ${assist.dropped.length > 1 ? "they" : "it"} could not be found on the receipt.`}
        </p>
      )}

      {ready && config && (
        <div className="grid gap-6 md:grid-cols-2">
          {upload && (
            <div className={`${card} h-fit p-3`}>
              {/* An image shows as itself; a PDF shows as page 1, the page that was read, so the highlights line up. */}
              <ReceiptEvidence
                src={`/api/receipts/${upload.sha256}/preview`}
                originalHref={`/api/receipts/${upload.sha256}/file`}
                evidence={evidence}
                active={active}
                caption={
                  !isImage && (
                    <p className="text-xs text-muted">
                      Showing page 1.{" "}
                      <a className="text-action underline" href={`/api/receipts/${upload.sha256}/file`} target="_blank" rel="noreferrer">
                        Open the original PDF
                      </a>
                    </p>
                  )
                }
              />
            </div>
          )}
          <div className={`${card} p-5 ${upload ? "" : "md:col-span-2"}`}>
            <ReceiptForm
              // a new scan result must reset the form, so it is part of the key
              key={`${upload?.sha256 ?? "manual"}:${scan?.status ?? ""}:${assist ? "ai" : ""}`}
              prefill={prefill(readScan, pickCategory(scan?.category_suggestion, assist), config.base_currency)}
              baseCurrency={config.base_currency}
              categories={categories}
              trips={trips}
              receiptSha256={upload?.sha256 ?? null}
              busy={saving || !identity.user.trim()}
              onSubmit={save}
              onFocusField={setActive}
            />
          </div>
        </div>
      )}
    </section>
  );
}
