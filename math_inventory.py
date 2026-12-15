"""Inventario revisable de fórmulas MathML por libro.

Convierte la salida de ``math_detect.py`` en un inventario con IDs estables,
clasificación, complejidad y estados editoriales. También fusiona fórmulas ya
aprobadas (por ejemplo el piloto de ``cc440``) preservando su LaTeX/MathML.

Uso:
    python math_inventory.py ccpdfs/cc440.pdf --candidates cc440_math_pilot/candidates.json
    python math_inventory.py ccpdfs/cc440.pdf --candidates ... --formulas cc440_math_pilot/formulas.json
"""

from __future__ import annotations

import argparse
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from lxml import etree

from mathml_builder import MATHML_NS

VALID_STATUSES = {
    "pending",
    "ocr",
    "needs_review",
    "approved",
    "rejected",
}
RESOLVED_STATUSES = {"approved", "rejected"}
VALID_KINDS = {"display", "inline", "table_cell", "code", "false_positive"}

_CODE_RE = re.compile(
    r"\b(library|entity|architecture|begin|end|process|signal|std_logic|"
    r"downto|port\s*\(|component|configuration|generate|if\s+.+\s+then)\b",
    re.IGNORECASE,
)
_URL_RE = re.compile(r"https?://|www\.|\.php\?|\.com/|doi\.org", re.IGNORECASE)
_LIKERT_RE = re.compile(
    r"\b(nunca|casi nunca|algunas veces|regularmente|casi siempre|siempre)\s*=",
    re.IGNORECASE,
)
_PAGE_NUMBER_RE = re.compile(r"^\d{1,4}$")
_COMPLEX_CHARS = set("∫∮∑∏∂∇√≤≥≈≠±")


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _as_payload(value: dict | str | Path | None) -> dict:
    if value is None:
        return {}
    if isinstance(value, dict):
        return value
    path = Path(value)
    if not path.is_file():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {}


def _book_key(pdf_path: Path | str | None, explicit: str | None = None) -> str:
    if explicit:
        return explicit
    if not pdf_path:
        return "libro"
    return Path(pdf_path).stem.lower()


def _norm_text(value: str) -> str:
    return re.sub(r"\s+", " ", value or "").strip().lower()


def _bbox_list(value) -> list[float]:
    if isinstance(value, (list, tuple)) and len(value) >= 4:
        try:
            return [float(value[i]) for i in range(4)]
        except (TypeError, ValueError):
            return []
    return []


def _bbox_iou(a: list[float], b: list[float]) -> float:
    if len(a) < 4 or len(b) < 4:
        return 0.0
    x0 = max(a[0], b[0])
    y0 = max(a[1], b[1])
    x1 = min(a[2], b[2])
    y1 = min(a[3], b[3])
    inter = max(0.0, x1 - x0) * max(0.0, y1 - y0)
    if inter <= 0:
        return 0.0
    area_a = max(0.0, (a[2] - a[0]) * (a[3] - a[1]))
    area_b = max(0.0, (b[2] - b[0]) * (b[3] - b[1]))
    union = area_a + area_b - inter
    return inter / union if union > 0 else 0.0


def _overlap_ratio(inner: list[float], outer: list[float]) -> float:
    if len(inner) < 4 or len(outer) < 4:
        return 0.0
    x0 = max(inner[0], outer[0])
    y0 = max(inner[1], outer[1])
    x1 = min(inner[2], outer[2])
    y1 = min(inner[3], outer[3])
    inter = max(0.0, x1 - x0) * max(0.0, y1 - y0)
    area = max(0.0, (inner[2] - inner[0]) * (inner[3] - inner[1]))
    return inter / area if area > 0 else 0.0


def _classify_candidate(candidate: dict, tables: list[list[float]] | None = None) -> tuple[str, list[str]]:
    kind = str(candidate.get("kind") or "inline")
    text = str(candidate.get("text") or "")
    reasons = list(candidate.get("reasons") or [])
    if _PAGE_NUMBER_RE.match(text.strip()):
        return "false_positive", reasons + ["número de página"]
    if _URL_RE.search(text):
        return "false_positive", reasons + ["URL"]
    if _LIKERT_RE.search(text):
        return "false_positive", reasons + ["escala Likert"]
    if _CODE_RE.search(text):
        return "code", reasons + ["posible código/VHDL"]
    bbox = _bbox_list(candidate.get("bbox"))
    if tables and bbox:
        for table_bbox in tables:
            if _overlap_ratio(bbox, table_bbox) >= 0.6:
                return "table_cell", reasons + ["dentro de tabla"]
    if kind not in VALID_KINDS:
        kind = "inline"
    return kind, reasons


