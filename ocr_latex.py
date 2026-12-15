"""Adaptador OCR de recortes de fórmulas → LaTeX revisable.

Motores soportados:
* ``mathpix``: API HTTP de Mathpix (requiere ``MATHPIX_APP_ID`` y
  ``MATHPIX_APP_KEY``).
* ``pix2tex``: modelo local LaTeX-OCR (requiere el paquete opcional ``pix2tex``).
* ``auto``: usa Mathpix si hay credenciales; si no, intenta pix2tex.

El OCR solo propone LaTeX y deja la fórmula en estado ``needs_review``.
Ninguna fórmula pasa a ``approved`` desde este módulo.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import urllib.error
import urllib.request
from pathlib import Path


def _mathpix_recognize(image_path: Path) -> dict:
    app_id = os.environ.get("MATHPIX_APP_ID", "").strip()
    app_key = os.environ.get("MATHPIX_APP_KEY", "").strip()
    if not app_id or not app_key:
        raise RuntimeError(
            "Mathpix no está configurado: define MATHPIX_APP_ID y MATHPIX_APP_KEY."
        )
    encoded = base64.b64encode(image_path.read_bytes()).decode("ascii")
    payload = {
        "src": "data:image/png;base64," + encoded,
        "formats": ["latex_styled"],
        "data_options": {"include_latex": True},
    }
    request = urllib.request.Request(
        "https://api.mathpix.com/v3/text",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "app_id": app_id,
            "app_key": app_key,
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            data = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")[:300]
        raise RuntimeError("Mathpix respondió HTTP %s: %s" % (exc.code, body)) from exc
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError("No se pudo consultar Mathpix: %s" % exc) from exc
    latex = (
        data.get("latex_styled")
        or data.get("latex")
        or (data.get("text") or "").strip()
    )
    if not latex:
        raise RuntimeError("Mathpix no devolvió LaTeX para %s." % image_path.name)
    confidence = data.get("confidence")
    try:
        confidence = float(confidence) if confidence is not None else None
    except (TypeError, ValueError):
        confidence = None
    return {
        "latex": latex.strip(),
        "confidence": confidence,
        "engine": "mathpix",
        "raw": data,
    }


_PIX2TEX_MODEL = None


def _pix2tex_recognize(image_path: Path) -> dict:
    global _PIX2TEX_MODEL
    try:
        from pix2tex.cli import LatexOCR  # type: ignore
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(
            "pix2tex no está instalado; instala requirements-ocr.txt o usa motor mathpix/manual."
        ) from exc
    try:
        from PIL import Image
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError("Falta Pillow para pix2tex.") from exc
    if _PIX2TEX_MODEL is None:
        _PIX2TEX_MODEL = LatexOCR()
    try:
        latex = _PIX2TEX_MODEL(Image.open(image_path).convert("RGB"))
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError("pix2tex falló con %s: %s" % (image_path.name, exc)) from exc
    if not str(latex or "").strip():
        raise RuntimeError("pix2tex no devolvió LaTeX para %s." % image_path.name)
    return {
        "latex": str(latex).strip(),
        "confidence": None,
        "engine": "pix2tex",
        "raw": {},
    }


def recognize_image(image_path: Path | str, engine: str = "auto") -> dict:
    """Reconoce una imagen PNG/JPEG y devuelve ``{latex, confidence, engine}``."""
    path = Path(image_path)
    if not path.is_file():
        raise FileNotFoundError("No existe el recorte: %s" % path)
    name = (engine or "auto").strip().lower()
    if name == "mathpix":
        return _mathpix_recognize(path)
    if name == "pix2tex":
        return _pix2tex_recognize(path)
    if name == "auto":
        if os.environ.get("MATHPIX_APP_ID") and os.environ.get("MATHPIX_APP_KEY"):
            return _mathpix_recognize(path)
        return _pix2tex_recognize(path)
    if name in ("manual", "none"):
        raise RuntimeError("Motor manual: escribe el LaTeX en formulas.json.")
    raise ValueError("Motor OCR no soportado: %s" % engine)


def ocr_inventory(
    inventory: dict,
    crops_dir: Path | str,
    *,
    engine: str = "auto",
    limit: int | None = None,
    only_ids: set[str] | None = None,
    update_status: str = "needs_review",
    recognize=None,
) -> dict:
    """Pasa OCR a las fórmulas del inventario que tengan recorte.

    Devuelve el inventario actualizado y un informe. Solo toca fórmulas en
    estado ``pending`` u ``ocr``; nunca modifica ``approved`` ni ``rejected``.
    """
    crops_dir = Path(crops_dir)
    recognize = recognize or recognize_image
    formulas = inventory.get("formulas") or []
    done = 0
    processed_ids: list[str] = []
    errors: list[dict] = []
    skipped = 0
    for formula in formulas:
        if not isinstance(formula, dict):
            continue
        status = str(formula.get("status") or "pending")
        if status not in ("pending", "ocr"):
            continue
        if formula.get("kind") in ("code", "false_positive"):
            continue
        fid = str(formula.get("id") or "")
        if only_ids is not None and fid not in only_ids:
            continue
        if limit is not None and done >= limit:
            break
        crop = Path(str(formula.get("crop") or ""))
        if not crop.is_file():
            crop = crops_dir / ("%s.png" % fid)
        if not crop.is_file():
            skipped += 1
            continue
        try:
            result = recognize(crop, engine)
        except Exception as exc:  # noqa: BLE001
            errors.append({"id": fid, "error": str(exc)})
            formula["ocr_error"] = str(exc)
            continue
        latex = str(result.get("latex") or "").strip()
        if not latex:
            errors.append({"id": fid, "error": "OCR sin LaTeX"})
            continue
        formula["latex"] = latex
        formula["ocr_confidence"] = result.get("confidence")
        formula["ocr_engine"] = result.get("engine") or engine
        formula["source"] = "ocr"
        formula["status"] = update_status
        formula["crop"] = str(crop)
        formula.pop("ocr_error", None)
        done += 1
        processed_ids.append(fid)
        if limit is not None and done >= limit:
            break

    return {
        "inventory": inventory,
        "report": {
            "engine": engine,
            "processed": done,
            "processed_ids": processed_ids,
            "errors": errors,
            "skipped_without_crop": skipped,
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inventory", type=Path)
    parser.add_argument("--crops-dir", type=Path, default=None)
    parser.add_argument("--engine", default="auto", choices=["auto", "mathpix", "pix2tex"])
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args()
    payload = json.loads(args.inventory.read_text(encoding="utf-8"))
    crops_dir = args.crops_dir or args.inventory.parent / "crops"
    updated = ocr_inventory(
        payload, crops_dir, engine=args.engine, limit=args.limit
    )
    out = args.out or args.inventory
    out.write_text(
        json.dumps(updated["inventory"], ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    report = updated["report"]
    print(
        "OCR: %d procesadas, %d errores, %d sin recorte (%s)"
        % (
            report["processed"],
            len(report["errors"]),
            report["skipped_without_crop"],
            out,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
