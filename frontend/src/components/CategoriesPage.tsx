import { useCallback, useEffect, useState } from "react";
import { api } from "../api";
import {
  type Category, type CategoryForm, type Suggestion, type VendorRule, buildTree, categoryPayload, emptyCategoryForm,
  validateCategory, validateRule,
} from "../categories";
import { formatMoney } from "../format";
import type { Identity } from "../identity";

const input = "w-full rounded border border-slate-300 px-2 py-1.5 text-sm";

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
      <p className="mb-4 text-sm text-slate-500">
        Once any category exists, expenses must use one of them. A category's limit raises a flag on larger expenses. Rules and past use only suggest a category; the person always chooses.
      </p>
      {error && <p className="mb-4 rounded bg-red-50 p-3 text-sm text-red-800">{error}</p>}
      {notice && <p className="mb-4 rounded bg-emerald-50 p-3 text-sm text-emerald-900">{notice}</p>}
      {categories === null && !error && <p className="text-sm text-slate-500">Loading…</p>}

      {categories && (
        <table className="mb-6 w-full overflow-hidden rounded-lg bg-white text-left text-sm shadow-sm">
          <thead className="bg-slate-100 text-xs uppercase text-slate-500">
            <tr><th className="px-3 py-2">Category</th><th className="px-3 py-2">GL account</th><th className="px-3 py-2 text-right">Limit per expense</th><th className="px-3 py-2" /></tr>
          </thead>
          <tbody>
            {tree.length === 0 && <tr><td colSpan={4} className="px-3 py-4 text-slate-500">No categories yet.</td></tr>}
            {tree.map(({ category: c, depth }) => (
              <tr key={c.category_id} className="border-t border-slate-100">
                <td className="px-3 py-2" style={{ paddingLeft: `${0.75 + depth * 1.5}rem` }}>{depth > 0 && "↳ "}{c.name} <span className="text-xs text-slate-400">{c.category_id}</span></td>
                <td className="px-3 py-2">{c.gl_account_code ?? <span className="text-slate-400">—</span>}</td>
                <td className="px-3 py-2 text-right tabular-nums">{c.limit_amount ? formatMoney(c.limit_amount, currency) : <span className="text-slate-400">—</span>}</td>
                <td className="px-3 py-2 text-right text-xs">
                  {canEdit && (<>
                    <button className="mr-3 text-blue-700 hover:underline" onClick={() => edit(c)}>Edit</button>
                    <button disabled={busy} className="text-red-700 hover:underline" onClick={() => send(`/api/categories/${encodeURIComponent(c.category_id)}`, { method: "DELETE" }, `Removed ${c.name}.`)}>Remove</button>
                  </>)}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}

      {canEdit ? (
        <form className="mb-8 rounded-lg bg-white p-4 shadow-sm" onSubmit={(e) => { e.preventDefault(); save(); }}>
          <h3 className="mb-3 text-sm font-semibold">{editing ? `Edit ${form.category_id}` : "Add a category"}</h3>
          <div className="grid gap-3 md:grid-cols-5">
            <label className="text-xs text-slate-600">Id<input className={input} disabled={editing} placeholder="travel" value={form.category_id} onChange={(e) => set("category_id", e.target.value)} />{shown && errors.category_id && <span className="text-red-700">{errors.category_id}</span>}</label>
            <label className="text-xs text-slate-600">Name<input className={input} value={form.name} onChange={(e) => set("name", e.target.value)} />{shown && errors.name && <span className="text-red-700">{errors.name}</span>}</label>
            <label className="text-xs text-slate-600">Parent
              <select className={input} value={form.parent_id} onChange={(e) => set("parent_id", e.target.value)}>
                <option value="">— none —</option>
                {tree.filter((r) => r.category.category_id !== form.category_id).map((r) => <option key={r.category.category_id} value={r.category.category_id}>{"  ".repeat(r.depth)}{r.category.name}</option>)}
              </select>{shown && errors.parent_id && <span className="text-red-700">{errors.parent_id}</span>}
            </label>
            <label className="text-xs text-slate-600">GL account<input className={input} placeholder="6200" value={form.gl_account_code} onChange={(e) => set("gl_account_code", e.target.value)} /></label>
            <label className="text-xs text-slate-600">Limit ({currency})<input className={`${input} tabular-nums`} inputMode="decimal" placeholder="none" value={form.limit_amount} onChange={(e) => set("limit_amount", e.target.value)} />{shown && errors.limit_amount && <span className="text-red-700">{errors.limit_amount}</span>}</label>
          </div>
          <div className="mt-3 flex gap-3">
            <button disabled={busy} className="rounded bg-blue-700 px-3 py-1.5 text-sm text-white disabled:opacity-50">{editing ? "Save changes" : "Add category"}</button>
            {editing && <button type="button" className="text-sm text-slate-600 underline" onClick={() => { setEditing(false); setForm(emptyCategoryForm()); setShown(false); }}>Cancel</button>}
          </div>
        </form>
      ) : (
        <p className="mb-8 text-sm text-slate-500">Only finance can change categories and rules. Add the finance role at the top to do so.</p>
      )}

      <h3 className="mb-2 text-sm font-semibold">Vendor rules</h3>
      <ul className="mb-3 rounded-lg bg-white p-3 text-sm shadow-sm">
        {rules.length === 0 && <li className="text-slate-500">No rules yet.</li>}
        {rules.map((r) => (
          <li key={r.rule_id} className="flex items-center justify-between border-t border-slate-100 py-1.5 first:border-t-0">
            <span>A vendor containing <code className="rounded bg-slate-100 px-1">{r.pattern}</code> → {nameOf(r.category_id)}</span>
            {canEdit && <button disabled={busy} className="text-xs text-red-700 hover:underline" onClick={() => send(`/api/vendor-rules/${encodeURIComponent(r.rule_id)}`, { method: "DELETE" }, "Rule removed.")}>Remove</button>}
          </li>
        ))}
      </ul>
      {canEdit && (
        <form className="mb-6 flex flex-wrap items-end gap-3 rounded-lg bg-white p-4 shadow-sm" onSubmit={(e) => { e.preventDefault(); addRule(); }}>
          <label className="text-xs text-slate-600">Vendor contains<input className={input} placeholder="uber" value={pattern} onChange={(e) => setPattern(e.target.value)} />{ruleShown && ruleErrors.pattern && <span className="block max-w-xs text-red-700">{ruleErrors.pattern}</span>}</label>
          <label className="text-xs text-slate-600">Category
            <select className={input} value={ruleCategory} onChange={(e) => setRuleCategory(e.target.value)}>
              <option value="">— choose —</option>
              {tree.map((r) => <option key={r.category.category_id} value={r.category.category_id}>{r.category.name}</option>)}
            </select>{ruleShown && ruleErrors.category_id && <span className="text-red-700">{ruleErrors.category_id}</span>}
          </label>
          <button disabled={busy} className="rounded bg-blue-700 px-3 py-1.5 text-sm text-white disabled:opacity-50">Add rule</button>
        </form>
      )}

      <h3 className="mb-2 text-sm font-semibold">Try a vendor</h3>
      <form className="flex flex-wrap items-center gap-3 rounded-lg bg-white p-4 shadow-sm" onSubmit={(e) => { e.preventDefault(); tryVendor(); }}>
        <input className={`${input} max-w-xs`} placeholder="e.g. DELTA AIR LINES" value={vendor} onChange={(e) => setVendor(e.target.value)} aria-label="vendor to try" />
        <button className="rounded border border-slate-300 bg-white px-3 py-1.5 text-sm">Suggest</button>
        {tried && (
          <span className="text-sm" data-testid="suggestion">
            {tried.suggestion ? <>→ <b>{nameOf(tried.suggestion.category_id)}</b> <span className="text-slate-500">({tried.suggestion.confidence}: {tried.suggestion.reason})</span></> : <span className="text-slate-500">No suggestion for “{tried.vendor}”.</span>}
          </span>
        )}
      </form>
    </section>
  );
}
