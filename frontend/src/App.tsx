import { useEffect, useState } from "react";
import { api } from "./api";
import { BudgetsPage } from "./components/BudgetsPage";
import { CaptureView } from "./components/CaptureView";
import { CategoriesPage } from "./components/CategoriesPage";
import { ExpenseDetail } from "./components/ExpenseDetail";
import { ExpenseList } from "./components/ExpenseList";
import { IdentityMenu } from "./components/IdentityMenu";
import { QueuePage } from "./components/QueuePage";
import { ReportsPage } from "./components/ReportsPage";
import { type Identity, loadIdentity, saveIdentity } from "./identity";
import { type Route, parseRoute } from "./route";
import type { Config } from "./types";
import { btnPrimary } from "./ui/styles";

const NAV: { label: string; href: string; pages: Route["page"][] }[] = [
  { label: "Expenses", href: "#/", pages: ["list", "expense"] },
  { label: "Waiting for me", href: "#/queue", pages: ["queue"] },
  { label: "Budgets", href: "#/budgets", pages: ["budgets"] },
  { label: "Spend", href: "#/reports", pages: ["reports"] },
  { label: "Categories", href: "#/categories", pages: ["categories"] },
];

export default function App() {
  const [identity, setIdentity] = useState<Identity>(() => loadIdentity());
  const [hash, setHash] = useState(window.location.hash);
  const [config, setConfig] = useState<Config | null>(null);

  useEffect(() => {
    const onHash = () => setHash(window.location.hash);
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);

  useEffect(() => {
    api<Config>("/api/config", identity).then(setConfig).catch(() => setConfig(null));
  }, []);
  // If the daemon cannot be asked, assume segregation of duties is on: the safe default, and the daemon enforces it anyway.
  const segregation = config?.segregation_of_duties ?? true;
  const currency = config?.base_currency ?? "USD";

  const update = (next: Identity) => {
    setIdentity(next);
    saveIdentity(next);
  };
  const route = parseRoute(hash);

  return (
    <div className="min-h-screen">
      <header className="border-b border-rule bg-surface">
        <div className="mx-auto flex max-w-5xl flex-wrap items-center gap-x-6 gap-y-2 px-4 py-3">
          <a href="#/" className="flex min-h-[36px] items-center gap-2 font-bold tracking-tight">
            <span className="h-[18px] w-[18px] rounded-[5px] bg-action" aria-hidden="true" />
            Expenses
          </a>
          <nav aria-label="Main" className="flex flex-wrap gap-1 text-sm">
            {NAV.map((item) => {
              const on = item.pages.includes(route.page);
              return (
                <a
                  key={item.href}
                  href={item.href}
                  aria-current={on ? "page" : undefined}
                  className={`inline-flex min-h-[36px] items-center rounded-lg px-2.5 ${on ? "bg-action-soft font-medium text-action" : "text-muted hover:bg-faint hover:text-ink"}`}
                >
                  {item.label}
                </a>
              );
            })}
          </nav>
          <a href="#/new" className={btnPrimary}>
            New expense
          </a>
          <IdentityMenu identity={identity} onChange={update} />
        </div>
      </header>
      <p className="border-b border-rule bg-ground px-4 py-1.5 text-center text-xs text-muted">
        Single-machine setup: the user and roles are chosen in this browser, not signed in. Only someone at this computer can reach it.
      </p>
      <main className="mx-auto max-w-5xl px-4 py-8">
        {route.page === "new" ? (
          <CaptureView identity={identity} />
        ) : route.page === "queue" ? (
          <QueuePage identity={identity} segregation={segregation} />
        ) : route.page === "budgets" ? (
          <BudgetsPage identity={identity} currency={currency} warnAt={Number(config?.budget_warn_pct) || 80} blockAt={Number(config?.budget_block_pct) || 100} />
        ) : route.page === "reports" ? (
          <ReportsPage identity={identity} currency={currency} />
        ) : route.page === "categories" ? (
          <CategoriesPage identity={identity} currency={currency} />
        ) : route.page === "expense" ? (
          <ExpenseDetail id={route.id} identity={identity} segregation={segregation} />
        ) : (
          <ExpenseList identity={identity} />
        )}
      </main>
    </div>
  );
}
