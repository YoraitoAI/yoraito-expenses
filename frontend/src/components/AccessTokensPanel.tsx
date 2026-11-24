import { type FormEvent, useCallback, useEffect, useState } from "react";
import { AuthFailure } from "../auth";
import { type AccessToken, type TokenList, type TokenScope, NEVER_NOTE, SCOPE_TEXT, createToken, expiryText, lastUsedText, listTokens, mcpSetting, revokeToken } from "../tokens";
import { btn, btnLink, btnPrimary, card, input, inputAuto, label, notice } from "../ui/styles";

/** Access tokens for programs (an AI client, a script): list, create (the secret is shown once), revoke. */
export function AccessTokensPanel() {
  const [data, setData] = useState<TokenList | null>(null);
  const [name, setName] = useState("");
  const [scope, setScope] = useState<TokenScope>("propose");
  const [days, setDays] = useState("90");
  const [fresh, setFresh] = useState<string | null>(null);
  const [copied, setCopied] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const now = Date.now() / 1000;

  const load = useCallback(() => {
    listTokens().then(setData).catch((e) => setError(e instanceof AuthFailure ? e.message : "Could not reach the server."));
  }, []);
  useEffect(load, [load]);

  const run = async (action: () => Promise<void>) => {
    if (busy) return;
    setBusy(true);
    setError("");
    try {
      await action();
    } catch (e) {
      setError(e instanceof AuthFailure ? e.message : "Could not reach the server.");
    } finally {
      setBusy(false);
    }
  };
  const create = (e: FormEvent) => {
    e.preventDefault();
    void run(async () => {
      const made = await createToken(name.trim(), scope, Number(days));
      setFresh(made.token);
      setCopied("");
      setName("");
      load();
    });
  };
  const revoke = (t: AccessToken) =>
    run(async () => {
      await revokeToken(t.id);
      load();
    });
  const copy = async (text: string, what: string) => {
    try {
      await navigator.clipboard.writeText(text);
      setCopied(what);
    } catch {
      setCopied("");
    }
  };
  const allowed = data ? data.scopes.filter((s) => s !== "full" || data.full_allowed) : [];

  return (
    <section className="mt-8">
      <h2 className="mb-1 text-lg font-semibold tracking-tight">Access tokens</h2>
      <p className="mb-4 text-sm text-muted">Let a program, such as an AI client, act as you with limited power. {NEVER_NOTE}</p>
      {error && <p className={`mb-3 ${notice.error}`}>{error}</p>}
      {fresh && (
        <div className={`${notice.ok} mb-4 grid gap-2`} role="status">
          <p className="font-medium">Copy your token now. It is shown only once and cannot be recovered.</p>
          <code className="break-all rounded bg-surface p-2 font-mono text-xs text-ink" aria-label="New token">{fresh}</code>
          <div className="flex flex-wrap items-center gap-3">
            <button type="button" className={btn} onClick={() => copy(fresh, "token")}>{copied === "token" ? "Copied" : "Copy token"}</button>
            <button type="button" className={btn} onClick={() => copy(mcpSetting(fresh), "setting")}>{copied === "setting" ? "Copied" : "Copy as a setting for an AI client"}</button>
            <button type="button" className={btnLink} onClick={() => setFresh(null)}>I have saved it</button>
          </div>
        </div>
      )}
      <form onSubmit={create} aria-label="New access token" className={`${card} mb-4 grid gap-3 p-4 text-sm`}>
        <div className="grid gap-3 md:grid-cols-3">
          <label className="grid gap-1">
            <span className={label}>Name</span>
            <input className={input} value={name} onChange={(e) => setName(e.target.value)} placeholder="e.g. Claude on my laptop" required maxLength={60} />
          </label>
          <label className="grid gap-1">
            <span className={label}>What it may do</span>
            <select className={inputAuto} value={scope} onChange={(e) => setScope(e.target.value as TokenScope)}>
              {allowed.map((s) => (
                <option key={s} value={s}>{SCOPE_TEXT[s].name}</option>
              ))}
            </select>
          </label>
          <label className="grid gap-1">
            <span className={label}>Valid for (days)</span>
            <input className={inputAuto} type="number" min={1} max={data?.max_days ?? 365} value={days} onChange={(e) => setDays(e.target.value)} />
          </label>
        </div>
        <p className="text-muted">{SCOPE_TEXT[scope].help}</p>
        {data && !data.full_allowed && <p className="text-muted">Full access is not offered to you: your role requires two-factor sign-in, and a token would sidestep it.</p>}
        <div>
          <button type="submit" className={btnPrimary} disabled={busy || !name.trim()}>Create token</button>
        </div>
      </form>
      {data && data.tokens.length === 0 && <p className={notice.info}>No tokens yet.</p>}
      {data && data.tokens.length > 0 && (
        <ul className="grid gap-2" aria-label="Your tokens">
          {data.tokens.map((t) => (
            <li key={t.id} className={`${card} flex flex-wrap items-center justify-between gap-3 p-3 text-sm`}>
              <div>
                <strong>{t.name}</strong> <span className="text-muted">· {SCOPE_TEXT[t.scope].name}</span>
                <div className="text-muted">{expiryText(t.expires, now)} · {lastUsedText(t.last_used, now)}</div>
              </div>
              <button type="button" className={btn} disabled={busy} onClick={() => revoke(t)}>Revoke</button>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
