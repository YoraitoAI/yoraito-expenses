import { useEffect, useState } from "react";
import { api } from "../api";
import type { Identity } from "../identity";
import { btnPrimary } from "../ui/styles";

interface AiStatus {
  configured: boolean;
  choice: string;
  provider?: string | null;
  model?: string;
  local?: boolean | null;
  base_url?: string;
  max_usd?: string;
  api_key_saved?: boolean;
  hint?: string | null;
}

const CHOICES = [
  ["off", "Off"],
  ["ollama", "Ollama (local model)"],
  ["openai_local", "OpenAI-compatible on this computer"],
  ["openai_cloud", "OpenAI / OpenAI-compatible (cloud)"],
  ["anthropic_cloud", "Anthropic (cloud)"],
];

export function AiSettingsPanel({ identity, onClose, onSaved }: {
  identity: Identity; onClose: () => void; onSaved: () => void;
}) {
  const [status, setStatus] = useState<AiStatus | null>(null);
  const [choice, setChoice] = useState("off");
  const [model, setModel] = useState("");
  const [baseUrl, setBaseUrl] = useState("");
  const [apiKey, setApiKey] = useState("");
  const [maxUsd, setMaxUsd] = useState("");
  const [msg, setMsg] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    api<AiStatus>("/api/ai/settings", identity).then((s) => {
      setStatus(s);
      setChoice(s.choice || "off");
      setModel(s.model || "");
      setBaseUrl(s.base_url || "");
      setMaxUsd(s.max_usd || "");
    }).catch((e: Error) => setMsg(e.message));
  }, [identity.user]);

  const save = async () => {
    setBusy(true); setMsg("");
    try {
      const s = await api<AiStatus>("/api/ai/settings", identity, {
        method: "POST",
        body: JSON.stringify({ choice, model, base_url: baseUrl, api_key: apiKey, max_usd: maxUsd }),
      });
      setStatus(s);
      setApiKey("");
      setMsg(s.configured ? `AI help is on (${s.provider}${s.model ? ", " + s.model : ""}).` : "AI help is off.");
      onSaved();
    } catch (e) {
      setMsg(e instanceof Error ? e.message : String(e));
    } finally { setBusy(false); }
  };

  const cloud = choice === "openai_cloud" || choice === "anthropic_cloud";
  const localOpenAi = choice === "openai_local";
  const needsModel = choice !== "off";
  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/30 p-4" role="dialog" aria-modal="true" aria-label="AI settings">
      <div className="w-full max-w-lg rounded-xl border border-rule bg-surface p-5 shadow-xl">
        <div className="mb-3 flex items-center justify-between gap-2">
          <h2 className="text-base font-semibold">AI settings</h2>
          <button type="button" onClick={onClose} className="rounded-lg px-2.5 py-1 text-sm text-muted hover:bg-faint">Close</button>
        </div>
        <p className="mb-3 text-xs text-muted">
          Optional AI help for reading receipts and suggesting a category. Settings are kept on this computer; the API key is never shown again.
        </p>
        <label className="mb-2 block text-xs text-muted">Provider
          <select value={choice} onChange={(e) => setChoice(e.target.value)} className="mt-1 w-full rounded-lg border border-rule bg-surface px-2 py-1.5 text-sm text-ink">
            {CHOICES.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
          </select>
        </label>
        {needsModel && (
          <>
            <label className="mb-2 block text-xs text-muted">Model
              <input value={model} onChange={(e) => setModel(e.target.value)} placeholder={choice === "anthropic_cloud" ? "claude-sonnet-5-5" : "model name"}
                className="mt-1 w-full rounded-lg border border-rule bg-surface px-2 py-1.5 text-sm text-ink" />
            </label>
            {(localOpenAi || cloud) && (
              <label className="mb-2 block text-xs text-muted">Base URL{(choice === "openai_cloud") ? " (optional)" : ""}
                <input value={baseUrl} onChange={(e) => setBaseUrl(e.target.value)}
                  placeholder={localOpenAi ? "http://localhost:1234/v1" : "https://api.openai.com/v1"}
                  className="mt-1 w-full rounded-lg border border-rule bg-surface px-2 py-1.5 text-sm text-ink" />
              </label>
            )}
            <label className="mb-2 block text-xs text-muted">API key{cloud ? "" : " (not needed for Ollama; optional for a local server)"}
              <input type="password" autoComplete="off" value={apiKey} onChange={(e) => setApiKey(e.target.value)}
                placeholder={status?.api_key_saved ? "Saved - leave blank to keep it" : "Paste API key"}
                className="mt-1 w-full rounded-lg border border-rule bg-surface px-2 py-1.5 text-sm text-ink" />
            </label>
            <label className="mb-2 block text-xs text-muted">Maximum AI spend in dollars (optional)
              <input value={maxUsd} onChange={(e) => setMaxUsd(e.target.value)} placeholder="for example 2.50"
                className="mt-1 w-full rounded-lg border border-rule bg-surface px-2 py-1.5 text-sm text-ink" />
            </label>
          </>
        )}
        {msg && <p className="mb-2 rounded-lg bg-faint p-2 text-xs text-ink">{msg}</p>}
        {status?.configured && !msg && <p className="mb-2 text-xs text-muted">Current: {status.provider} {status.model}{status.local ? " (on this computer)" : ""}</p>}
        <div className="mt-3 flex justify-end gap-2">
          <button type="button" onClick={onClose} className="rounded-lg px-3 py-1.5 text-sm text-muted hover:bg-faint">Cancel</button>
          <button type="button" disabled={busy} onClick={save} className={btnPrimary}>{busy ? "Saving..." : "Save AI settings"}</button>
        </div>
      </div>
    </div>
  );
}
