import type { Evidence, EvidenceField } from "../evidence";

interface Props {
  src: string;
  evidence: Evidence[];
  /** The field being looked at in the form: its line on the receipt gets an outline and a label. */
  active: EvidenceField | null;
}

// The receipt photo is light in both themes, so the highlighter is a fixed yellow that multiplies into the paper (the
// printed text stays readable, like a real highlighter) and not the theme's own tint.
const HIGHLIGHT = "#ffe97c";

/** The receipt with the line each suggested field was read from highlighted on it. */
export function ReceiptEvidence({ src, evidence, active }: Props) {
  return (
    <div>
      <div className="relative">
        <img src={src} alt="The uploaded receipt" className="block w-full rounded-lg" />
        {evidence.map((e) => {
          const on = active === e.field;
          return (
            <div key={e.field} aria-hidden="true" className="pointer-events-none absolute" style={{ left: `${e.rect.left}%`, top: `${e.rect.top}%`, width: `${e.rect.width}%`, height: `${e.rect.height}%` }}>
              <div className="absolute inset-0 rounded-sm" style={{ background: HIGHLIGHT, mixBlendMode: "multiply", outline: on ? "2px solid var(--action)" : "none", outlineOffset: 1 }} />
              {on && (
                // To the right of the line, in the blank margin, so the label never covers receipt text. Only a line that
                // reaches the right edge has no room there, and takes the label above (or below, at the very top).
                <span
                  className={`absolute whitespace-nowrap rounded bg-action px-1.5 py-0.5 text-[10px] font-medium text-action-ink ${
                    e.rect.left + e.rect.width > 72 ? `left-0 ${e.rect.top < 7 ? "top-full mt-1" : "bottom-full mb-1"}` : "left-full top-1/2 ml-1.5 -translate-y-1/2"
                  }`}
                >
                  {e.label}
                </span>
              )}
            </div>
          );
        })}
      </div>
      {evidence.length > 0 && (
        <div className="mt-3">
          <p className="text-xs text-muted">Highlighted lines are where each suggestion was read from.</p>
          <ul className="mt-1.5 space-y-1 text-sm">
            {evidence.map((e) => (
              <li key={e.field} className="flex gap-2">
                <span className="w-14 flex-none text-muted">{e.label}</span>
                <span className="min-w-0 break-words font-mono text-[0.85em]">{e.text}</span>
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}