def _complexity(text: str, kind: str) -> str:
    value = (text or "").strip()
    if kind in ("code", "false_positive"):
        return "none"
    if len(value) > 85 or any(ch in _COMPLEX_CHARS for ch in value):
        return "compleja"
    if len(value) > 38 or kind == "table_cell":
        return "media"
    return "simple"


def _table_bboxes_by_page(pdf_path: Path | str | None) -> dict[int, list[list[float]]]:
    """Extrae bboxes de tablas por página (1-based) si el PDF está disponible."""
    if not pdf_path:
        return {}
    path = Path(pdf_path)
    if not path.is_file():
        return {}
    try:
        import pymupdf
    except Exception:  # noqa: BLE001
        return {}
    out: dict[int, list[list[float]]] = {}
    try:
        doc = pymupdf.open(path)
    except Exception:  # noqa: BLE001
        return {}
    try:
        for page_number in range(1, doc.page_count + 1):
            try:
                found = doc[page_number - 1].find_tables().tables
            except Exception:  # noqa: BLE001
                found = []
            if found:
                out[page_number] = [list(map(float, table.bbox)) for table in found]
    finally:
        doc.close()
    return out


def _new_formula_id(book: str, page: int, kind: str, index: int, used: set[str]) -> str:
    prefix = {"display": "f", "inline": "i", "table_cell": "t"}.get(kind, "x")
    base = "%s-p%03d-%s%02d" % (book, page, prefix, index)
    candidate = base
    suffix = 2
    while candidate in used:
        candidate = "%s-%d" % (base, suffix)
        suffix += 1
    used.add(candidate)
    return candidate


def _existing_formulas(formulas_data: dict | None) -> list[dict]:
    if not formulas_data:
        return []
    if isinstance(formulas_data, dict):
        items = formulas_data.get("formulas")
        if isinstance(items, list):
            return [item for item in items if isinstance(item, dict)]
    if isinstance(formulas_data, list):
        return [item for item in formulas_data if isinstance(item, dict)]
    return []


