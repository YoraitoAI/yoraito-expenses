import { useCallback, useEffect, useMemo, useState } from "react";
import { api } from "./api";
import { type ActivityFeed, loadSeen, unreadCount } from "./activity";
import { canOpen } from "./access";
import { type SessionUser, isAdmin, toIdentity } from "./auth";
import { AiSettingsPanel } from "./components/AiSettingsPanel";
import { BudgetsPage } from "./components/BudgetsPage";
import { ActivityPage } from "./components/ActivityPage";
import { AccountingPage } from "./components/AccountingPage";
import { CaptureView } from "./components/CaptureView";
import { CardsPage } from "./components/CardsPage";
import { CategoriesPage } from "./components/CategoriesPage";
import { ChangePasswordForm } from "./components/ChangePasswordForm";
import { AccessTokensPanel } from "./components/AccessTokensPanel";
import { TwoFactorPanel } from "./components/TwoFactorPanel";
import { myManagerText } from "./teams";
import { DelegationsPage } from "./components/DelegationsPage";
import { ExpenseDetail } from "./components/ExpenseDetail";
import { ExpenseList } from "./components/ExpenseList";
import { IdentityMenu } from "./components/IdentityMenu";
import { MailboxPage } from "./components/MailboxPage";
import { MileagePage } from "./components/MileagePage";
import { ProposalsPage } from "./components/ProposalsPage";
import { QueuePage } from "./components/QueuePage";
import { ReimbursementsPage } from "./components/ReimbursementsPage";
import { ReportsPage } from "./components/ReportsPage";
import { SessionMenu } from "./components/SessionMenu";
import { TripsPage } from "./components/TripsPage";
import { UsersPage } from "./components/UsersPage";
import { type Delegation, delegatedTo } from "./delegations";
import { type Identity, loadIdentity, saveIdentity } from "./identity";
import { type Proposal, pendingFor } from "./proposals";
import { type Route, parseRoute } from "./route";
import type { Config } from "./types";
import { btnPrimary } from "./ui/styles";

const NAV: { label: string; href: string; pages: Route["page"][] }[] = [
  { label: "Expenses", href: "#/", pages: ["list", "expense"] },
  { label: "Waiting for me", href: "#/queue", pages: ["queue"] },
  { label: "Trips", href: "#/trips", pages: ["trips"] },
  { label: "Activity", href: "#/activity", pages: ["activity"] },
  { label: "Proposals", href: "#/proposals", pages: ["proposals"] },
  { label: "Delegation", href: "#/delegation", pages: ["delegation"] },
  { label: "Reimbursements", href: "#/reimbursements", pages: ["reimbursements"] },
  { label: "Accounting", href: "#/accounting", pages: ["accounting"] },
  { label: "Budgets", href: "#/budgets", pages: ["budgets"] },
  { label: "Spend", href: "#/reports", pages: ["reports"] },
  { label: "Categories", href: "#/categories", pages: ["categories"] },
];

/** Present when per-user sign-in is on: who is signed in, and how to sign out or update them after a password change. */
export interface Session {
  user: SessionUser;
  signOut: () => void;
  onChanged: (user: SessionUser) => void;
}

