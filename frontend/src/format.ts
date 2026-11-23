// Amounts are exact decimal strings from the API ("1234567.50"). They are formatted with string operations only:
// converting to a JavaScript number would silently round large or precise values.

export function groupDigits(amount: string): string {
  const m = /^(-?)(\d+)(?:\.(\d+))?$/.exec(amount.trim());
  if (!m) return amount; // not a plain decimal: show it as received rather than guess
  const [, sign, whole, fraction] = m;
  return sign + whole.replace(/\B(?=(\d{3})+(?!\d))/g, ",") + (fraction ? "." + fraction : "");
}

export function formatMoney(amount: string, currency: string): string {
  return `${groupDigits(amount)} ${currency}`;
}

/** "cfo" is an acronym, the other roles are words: CFO, Manager, Finance. */
export function roleLabel(role: string): string {
  return role.toLowerCase() === "cfo" ? "CFO" : role.charAt(0).toUpperCase() + role.slice(1);
}

export function formatDate(iso: string | null | undefined): string {
  return iso ? iso.slice(0, 10) : "";
}
