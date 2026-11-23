// Shared class strings, so a button or a field looks the same everywhere and a change is made once.

export const btn = "inline-flex items-center justify-center gap-2 rounded-lg border border-rule bg-surface px-3.5 py-2 text-sm font-medium text-ink transition-colors hover:bg-faint disabled:cursor-not-allowed disabled:opacity-50";
export const btnPrimary = "inline-flex items-center justify-center gap-2 rounded-lg border border-action bg-action px-3.5 py-2 text-sm font-medium text-action-ink transition-opacity hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-50";
export const btnQuiet = "inline-flex items-center justify-center gap-2 rounded-lg px-3 py-2 text-sm font-medium text-muted hover:bg-faint hover:text-ink disabled:opacity-50";
export const btnDanger = "inline-flex items-center justify-center gap-2 rounded-lg border border-rule bg-surface px-3.5 py-2 text-sm font-medium text-bad hover:bg-bad-soft disabled:cursor-not-allowed disabled:opacity-50";

// The base has no colours: a field picks exactly one look (plain, suggested or edited). Two background classes on one
// element are decided by stylesheet order, not by the order they are written, so the looks must never be stacked.
export const inputBase = "w-full min-h-[38px] rounded-lg border px-2.5 py-1.5 text-sm placeholder:text-muted";
export const inputPlain = "border-rule bg-surface text-ink";
export const input = `${inputBase} ${inputPlain}`;
/** Text-style controls ("Remove", "Edit"): a hit area of at least 36px, not just the width of the word. */
export const btnLink = "inline-flex min-h-[36px] items-center rounded px-2 text-sm font-medium text-action hover:underline disabled:opacity-50";
export const btnLinkDanger = "inline-flex min-h-[36px] items-center rounded px-2 text-sm font-medium text-bad hover:underline disabled:opacity-50";
/** The three looks of a form field: nothing suggested, suggested by the machine (highlighter), edited by the person. */
export const fieldLook = {
  plain: inputPlain,
  suggested: "border-transparent bg-mark text-mark-ink",
  edited: "border-action bg-surface text-ink shadow-[inset_3px_0_0_var(--action)]",
} as const;
export const inputAuto = "min-h-[38px] w-auto rounded-lg border border-rule bg-surface px-2.5 py-1.5 text-sm text-ink";
export const card = "rounded-card border border-rule bg-surface";
export const label = "text-xs text-muted";
export const mono = "font-mono text-[0.92em]";
export const th = "px-3.5 py-2.5 text-left font-mono text-[0.68rem] font-medium uppercase tracking-[0.08em] text-muted";
export const notice = { error: "rounded-lg bg-bad-soft p-3 text-sm text-bad", ok: "rounded-lg bg-ok-soft p-3 text-sm text-ok", warn: "rounded-lg bg-warn-soft p-3 text-sm text-warn", info: "rounded-lg bg-faint p-3 text-sm text-muted" };
