import { useCallback, useEffect, useState } from "react";
import { api } from "../api";
import {
  type Category, type CategoryForm, type Suggestion, type VendorRule, buildTree, categoryPayload, effectiveGl, emptyCategoryForm,
  validateCategory, validateRule,
} from "../categories";
import { type BooksAccount, type BooksLink, glChoices, providerName } from "../accounting";
import { formatMoney } from "../format";
import type { Identity } from "../identity";

const input = "w-full min-h-[38px] rounded-lg border border-rule bg-surface px-2.5 py-1.5 text-sm text-ink";

export function CategoriesPage({ identity, currency }: { identity: Identity; currency: string }) {
  const [categories, setCategories] = useState<Category[] | null>(null);
  const [rules, setRules] = useState<VendorRule[]>([]);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const [form, setForm] = useState<CategoryForm>(emptyCategoryForm());
  const [editing, setEditing] = useState(false);
  const [shown, setShown] = useState(false);
  const [pattern, setPattern] = useState("");
  const [ruleCategory, setRuleCategory] = useState("");
  const [ruleShown, setRuleShown] = useState(false);
  const [vendor, setVendor] = useState("");
  const [tried, setTried] = useState<{ vendor: string; suggestion: Suggestion | null } | null>(null);
  const canEdit = identity.roles.includes("finance") || identity.roles.includes("admin");
  // When an accounting system is connected, a GL account is chosen from the books' own chart (read only) instead of typed.
  const [books, setBooks] = useState<{ provider: string; chart: BooksAccount[] } | null>(null);
  useEffect(() => {
    if (!canEdit) return;
    api<BooksLink>("/api/accounting/link", identity)
      .then((b) => setBooks(b.connected ? { provider: b.provider, chart: b.chart } : null))
      .catch(() => setBooks(null));
  }, [identity.user, canEdit]);

  const load = useCallback(() => {
    api<Category[]>("/api/categories", identity).then(setCategories).catch((e: Error) => setError(e.message));
    api<VendorRule[]>("/api/vendor-rules", identity).then(setRules).catch(() => setRules([]));
  }, [identity.user]);
  useEffect(load, [load]);

  const errors = validateCategory(form, categories ?? [], editing);
  const ruleErrors = validateRule(pattern, ruleCategory);
  const nameOf = (id: string) => categories?.find((c) => c.category_id === id)?.name ?? id;
  const set = (key: keyof CategoryForm, value: string) => setForm((f) => ({ ...f, [key]: value }));

  const send = async (path: string, init: RequestInit, done: string) => {
    setBusy(true);
    setError("");
    setNotice("");
    try {
      await api(path, identity, init);
      setNotice(done);
      load();
      return true;
    } catch (e) {
      setError((e as Error).message); // e.g. "category 'travel' is still used by 1 expense(s), ..."
      return false;
    } finally {
      setBusy(false);
    }
  };

  const save = async () => {
    setShown(true);
    if (Object.keys(errors).length > 0) return;
    if (await send("/api/categories", { method: "POST", body: JSON.stringify(categoryPayload(form)) }, `Saved ${form.name.trim()}.`)) {
      setForm(emptyCategoryForm());
      setEditing(false);
      setShown(false);
    }
  };
  const addRule = async () => {
    setRuleShown(true);
    if (Object.keys(ruleErrors).length > 0) return;
    if (await send("/api/vendor-rules", { method: "POST", body: JSON.stringify({ pattern: pattern.trim(), category_id: ruleCategory }) }, "Rule added.")) {
      setPattern("");
      setRuleShown(false);
    }
  };
  const tryVendor = async () => {
    if (!vendor.trim()) return;
    try {
      const r = await api<{ suggestion: Suggestion | null }>(`/api/categories/suggest?vendor=${encodeURIComponent(vendor.trim())}`, identity);
      setTried({ vendor: vendor.trim(), suggestion: r.suggestion });
    } catch (e) {
      setError((e as Error).message);
    }
  };
  const edit = (c: Category) => {
    setEditing(true);
    setShown(false);
    setForm({ category_id: c.category_id, name: c.name, parent_id: c.parent_id ?? "", gl_account_code: c.gl_account_code ?? "", limit_amount: c.limit_amount ?? "" });
  };

  const tree = buildTree(categories ?? []);
  return (
    <section>
      <h2 className="mb-1 text-lg font-semibold">Categories and vendor rules</h2>
      <p className="mb-4 text-sm text-muted">
        Once any category exists, expenses must use one of them. A category's limit raises a flag on larger expenses. Rules and past use only suggest a category; the person always chooses.
      </p>
      {error && <p className="mb-4 rounded bg-bad-soft p-3 text-sm text-bad">{error}</p>}
      {notice && <p className="mb-4 rounded bg-ok-soft p-3 text-sm text-ok">{notice}</p>}
      {categories === null && !error && <p className="text-sm text-muted">Loading…</p>}

      {categories && (
        <table className="mb-6 w-full overflow-hidden rounded-card border border-rule bg-surface text-left text-sm">
          <thead className="bg-faint text-xs uppercase text-muted">
            <tr><th className="px-3 py-2">Category</th><th className="px-3 py-2">GL account</th><th className="px-3 py-2 text-right">Limit per expense</th><th className="px-3 py-2" /></tr>
          </thead>
          <tbody>
            {tree.length === 0 && <tr><td colSpan={4} className="px-3 py-4 text-muted">No categories yet.</td></tr>}
            {tree.map(({ category: c, depth }) => (
              <tr key={c.category_id} className="border-t border-faint">
                <td className="px-3 py-2" style={{ paddingLeft: `${0.75 + depth * 1.5}rem` }}>{depth > 0 && "↳ "}{c.name} <span className="text-xs text-muted">{c.category_id}</span></td>
                <td className="px-3 py-2">
                  {(() => {
                    const gl = effectiveGl(categories, c.category_id);
                    if (!gl) return <span className="text-muted">—</span>;
                    return gl.from ? <>{gl.code} <span className="text-xs text-muted">from {gl.from.name}</span></> : gl.code;
                  })()}
                </td>
                <td className="px-3 py-2 text-right tabular-nums">{c.limit_amount ? formatMoney(c.limit_amount, currency) : <span className="text-muted">—</span>}</td>
                <td className="px-3 py-2 text-right text-xs">
                  {canEdit && (<>
                    <button className="mr-3 text-action hover:underline" onClick={() => edit(c)}>Edit</button>
                    <button disabled={busy} className="text-bad hover:underline" onClick={() => send(`/api/categories/${encodeURIComponent(c.category_id)}`, { method: "DELETE" }, `Removed ${c.name}.`)}>Remove</button>
                  </>)}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}

      {canEdit ? (
        <form className="mb-8 rounded-card border border-rule bg-surface p-4" onSubmit={(e) => { e.preventDefault(); save(); }}>
          <h3 className="mb-3 text-sm font-semibold">{editing ? `Edit ${form.category_id}` : "Add a category"}</h3>
          <div className="grid gap-3 md:grid-cols-5">
            <label className="text-xs text-muted">Id<input className={input} disabled={editing} placeholder="travel" value={form.category_id} onChange={(e) => set("category_id", e.target.value)} />{shown && errors.category_id && <span className="text-bad">{errors.category_id}</span>}</label>
            <label className="text-xs text-muted">Name<input className={input} value={form.name} onChange={(e) => set("name", e.target.value)} />{shown && errors.name && <span className="text-bad">{errors.name}</span>}</label>
            <label className="text-xs text-muted">Parent
              <select className={input} value={form.parent_id} onChange={(e) => set("parent_id", e.target.value)}>
                <option value="">— none —</option>
                {tree.filter((r) => r.category.category_id !== form.category_id).map((r) => <option key={r.category.category_id} value={r.category.category_id}>{"  ".repeat(r.depth)}{r.category.name}</option>)}
              </select>{shown && errors.parent_id && <span className="text-bad">{errors.parent_id}</span>}
            </label>
            <label className="text-xs text-muted">GL account{books ? ` (from ${providerName(books.provider)})` : ""}
              {books ? (
                <select className={input} value={form.gl_account_code} onChange={(e) => set("gl_account_code", e.target.value)}>
                  <option value="">None yet</option>
                  {glChoices(books.chart, form.gl_account_code).map((c) => <option key={c.code} value={c.code}>{c.label}</option>)}
                </select>
              ) : (
                <input className={input} placeholder="6200" value={form.gl_account_code} onChange={(e) => set("gl_account_code", e.target.value)} />
              )}
              {shown && errors.gl_account_code && <span className="text-bad">{errors.gl_account_code}</span>}
            </label>
            <label className="text-xs text-muted">Limit ({currency})<input className={`${input} tabular-nums`} inputMode="decimal" placeholder="none" value={form.limit_amount} onChange={(e) => set("limit_amount", e.target.value)} />{shown && errors.limit_amount && <span className="text-bad">{errors.limit_amount}</span>}</label>
          </div>
          <div className="mt-3 flex gap-3">
            <button disabled={busy} className="rounded bg-action px-3.5 py-2 text-sm text-action-ink disabled:opacity-50">{editing ? "Save changes" : "Add category"}</button>
            {editing && <button type="button" className="text-sm text-muted underline" onClick={() => { setEditing(false); setForm(emptyCategoryForm()); setShown(false); }}>Cancel</button>}
          </div>
        </form>
      ) : (
        <p className="mb-8 text-sm text-muted">Only finance can change categories and rules. Add the finance role at the top to do so.</p>
      )}

      <h3 className="mb-2 text-sm font-semibold">Vendor rules</h3>
      <ul className="mb-3 rounded-card border border-rule bg-surface p-3 text-sm">
        {rules.length === 0 && <li className="text-muted">No rules yet.</li>}
        {rules.map((r) => (
          <li key={r.rule_id} className="flex items-center justify-between border-t border-faint py-1.5 first:border-t-0">
            <span>A vendor containing <code className="rounded bg-faint px-1">{r.pattern}</code> → {nameOf(r.category_id)}</span>
            {canEdit && <button disabled={busy} className="text-xs text-bad hover:underline" onClick={() => send(`/api/vendor-rules/${encodeURIComponent(r.rule_id)}`, { method: "DELETE" }, "Rule removed.")}>Remove</button>}
          </li>
        ))}
      </ul>
      {canEdit && (
        <form className="mb-6 flex flex-wrap items-end gap-3 rounded-card border border-rule bg-surface p-4" onSubmit={(e) => { e.preventDefault(); addRule(); }}>
          <label className="text-xs text-muted">Vendor contains<input className={input} placeholder="uber" value={pattern} onChange={(e) => setPattern(e.target.value)} />{ruleShown && ruleErrors.pattern && <span className="block max-w-xs text-bad">{ruleErrors.pattern}</span>}</label>
          <label className="text-xs text-muted">Category
            <select className={input} value={ruleCategory} onChange={(e) => setRuleCategory(e.target.value)}>
              <option value="">— choose —</option>
              {tree.map((r) => <option key={r.category.category_id} value={r.category.category_id}>{r.category.name}</option>)}
            </select>{ruleShown && ruleErrors.category_id && <span className="text-bad">{ruleErrors.category_id}</span>}
          </label>
          <button disabled={busy} className="rounded bg-action px-3.5 py-2 text-sm text-action-ink disabled:opacity-50">Add rule</button>
        </form>
      )}

      <h3 className="mb-2 text-sm font-semibold">Try a vendor</h3>
      <form className="flex flex-wrap items-center gap-3 rounded-card border border-rule bg-surface p-4" onSubmit={(e) => { e.preventDefault(); tryVendor(); }}>
        <input className={`${input} max-w-xs`} placeholder="e.g. DELTA AIR LINES" value={vendor} onChange={(e) => setVendor(e.target.value)} aria-label="vendor to try" />
        <button className="rounded border border-rule bg-surface px-3.5 py-2 text-sm">Suggest</button>
        {tried && (
          <span className="text-sm" data-testid="suggestion">
            {tried.suggestion ? <>→ <b>{nameOf(tried.suggestion.category_id)}</b> <span className="text-muted">({tried.suggestion.confidence}: {tried.suggestion.reason})</span></> : <span className="text-muted">No suggestion for “{tried.vendor}”.</span>}
          </span>
        )}
      </form>
    </section>
  );
}
