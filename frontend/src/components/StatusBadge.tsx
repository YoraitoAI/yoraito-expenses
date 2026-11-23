import type { Status } from "../types";
import { Icon } from "../ui/Icon";
import { STATUS_LOOK, TONE_CLASS } from "../ui/status";

export function StatusBadge({ status }: { status: Status }) {
  const look = STATUS_LOOK[status];
  return (
    <span className={`inline-flex items-center gap-1.5 whitespace-nowrap rounded-full py-0.5 pl-2 pr-2.5 text-xs font-medium ${TONE_CLASS[look.tone]}`}>
      <Icon name={look.icon} />
      {status}
    </span>
  );
}

/** "▲ 2": how many policy flags an expense has, in words for screen readers. */
export function FlagCount({ count }: { count: number }) {
  if (count === 0) return null;
  return (
    // "relative" anchors the screen-reader-only text here; inside a scrolling table it would otherwise sit far off to the
    // side and widen the whole page on a phone.
    <span className="relative inline-flex items-center gap-1 text-xs font-medium text-warn" title={`${count} policy flag${count > 1 ? "s" : ""}`}>
      <Icon name="warn" />
      {count}
      <span className="sr-only"> policy flag{count > 1 ? "s" : ""}</span>
    </span>
  );
}