def build_inventory(
    candidates_data: dict | str | Path | None,
    *,
    formulas_data: dict | str | Path | None = None,
    pdf_path: Path | str | None = None,
    book: str | None = None,
    detect_tables: bool = False,
) -> dict:
    """Construye el inventario del libro fusionando candidatos y fórmulas aprobadas."""
    candidates_payload = _as_payload(candidates_data)
    formulas_payload = _as_payload(formulas_data)
    candidates = candidates_payload.get("candidates") or []
    if not isinstance(candidates, list):
        candidates = []
    existing = _existing_formulas(formulas_payload)
    book_key = (formulas_payload.get("book") or candidates_payload.get("book") or book or "libro")
    if isinstance(book_key, str) and book_key.lower().endswith(".pdf"):
        book_key = Path(book_key).stem.lower()
    book_key = str(book_key).strip().lower() or "libro"

    tables = _table_bboxes_by_page(pdf_path) if detect_tables else {}
    used_ids: set[str] = {str(item.get("id")) for item in existing if item.get("id")}
    matched_existing: set[int] = set()

    candidates_sorted = sorted(
        candidates,
        key=lambda item: (
            int(item.get("page") or 0),
            (_bbox_list(item.get("bbox")) or [0, 0, 0, 0])[1],
            (_bbox_list(item.get("bbox")) or [0, 0, 0, 0])[0],
        ),
    )

    # Índices auxiliares para asignar secuencias por página/kind.
    page_kind_counter: dict[tuple[int, str], int] = {}
    formulas: list[dict] = []

    for candidate in candidates_sorted:
        if not isinstance(candidate, dict):
            continue
        page = int(candidate.get("page") or 0)
        bbox = _bbox_list(candidate.get("bbox"))
        kind, reasons = _classify_candidate(candidate, tables.get(page))
        # Buscar una fórmula existente que corresponda a este candidato.
        match_index = None
        best = 0.0
        for idx, formula in enumerate(existing):
            if idx in matched_existing:
                continue
            if int(formula.get("page") or 0) != page:
                continue
            f_bbox = _bbox_list(formula.get("bbox"))
            iou = _bbox_iou(bbox, f_bbox)
            overlap = max(iou, _overlap_ratio(f_bbox, bbox) if f_bbox else 0.0)
            if overlap > best and overlap >= 0.45:
                best = overlap
                match_index = idx
        if match_index is not None:
            matched_existing.add(match_index)
            formula = dict(existing[match_index])
            formula["kind"] = formula.get("kind") or kind
            formula["complexity"] = formula.get("complexity") or _complexity(
                candidate.get("text") or "", formula["kind"]
            )
            formula.setdefault("source", "manual")
            formula.setdefault("status", "approved")
            formula["confidence"] = formula.get("confidence", candidate.get("confidence"))
            formula["candidate_id"] = formula.get("candidate_id") or candidate.get("candidate_id")
            formula["text"] = formula.get("text") or candidate.get("text") or ""
            formula["text_normalized"] = formula.get("text_normalized") or candidate.get("text_normalized") or ""
            formula["fonts"] = formula.get("fonts") or candidate.get("fonts") or []
            formula["reasons"] = list(dict.fromkeys((formula.get("reasons") or []) + reasons))
            formulas.append(formula)
            continue

        key = (page, kind)
        page_kind_counter[key] = page_kind_counter.get(key, 0) + 1
        formula_id = _new_formula_id(
            book_key, page, kind, page_kind_counter[key], used_ids
        )
        text = str(candidate.get("text") or "")
        formulas.append(
            {
                "id": formula_id,
                "book": book_key,
                "candidate_id": candidate.get("candidate_id") or "",
                "page": page,
                "bbox": bbox,
                "kind": kind,
                "complexity": _complexity(text, kind),
                "source": "text",
                "status": "pending",
                "confidence": candidate.get("confidence"),
                "text": text,
                "text_normalized": candidate.get("text_normalized") or "",
                "fonts": candidate.get("fonts") or [],
                "reasons": reasons,
                "group_id": candidate.get("group_id") or "",
                "latex": "",
                "mathml": "",
                "alt": "",
                "reviewer": "",
                "reviewed_at": "",
            }
        )

    # Fórmulas existentes que no tuvieron candidato equivalente se conservan.
    for idx, formula in enumerate(existing):
        if idx in matched_existing:
            continue
        item = dict(formula)
        item.setdefault("book", book_key)
        item.setdefault("kind", "display")
        item.setdefault("status", "approved")
        item.setdefault("source", "manual")
        item.setdefault("bbox", [])
        item.setdefault("page", 0)
        if not item.get("id"):
            item["id"] = _new_formula_id(
                book_key,
                int(item.get("page") or 0),
                str(item.get("kind") or "display"),
                1,
                used_ids,
            )
        formulas.append(item)

    formulas.sort(
        key=lambda item: (
            int(item.get("page") or 0),
            (_bbox_list(item.get("bbox")) or [0, 0, 0, 0])[1],
            (_bbox_list(item.get("bbox")) or [0, 0, 0, 0])[0],
            str(item.get("id") or ""),
        )
    )

    status_counts: dict[str, int] = {}
    kind_counts: dict[str, int] = {}
    for item in formulas:
        status = str(item.get("status") or "pending")
        kind = str(item.get("kind") or "inline")
        status_counts[status] = status_counts.get(status, 0) + 1
        kind_counts[kind] = kind_counts.get(kind, 0) + 1

    return {
        "schema": "makerhtmlcaps.math_inventory/1",
        "book": book_key,
        "title": formulas_payload.get("title") or candidates_payload.get("title") or "",
        "pdf": str(pdf_path or candidates_payload.get("path") or ""),
        "generated_at": _now(),
        "source_candidates": len(candidates),
        "total": len(formulas),
        "display": sum(1 for item in formulas if item.get("kind") == "display"),
        "inline": sum(1 for item in formulas if item.get("kind") == "inline"),
        "counts": {
            "status": dict(sorted(status_counts.items())),
            "kind": dict(sorted(kind_counts.items())),
        },
        "review_required": [
            item.get("id")
            for item in formulas
            if item.get("status") not in RESOLVED_STATUSES
        ],
        "formulas": formulas,
    }


def load_inventory(value: dict | str | Path) -> dict:
    return _as_payload(value)


