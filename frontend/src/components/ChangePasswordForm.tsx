import { type FormEvent, useState } from "react";
import { AuthFailure, type SessionUser, changePassword, passwordProblem } from "../auth";
import { btn, btnPrimary, card, input, label, notice } from "../ui/styles";

interface Props {
  user: SessionUser;
  /** True when the person has nothing else they may do until they choose a new password (a new or reset account). */
  forced?: boolean;
  onChanged: (user: SessionUser) => void;
  onSignOut?: () => void;
}

export function ChangePasswordForm({ user, forced = false, onChanged, onSignOut }: Props) {
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [confirm, setConfirm] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [done, setDone] = useState(false);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (busy) return;
    const problem = passwordProblem(next, confirm, user.user_id);
    if (problem) return setError(problem);
    setBusy(true);
    setError("");
    try {
      const updated = await changePassword(current, next);
      setCurrent("");
      setNext("");
      setConfirm("");
      setDone(true);
      onChanged(updated);
    } catch (err) {
      setError(err instanceof AuthFailure ? err.message : "Could not reach the server.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className={forced ? "mx-auto flex min-h-screen max-w-sm flex-col justify-center px-4" : "max-w-md"}>
      <h1 className="mb-1 text-2xl font-semibold tracking-tight">{forced ? "Choose a new password" : "Change password"}</h1>
      <p className="mb-5 text-sm text-muted">
        {forced
          ? `Hello ${user.display_name}. This password was set for you by someone else, so choose your own before you continue.`
          : "Changing it signs you out everywhere else."}{" "}
        Use at least 12 characters. A few unrelated words make a good password; you do not need symbols or capitals.
      </p>
      <form onSubmit={submit} className={`${card} grid gap-4 p-5`} aria-label="Change password">
        {error && (
          <p role="alert" className={notice.error}>
            {error}
          </p>
        )}
        {done && !forced && <p className={notice.ok}>Password changed.</p>}
        <label className={label}>
          Current password
          <input className={`${input} mt-1`} type="password" value={current} onChange={(e) => setCurrent(e.target.value)} autoComplete="current-password" required />
        </label>
        <label className={label}>
          New password
          <input className={`${input} mt-1`} type="password" value={next} onChange={(e) => setNext(e.target.value)} autoComplete="new-password" required />
        </label>
        <label className={label}>
          New password again
          <input className={`${input} mt-1`} type="password" value={confirm} onChange={(e) => setConfirm(e.target.value)} autoComplete="new-password" required />
        </label>
        <div className="flex flex-wrap gap-2">
          <button className={btnPrimary} type="submit" disabled={busy || !current || !next}>
            {busy ? "Saving…" : "Change password"}
          </button>
          {forced && onSignOut && (
            <button className={btn} type="button" onClick={onSignOut}>
              Sign out
            </button>
          )}
        </div>
      </form>
    </section>
  );
}
