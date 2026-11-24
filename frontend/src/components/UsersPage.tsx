import { useCallback, useEffect, useState } from "react";
import { api } from "../api";
import { type SessionUser, passwordProblem } from "../auth";
import type { Identity, Role } from "../identity";
import { ROLES } from "../identity";
import { managerChoices, reportsToText } from "../teams";
import { btn, btnPrimary, card, input, inputAuto, label, notice } from "../ui/styles";

const ASSIGNABLE = ROLES.filter((r) => r !== "employee"); // employee is implied by every account

function RoleBoxes({ value, onChange, disabled }: { value: Role[]; onChange: (roles: Role[]) => void; disabled?: boolean }) {
  return (
    <div className="flex flex-wrap gap-x-4 gap-y-1">
      {ASSIGNABLE.map((role) => (
        <label key={role} className="flex min-h-[28px] items-center gap-1.5 text-sm">
          <input type="checkbox" disabled={disabled} checked={value.includes(role)} onChange={() => onChange(value.includes(role) ? value.filter((r) => r !== role) : [...value, role])} />
          {role}
        </label>
      ))}
    </div>
  );
}

function Row({ u, me, identity, choices, onChanged, onError }: { u: SessionUser; me: string; identity: Identity; choices: SessionUser[]; onChanged: () => void; onError: (m: string) => void }) {
  const [roles, setRoles] = useState<Role[]>(u.roles.filter((r) => r !== "employee"));
  const [resetting, setResetting] = useState(false);
  const [manager, setManager] = useState(u.manager ?? "");
  const [fresh, setFresh] = useState("");
  const [busy, setBusy] = useState(false);
  const dirty = [...roles].sort().join() !== u.roles.filter((r) => r !== "employee").sort().join();

  const run = async (path: string, body?: object) => {
    setBusy(true);
    onError("");
    try {
      await api(path, identity, { method: "POST", body: body ? JSON.stringify(body) : undefined });
      onChanged();
      return true;
    } catch (e) {
      onError((e as Error).message);
      return false;
    } finally {
      setBusy(false);
    }
  };
  const base = `/api/users/${encodeURIComponent(u.user_id)}`;

  return (
    <li className={`${card} grid gap-3 p-4 text-sm`}>
      <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
        <strong>{u.display_name}</strong>
        <span className="text-muted">{u.user_id}</span>
        {u.user_id === me && <span className="rounded-full bg-action-soft px-2 py-0.5 text-xs text-action">you</span>}
        {u.disabled && <span className="rounded-full bg-bad-soft px-2 py-0.5 text-xs text-bad">disabled</span>}
        {u.must_change_password && <span className="rounded-full bg-warn-soft px-2 py-0.5 text-xs text-warn">must choose a new password</span>}
        {u.mfa_enabled ? (
          <span className="rounded-full bg-ok-soft px-2 py-0.5 text-xs text-ok">two-factor on</span>
        ) : (
          u.mfa_required && <span className="rounded-full bg-warn-soft px-2 py-0.5 text-xs text-warn">two-factor not set up yet</span>
        )}
      </div>
      <RoleBoxes value={roles} onChange={setRoles} disabled={busy} />
      <div className="flex flex-wrap items-center gap-2">
        <label className="flex flex-wrap items-center gap-2">
          <span className="text-muted">{reportsToText(u.manager)}</span>
          <select className={inputAuto} aria-label={`Manager for ${u.user_id}`} value={manager} disabled={busy} onChange={(e) => setManager(e.target.value)}>
            <option value="">No manager</option>
            {managerChoices(choices, u.user_id).map((c) => (
              <option key={c.user_id} value={c.user_id}>{c.display_name || c.user_id}</option>
            ))}
          </select>
        </label>
        <button className={btn} disabled={busy || manager === (u.manager ?? "")} onClick={() => run(`${base}/manager`, { manager: manager || null })}>
          Save manager
        </button>
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <button className={btn} disabled={busy || !dirty} onClick={() => run(`${base}/roles`, { roles })}>
          Save roles
        </button>
        <button className={btn} disabled={busy} onClick={() => setResetting((r) => !r)}>
          Reset password
        </button>
        <button className={btn} disabled={busy} onClick={() => run(`${base}/unlock`)}>
          Unlock
        </button>
        {u.mfa_enabled && (
          <button
            className={btn}
            disabled={busy}
            title="For a lost phone and lost recovery codes. They are signed out and set it up again."
            onClick={() => window.confirm(`Reset two-factor for ${u.user_id}? They will be signed out and must set it up again.`) && run(`${base}/mfa/reset`)}
          >
            Reset two-factor
          </button>
        )}
        <button className={btn} disabled={busy} onClick={() => run(`${base}/${u.disabled ? "enable" : "disable"}`)}>
          {u.disabled ? "Enable" : "Disable"}
        </button>
      </div>
      {resetting && (
        <form
          className="flex flex-wrap items-end gap-2 rounded-lg bg-faint p-3"
          onSubmit={async (e) => {
            e.preventDefault();
            const problem = passwordProblem(fresh, fresh, u.user_id);
            if (problem) return onError(problem);
            if (await run(`${base}/password`, { password: fresh })) {
              setFresh("");
              setResetting(false);
            }
          }}
        >
          <label className={label}>
            New password for {u.user_id}
            <input className={`${input} mt-1`} type="password" value={fresh} onChange={(e) => setFresh(e.target.value)} autoComplete="new-password" />
          </label>
          <button className={btnPrimary} type="submit" disabled={busy || !fresh}>
            Set it
          </button>
          <span className="text-xs text-muted">They are signed out everywhere and must choose their own at the next sign-in.</span>
        </form>
      )}
    </li>
  );
}

