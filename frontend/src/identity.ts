// Who the person using this browser says they are. The daemon takes identity from request headers (single-machine
// setup, docs/decisions.md D5); this is not sign-in, and the UI says so.

export const ROLES = ["employee", "manager", "finance", "cfo", "admin"] as const;
export type Role = (typeof ROLES)[number];
/** Approving authority someone else has handed to this person for now. Looked up from the daemon, never saved or sent. */
export interface Delegated {
  role: string;
  delegator: string;
}
export interface Identity {
  user: string;
  roles: Role[];
  delegated?: Delegated[];
}

const STORAGE_KEY = "yoraito-expenses.identity";
const EMPTY: Identity = { user: "", roles: ["employee"] };

type Reader = Pick<Storage, "getItem">;
type Writer = Pick<Storage, "setItem">;

export function loadIdentity(storage?: Reader): Identity {
  try {
    const raw = (storage ?? localStorage).getItem(STORAGE_KEY);
    if (!raw) return EMPTY;
    const parsed = JSON.parse(raw) as Partial<Identity>;
    const roles = (parsed.roles ?? []).filter((r): r is Role => (ROLES as readonly string[]).includes(r));
    return { user: typeof parsed.user === "string" ? parsed.user : "", roles: roles.length ? roles : ["employee"] };
  } catch {
    return EMPTY; // storage unavailable or corrupt: start empty
  }
}

export function saveIdentity(identity: Identity, storage?: Writer): void {
  try {
    (storage ?? localStorage).setItem(STORAGE_KEY, JSON.stringify(identity));
  } catch {
    /* a private window may refuse storage; the identity then lasts for this page only */
  }
}

export function identityHeaders(identity: Identity): Record<string, string> {
  const user = identity.user.trim();
  if (!user) return {};
  return { "X-Yoraito-User": user, "X-Yoraito-Roles": identity.roles.join(",") };
}
