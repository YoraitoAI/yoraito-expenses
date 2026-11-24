import { type FormEvent, useState } from "react";
import { AuthFailure, type MfaSetup, type SessionUser, codeKind, groupSecret, mfaDisable, mfaEnable, mfaNewRecoveryCodes, mfaSetup, recoveryCodesText } from "../auth";
import { btn, btnPrimary, card, input, label, notice } from "../ui/styles";
import { QrCode } from "./QrCode";

type Step = { kind: "idle" } | { kind: "setup"; setup: MfaSetup } | { kind: "codes"; codes: string[]; heading: string };

interface Props {
  user: SessionUser;
  /** True on the page that holds someone until they have set this up (their role requires it). */
  forced?: boolean;
  onChanged: (user: SessionUser) => void;
  onSignOut?: () => void;
}

/** Two-factor sign-in: set it up, see how many recovery codes are left, get new ones, turn it off (unless a role requires it). */
export function TwoFactorPanel({ user, forced = false, onChanged, onSignOut }: Props) {
  const [step, setStep] = useState<Step>({ kind: "idle" });
  const [code, setCode] = useState("");
  const [password, setPassword] = useState("");
  const [mode, setMode] = useState<"" | "recovery" | "off">("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [copied, setCopied] = useState(false);
  // Held back while the recovery codes are on screen when this page is the one that gates the app: telling the app at once
  // would swap this page for the app and the codes, shown only once, would vanish before they were saved.
  const [finished, setFinished] = useState<SessionUser | null>(null);

  const fail = (err: unknown) => setError(err instanceof AuthFailure ? err.message : "Could not reach the server.");
  const run = async (action: () => Promise<void>) => {
    if (busy) return;
    setBusy(true);
    setError("");
    try {
      await action();
    } catch (err) {
      fail(err);
    } finally {
      setBusy(false);
    }
  };

  const start = () => run(async () => setStep({ kind: "setup", setup: await mfaSetup() }));
  const finish = (e: FormEvent) => {
    e.preventDefault();
    void run(async () => {
      const done = await mfaEnable(code);
      setCode("");
      setStep({ kind: "codes", codes: done.recovery_codes, heading: "Two-factor sign-in is on. Save your recovery codes." });
      if (forced) setFinished(done.user);
      else onChanged(done.user);
    });
  };
  const sensitive = (e: FormEvent) => {
    e.preventDefault();
    void run(async () => {
      if (mode === "recovery") {
        const fresh = await mfaNewRecoveryCodes(password, code);
        setStep({ kind: "codes", codes: fresh.recovery_codes, heading: "New recovery codes. The old ones no longer work." });
      } else {
        onChanged((await mfaDisable(password, code)).user);
      }
      setPassword("");
      setCode("");
      setMode("");
    });
  };
  const copy = async (codes: string[]) => {
    try {
      await navigator.clipboard.writeText(codes.join("\n"));
      setCopied(true);
    } catch {
      setError("Could not copy. Select the codes and copy them by hand.");
    }
  };
  const save = (codes: string[]) => {
    const url = URL.createObjectURL(new Blob([recoveryCodesText(codes, user.user_id)], { type: "text/plain" }));
    const a = document.createElement("a");
    a.href = url;
    a.download = "recovery-codes.txt";
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 10_000);
  };

  const heading = forced ? "Set up two-factor sign-in" : "Two-factor sign-in";
  return (
    <section className={forced ? "mx-auto flex min-h-screen max-w-md flex-col justify-center px-4" : "mt-10 max-w-md"}>
      <h2 className={forced ? "mb-1 text-2xl font-semibold tracking-tight" : "mb-1 text-lg font-semibold"}>{heading}</h2>
      <p className="mb-4 text-sm text-muted">
        {forced
          ? `Hello ${user.display_name}. Your role requires a second step when you sign in, so set it up before you continue. `
          : "A second step when you sign in: a 6-digit code from an authenticator app on your phone. "}
        Any authenticator app works (Google Authenticator, Microsoft Authenticator, 1Password, Authy).
      </p>
      {error && (
        <p role="alert" className={`mb-4 ${notice.error}`}>
          {error}
        </p>
      )}

      {step.kind === "codes" && (
        <div className={`${card} grid gap-3 p-5`}>
          <p className={notice.ok}>{step.heading}</p>
          <p className="text-sm text-muted">Each works once, for when you lose your phone. They are shown only now. Keep them somewhere safe, apart from your phone.</p>
          <ul aria-label="Recovery codes" className="grid grid-cols-2 gap-x-4 gap-y-1 font-mono text-sm">
            {step.codes.map((c) => (
              <li key={c}>{c}</li>
            ))}
          </ul>
          <div className="flex flex-wrap gap-2">
            <button className={btn} type="button" onClick={() => void copy(step.codes)}>
              {copied ? "Copied" : "Copy"}
            </button>
            <button className={btn} type="button" onClick={() => save(step.codes)}>
              Save as a file
            </button>
            <button
              className={btnPrimary}
              type="button"
              onClick={() => {
                setStep({ kind: "idle" });
                setCopied(false);
                if (finished) onChanged(finished); // now the app may open
              }}
            >
              I have saved them
            </button>
          </div>
        </div>
      )}

      {step.kind === "setup" && (
        <form onSubmit={finish} className={`${card} grid gap-4 p-5`} aria-label="Finish two-factor setup">
          <ol className="grid list-decimal gap-2 pl-5 text-sm">
            <li>
              In your authenticator app, add an account and scan this code:
              <span className="my-2 block"><QrCode text={step.setup.uri} label="QR code for your authenticator app" /></span>
              Or enter this key by hand (or open <a className="text-action underline" href={step.setup.uri}>this link</a> on your phone):
              <code className="mt-1 block break-all rounded bg-faint p-2 font-mono text-base tracking-wider">{groupSecret(step.setup.secret)}</code>
            </li>
            <li>Type the 6-digit code the app shows now.</li>
          </ol>
          <label className={label}>
            Code from the app
            <input className={`${input} mt-1 tracking-widest`} value={code} onChange={(e) => setCode(e.target.value)} inputMode="numeric" autoComplete="one-time-code" placeholder="123 456" autoFocus />
          </label>
          <div className="flex flex-wrap gap-2">
            <button className={btnPrimary} type="submit" disabled={busy || codeKind(code) !== "app"}>
              {busy ? "Checking…" : "Turn on"}
            </button>
            <button className={btn} type="button" onClick={() => { setStep({ kind: "idle" }); setCode(""); }}>
              Cancel
            </button>
          </div>
        </form>
      )}

      {step.kind === "idle" && !user.mfa_enabled && (
        <div className="flex flex-wrap gap-2">
          <button className={btnPrimary} onClick={() => void start()} disabled={busy}>
            Set up two-factor sign-in
          </button>
          {forced && onSignOut && (
            <button className={btn} onClick={onSignOut}>
              Sign out
            </button>
          )}
        </div>
      )}

      {step.kind === "idle" && user.mfa_enabled && (
        <div className={`${card} grid gap-3 p-5`}>
          <p className="text-sm">
            <span className="mr-2 rounded-full bg-ok-soft px-2 py-0.5 text-xs font-medium text-ok">On</span>{" "}
            {user.recovery_codes_remaining} recovery code{user.recovery_codes_remaining === 1 ? "" : "s"} left.
            {user.recovery_codes_remaining <= 2 && <span className="text-warn"> Make new ones soon.</span>}
          </p>
          {mode === "" ? (
            <div className="flex flex-wrap gap-2">
              <button className={btn} onClick={() => setMode("recovery")}>
                New recovery codes
              </button>
              {user.mfa_required ? (
                <span className="self-center text-xs text-muted">Your role requires it, so it cannot be turned off.</span>
              ) : (
                <button className={btn} onClick={() => setMode("off")}>
                  Turn off
                </button>
              )}
            </div>
          ) : (
            <form onSubmit={sensitive} className="grid gap-3" aria-label={mode === "off" ? "Turn off two-factor" : "New recovery codes"}>
              <p className="text-xs text-muted">To {mode === "off" ? "turn it off" : "make new recovery codes"}, confirm with your password and a current code.</p>
              <label className={label}>
                Password
                <input className={`${input} mt-1`} type="password" value={password} onChange={(e) => setPassword(e.target.value)} autoComplete="current-password" />
              </label>
              <label className={label}>
                Code from the app
                <input className={`${input} mt-1 tracking-widest`} value={code} onChange={(e) => setCode(e.target.value)} inputMode="numeric" autoComplete="one-time-code" />
              </label>
              <div className="flex flex-wrap gap-2">
                <button className={btnPrimary} type="submit" disabled={busy || !password || codeKind(code) !== "app"}>
                  {mode === "off" ? "Turn off" : "Make new codes"}
                </button>
                <button className={btn} type="button" onClick={() => { setMode(""); setPassword(""); setCode(""); setError(""); }}>
                  Cancel
                </button>
              </div>
            </form>
          )}
        </div>
      )}
    </section>
  );
}
