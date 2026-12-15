"""Detecta fórmulas candidatas en PDFs sin MathML nativo.

El objetivo es producir un inventario revisable, no convertir nada. Cada
candidato conserva página, bbox, texto, fuentes y una confianza para que el
editor decida si es fórmula, texto o falso positivo.

Uso:
    python math_detect.py ccpdfs/cc440.pdf --out cc440_math_pilot/candidates.json
    python math_detect.py ccpdfs/cc440.pdf --pages 37-164 --min-confidence 0.5
"""

from __future__ import annotations

import argparse
import json
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path

import pymupdf

MATH_FONT_RE = re.compile(
    r"(math|symbol|stix|latin modern math|lmmath|cmsy|cmex|msam|msbm|mathematicalpi)",
    re.IGNORECASE,
)
MATH_CHARS = set(
    "=≠≈≤≥±∓×÷∑∏∫∮√∞∂∇∈∉⊂⊃⊆⊇∪∩∀∃∅∖"
    "αβγδεζηθικλμνξπρστυφχψωΓΔΘΛΞΠΣΦΨΩ"
    "₀₁₂₃₄₅₆₇₈₉⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻"
)
OPERATORS = set("=≠≈≤≥±∓×÷∑∏∫∮√∈∉⊂⊃⊆⊇∪∩∧∨¬→↔⊕")
URL_RE = re.compile(r"https?://|www\.|\.php\?|\.com/|doi\.org", re.IGNORECASE)
LIKERT_RE = re.compile(r"\b(nunca|casi nunca|algunas veces|regularmente|casi siempre|siempre)\s*=", re.IGNORECASE)
PAGE_NUMBER_RE = re.compile(r"^\d{1,4}$")
SENTENCE_END_RE = re.compile(r"[.;:,]\s*$")


@dataclass
class Line:
    page: int
    text: str
    bbox: tuple[float, float, float, float]
    fonts: list[str]
    math_font_chars: int
    symbol_chars: int
    chars: int
    centered: bool
    word_count: int

    @property
    def ratio(self) -> float:
        return (self.math_font_chars + 2 * self.symbol_chars) / max(1, self.chars)


@dataclass
class Candidate:
    candidate_id: str
    page: int
    bbox: tuple[float, float, float, float]
    kind: str
    confidence: float
    text: str
    text_normalized: str
    fonts: list[str]
    lines: list[dict] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)
    group_id: str = ""
    crop: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


def _normalize_math_text(text: str) -> str:
    """Colapsa el doble glifo típico de CambriaMath en estos PDFs.

    No se usa para publicar: solo para que el inventario sea legible. Las
    variables reales de dos letras se revisan a mano.
    """
    text = re.sub(r"\s+", " ", text).strip()
    # '𝐵𝐵𝐵𝐵' -> 'B'; '𝑛𝑛𝑛𝑛' -> 'n'. Solo letras latinas y griegas.
    text = re.sub(r"([A-Za-zΑ-Ωα-ω])\1", r"\1", text)
    text = re.sub(r"\s*([=∪∩∈⊆⊂∅])\s*", r" \1 ", text)
    return re.sub(r"\s+", " ", text).strip()


def _line_from_pdf(page, page_number: int, raw_line) -> Line | None:
    spans = raw_line.get("spans", [])
    text = "".join(span.get("text", "") for span in spans).strip()
    if not text:
        return None
    fonts = [span.get("font", "").split("+")[-1] for span in spans]
    math_font_chars = sum(
        len(span.get("text", ""))
        for span in spans
        if MATH_FONT_RE.search(span.get("font", ""))
    )
    symbol_chars = sum(1 for char in text if char in MATH_CHARS)
    bbox = tuple(float(value) for value in raw_line["bbox"])
    page_width = page.rect.width
    center = (bbox[0] + bbox[2]) / 2
    centered = abs(center - page_width / 2) < page_width * 0.09
    return Line(
        page=page_number,
        text=text,
        bbox=bbox,
        fonts=sorted(set(fonts)),
        math_font_chars=math_font_chars,
        symbol_chars=symbol_chars,
        chars=len(text),
        centered=centered,
        word_count=len(text.split()),
    )


def _classify(line: Line) -> tuple[str, float, list[str]]:
    reasons: list[str] = []
    if PAGE_NUMBER_RE.match(line.text):
        return "false_positive", 0.0, ["número de página"]
    if URL_RE.search(line.text):
        return "false_positive", 0.0, ["URL"]
    if LIKERT_RE.search(line.text):
        return "false_positive", 0.0, ["escala Likert"]

    has_operator = any(char in OPERATORS for char in line.text)
    ratio = line.ratio
    if ratio >= 0.45 and has_operator and line.word_count <= 25:
        reasons.append(f"ratio_matematico={ratio:.2f}")
        if line.centered:
            reasons.append("centrado")
        if any(char in "∪∩∈⊆⊂∅" for char in line.text):
            reasons.append("notacion_de_conjuntos")
        if line.math_font_chars:
            reasons.append("fuente_matematica")
        return "display", min(0.99, 0.55 + ratio * 0.4 + (0.05 if line.centered else 0)), reasons

    if has_operator and ratio >= 0.08 and line.word_count <= 40:
        reasons.append(f"ratio_matematico={ratio:.2f}")
        reasons.append("operador_en_prosa")
        return "inline", min(0.9, 0.4 + ratio), reasons

    if line.math_font_chars >= 2:
        reasons.append("fuente_matematica_sin_operador")
        return "inline", 0.45, reasons

    return "false_positive", 0.0, ["sin señal matemática"]


