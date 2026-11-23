import type { Status } from "../types";

const STYLES: Record<Status, string> = {
  draft: "bg-slate-100 text-slate-700",
  submitted: "bg-amber-100 text-amber-800",
  approved: "bg-emerald-100 text-emerald-800",
  rejected: "bg-red-100 text-red-800",
  scheduled: "bg-sky-100 text-sky-800",
  paid: "bg-emerald-200 text-emerald-900",
  void: "bg-slate-200 text-slate-500 line-through",
};

export function StatusBadge({ status }: { status: Status }) {
  return <span className={`rounded-full px-2.5 py-0.5 text-xs font-medium ${STYLES[status]}`}>{status}</span>;
}
