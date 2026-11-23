import { barPercent } from "../insights";

const FILL = { ok: "bg-ok", warn: "bg-warn", over: "bg-bad" } as const;

interface Props {
  /** Percent used, as the daemon's decimal string ("85.08"). Used for drawing only; the figure shown to people is the string. */
  pct: string;
  state: keyof typeof FILL;
  /** Where the rules bite: a flag is added from ``warnAt`` percent, finance approval is required from ``blockAt``. */
  warnAt?: number;
  blockAt?: number;
  label: string;
}

/** A budget meter that marks the two policy lines, so it shows where the rules apply and not only how full it is. */
export function Meter({ pct, state, warnAt = 80, blockAt = 100, label }: Props) {
  const clamp = (n: number) => Math.min(100, Math.max(0, n));
  return (
    <div
      className="relative h-2 rounded-full bg-faint"
      role="progressbar"
      aria-label={label}
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={barPercent(pct)}
      aria-valuetext={`${pct}% used`}
    >
      <div className={`absolute inset-y-0 left-0 rounded-full ${FILL[state]}`} style={{ width: `${barPercent(pct)}%` }} />
      {[warnAt, blockAt].map((at) => (
        <span key={at} className="absolute -bottom-[3px] -top-[3px] w-0.5 bg-ink opacity-40" style={{ left: `calc(${clamp(at)}% - ${at >= 100 ? 2 : 1}px)` }} aria-hidden="true" />
      ))}
    </div>
  );
}