def save_inventory(inventory: dict, path: Path | str) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(inventory, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return path


def validate_inventory(
    inventory: dict | str | Path,
    *,
    require_resolved: bool = False,
    require_mathml: bool = True,
) -> list[str]:
    """Valida estados y campos obligatorios; devuelve lista de problemas."""
    payload = load_inventory(inventory)
    formulas = payload.get("formulas") or []
    issues: list[str] = []
    if not isinstance(formulas, list):
        return ["El inventario no contiene la lista 'formulas'."]
    seen: set[str] = set()
    for index, formula in enumerate(formulas, start=1):
        if not isinstance(formula, dict):
            issues.append("Fórmula %d no es un objeto." % index)
            continue
        fid = str(formula.get("id") or "").strip()
        if not fid:
            issues.append("Fórmula %d sin id." % index)
            continue
        if fid in seen:
            issues.append("ID duplicado: %s" % fid)
        seen.add(fid)
        status = str(formula.get("status") or "pending")
        if status not in VALID_STATUSES:
            issues.append("%s: estado inválido %s" % (fid, status))
        kind = str(formula.get("kind") or "inline")
        if kind not in VALID_KINDS:
            issues.append("%s: kind inválido %s" % (fid, kind))
        if require_resolved and status not in RESOLVED_STATUSES:
            issues.append("%s: estado sin resolver (%s)" % (fid, status))
        if status == "approved":
            if not str(formula.get("alt") or "").strip():
                issues.append("%s: aprobada sin alt" % fid)
            if kind not in ("code", "false_positive"):
                if not str(formula.get("latex") or "").strip():
                    issues.append("%s: aprobada sin latex" % fid)
                mathml = str(formula.get("mathml") or "").strip()
                if require_mathml and not mathml:
                    issues.append("%s: aprobada sin MathML" % fid)
                if mathml:
                    try:
                        root = etree.fromstring(mathml.encode("utf-8"))
                        if etree.QName(root).localname != "math":
                            issues.append("%s: la raíz MathML no es <math>" % fid)
                        elif etree.QName(root).namespace != MATHML_NS:
                            issues.append("%s: MathML fuera del namespace" % fid)
                    except Exception as exc:  # noqa: BLE001
                        issues.append("%s: MathML no es XML válido (%s)" % (fid, exc))
                if "??" in mathml or "??" in str(formula.get("alt") or ""):
                    issues.append("%s: contiene '??' sin resolver" % fid)
            if not str(formula.get("page") or 0):
                issues.append("%s: aprobada sin página" % fid)
    return issues


def approved_formulas(
    inventory: dict | str | Path,
    *,
    include_alt_inline: bool = True,
) -> list[dict]:
    """Devuelve solo fórmulas aprobadas con MathML, listas para normalizer."""
    payload = load_inventory(inventory)
    result: list[dict] = []
    for formula in payload.get("formulas") or []:
        if not isinstance(formula, dict):
            continue
        if formula.get("status") != "approved":
            continue
        if formula.get("kind") in ("code", "false_positive"):
            continue
        if not str(formula.get("mathml") or "").strip():
            continue
        if not include_alt_inline and formula.get("kind") == "inline":
            continue
        item = dict(formula)
        item["book"] = payload.get("book") or item.get("book") or ""
        # Texto original para intentar sustitución inline en el HTML extraído.
        if not item.get("source_text"):
            item["source_text"] = (
                item.get("text")
                or item.get("text_normalized")
                or ""
            )
        result.append(item)
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pdf", type=Path, nargs="?", default=None)
    parser.add_argument("--candidates", type=Path, required=True)
    parser.add_argument("--formulas", type=Path, default=None)
    parser.add_argument("--book", type=str, default=None)
    parser.add_argument("--out", type=Path, default=None)
    parser.add_argument("--detect-tables", action="store_true")
    parser.add_argument("--strict", action="store_true", help="Falla si quedan fórmulas sin resolver")
    args = parser.parse_args()

    inventory = build_inventory(
        args.candidates,
        formulas_data=args.formulas,
        pdf_path=args.pdf,
        book=args.book,
        detect_tables=args.detect_tables,
    )
    out = args.out or Path("math") / inventory["book"] / "formulas.json"
    save_inventory(inventory, out)
    print(
        "%s: %d fórmulas (%s)"
        % (out, inventory["total"], inventory["counts"]["status"])
    )
    if args.strict:
        issues = validate_inventory(inventory, require_resolved=True)
        if issues:
            print("Inventario incompleto:")
            for issue in issues[:40]:
                print(" -", issue)
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
