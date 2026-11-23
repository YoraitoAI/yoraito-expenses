import { useEffect, useState } from "react";
import { CaptureView } from "./components/CaptureView";
import { ExpenseDetail } from "./components/ExpenseDetail";
import { ExpenseList } from "./components/ExpenseList";
import { IdentityBar } from "./components/IdentityBar";
import { type Identity, loadIdentity, saveIdentity } from "./identity";
import { parseRoute } from "./route";

export default function App() {
  const [identity, setIdentity] = useState<Identity>(() => loadIdentity());
  const [hash, setHash] = useState(window.location.hash);

  useEffect(() => {
    const onHash = () => setHash(window.location.hash);
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);

  const update = (next: Identity) => {
    setIdentity(next);
    saveIdentity(next);
  };
  const route = parseRoute(hash);

  return (
    <div className="mx-auto max-w-5xl px-4 py-6">
      <header className="mb-6 flex flex-wrap items-center justify-between gap-4">
        <nav className="flex items-center gap-5">
          <a href="#/" className="text-xl font-bold">
            yoraito-expenses
          </a>
          <a href="#/new" className="rounded bg-blue-700 px-3 py-1.5 text-sm text-white">
            New expense
          </a>
        </nav>
        <IdentityBar identity={identity} onChange={update} />
      </header>
      <p className="mb-6 rounded bg-slate-100 px-3 py-2 text-xs text-slate-600">
        This installation trusts the user and roles above: it is a single-machine setup, not a sign-in. Only the person at
        this computer can reach it, but anyone using this browser can act as any user.
      </p>
      {route.page === "new" ? (
        <CaptureView identity={identity} />
      ) : route.page === "expense" ? (
        <ExpenseDetail id={route.id} identity={identity} />
      ) : (
        <ExpenseList identity={identity} />
      )}
    </div>
  );
}
