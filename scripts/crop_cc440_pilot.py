"""Genera recortes de las fórmulas del piloto cc440."""

from __future__ import annotations

import json
from pathlib import Path

import pymupdf

ROOT = Path(__file__).resolve().parent.parent
PILOT = ROOT / "cc440_math_pilot"
PDF = ROOT / "ccpdfs" / "cc440.pdf"
MARGIN = 6


def main() -> int:
    formulas = json.loads((PILOT / "formulas.json").read_text(encoding="utf-8"))["formulas"]
    out_dir = PILOT / "crops"
    out_dir.mkdir(parents=True, exist_ok=True)
    doc = pymupdf.open(PDF)
    try:
        for formula in formulas:
            if formula["kind"] != "display":
                continue
            page = doc[formula["page"] - 1]
            x0, y0, x1, y1 = formula["bbox"]
            clip = pymupdf.Rect(
                max(0, x0 - MARGIN),
                max(0, y0 - MARGIN),
                min(page.rect.width, x1 + MARGIN),
                min(page.rect.height, y1 + MARGIN),
            )
            pix = page.get_pixmap(clip=clip, dpi=300, colorspace=pymupdf.csGRAY)
            path = out_dir / f"{formula['id']}.png"
            pix.save(path)
            print(path.name, pix.width, pix.height)
    finally:
        doc.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
