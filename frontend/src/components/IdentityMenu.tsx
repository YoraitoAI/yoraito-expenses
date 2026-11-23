import { useEffect, useId, useRef, useState } from "react";
import { type Identity, ROLES, type Role } from "../identity";
import { input } from "../ui/styles";

interface Props {
  identity: Identity;
  onChange: (identity: Identity) => void;
}

/** A chip that says who the browser is acting as; opens a small panel to change it. Closes on Escape or an outside click. */
export function IdentityMenu({ identity, onChange }: Props) {
  const [open, setOpen] = useState(false);
  const root = useRef<HTMLDivElement>(null);
  const panelId = useId();

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && setOpen(false);
    const onDown = (e: MouseEvent) => root.current && !root.current.contains(e.target as Node) && setOpen(false);
    document.addEventListener("keydown", onKey);
    document.addEventListener("mousedown", onDown);
    return () => {
      document.removeEventListener("keydown", onKey);
      document.removeEventListener("mousedown", onDown);
    };
  }, [open]);

  const toggle = (role: Role) => {
    const roles = identity.roles.includes(role) ? identity.roles.filter((r) => r !== role) : [...identity.roles, role];
    onChange({ ...identity, roles: roles.length ? roles : ["employee"] });
  };
  const named = identity.user.trim() !== "";

  return (
    <div className="relative ml-auto" ref={root}>
      <button
        type="button"
        aria-expanded={open}
        aria-controls={panelId}
        onClick={() => setOpen((o) => !o)}
        className="inline-flex min-h-[36px] items-center gap-2 rounded-full border border-rule bg-surface px-3.5 py-2 text-sm text-muted hover:bg-faint"
      >
        <span>Acting as</span>
        <b className={`font-medium ${named ? "text-ink" : "text-warn"}`}>{named ? identity.user.trim() : "nobody yet"}</b>
        <span aria-hidden="true">·</span>
        <span>{identity.roles.join(", ")}</span>
      </button>
      {open && (
        <div id={panelId} role="group" aria-label="Who you are acting as" className="absolute right-0 z-20 mt-2 w-72 rounded-card border border-rule bg-surface p-4 shadow-lg">
          <label className="block text-xs text-muted">
            User id
            <input className={`${input} mt-1`} value={identity.user} onChange={(e) => onChange({ ...identity, user: e.target.value })} placeholder="e.g. alice" autoFocus />
          </label>
          <fieldset className="mt-3">
            <legend className="text-xs text-muted">Roles</legend>
            <div className="mt-1 grid grid-cols-2 gap-1.5">
              {ROLES.map((role) => (
                <label key={role} className="flex items-center gap-2 text-sm">
                  <input type="checkbox" checked={identity.roles.includes(role)} onChange={() => toggle(role)} />
                  {role}
                </label>
              ))}
            </div>
          </fieldset>
          <p className="mt-3 text-xs text-muted">This is not a sign-in. The daemon trusts whatever is set here.</p>
        </div>
      )}
    </div>
  );
}
