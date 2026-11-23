// Logic for the categories and vendor-rules page, mirroring the daemon's rules (categories.py, service.py) so a person
// is told what is wrong before anything is sent. The daemon stays the authority and its message is shown if it refuses.

import { isPositiveDecimal } from "./capture";

export interface Category {
  category_id: string;
  name: string;
  parent_id: string | null;
  gl_account_code: string | null;
  limit_amount: string | null;
}
export interface VendorRule {
  rule_id: string;
  pattern: string;
  category_id: string;
}
export interface Suggestion {
  category_id: string;
  confidence: "high" | "medium" | "low";
  reason: string;
}

export interface CategoryForm {
  category_id: string;
  name: string;
  parent_id: string;
  gl_account_code: string;
  limit_amount: string;
}
export const emptyCategoryForm = (): CategoryForm => ({ category_id: "", name: "", parent_id: "", gl_account_code: "", limit_amount: "" });

const ID = /^[a-z0-9][a-z0-9_-]{0,63}$/;
// Same rule as the daemon: an account number, starting with a letter or digit, no spaces, at most 32 characters.
const GL = /^[A-Za-z0-9][A-Za-z0-9._:/-]{0,31}$/;

/** The GL code a category books to and where it comes from: its own, else the nearest parent's, else none. */
export function effectiveGl(categories: Category[], id: string): { code: string; from: Category | null } | null {
  const byId = new Map(categories.map((c) => [c.category_id, c]));
  const seen = new Set<string>();
  let current = byId.get(id);
  while (current && !seen.has(current.category_id)) {
    seen.add(current.category_id);
    if (current.gl_account_code) return { code: current.gl_account_code, from: current.category_id === id ? null : current };
    current = current.parent_id ? byId.get(current.parent_id) : undefined;
  }
  return null;
}

/** Would making ``parent`` the parent of ``id`` create a loop (including a category being its own parent)? */
export function wouldLoop(categories: Category[], id: string, parent: string | null): boolean {
  if (!parent) return false;
  if (parent === id) return true;
  const byId = new Map(categories.map((c) => [c.category_id, c]));
  const seen = new Set<string>();
  let current: string | null = parent;
  while (current) {
    if (current === id || seen.has(current)) return true;
    seen.add(current);
    current = byId.get(current)?.parent_id ?? null;
  }
  return false;
}

export type CategoryErrors = Partial<Record<keyof CategoryForm, string>>;

export function validateCategory(form: CategoryForm, categories: Category[], editing: boolean): CategoryErrors {
  const errors: CategoryErrors = {};
  const id = form.category_id.trim();
  if (!ID.test(id)) errors.category_id = "Use lowercase letters, digits, '-' and '_' (up to 64), starting with a letter or digit.";
  else if (!editing && categories.some((c) => c.category_id === id)) errors.category_id = "A category with this id already exists.";
  if (!form.name.trim()) errors.name = "Enter a name.";
  if (form.gl_account_code.trim() && !GL.test(form.gl_account_code.trim()))
    errors.gl_account_code = "Letters, digits and . - _ : / only, no spaces, starting with a letter or digit (up to 32).";
  if (form.limit_amount.trim() && !isPositiveDecimal(form.limit_amount.trim())) errors.limit_amount = "Use digits and a dot, like 250.00, greater than zero.";
  const parent = form.parent_id.trim();
  if (parent && !categories.some((c) => c.category_id === parent)) errors.parent_id = "That parent does not exist.";
  else if (wouldLoop(categories, id, parent || null)) errors.parent_id = "That parent would make a loop of categories.";
  return errors;
}

export function categoryPayload(form: CategoryForm): Record<string, string> {
  const payload: Record<string, string> = { category_id: form.category_id.trim(), name: form.name.trim() };
  if (form.parent_id.trim()) payload.parent_id = form.parent_id.trim();
  if (form.gl_account_code.trim()) payload.gl_account_code = form.gl_account_code.trim();
  if (form.limit_amount.trim()) payload.limit_amount = form.limit_amount.trim();
  return payload;
}

export interface TreeRow {
  category: Category;
  depth: number;
}

/** Categories in tree order (parents before children, siblings by name). A missing parent makes a root; a loop can neither hang it nor hide a category. */
export function buildTree(categories: Category[]): TreeRow[] {
  const ids = new Set(categories.map((c) => c.category_id));
  const children = new Map<string | null, Category[]>();
  for (const c of categories) {
    const parent = c.parent_id && ids.has(c.parent_id) ? c.parent_id : null;
    children.set(parent, [...(children.get(parent) ?? []), c]);
  }
  const out: TreeRow[] = [];
  const visited = new Set<string>();
  const walk = (parent: string | null, depth: number) => {
    for (const c of (children.get(parent) ?? []).sort((a, b) => a.name.localeCompare(b.name))) {
      if (visited.has(c.category_id)) continue;
      visited.add(c.category_id);
      out.push({ category: c, depth });
      walk(c.category_id, depth + 1);
    }
  };
  walk(null, 0);
  // Anything not reached (only possible if the data already loops) is still shown, as a root, rather than hidden.
  for (const c of [...categories].sort((a, b) => a.name.localeCompare(b.name))) {
    if (!visited.has(c.category_id)) {
      visited.add(c.category_id);
      out.push({ category: c, depth: 0 });
    }
  }
  return out;
}

/** Letters and digits in a pattern, the way the daemon counts them (it ignores spaces and punctuation). */
export function significantLength(text: string): number {
  return (text.match(/[\p{L}\p{N}]/gu) ?? []).length;
}

export function validateRule(pattern: string, categoryId: string): Partial<Record<"pattern" | "category_id", string>> {
  const errors: Partial<Record<"pattern" | "category_id", string>> = {};
  if (significantLength(pattern) < 3) errors.pattern = "Use at least 3 letters or digits, or the rule would match almost everything.";
  if (!categoryId) errors.category_id = "Choose a category.";
  return errors;
}
