"""Recorta fórmulas del PDF para revisión y OCR.

Lee un inventario ``formulas.json`` (o ``candidates.json``) con ``page`` y
``bbox`` y guarda un PNG por fórmula en ``crops/<id>.png`` a 300–400 DPI.
No modifica el PDF ni el inventario; devuelve un informe con los recortes
generados y los omitidos.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

DEFAULT_MARGIN = 6.0
DEFAULT_DPI = 300


def _items(payload: dict) -> list[dict]:
    if isinstance(payload.get("formulas"), list):
        return [item for item in payload["formulas"] if isinstance(item, dict)]
    if isinstance(payload.get("candidates"), list):
        return [item for item in payload["candidates"] if isinstance(item, dict)]
    return []


def _item_id(item: dict, index: int) -> str:
    return str(item.get("id") or item.get("candidate_id") or "formula-%04d" % index)


def _bbox(item: dict) -> list[float] | None:
    value = item.get("bbox")
    if isinstance(value, (list, tuple)) and len(value) >= 4:
        try:
            return [float(value[i]) for i in range(4)]
        except (TypeError, ValueError):
            return None
    return None


def crop_formulas(
    pdf_path: Path | str,
    source: dict | str | Path,
    out_dir: Path | str,
    *,
    margin: float = DEFAULT_MARGIN,
    dpi: int = DEFAULT_DPI,
    only_display: bool = False,
    include_rejected: bool = False,
    grayscale: bool = True,
    overwrite: bool = True,
) -> dict:
    """Genera recortes PNG por fórmula y devuelve un informe serializable."""
    import pymupdf

    pdf_path = Path(pdf_path)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    if isinstance(source, dict):
        payload = source
    else:
        payload = json.loads(Path(source).read_text(encoding="utf-8"))
    items = _items(payload)

    generated: list[dict] = []
    skipped: list[dict] = []
    doc = pymupdf.open(pdf_path)
    try:
        for index, item in enumerate(items, start=1):
            fid = _item_id(item, index)
            kind = str(item.get("kind") or "inline")
            status = str(item.get("status") or "pending")
            if kind in ("code", "false_positive"):
                skipped.append({"id": fid, "reason": "kind=%s" % kind})
                continue
            if status == "rejected" and not include_rejected:
                skipped.append({"id": fid, "reason": "rejected"})
                continue
            if only_display and kind != "display":
                continue
            bbox = _bbox(item)
            if not bbox:
                skipped.append({"id": fid, "reason": "sin bbox"})
                continue
            page_number = int(item.get("page") or 0)
            if page_number < 1 or page_number > doc.page_count:
                skipped.append({"id": fid, "reason": "página fuera de rango"})
                continue
            path = out_dir / ("%s.png" % fid)
            if path.exists() and not overwrite:
                skipped.append({"id": fid, "reason": "ya existe"})
                continue
            page = doc[page_number - 1]
            rect = pymupdf.Rect(
                max(0.0, bbox[0] - margin),
                max(0.0, bbox[1] - margin),
                min(page.rect.width, bbox[2] + margin),
                min(page.rect.height, bbox[3] + margin),
            )
            if rect.is_empty or rect.width < 1 or rect.height < 1:
                skipped.append({"id": fid, "reason": "bbox vacío"})
                continue
            pix = page.get_pixmap(
                clip=rect,
                dpi=dpi,
                colorspace=pymupdf.csGRAY if grayscale else pymupdf.csRGB,
            )
            pix.save(path)
            generated.append(
                {
                    "id": fid,
                    "page": page_number,
                    "bbox": bbox,
                    "crop": str(path),
                    "width": pix.width,
                    "height": pix.height,
                }
            )
    finally:
        doc.close()
    return {
        "pdf": str(pdf_path),
        "out_dir": str(out_dir),
        "total": len(items),
        "generated": len(generated),
        "skipped": len(skipped),
        "crops": generated,
        "skipped_items": skipped,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pdf", type=Path)
    parser.add_argument("--inventory", type=Path, required=True)
    parser.add_argument("--out-dir", type=Path, default=None)
    parser.add_argument("--margin", type=float, default=DEFAULT_MARGIN)
    parser.add_argument("--dpi", type=int, default=DEFAULT_DPI)
    parser.add_argument("--only-display", action="store_true")
    parser.add_argument("--include-rejected", action="store_true")
    args = parser.parse_args()
    out_dir = args.out_dir or args.inventory.parent / "crops"
    report = crop_formulas(
        args.pdf,
        args.inventory,
        out_dir,
        margin=args.margin,
        dpi=args.dpi,
        only_display=args.only_display,
        include_rejected=args.include_rejected,
    )
    print(
        "Recortes: %d generados, %d omitidos (%s)"
        % (report["generated"], report["skipped"], out_dir)
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
