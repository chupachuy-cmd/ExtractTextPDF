"""Extrae el MathML incrustado en la estructura de un PDF etiquetado.

Los PDFs generados por Word con ecuaciones suelen incluir:

    /S /Formula
    /A << /O /MSFT_Office /MSFT_MathML (<math …>) >>

Este módulo recorre el árbol de estructura, recupera ese MathML, su texto
alternativo y su página, y lo deja saneado para el pipeline HTML/EPUB.
"""

from __future__ import annotations

import html
import json
import re
from pathlib import Path

import pymupdf

from mathml_builder import sanitize_mathml, strip_equation_number

_DISPLAY_RE = re.compile(r'display\s*=\s*"([^"]+)"', re.IGNORECASE)
_EQUATION_RE = re.compile(r"(?:par[ée]ntesis|parentesis)\s+(\d+(?:\.\d+)+)", re.IGNORECASE)


def _xref(value: str) -> int | None:
    match = re.match(r"\s*(\d+)\s+0\s+R", value or "")
    return int(match.group(1)) if match else None


def _page_map(doc: pymupdf.Document) -> dict[int, int]:
    result = {}
    for pno in range(doc.page_count):
        try:
            result[doc.page_xref(pno)] = pno + 1
        except Exception:  # noqa: BLE001
            continue
    return result


def _equation_number(alt: str, mathml: str | None = None) -> str:
    """Número de ecuación solo si aparece al final de la fórmula.

    Word incluye el número como ``(4.2)`` al final del MathML. Un valor como
    ``0.775`` dentro de una fórmula no debe convertirse en número de ecuación.
    """
    if mathml:
        text = html.unescape(re.sub(r"<[^>]+>", "", mathml))
        match = re.search(r"\(\s*(\d+(?:\.\d+)+[a-z]?)\s*\)\s*$", text)
        if match:
            return match.group(1)
    matches = list(_EQUATION_RE.finditer(alt or ""))
    if not matches:
        return ""
    for match in reversed(matches):
        tail = (alt or "")[match.end():].strip(" ,.;")
        if len(tail) <= 40:
            return match.group(1)
    return ""


def extract_math_formulas(doc: pymupdf.Document, *, min_display_length: int = 350) -> list[dict]:
    """Devuelve fórmulas MathML encontradas en la estructura del PDF.

    Cada elemento contiene: ``page`` (1-based), ``order``, ``mathml``,
    ``display``, ``number``, ``alt``, ``is_display`` y ``issues``.
    """
    catalog = doc.pdf_catalog()
    root_key = doc.xref_get_key(catalog, "StructTreeRoot")
    root_xref = _xref(root_key[1]) if root_key[0] == "xref" else None
    if root_xref is None:
        return []

    pages = _page_map(doc)
    formulas: list[dict] = []
    seen: set[int] = set()
    order = 0

    def walk(xref: int, depth: int = 0) -> None:
        nonlocal order
        if xref in seen or depth > 30:
            return
        seen.add(xref)
        struct_type = doc.xref_get_key(xref, "S")
        if struct_type[0] == "name" and struct_type[1] == "/Formula":
            page_key = doc.xref_get_key(xref, "Pg")
            page = pages.get(_xref(page_key[1]) or -1) if page_key[0] == "xref" else None
            attr_key = doc.xref_get_key(xref, "A")
            mathml = None
            if attr_key[0] == "xref":
                attr_xref = _xref(attr_key[1])
                if attr_xref:
                    raw = doc.xref_get_key(attr_xref, "MSFT_MathML")
                    if raw[0] == "string":
                        mathml = raw[1]
            alt_key = doc.xref_get_key(xref, "Alt")
            alt = alt_key[1] if alt_key[0] == "string" else ""
            display_match = _DISPLAY_RE.search(mathml or "")
            display = display_match.group(1) if display_match else "inline"
            number = _equation_number(alt, mathml)
            cleaned, issues = (None, ["Sin MSFT_MathML"])
            if mathml:
                cleaned, issues = sanitize_mathml(mathml, display=display, alttext=None)
                if cleaned and number:
                    cleaned = strip_equation_number(cleaned, number)
            is_display = bool(
                cleaned
                and display == "block"
                and (
                    len(cleaned) >= min_display_length
                    or number
                    or any(tag in cleaned for tag in ("<mfrac", "<msqrt", "<mroot", "<mtable", "&#x222B;"))
                )
            )
            formulas.append(
                {
                    "xref": xref,
                    "page": page,
                    "order": order,
                    "display": display,
                    "number": number,
                    "alt": alt,
                    "mathml": cleaned,
                    "is_display": is_display,
                    "issues": issues,
                }
            )
            order += 1

        key = doc.xref_get_key(xref, "K")
        if key[0] == "xref":
            child = _xref(key[1])
            if child:
                walk(child, depth + 1)
        elif key[0] == "array":
            for token in re.findall(r"(\d+)\s+0\s+R", key[1]):
                walk(int(token), depth + 1)

    walk(root_xref)
    formulas.sort(key=lambda f: (f["page"] or 10**9, f["order"]))
    return formulas


def write_formula_inventory(formulas: list[dict], path: Path | str) -> Path:
    """Guarda un inventario revisable en JSON."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {
        "total": len(formulas),
        "with_mathml": sum(1 for f in formulas if f["mathml"]),
        "display": sum(1 for f in formulas if f["is_display"]),
        "formulas": formulas,
    }
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return path
