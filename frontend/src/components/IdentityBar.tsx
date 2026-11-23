import { type Identity, ROLES, type Role } from "../identity";

interface Props {
  identity: Identity;
  onChange: (identity: Identity) => void;
}

export function IdentityBar({ identity, onChange }: Props) {
  const toggle = (role: Role) => {
    const roles = identity.roles.includes(role) ? identity.roles.filter((r) => r !== role) : [...identity.roles, role];
    onChange({ ...identity, roles: roles.length ? roles : ["employee"] });
  };
  return (
    <div className="flex flex-wrap items-center gap-x-5 gap-y-2 text-sm">
      <label className="flex items-center gap-2">
        <span className="text-slate-500">Acting as</span>
        <input
          className="w-32 rounded border border-slate-300 px-2 py-1"
          placeholder="user id"
          value={identity.user}
          onChange={(e) => onChange({ ...identity, user: e.target.value })}
          aria-label="user id"
        />
      </label>
      <fieldset className="flex flex-wrap items-center gap-3">
        <legend className="sr-only">Roles</legend>
        {ROLES.map((role) => (
          <label key={role} className="flex items-center gap-1">
            <input type="checkbox" checked={identity.roles.includes(role)} onChange={() => toggle(role)} />
            {role}
          </label>
        ))}
      </fieldset>
    </div>
  );
}
