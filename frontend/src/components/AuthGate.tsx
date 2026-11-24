import { useCallback, useEffect, useState } from "react";
import App from "../App";
import { type SessionUser, getMe, getMode, logout, resetFromHash, SIGNED_OUT_EVENT } from "../auth";
import { btn, notice } from "../ui/styles";
import { ChangePasswordForm } from "./ChangePasswordForm";
import { TwoFactorPanel } from "./TwoFactorPanel";
import { LoginPage } from "./LoginPage";
import { ResetPage } from "./ResetPage";

type State =
  | { kind: "loading" }
  | { kind: "headers" } // the single-machine setup: identity is typed in the app, exactly as before
  | { kind: "out" }
  | { kind: "in"; user: SessionUser }
  | { kind: "error"; message: string };

/**
 * Decides what to show. With per-user sign-in off it is the app, unchanged. With it on, nothing but the sign-in page is
 * shown until someone has signed in, a new or reset account must choose its own password first, and a session that ends
 * (idle, expired, or the account was disabled) sends the person back to sign in instead of leaving them on a page that fails.
 */
export function AuthGate() {
  const [state, setState] = useState<State>({ kind: "loading" });
  // A password-reset link opens here. Its secret is read once into memory and taken out of the address bar at once.
  const [resetToken, setResetToken] = useState<string | null>(() => {
    const found = resetFromHash(window.location.hash);
    if (found) window.history.replaceState(null, "", window.location.pathname + "#/reset");
    return found;
  });
  const [resetting, setResetting] = useState<boolean>(() => resetFromHash(window.location.hash) !== null);
  useEffect(() => {
    const onHash = () => {
      const found = resetFromHash(window.location.hash);
      setResetting(found !== null);
      if (found) window.history.replaceState(null, "", window.location.pathname + "#/reset");
      setResetToken(found || null);
    };
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);

  const check = useCallback(async () => {
    try {
      if ((await getMode()) === "headers") return setState({ kind: "headers" });
      const user = await getMe();
      setState(user ? { kind: "in", user } : { kind: "out" });
    } catch (e) {
      setState({ kind: "error", message: (e as Error).message });
    }
  }, []);
  useEffect(() => {
    void check();
  }, [check]);

  useEffect(() => {
    const onSignedOut = () => void check();
    window.addEventListener(SIGNED_OUT_EVENT, onSignedOut);
    return () => window.removeEventListener(SIGNED_OUT_EVENT, onSignedOut);
  }, [check]);

  const signOut = async () => {
    await logout().catch(() => undefined);
    window.location.hash = "#/";
    setState({ kind: "out" });
  };

  switch (state.kind) {
    case "loading":
      return <p className="p-8 text-sm text-muted">Loading…</p>;
    case "headers":
      return <App />;
    case "error":
      return (
        <main className="mx-auto max-w-sm px-4 py-16">
          <p role="alert" className={notice.error}>
            {state.message}
          </p>
          <button className={`${btn} mt-4`} onClick={() => void check()}>
            Try again
          </button>
        </main>
      );
    case "out":
      if (resetting) {
        return <ResetPage token={resetToken || null} onDone={() => { setResetToken(null); setResetting(false); window.location.hash = "#/"; }} />;
      }
      return (
        <LoginPage
          onSignedIn={(user) => {
            window.location.hash = "#/";
            setState({ kind: "in", user });
          }}
        />
      );
    case "in": {
      const changed = (user: SessionUser) => setState({ kind: "in", user });
      if (state.user.must_change_password) return <ChangePasswordForm forced user={state.user} onChanged={changed} onSignOut={() => void signOut()} />;
      // a role that requires two-factor sign-in can do nothing else until it is set up
      if (state.user.mfa_required && !state.user.mfa_enabled) return <TwoFactorPanel forced user={state.user} onChanged={changed} onSignOut={() => void signOut()} />;
      return <App session={{ user: state.user, signOut: () => void signOut(), onChanged: changed }} />;
    }
  }
}