export default function App({ session }: { session?: Session }) {
  const [typed, setIdentity] = useState<Identity>(() => loadIdentity());
  // Signed in: the account says who this is and what it may do. Otherwise (single-machine setup) it is what was typed.
  const identity = useMemo<Identity>(() => (session ? toIdentity(session.user) : typed), [session, typed]);
  const [hash, setHash] = useState(window.location.hash);
  const [config, setConfig] = useState<Config | null>(null);
  const [aiOpen, setAiOpen] = useState(false);

  useEffect(() => {
    const onHash = () => setHash(window.location.hash);
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);

  useEffect(() => {
    api<Config>("/api/config", identity).then(setConfig).catch(() => setConfig(null));
  }, []);
  // "Inbox" is offered only where receipts by email is set up, and "Cards" to finance always and to anyone with charges on a card.
  const [mailboxOn, setMailboxOn] = useState(false);
  const [cardCharges, setCardCharges] = useState(0);
  useEffect(() => {
    api<{ enabled: boolean }>("/api/mailbox", identity).then((m) => setMailboxOn(m.enabled)).catch(() => setMailboxOn(false));
  }, [identity.user]);
  useEffect(() => {
    api<{ lines: unknown[] }>("/api/cards/lines", identity).then((v) => setCardCharges(v.lines.length)).catch(() => setCardCharges(0));
  }, [identity.user, hash]);
  // How many AI suggestions are waiting for this person, shown beside "Proposals". Re-read on every page change.
  const [waiting, setWaiting] = useState(0);
  const rolesKey = identity.roles.join(",");
  const refreshWaiting = useCallback(() => {
    api<Proposal[]>("/api/proposals?status=pending", identity)
      .then((all) => setWaiting(pendingFor(all, identity).length))
      .catch(() => setWaiting(0));
  }, [identity.user, rolesKey]);
  // On every page change, and (through onDecided) right after a decision on the proposals page itself.
  useEffect(refreshWaiting, [hash, refreshWaiting]);
  // How much has happened to this person's expenses since they last opened Activity.
  const [unread, setUnread] = useState(0);
  const refreshUnread = useCallback(() => {
    if (!identity.user.trim()) return setUnread(0);
    api<ActivityFeed>("/api/activity", identity)
      .then((f) => setUnread(unreadCount(f.items, loadSeen(identity.user))))
      .catch(() => setUnread(0));
  }, [identity.user, rolesKey]);
  useEffect(refreshUnread, [hash, refreshUnread]);
  // Authority other people have handed to this person today. It is looked up, not typed in or saved, and re-read on
  // every page change and right after a delegation is made or revoked, so "Waiting for me" matches who is covering.
  const [delegated, setDelegated] = useState<Identity["delegated"]>([]);
  const refreshDelegated = useCallback(() => {
    api<Delegation[]>("/api/delegations", identity)
      .then((all) => setDelegated(delegatedTo(all, identity.user)))
      .catch(() => setDelegated([]));
  }, [identity.user]);
  useEffect(refreshDelegated, [hash, refreshDelegated]);
  const acting: Identity = { ...identity, delegated };
  // If the daemon cannot be asked, assume segregation of duties is on: the safe default, and the daemon enforces it anyway.
  const segregation = config?.segregation_of_duties ?? true;
  const currency = config?.base_currency ?? "USD";

  const update = (next: Identity) => {
    setIdentity(next);
    saveIdentity(next);
  };
  const route = parseRoute(hash);
  // Signed in, only offer the pages this person's roles can use (the daemon enforces it either way); admins also get Users.
  const roles = session ? session.user.roles : identity.roles;
  const offered = session ? NAV.filter((item) => canOpen(item.href, roles)) : NAV;
  const handlesCards = roles.some((r) => ["finance", "cfo", "admin"].includes(r));
  const withCards = handlesCards || cardCharges > 0 ? [...offered, { label: "Cards", href: "#/cards", pages: ["cards"] as Route["page"][] }] : offered;
  const withInbox = mailboxOn ? [...withCards, { label: "Inbox", href: "#/mailbox", pages: ["mailbox"] as Route["page"][] }] : withCards;
  const nav = session && isAdmin(session.user) ? [...withInbox, { label: "Users", href: "#/users", pages: ["users"] as Route["page"][] }] : withInbox;

  return (
    <div className="min-h-screen">
      <header className="border-b border-rule bg-surface">
        <div className="mx-auto flex max-w-6xl flex-wrap items-center gap-x-4 gap-y-2 px-4 py-3">
          <a href="#/" className="flex min-h-[36px] items-center gap-2 font-bold tracking-tight">
            <span className="h-[18px] w-[18px] rounded-[5px] bg-action" aria-hidden="true" />
            Expenses
          </a>
          <nav aria-label="Main" className="flex flex-wrap gap-1 text-sm">
            {nav.map((item) => {
              const on = item.pages.includes(route.page);
              return (
                <a
                  key={item.href}
                  href={item.href}
                  aria-current={on ? "page" : undefined}
                  className={`inline-flex min-h-[36px] items-center rounded-lg px-2.5 ${on ? "bg-action-soft font-medium text-action" : "text-muted hover:bg-faint hover:text-ink"}`}
                >
                  {item.label}
                  {item.href === "#/activity" && unread > 0 && (
                    <span className="ml-1.5 rounded-full bg-mark px-1.5 text-[11px] font-semibold text-mark-ink">
                      {unread}
                      <span className="sr-only"> new</span>
                    </span>
                  )}
                  {item.href === "#/proposals" && waiting > 0 && (
                    <span className="ml-1.5 rounded-full bg-mark px-1.5 text-[11px] font-semibold text-mark-ink">
                      {waiting}
                      <span className="sr-only"> waiting</span>
                    </span>
                  )}
                </a>
              );
            })}
          </nav>
          {(!session || isAdmin(session.user)) && (
            <button type="button" onClick={() => setAiOpen(true)} className="inline-flex min-h-[36px] items-center rounded-lg px-2.5 text-sm text-muted hover:bg-faint hover:text-ink">
              AI settings
            </button>
          )}
          <a href="#/new" className={btnPrimary}>
            New expense
          </a>
          {session ? <SessionMenu user={session.user} onSignOut={session.signOut} /> : <IdentityMenu identity={identity} onChange={update} />}
        </div>
      </header>
      {!session && (
        <p className="border-b border-rule bg-ground px-4 py-1.5 text-center text-xs text-muted">
          Single-machine setup: the user and roles are chosen in this browser, not signed in. Only someone at this computer can reach it.
        </p>
      )}
      <main className="mx-auto max-w-6xl px-4 py-8">
        {route.page === "new" ? (
          <CaptureView identity={acting} receipt={route.receipt} />
        ) : route.page === "mailbox" ? (
          <MailboxPage identity={identity} />
        ) : route.page === "cards" ? (
          <CardsPage identity={acting} isFinance={handlesCards} />
        ) : route.page === "trips" ? (
          <TripsPage identity={acting} currency={currency} />
        ) : route.page === "accounting" ? (
          <AccountingPage identity={acting} currency={currency} />
        ) : route.page === "queue" ? (
          <QueuePage identity={acting} segregation={segregation} />
        ) : route.page === "proposals" ? (
          <ProposalsPage identity={acting} onDecided={refreshWaiting} />
        ) : route.page === "activity" ? (
          <ActivityPage identity={identity} onSeen={refreshUnread} />
        ) : route.page === "delegation" ? (
          <DelegationsPage identity={identity} onChanged={refreshDelegated} />
        ) : route.page === "mileage" ? (
          <MileagePage identity={acting} />
        ) : route.page === "reimbursements" ? (
          <ReimbursementsPage identity={acting} segregation={segregation} />
        ) : route.page === "budgets" ? (
          <BudgetsPage identity={acting} currency={currency} warnAt={Number(config?.budget_warn_pct) || 80} blockAt={Number(config?.budget_block_pct) || 100} />
        ) : route.page === "reports" ? (
          <ReportsPage identity={acting} currency={currency} />
        ) : route.page === "categories" ? (
          <CategoriesPage identity={acting} currency={currency} />
        ) : route.page === "account" && session ? (
          <>
            <p className="mb-6 rounded-lg bg-faint p-3 text-sm text-muted">{myManagerText(session.user.manager)}</p>
            <ChangePasswordForm user={session.user} onChanged={session.onChanged} />
            <TwoFactorPanel user={session.user} onChanged={session.onChanged} />
            <AccessTokensPanel />
          </>
        ) : route.page === "users" && session && isAdmin(session.user) ? (
          <UsersPage identity={identity} me={session.user.user_id} />
        ) : route.page === "expense" ? (
          <ExpenseDetail id={route.id} identity={acting} segregation={segregation} />
        ) : (
          <ExpenseList identity={acting} />
        )}
      </main>
      {aiOpen && (
        <AiSettingsPanel identity={identity} onClose={() => setAiOpen(false)}
          onSaved={() => api<Config>("/api/config", identity).then(setConfig).catch(() => setConfig(null))} />
      )}
    </div>
  );
}
