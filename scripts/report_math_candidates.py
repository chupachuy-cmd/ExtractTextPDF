"""Audita los PDFs de una carpeta y estima su complejidad matemática.

Uso:
    python scripts/report_math_candidates.py ccpdfs --json math_candidates.json --md INFORME_MATHML_CCPDFS.md

Métricas por PDF:
    * páginas y si está etiquetado (StructTreeRoot)
    * elementos /Formula y cuántos traen /MSFT_MathML
    * familias tipográficas matemáticas (Cambria Math, Symbol, STIX, ...)
    * líneas con caracteres matemáticos y líneas con número de ecuación
    * densidad de fórmulas por página

La complejidad es una estimación editorial/técnica: no decide la conversión,
solo prioriza qué libros conviene revisar antes de activar MathML.
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from collections import Counter
from pathlib import Path

import pymupdf

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pdf_math_extract import extract_math_formulas  # noqa: E402

MATH_FONT_RE = re.compile(
    r"(math|symbol|stix|latin modern math|lmmath|cmsy|cmex|msam|msbm|mathematicalpi|euclid|minionmath)",
    re.IGNORECASE,
)
MATH_CHARS = set("=≠≈≤≥±∓×÷∑∏∫∮√∞∂∇∈∉⊂⊃∪∩∀∃∅αβγδεζηθικλμνξπρστυφχψωΓΔΘΛΞΠΣΦΨΩ₀₁₂₃₄₅₆₇₈₉⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻")
EQUATION_NUMBER_RE = re.compile(r"\(\s*\d+(?:\.\d+)+\s*\)\s*$")
DISPLAY_HINT_RE = re.compile(r"[=<>≈≤≥∫∑∏√]")
WORD_FORMULA_RE = re.compile(r"[A-Za-z0-9)\]]\s*[=<>]\s*[A-Za-z0-9(\[]")


def sample_pages(total: int, limit: int) -> list[int]:
    if total <= limit:
        return list(range(total))
    step = max(1, math.ceil(total / limit))
    pages = list(range(0, total, step))[:limit]
    if pages[-1] != total - 1:
        pages.append(total - 1)
    return pages


def is_tagged(doc: pymupdf.Document) -> bool:
    try:
        catalog = doc.pdf_catalog()
        kind, value = doc.xref_get_key(catalog, "StructTreeRoot")
        return kind == "xref" and bool(value)
    except Exception:  # noqa: BLE001
        return False


def has_marked_flag(doc: pymupdf.Document) -> bool:
    try:
        catalog = doc.pdf_catalog()
        return doc.xref_get_key(catalog, "MarkInfo")[0] == "xref"
    except Exception:  # noqa: BLE001
        return False


def font_families(doc: pymupdf.Document) -> tuple[Counter, int]:
    families: Counter = Counter()
    pages_with_math = 0
    for pno in range(doc.page_count):
        page_has_math = False
        try:
            for font in doc.get_page_fonts(pno, full=False):
                name = font[3] if len(font) > 3 else ""
                base = name.split("+")[-1]
                families[base] += 1
                if MATH_FONT_RE.search(base):
                    page_has_math = True
        except Exception:  # noqa: BLE001
            continue
        pages_with_math += int(page_has_math)
    return families, pages_with_math


def scan_text(pages: list[int], doc: pymupdf.Document) -> dict:
    text_lines = 0
    math_lines = 0
    display_lines = 0
    equation_number_lines = 0
    operator_chars = 0
    examples: list[str] = []
    for pno in pages:
        try:
            text = doc[pno].get_text("text")
        except Exception:  # noqa: BLE001
            continue
        for raw in text.splitlines():
            line = raw.strip()
            if not line:
                continue
            text_lines += 1
            chars = sum(1 for ch in line if ch in MATH_CHARS)
            if chars:
                operator_chars += chars
            distinct_math = {ch for ch in line if ch in MATH_CHARS}
            if chars >= 3 or len(distinct_math) >= 3:
                math_lines += 1
                if EQUATION_NUMBER_RE.search(line):
                    equation_number_lines += 1
                if DISPLAY_HINT_RE.search(line) and len(line) <= 240:
                    display_lines += 1
                    if len(examples) < 3 and WORD_FORMULA_RE.search(line):
                        examples.append(line[:200])
    return {
        "text_lines": text_lines,
        "math_lines": math_lines,
        "display_lines": display_lines,
        "equation_number_lines": equation_number_lines,
        "operator_chars": operator_chars,
        "examples": examples,
    }


def scan_span_fonts(pages: list[int], doc: pymupdf.Document, math_families: set[str]) -> dict:
    spans = 0
    math_spans = 0
    superscript_spans = 0
    for pno in pages:
        try:
            data = doc[pno].get_text("dict")
        except Exception:  # noqa: BLE001
            continue
        for block in data.get("blocks", []):
            for line in block.get("lines", []):
                for span in line.get("spans", []):
                    spans += 1
                    base = span.get("font", "").split("+")[-1]
                    if base in math_families:
                        math_spans += 1
                    if span.get("flags", 0) & 1:
                        superscript_spans += 1
    return {"spans": spans, "math_spans": math_spans, "superscript_spans": superscript_spans}


def classify(metrics: dict) -> tuple[str, str, str, float]:
    """Devuelve (nivel, etiqueta, ruta, puntuación 0-100)."""
    pages = max(1, metrics["pages"])
    sampled = max(1, metrics["sampled_pages"])
    formula_per_page = metrics["formulas_total"] / pages
    eqnum_per_page = metrics["equation_number_lines"] / sampled
    mathlines_per_page = metrics["math_lines"] / sampled
    mathspan_ratio = metrics["math_spans"] / max(1, metrics["spans"])
    mathfont_page_ratio = metrics["math_font_pages"] / pages
    superscript_ratio = metrics["superscript_spans"] / max(1, metrics["spans"])

    score = 0.0
    score += min(25.0, mathspan_ratio * 180.0)
    score += min(15.0, mathfont_page_ratio * 25.0)
    score += min(25.0, mathlines_per_page * 12.0)
    score += min(20.0, eqnum_per_page * 30.0)
    score += min(10.0, superscript_ratio * 60.0)
    score += min(20.0, formula_per_page * 1.2)
    score = round(score, 1)

    if metrics["formulas_mathml"] >= 20:
        route = f"MathML nativo ({metrics['formulas_mathml']} fórmulas)"
    elif metrics["formulas_total"] > 0:
        route = "MathML parcial; revisar sin MathML"
    elif mathfont_page_ratio >= 0.10 or mathspan_ratio >= 0.02 or mathlines_per_page >= 2:
        route = "LaTeX/OCR asistido"
    elif mathlines_per_page > 0.2 or metrics["math_lines"] > 0:
        route = "Revisión puntual"
    else:
        route = "Revisión puntual" if score >= 2 else "Sin fórmulas"

    if score < 2:
        return "0", "Sin matemáticas", route, round(score, 1)
    if score < 10:
        return "1", "Ligera", route, round(score, 1)
    if score < 25:
        return "2", "Media", route, round(score, 1)
    if score < 45:
        return "3", "Alta", route, round(score, 1)
    return "4", "Muy alta", route, round(score, 1)


def audit_pdf(path: Path) -> dict:
    doc = pymupdf.open(path)
    try:
        pages = doc.page_count
        sampled = sample_pages(pages, 40)
        dict_pages = sample_pages(pages, 8)
        families, math_font_pages = font_families(doc)
        math_families = {name for name in families if MATH_FONT_RE.search(name)}
        text_metrics = scan_text(sampled, doc)
        span_metrics = scan_span_fonts(dict_pages, doc, math_families)

        formulas_total = 0
        formulas_mathml = 0
        formula_pages: set[int] = set()
        try:
            formulas = extract_math_formulas(doc)
            formulas_total = len(formulas)
            formulas_mathml = sum(1 for f in formulas if f.get("mathml"))
            formula_pages = {f["page"] for f in formulas if f.get("page")}
        except Exception as exc:  # noqa: BLE001
            text_metrics["formula_error"] = str(exc)

        metrics = {
            "file": path.name,
            "pages": pages,
            "sampled_pages": len(sampled),
            "tagged": is_tagged(doc),
            "marked": has_marked_flag(doc),
            "formulas_total": formulas_total,
            "formulas_mathml": formulas_mathml,
            "formula_pages": len(formula_pages),
            "math_fonts": sorted(math_families),
            "math_font_pages": math_font_pages,
            "math_spans": span_metrics["math_spans"],
            "spans": span_metrics["spans"],
            "superscript_spans": span_metrics["superscript_spans"],
            **{k: v for k, v in text_metrics.items() if k != "examples"},
            "examples": text_metrics.get("examples", []),
        }
        level, label, route, score = classify(metrics)
        metrics.update({"level": level, "label": label, "route": route, "score": score})
        return metrics
    finally:
        doc.close()


def fmt_pct(value: float) -> str:
    return f"{value * 100:.1f}%"


def to_markdown(rows: list[dict]) -> str:
    lines = [
        "# Candidatos MathML en `ccpdfs`",
        "",
        "Auditoría automática de los PDFs de muestra. La puntuación combina fuentes "
        "matemáticas, líneas con operadores, numeración de ecuaciones y fórmulas "
        "MathML incrustadas. **No sustituye la revisión visual.**",
        "",
        "| # | Archivo | Págs. | Nivel | Puntuación | Ruta técnica | Fórmulas MathML | Líneas mát. | Ecuaciones numeradas | Págs. con fuente mát. | Fuentes matemáticas |",
        "|---:|---|---:|---|---:|---|---:|---:|---:|---:|---|",
    ]
    for i, row in enumerate(rows, 1):
        fonts = ", ".join(row["math_fonts"][:3]) or "—"
        lines.append(
            "| {i} | `{file}` | {pages} | {level} · {label} | {score} | {route} | "
            "{ml}/{tot} | {mlines} | {eqnum} | {fontpages} | {fonts} |".format(
                i=i,
                file=row["file"],
                pages=row["pages"],
                level=row["level"],
                label=row["label"],
                score=row["score"],
                route=row["route"],
                ml=row["formulas_mathml"],
                tot=row["formulas_total"],
                mlines=row["math_lines"],
                eqnum=row["equation_number_lines"],
                fontpages=row["math_font_pages"],
                fonts=fonts.replace("|", "/"),
            )
        )
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--json", type=Path, default=Path("math_candidates.json"))
    parser.add_argument("--md", type=Path, default=None)
    parser.add_argument("--limit", type=int, default=0)
    args = parser.parse_args()

    pdfs = sorted(p for p in args.folder.iterdir() if p.suffix.lower() == ".pdf")
    if args.limit:
        pdfs = pdfs[: args.limit]
    rows = []
    for path in pdfs:
        try:
            row = audit_pdf(path)
        except Exception as exc:  # noqa: BLE001
            row = {
                "file": path.name,
                "pages": 0,
                "sampled_pages": 0,
                "tagged": False,
                "marked": False,
                "formulas_total": 0,
                "formulas_mathml": 0,
                "formula_pages": 0,
                "math_fonts": [],
                "math_font_pages": 0,
                "math_spans": 0,
                "spans": 0,
                "superscript_spans": 0,
                "text_lines": 0,
                "math_lines": 0,
                "display_lines": 0,
                "equation_number_lines": 0,
                "operator_chars": 0,
                "examples": [],
                "level": "?",
                "label": "Error",
                "route": f"Error: {exc}",
                "score": 0.0,
            }
        rows.append(row)
        print(
            f"{row['file'][:60]:60} {row['level']:>2} {row['label']:<14} "
            f"score={row['score']:>5} mathml={row['formulas_mathml']:>5}",
            flush=True,
        )

    payload = {"generated_by": "scripts/report_math_candidates.py", "count": len(rows), "books": rows}
    args.json.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    if args.md:
        args.md.write_text(to_markdown(rows), encoding="utf-8")
    print(f"\nJSON: {args.json}")
    if args.md:
        print(f"Markdown: {args.md}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