def _merge_display(candidates: list[Candidate], page_height: float) -> list[Candidate]:
    """Une líneas desplegadas contiguas de una misma ecuación."""
    if not candidates:
        return candidates
    merged: list[Candidate] = []
    group_index = 0
    for candidate in candidates:
        if not merged:
            group_index += 1
            candidate.group_id = f"g{candidate.page}-{group_index:03d}"
            merged.append(candidate)
            continue
        previous = merged[-1]
        if previous.kind != "display" or candidate.kind != "display" or previous.page != candidate.page:
            group_index += 1
            candidate.group_id = f"g{candidate.page}-{group_index:03d}"
            merged.append(candidate)
            continue
        prev_y1 = previous.bbox[3]
        gap = candidate.bbox[1] - prev_y1
        overlap = min(previous.bbox[2], candidate.bbox[2]) - max(previous.bbox[0], candidate.bbox[0])
        same_column = overlap > 0.3 * min(previous.bbox[2] - previous.bbox[0], candidate.bbox[2] - candidate.bbox[0])
        if -2 <= gap <= page_height * 0.025 and same_column:
            previous.lines.append(
                {
                    "text": candidate.text,
                    "bbox": candidate.bbox,
                    "fonts": candidate.fonts,
                }
            )
            previous.bbox = (
                min(previous.bbox[0], candidate.bbox[0]),
                min(previous.bbox[1], candidate.bbox[1]),
                max(previous.bbox[2], candidate.bbox[2]),
                max(previous.bbox[3], candidate.bbox[3]),
            )
            previous.text = (previous.text + " " + candidate.text).strip()
            previous.text_normalized = _normalize_math_text(previous.text)
            previous.confidence = max(previous.confidence, candidate.confidence)
            previous.reasons = sorted(set(previous.reasons + candidate.reasons))
        else:
            group_index += 1
            candidate.group_id = f"g{candidate.page}-{group_index:03d}"
            merged.append(candidate)
    return merged


def detect(pdf_path: Path, pages: range | None = None, min_confidence: float = 0.4) -> dict:
    doc = pymupdf.open(pdf_path)
    try:
        selected = pages or range(1, doc.page_count + 1)
        candidates: list[Candidate] = []
        for page_number in selected:
            if page_number < 1 or page_number > doc.page_count:
                continue
            page = doc[page_number - 1]
            page_candidates: list[Candidate] = []
            for block in page.get_text("dict").get("blocks", []):
                for raw_line in block.get("lines", []):
                    line = _line_from_pdf(page, page_number, raw_line)
                    if line is None:
                        continue
                    kind, confidence, reasons = _classify(line)
                    if kind == "false_positive" or confidence < min_confidence:
                        continue
                    candidate = Candidate(
                        candidate_id=f"p{page_number:03d}-l{len(page_candidates) + 1:02d}",
                        page=page_number,
                        bbox=line.bbox,
                        kind=kind,
                        confidence=round(confidence, 2),
                        text=line.text,
                        text_normalized=_normalize_math_text(line.text),
                        fonts=line.fonts,
                        lines=[
                            {
                                "text": line.text,
                                "bbox": line.bbox,
                                "fonts": line.fonts,
                            }
                        ],
                        reasons=reasons,
                    )
                    page_candidates.append(candidate)
            page_candidates = _merge_display(page_candidates, page.rect.height)
            candidates.extend(page_candidates)
        return {
            "book": pdf_path.name,
            "path": str(pdf_path),
            "page_count": doc.page_count,
            "pages_scanned": [selected.start, selected.stop - 1] if isinstance(selected, range) else [],
            "count": len(candidates),
            "display": sum(1 for c in candidates if c.kind == "display"),
            "inline": sum(1 for c in candidates if c.kind == "inline"),
            "candidates": [c.to_dict() for c in candidates],
        }
    finally:
        doc.close()


def parse_pages(value: str | None) -> range | None:
    if not value:
        return None
    if "-" in value:
        start, end = value.split("-", 1)
        return range(int(start), int(end) + 1)
    return range(int(value), int(value) + 1)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pdf", type=Path)
    parser.add_argument("--out", type=Path, default=Path("math/candidates.json"))
    parser.add_argument("--pages", type=str, default=None, help="1-20 o 7")
    parser.add_argument("--min-confidence", type=float, default=0.4)
    args = parser.parse_args()

    data = detect(args.pdf, parse_pages(args.pages), args.min_confidence)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    print(
        f"{args.pdf.name}: {data['count']} candidatos "
        f"({data['display']} display, {data['inline']} inline)"
    )
    print(f"Inventario: {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
