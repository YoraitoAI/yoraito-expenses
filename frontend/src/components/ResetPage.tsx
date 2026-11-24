import { type FormEvent, useState } from "react";
import { AuthFailure, completeReset, passwordProblem, requestReset } from "../auth";
import { btn, btnPrimary, card, input, label, notice } from "../ui/styles";

/**
 * Forgotten password, by email. Two steps in one page: ask for a link (by user name; the answer never says whether the
 * account exists), then, from the link in the email, choose a new password. The link's secret rides in the part of the
 * address after #, so no server ever sees it; it is cleared from the address bar as soon as this page has read it.
 */
export function ResetPage({ token, onDone }: { token: string | null; onDone: () => void }) {
  const [user, setUser] = useState("");
  const [password, setPassword] = useState("");
  const [again, setAgain] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [finished, setFinished] = useState(false);

  const ask = async (e: FormEvent) => {
    e.preventDefault();
    if (busy) return;
    setBusy(true);
    setError("");
    try {
      setMessage(await requestReset(user));
    } catch (err) {
      setError(err instanceof AuthFailure ? err.message : "Could not reach the server. Is it running?");
    } finally {
      setBusy(false);
    }
  };

  const choose = async (e: FormEvent) => {
    e.preventDefault();
    if (busy || !token) return;
    const problem = passwordProblem(password, again, "");
    if (problem) return setError(problem);
    setBusy(true);
    setError("");
    try {
      await completeReset(token, password);
      setPassword("");
      setAgain("");
      setFinished(true);
    } catch (err) {
      setError(err instanceof AuthFailure ? err.message : "Could not reach the server. Is it running?");
    } finally {
      setBusy(false);
    }
  };

  return (
    <main className="mx-auto flex min-h-screen max-w-sm flex-col justify-center px-4">
      <h1 className="mb-1 flex items-center gap-2 text-2xl font-bold tracking-tight">
        <span className="h-[22px] w-[22px] rounded-[6px] bg-action" aria-hidden="true" />
        Expenses
      </h1>
      <p className="mb-6 text-sm text-muted">{token ? "Choose a new password." : "Forgot your password?"}</p>
      {error && (
        <p role="alert" className={`mb-4 ${notice.error}`}>
          {error}
        </p>
      )}
      {finished ? (
        <div className={`${card} grid gap-4 p-5`}>
          <p role="status" className="text-sm">Your password is changed. If you use two-factor sign-in, you will still be asked for a code.</p>
          <button className={btnPrimary} onClick={onDone}>Sign in</button>
        </div>
      ) : token ? (
        <form onSubmit={choose} className={`${card} grid gap-4 p-5`} aria-label="Choose a new password">
          <label className={label}>
            New password
            <input className={`${input} mt-1`} type="password" value={password} onChange={(e) => setPassword(e.target.value)} autoComplete="new-password" autoFocus required />
          </label>
          <label className={label}>
            Type it again
            <input className={`${input} mt-1`} type="password" value={again} onChange={(e) => setAgain(e.target.value)} autoComplete="new-password" required />
          </label>
          <button className={btnPrimary} type="submit" disabled={busy || !password || !again}>
            {busy ? "Saving…" : "Save new password"}
          </button>
        </form>
      ) : message ? (
        <div className={`${card} grid gap-4 p-5`}>
          <p role="status" className="text-sm">{message}</p>
          <button className={btn} onClick={onDone}>Back to sign in</button>
        </div>
      ) : (
        <form onSubmit={ask} className={`${card} grid gap-4 p-5`} aria-label="Ask for a reset link">
          <label className={label}>
            User name
            <input className={`${input} mt-1`} value={user} onChange={(e) => setUser(e.target.value)} autoComplete="username" autoCapitalize="none" autoCorrect="off" spellCheck={false} autoFocus required />
          </label>
          <button className={btnPrimary} type="submit" disabled={busy || !user.trim()}>
            {busy ? "Sending…" : "Email me a link"}
          </button>
          <button className={btn} type="button" onClick={onDone}>Back to sign in</button>
        </form>
      )}
    </main>
  );
}