export function UsersPage({ identity, me }: { identity: Identity; me: string }) {
  const [users, setUsers] = useState<SessionUser[] | null>(null);
  const [error, setError] = useState("");
  const [ok, setOk] = useState("");
  const [form, setForm] = useState({ user_id: "", display_name: "", password: "", roles: [] as Role[] });
  const [busy, setBusy] = useState(false);

  const load = useCallback(() => {
    api<{ users: SessionUser[] }>("/api/users", identity)
      .then((r) => setUsers(r.users))
      .catch((e: Error) => setError(e.message));
  }, [identity.user]);
  useEffect(load, [load]);

  const create = async () => {
    const problem = passwordProblem(form.password, form.password, form.user_id);
    if (problem) return setError(problem);
    setBusy(true);
    setError("");
    setOk("");
    try {
      await api("/api/users", identity, { method: "POST", body: JSON.stringify({ ...form, user_id: form.user_id.trim() }) });
      setOk(`Created ${form.user_id.trim().toLowerCase()}. They choose their own password at first sign-in.`);
      setForm({ user_id: "", display_name: "", password: "", roles: [] });
      load();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <section>
      <h1 className="mb-1 text-2xl font-semibold tracking-tight">Users</h1>
      <p className="mb-5 text-sm text-muted">
        Everyone signs in as themselves, and their roles come from here, not from anything they type. Disabling someone signs them out at once. At least one
        administrator always remains.
      </p>
      {error && (
        <p role="alert" className={`mb-4 ${notice.error}`}>
          {error}
        </p>
      )}
      {ok && <p className={`mb-4 ${notice.ok}`}>{ok}</p>}

      <form
        className={`${card} mb-6 grid gap-4 p-5 sm:grid-cols-2`}
        aria-label="Add a user"
        onSubmit={(e) => {
          e.preventDefault();
          create();
        }}
      >
        <label className={label}>
          User name
          <input className={`${input} mt-1`} value={form.user_id} onChange={(e) => setForm({ ...form, user_id: e.target.value })} autoComplete="off" autoCapitalize="none" placeholder="e.g. alice" />
        </label>
        <label className={label}>
          Full name (optional)
          <input className={`${input} mt-1`} value={form.display_name} onChange={(e) => setForm({ ...form, display_name: e.target.value })} autoComplete="off" />
        </label>
        <label className={label}>
          First password (they will change it)
          <input className={`${input} mt-1`} type="password" value={form.password} onChange={(e) => setForm({ ...form, password: e.target.value })} autoComplete="new-password" />
        </label>
        <div>
          <span className={label}>Roles</span>
          <div className="mt-1">
            <RoleBoxes value={form.roles} onChange={(roles) => setForm({ ...form, roles })} />
          </div>
        </div>
        <div className="sm:col-span-2">
          <button className={btnPrimary} type="submit" disabled={busy || !form.user_id.trim() || !form.password}>
            Add user
          </button>
        </div>
      </form>

      {!users && !error && <p className="text-sm text-muted">Loading…</p>}
      {users && (
        <ul className="grid gap-3" aria-label="Accounts">
          {users.map((u) => (
            <Row key={`${u.user_id}:${u.roles.join()}:${u.disabled}:${u.must_change_password}:${u.manager ?? ""}`} u={u} me={me} identity={identity} choices={users} onChanged={load} onError={setError} />
          ))}
        </ul>
      )}
    </section>
  );
}
