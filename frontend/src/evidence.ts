// Where on the receipt each suggested field came from. Every OCR engine returns its lines with a box (pixels of the
// image it read); each extracted candidate points at a line. Joining the two lets the page highlight, on the receipt
// itself, the line a field was read from, which is the evidence a person needs to trust or correct it.
// This only reads what the daemon already computed; it decides nothing.

export type EvidenceField = "vendor" | "date" | "amount";
export type Box = [number, number, number, number]; // x0, y0, x1, y1 in image pixels

export interface ScanLine {
  text: string;
  box: Box | null;
}
export interface ScanCandidate {
  value: string;
  line: number; // index among the engine's non-empty lines
}
export interface EvidenceScan {
  image?: { width: number; height: number };
  engines?: Record<string, { lines: ScanLine[] }>;
  extractions?: Record<string, Partial<Record<string, ScanCandidate[]>>>;
  suggestion?: Record<string, { value: string | null; agreed_by?: string[] } | undefined>;
}

export interface Evidence {
  field: EvidenceField;
  label: string;
  engine: string;
  text: string; // the receipt line as the engine read it
  /** Where to draw it over the receipt, in percent of the image so it works at any size. */
  rect: { left: number; top: number; width: number; height: number };
}

const SOURCE: Record<EvidenceField, string> = { vendor: "vendor", date: "date", amount: "total" };
const LABEL: Record<EvidenceField, string> = { vendor: "Vendor", date: "Date", amount: "Amount" };

const pct = (n: number) => Math.round(Math.min(100, Math.max(0, n)) * 100) / 100;

/**
 * One piece of evidence per field the scan suggested, from the first engine that agreed with the suggestion and
 * has a drawable box. Empty when the scan predates image sizes (older cached scans) so nothing is drawn wrongly.
 */
export function evidenceFor(scan: EvidenceScan | null | undefined): Evidence[] {
  const size = scan?.image;
  if (!scan || !size || size.width <= 0 || size.height <= 0) return [];
  const out: Evidence[] = [];
  for (const field of Object.keys(SOURCE) as EvidenceField[]) {
    const decision = scan.suggestion?.[SOURCE[field]];
    if (!decision || decision.value === null || decision.value === undefined) continue;
    const engines = decision.agreed_by?.length ? decision.agreed_by : Object.keys(scan.engines ?? {});
    for (const engine of engines) {
      const candidate = scan.extractions?.[engine]?.[SOURCE[field]]?.find((c) => c.value === decision.value);
      const line = candidate && scan.engines?.[engine]?.lines.filter((l) => l.text.trim() !== "")[candidate.line];
      if (!line?.box) continue;
      // Clamp the corners to the image first (a box can spill over an edge), then convert; clamping left and width
      // separately would let left + width run past 100%. A box wholly outside the image cannot be drawn.
      const cx = (n: number) => Math.min(size.width, Math.max(0, n));
      const cy = (n: number) => Math.min(size.height, Math.max(0, n));
      const [x0, x1, y0, y1] = [cx(line.box[0]), cx(line.box[2]), cy(line.box[1]), cy(line.box[3])];
      if (x1 <= x0 || y1 <= y0) continue;
      out.push({
        field, label: LABEL[field], engine, text: line.text,
        rect: { left: pct((x0 / size.width) * 100), top: pct((y0 / size.height) * 100), width: pct(((x1 - x0) / size.width) * 100), height: pct(((y1 - y0) / size.height) * 100) },
      });
      break;
    }
  }
  return out;
}
