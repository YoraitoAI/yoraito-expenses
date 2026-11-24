import { type FormEvent, useState } from "react";
import { AuthFailure, type SessionUser, login, waitText } from "../auth";
import { btnPrimary, card, input, label, notice } from "../ui/styles";

/** The sign-in page. Shown instead of the app when per-user sign-in is on and nobody is signed in. */
export function LoginPage({ onSignedIn }: { onSignedIn: (user: SessionUser) => void }) {
  const [user, setUser] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (busy) return;
    setBusy(true);
    setError("");
    try {
      onSignedIn(await login(user, password));
      setPassword(""); // do not leave it in the form
    } catch (err) {
      setPassword("");
      setError(err instanceof AuthFailure ? `${err.message} ${waitText(err.retryAfter)}`.trim() : "Could not reach the server. Is it running?");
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
      <p className="mb-6 text-sm text-muted">Sign in with your own account.</p>
      <form onSubmit={submit} className={`${card} grid gap-4 p-5`} aria-label="Sign in">
        {error && (
          <p role="alert" className={notice.error}>
            {error}
          </p>
        )}
        <label className={label}>
          User name
          <input className={`${input} mt-1`} value={user} onChange={(e) => setUser(e.target.value)} autoComplete="username" autoCapitalize="none" autoCorrect="off" spellCheck={false} autoFocus required />
        </label>
        <label className={label}>
          Password
          <input className={`${input} mt-1`} type="password" value={password} onChange={(e) => setPassword(e.target.value)} autoComplete="current-password" required />
        </label>
        <button className={btnPrimary} type="submit" disabled={busy || !user.trim() || !password}>
          {busy ? "Signing in…" : "Sign in"}
        </button>
      </form>
      <p className="mt-4 text-xs text-muted">Forgot your password? Ask an administrator to reset it.</p>
    </main>
  );
}
