import { type FormEvent, useState } from "react";
import { useEffect } from "react";
import { AuthFailure, type SessionUser, codeKind, completeCode, login, resetAvailable, waitText } from "../auth";
import { btn, btnPrimary, card, input, label, notice } from "../ui/styles";

/**
 * The sign-in page: a password, and for accounts with two-factor on a second step for the code. Shown instead of the app
 * when per-user sign-in is on and nobody is signed in.
 */
export function LoginPage({ onSignedIn }: { onSignedIn: (user: SessionUser) => void }) {
  const [user, setUser] = useState("");
  const [password, setPassword] = useState("");
  const [challenge, setChallenge] = useState<string | null>(null); // set once the password was right and a code is needed
  const [code, setCode] = useState("");
  const [recovery, setRecovery] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [canReset, setCanReset] = useState(false);
  useEffect(() => {
    void resetAvailable().then(setCanReset);
  }, []);

  const explain = (err: unknown) => (err instanceof AuthFailure ? `${err.message} ${waitText(err.retryAfter)}`.trim() : "Could not reach the server. Is it running?");
  const startOver = () => {
    setChallenge(null);
    setCode("");
    setRecovery(false);
  };

  const submitPassword = async (e: FormEvent) => {
    e.preventDefault();
    if (busy) return;
    setBusy(true);
    setError("");
    try {
      const result = await login(user, password);
      setPassword(""); // never left in the form
      if (result.kind === "code") setChallenge(result.challenge);
      else onSignedIn(result.user);
    } catch (err) {
      setPassword("");
      setError(explain(err));
    } finally {
      setBusy(false);
    }
  };

  const submitCode = async (e: FormEvent) => {
    e.preventDefault();
    if (busy || !challenge) return;
    setBusy(true);
    setError("");
    try {
      onSignedIn(await completeCode(challenge, code));
      setCode("");
    } catch (err) {
      setCode("");
      setError(explain(err));
      // the challenge is spent after a few wrong tries or when it times out: then it is back to the password
      if (err instanceof AuthFailure && ["challenge_expired", "locked"].includes(err.code)) startOver();
      else if (err instanceof AuthFailure && err.message.includes("start over")) startOver();
    } finally {
      setBusy(false);
    }
  };

  const expected = recovery ? "recovery" : "app";
  const ready = codeKind(code) === expected;

  return (
    <main className="mx-auto flex min-h-screen max-w-sm flex-col justify-center px-4">
      <h1 className="mb-1 flex items-center gap-2 text-2xl font-bold tracking-tight">
        <span className="h-[22px] w-[22px] rounded-[6px] bg-action" aria-hidden="true" />
        Expenses
      </h1>
      <p className="mb-6 text-sm text-muted">{challenge ? "One more step: prove it is you." : "Sign in with your own account."}</p>
      {error && (
        <p role="alert" className={`mb-4 ${notice.error}`}>
          {error}
        </p>
      )}
      {!challenge ? (
        <form onSubmit={submitPassword} className={`${card} grid gap-4 p-5`} aria-label="Sign in">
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
      ) : (
        <form onSubmit={submitCode} className={`${card} grid gap-4 p-5`} aria-label="Two-factor code">
          <label className={label}>
            {recovery ? "Recovery code" : "6-digit code from your authenticator app"}
            <input
              className={`${input} mt-1 tracking-widest`}
              value={code}
              onChange={(e) => setCode(e.target.value)}
              inputMode={recovery ? "text" : "numeric"}
              autoComplete="one-time-code"
              autoCapitalize="characters"
              spellCheck={false}
              placeholder={recovery ? "ABCDE-FGHJK" : "123 456"}
              autoFocus
              required
            />
          </label>
          <button className={btnPrimary} type="submit" disabled={busy || !ready}>
            {busy ? "Checking…" : "Sign in"}
          </button>
          <div className="flex flex-wrap gap-2">
            <button className={btn} type="button" onClick={() => { setRecovery((r) => !r); setCode(""); setError(""); }}>
              {recovery ? "Use the app instead" : "Lost your phone? Use a recovery code"}
            </button>
            <button className={btn} type="button" onClick={() => { startOver(); setError(""); }}>
              Back
            </button>
          </div>
        </form>
      )}
      <p className="mt-4 text-xs text-muted">
        {canReset && (
          <>
            <a className="text-action underline" href="#/reset">Forgot your password?</a>{" "}
          </>
        )}
        {canReset ? "Lost your phone and recovery codes?" : "Forgot your password, or lost your phone and recovery codes?"} Ask an administrator.
      </p>
    </main>
  );
}
