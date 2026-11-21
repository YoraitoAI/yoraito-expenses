"""Plain data types shared by the OCR pipeline."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Line:
    text: str
    conf: float | None = None  # 0-100 where the engine reports one
    box: tuple[int, int, int, int] | None = None  # x0, y0, x1, y1


@dataclass
class EngineResult:
    engine: str
    lines: list[Line] = field(default_factory=list)
    seconds: float = 0.0
    error: str | None = None

    @property
    def text(self) -> str:
        return "\n".join(line.text for line in self.lines)

    def to_dict(self) -> dict:
        return {"engine": self.engine, "seconds": round(self.seconds, 3), "error": self.error,
                "lines": [{"text": l.text, "conf": l.conf, "box": l.box} for l in self.lines]}

    @classmethod
    def from_dict(cls, data: dict) -> "EngineResult":
        return cls(data["engine"], [Line(l["text"], l.get("conf"), tuple(l["box"]) if l.get("box") else None)
                                    for l in data["lines"]], data.get("seconds", 0.0), data.get("error"))


def merge_rows(items: list[Line], tolerance: float = 0.6) -> list[Line]:
    """Join detections that sit on the same visual row (label on the left, price on the right) into one line.

    Detectors such as RapidOCR return separate boxes for ``TOTAL`` and ``45,000``; the field extractor wants
    them together. Two boxes share a row when their vertical centres are closer than ``tolerance`` times the
    smaller box height.
    """
    boxed = [i for i in items if i.box]
    if len(boxed) != len(items):
        return items
    rows: list[list[Line]] = []
    for item in sorted(boxed, key=lambda i: (i.box[1] + i.box[3]) / 2):
        cy, h = (item.box[1] + item.box[3]) / 2, max(1, item.box[3] - item.box[1])
        for row in rows:
            ref = row[0]
            rcy, rh = (ref.box[1] + ref.box[3]) / 2, max(1, ref.box[3] - ref.box[1])
            if abs(cy - rcy) < tolerance * min(h, rh):
                row.append(item)
                break
        else:
            rows.append([item])
    merged = []
    for row in rows:
        row.sort(key=lambda i: i.box[0])
        confs = [i.conf for i in row if i.conf is not None]
        merged.append(Line(" ".join(i.text for i in row), sum(confs) / len(confs) if confs else None,
                           (min(i.box[0] for i in row), min(i.box[1] for i in row),
                            max(i.box[2] for i in row), max(i.box[3] for i in row))))
    return merged
