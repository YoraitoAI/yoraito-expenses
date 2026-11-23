import type { IconName } from "./status";

const PATHS: Record<IconName, React.ReactNode> = {
  check: <path d="M2 6.3l2.6 2.6L10 3.4" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />,
  dot: <circle cx="6" cy="6" r="3.2" fill="currentColor" />,
  ring: <circle cx="6" cy="6" r="3.2" fill="none" stroke="currentColor" strokeWidth="1.6" />,
  cross: <path d="M3 3l6 6M9 3l-6 6" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" />,
  clock: (
    <>
      <circle cx="6" cy="6" r="4" fill="none" stroke="currentColor" strokeWidth="1.5" />
      <path d="M6 3.8V6l1.5 1" fill="none" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" />
    </>
  ),
  slash: <path d="M2.5 9.5l7-7" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" />,
  warn: (
    <>
      <path d="M6 1.8l4.6 8H1.4z" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinejoin="round" />
      <path d="M6 5v2.4" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
    </>
  ),
};

/** A 12px glyph that inherits the text colour. Decorative: the word next to it carries the meaning. */
export function Icon({ name, className = "h-3 w-3" }: { name: IconName; className?: string }) {
  return (
    <svg viewBox="0 0 12 12" className={`${className} flex-none`} aria-hidden="true">
      {PATHS[name]}
    </svg>
  );
}
