import QRCode from "qrcode";
import { useMemo } from "react";

/** Square grid of dark modules for ``text``, or null if it cannot be encoded. Built here, in the browser: the text (a
 *  two-factor secret) is never sent to anyone to be drawn. */
export function qrModules(text: string): boolean[][] | null {
  try {
    const { modules } = QRCode.create(text, { errorCorrectionLevel: "M" });
    const rows: boolean[][] = [];
    for (let y = 0; y < modules.size; y++) {
      const row: boolean[] = [];
      for (let x = 0; x < modules.size; x++) row.push(!!modules.get(y, x));
      rows.push(row);
    }
    return rows;
  } catch {
    return null;
  }
}

/** One path covering every dark module, with the 4-module quiet zone scanners need. */
export function qrPath(rows: boolean[][]): { d: string; size: number } {
  const quiet = 4;
  let d = "";
  rows.forEach((row, y) => row.forEach((dark, x) => { if (dark) d += `M${x + quiet} ${y + quiet}h1v1h-1z`; }));
  return { d, size: rows.length + quiet * 2 };
}

/** A scannable QR code. Always dark on white, even in dark mode: scanners need that contrast. */
export function QrCode({ text, label }: { text: string; label: string }) {
  const drawn = useMemo(() => { const rows = qrModules(text); return rows ? qrPath(rows) : null; }, [text]);
  if (!drawn) return null;
  return (
    <svg role="img" aria-label={label} viewBox={`0 0 ${drawn.size} ${drawn.size}`} shapeRendering="crispEdges"
         className="h-44 w-44 max-w-full rounded border border-rule">
      <rect width={drawn.size} height={drawn.size} fill="#ffffff" />
      <path d={drawn.d} fill="#000000" />
    </svg>
  );
}
