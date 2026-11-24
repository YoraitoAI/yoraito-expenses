import { useEffect, useId, useRef, useState } from "react";
import type { SessionUser } from "../auth";

/** Who is signed in, with a menu to change their password or sign out. Closes on Escape or an outside click. */
export function SessionMenu({ user, onSignOut }: { user: SessionUser; onSignOut: () => void }) {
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

  const roles = user.roles.filter((r) => r !== "employee");
  return (
    <div className="relative ml-auto" ref={root}>
      <button
        type="button"
        aria-expanded={open}
        aria-controls={panelId}
        onClick={() => setOpen((o) => !o)}
        className="inline-flex min-h-[36px] items-center gap-2 rounded-full border border-rule bg-surface px-3.5 py-2 text-sm text-muted hover:bg-faint"
      >
        <span>Signed in as</span>
        <b className="font-medium text-ink">{user.display_name}</b>
        {roles.length > 0 && (
          <>
            <span aria-hidden="true">·</span>
            <span>{roles.join(", ")}</span>
          </>
        )}
      </button>
      {open && (
        <div id={panelId} role="menu" aria-label="Your account" className="absolute right-0 z-20 mt-2 w-56 rounded-card border border-rule bg-surface p-2 shadow-lg">
          <a role="menuitem" href="#/account" onClick={() => setOpen(false)} className="flex min-h-[36px] items-center rounded-lg px-3 text-sm text-ink hover:bg-faint">
            Change password
          </a>
          <button role="menuitem" type="button" onClick={onSignOut} className="flex min-h-[36px] w-full items-center rounded-lg px-3 text-left text-sm text-ink hover:bg-faint">
            Sign out
          </button>
        </div>
      )}
    </div>
  );
}
