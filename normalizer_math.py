"""Utilidades de texto, escape y matemáticas extraídas de ``normalizer``.

Se mantiene como módulo independiente para reducir el tamaño de
``normalizer.py``; este reexporta sus funciones públicas para conservar
compatibilidad con el resto del proyecto y las pruebas.
"""

from __future__ import annotations

import html as html_lib
import re

import pymupdf

from epub_semantics import semantic_attrs
from mathml_builder import math_block_html, math_inline_html
from rules import (
    BOLD_TOKENS,
    ITALIC_TOKENS,
    SIGLO_ROMAN_RE,
    SUBSCRIPT_UNICODE,
    SUPERSCRIPT_UNICODE,
    TRIPLE_BOND_CHAR,
    TRIPLE_BOND_GAP_TOL,
    TRIPLE_BOND_MAX_GAP,
    TRIPLE_BOND_MAX_HEIGHT,
    TRIPLE_BOND_MAX_WIDTH,
    TRIPLE_BOND_MIN_GAP,
    TRIPLE_BOND_MIN_WIDTH,
)


# Escape a entidades HTML numéricas (códigos ASCII), p. ej. '>' -> '&#62;'.
_HTML_ESCAPE_NUM = {
    "&": "&#38;",
    "<": "&#60;",
    ">": "&#62;",
    '"': "&#34;",
    "'": "&#39;",
}


def _escape(text):
    return "".join(_HTML_ESCAPE_NUM.get(c, c) for c in text)


def _attr_escape(text):
    """Escape para valores de atributos (href, src, etc.)."""
    return html_lib.escape(text, quote=True)




def _semantic_html_attrs(term, element):
    """Atributos HTML (data-epub-type + role) según la tabla central."""
    attrs = semantic_attrs(term, element, "html")
    return " ".join('%s="%s"' % (key, _escape(value)) for key, value in attrs.items())


def _semantic_html_data_attrs(term, element):
    """Solo ``data-epub-type``; para roles condicionados a una estructura."""
    attrs = semantic_attrs(term, element, "html")
    attrs.pop("role", None)
    return " ".join('%s="%s"' % (key, _escape(value)) for key, value in attrs.items())


def _block_text(block):
    return re.sub(
        r"\s+", " ",
        "".join(s.get("text", "") for line in block.get("lines", []) for s in line.get("spans", [])).replace("\xa0", " "),
    ).strip()


def is_bold(span):
    flags = span.get("flags", 0)
    if flags & 16:
        return True
    name = (span.get("font") or "").lower()
    return any(tok in name for tok in BOLD_TOKENS)


def is_italic(span):
    flags = span.get("flags", 0)
    if flags & 2:
        return True
    name = (span.get("font") or "").lower()
    return any(tok in name for tok in ITALIC_TOKENS)


def _wrap_siglo_romans(html):
    """'siglo xx' / 'siglos xviii' -> envuelve el número romano en versalitas."""
    return SIGLO_ROMAN_RE.sub(r'\1<span class="versalitas">\2</span>', html)


def _wrap_subsup_unicode(html):
    """Normaliza caracteres Unicode de sub/superíndice a <sub>/<sup>.

    'CO₂' -> 'CO<sub>2</sub>', 'sp³' -> 'sp<sup>3</sup>'. Se aplica sobre HTML
    ya escapado; los caracteres Unicode pasan intactos por _escape().
    """
    def _sub_repl(m):
        return "<sub>%s</sub>" % SUBSCRIPT_UNICODE[m.group(0)]

    def _sup_repl(m):
        return "<sup>%s</sup>" % SUPERSCRIPT_UNICODE[m.group(0)]

    html = re.sub("[" + "".join(SUBSCRIPT_UNICODE) + "]", _sub_repl, html)
    html = re.sub("[" + "".join(SUPERSCRIPT_UNICODE) + "]", _sup_repl, html)
    return html


def _seg_block(block, lines):
    nb = dict(block)
    nb["lines"] = list(lines)
    if lines:
        nb["bbox"] = (
            min(l["bbox"][0] for l in lines),
            min(l["bbox"][1] for l in lines),
            max(l["bbox"][2] for l in lines),
            max(l["bbox"][3] for l in lines),
        )
    return nb


def _block_mode_size(block):
    sizes = [round(s.get("size", 0) * 2) / 2 for line in block.get("lines", []) for s in line.get("spans", [])]
    if not sizes:
        return None
    return max(set(sizes), key=sizes.count)


def _line_mode_size(line):
    """Tamaño de fuente modal de una línea (redondeado a 0.5 pt)."""
    sizes = [round(s.get("size", 0) * 2) / 2 for s in line.get("spans", [])]
    if not sizes:
        return None
    return max(set(sizes), key=sizes.count)


def _detect_triple_bonds(page):
    """Rects de enlaces triples (≡) dibujados como vector en la página.

    El enlace triple no es texto sino un dibujo de 3 trazos horizontales
    equiespaciados (con extremos redondeados). Se detecta agrupando los tramos
    horizontales por su y (cada trazo aporta borde superior e inferior) y
    verificando que queden exactamente 3 grupos equiespaciados.
    """
    rects = []
    for dr in page.get_drawings():
        r = dr["rect"]
        if r.width > TRIPLE_BOND_MAX_WIDTH or r.height > TRIPLE_BOND_MAX_HEIGHT:
            continue
        ys = []
        for it in dr["items"]:
            if it[0] != "l":
                continue
            p1, p2 = it[1], it[2]
            if abs(p1.y - p2.y) < 0.3 and abs(p1.x - p2.x) > TRIPLE_BOND_MIN_WIDTH:
                ys.append((p1.y + p2.y) / 2)
        clusters = []
        for y in sorted(ys):
            if clusters and y - clusters[-1][-1] <= 1.2:
                clusters[-1].append(y)
            else:
                clusters.append([y])
        if len(clusters) != 3:
            continue
        centers = [sum(c) / len(c) for c in clusters]
        g1 = centers[1] - centers[0]
        g2 = centers[2] - centers[1]
        if abs(g1 - g2) <= TRIPLE_BOND_GAP_TOL and TRIPLE_BOND_MIN_GAP <= g1 <= TRIPLE_BOND_MAX_GAP:
            rects.append(pymupdf.Rect(r))
    return rects


def _inject_triple_bonds(blocks, rects):
    """Inserta un span sintético "≡" en la línea correspondiente a cada rect.

    El dibujo del enlace parte la línea en dos "líneas" de PyMuPDF (la
    continuación queda sangrada). Se funde la continuación en la línea previa
    con el "≡" entre ambas, para que el párrafo no se rompa.
    """
    if not rects:
        return

    def _bond_span(r, baseline, size):
        return {
            "text": TRIPLE_BOND_CHAR,
            "size": size,
            "flags": 0,
            "font": "",
            "origin": (r.x0, baseline),
            "bbox": (r.x0, r.y0, r.x1, r.y1),
            "_origin_y": baseline,
        }

    for r in rects:
        cy = (r.y0 + r.y1) / 2
        for b in blocks:
            lines = b["lines"]
            done = False
            for i in range(len(lines) - 1):
                line = lines[i]
                ly0 = line["bbox"][1]
                ly1 = line["bbox"][3]
                if not (ly0 - 2 <= cy <= ly1 + 2):
                    continue
                spans = line["spans"]
                if not spans or max(s["bbox"][2] for s in spans) > r.x0 + 1:
                    continue

                oys = [s["origin"][1] for s in spans if "origin" in s]
                baseline = sorted(oys)[len(oys) // 2] if oys else (ly0 + ly1) / 2
                size = max((s.get("size", 0) for s in spans), default=12.0)

                nxt = lines[i + 1]
                if (
                    abs(nxt["bbox"][1] - ly0) <= 3
                    and nxt["spans"]
                    and min(s["bbox"][0] for s in nxt["spans"]) >= r.x1 - 1
                ):
                    spans.append(_bond_span(r, baseline, size))
                    spans.extend(nxt["spans"])
                    spans.sort(key=lambda s: s["bbox"][0])
                    line["bbox"] = (
                        min(s["bbox"][0] for s in spans),
                        min(s["bbox"][1] for s in spans),
                        max(s["bbox"][2] for s in spans),
                        max(s["bbox"][3] for s in spans),
                    )
                    del lines[i + 1]
                else:
                    spans.append(_bond_span(r, baseline, size))
                    spans.sort(key=lambda s: s["bbox"][0])
                done = True
                break
            if done:
                break


_MATH_EQ_RE = re.compile(r"\((\d+(?:\.\d+)+)\)")
_MATH_WORD_RE = re.compile(r"[A-Za-zÁÉÍÓÚÜÑáéíóúüñ]{3,}")


def _line_text(line):
    return "".join(span.get("text") or "" for span in line.get("spans", [])).strip()


def _is_formula_line(line):
    spans = line.get("spans", [])
    text = _line_text(line)
    if not text:
        return False
    math_chars = sum(
        len(span.get("text") or "")
        for span in spans
        if "CambriaMath" in (span.get("font") or "")
    )
    total = sum(len(span.get("text") or "") for span in spans)
    return bool(math_chars) and (
        math_chars / max(total, 1) >= 0.55
        or (not _MATH_WORD_RE.search(text) and len(text) <= 45)
    )


def _is_formula_only_block(block):
    text = _block_text(block)
    return bool(text) and not _MATH_WORD_RE.search(text)


def _bbox_overlap_ratio(inner, outer) -> float:
    if not inner or not outer or len(inner) < 4 or len(outer) < 4:
        return 0.0
    x0 = max(float(inner[0]), float(outer[0]))
    y0 = max(float(inner[1]), float(outer[1]))
    x1 = min(float(inner[2]), float(outer[2]))
    y1 = min(float(inner[3]), float(outer[3]))
    inter = max(0.0, x1 - x0) * max(0.0, y1 - y0)
    area = max(0.0, (float(inner[2]) - float(inner[0])) * (float(inner[3]) - float(inner[1])))
    return inter / area if area > 0 else 0.0


def _approved_display_math_blocks(blocks, math_formulas, eq_ids=None):
    """Sustituye fórmulas aprobadas por página/bbox por su MathML.

    Se usa para libros sin MathML nativo (inventario ``formulas.json``). Elimina
    las líneas del PDF que caen dentro del bbox de la fórmula y coloca el
    bloque MathML en esa misma posición vertical.
    """
    approved = [
        f for f in (math_formulas or [])
        if f.get("status", "approved") == "approved"
        and f.get("kind") == "display"
        and f.get("mathml")
        and f.get("bbox")
        and len(f.get("bbox") or []) >= 4
    ]
    if not approved:
        return [], blocks
    if eq_ids is None:
        eq_ids = set()
    fragments = []
    remove_blocks: set[int] = set()
    for formula in sorted(approved, key=lambda f: float(f["bbox"][1])):
        bbox = [float(v) for v in formula["bbox"][:4]]
        y0_formula = bbox[1]
        for block_index, block in enumerate(blocks):
            if block_index in remove_blocks:
                continue
            kept = []
            removed = False
            removed_y0 = None
            for line in block.get("lines", []):
                line_bbox = line.get("bbox")
                inside = False
                if line_bbox and len(line_bbox) >= 4:
                    ratio = _bbox_overlap_ratio(line_bbox, bbox)
                    center_x = (float(line_bbox[0]) + float(line_bbox[2])) / 2
                    center_y = (float(line_bbox[1]) + float(line_bbox[3])) / 2
                    center_inside = (
                        bbox[0] - 2 <= center_x <= bbox[2] + 2
                        and bbox[1] - 2 <= center_y <= bbox[3] + 2
                    )
                    inside = ratio >= 0.45 or center_inside
                if inside:
                    removed = True
                    if removed_y0 is None:
                        removed_y0 = float(line_bbox[1]) if line_bbox else y0_formula
                else:
                    kept.append(line)
            if removed:
                if kept:
                    block["lines"] = kept
                    xs0 = [l["bbox"][0] for l in kept if l.get("bbox")]
                    ys0 = [l["bbox"][1] for l in kept if l.get("bbox")]
                    xs1 = [l["bbox"][2] for l in kept if l.get("bbox")]
                    ys1 = [l["bbox"][3] for l in kept if l.get("bbox")]
                    if xs0:
                        block["bbox"] = (
                            min(xs0), min(ys0), max(xs1), max(ys1)
                        )
                else:
                    remove_blocks.add(block_index)
                if removed_y0 is not None:
                    y0_formula = min(y0_formula, removed_y0)
        eq_id = re.sub(r"[^A-Za-z0-9_.-]+", "-", str(formula.get("id") or "formula"))
        unique_id = eq_id
        suffix = 2
        while unique_id in eq_ids:
            unique_id = "%s-%d" % (eq_id, suffix)
            suffix += 1
        eq_ids.add(unique_id)
        fragments.append(
            (
                y0_formula,
                math_block_html(
                    formula["mathml"],
                    eq_id=unique_id,
                    scrollable=len(str(formula.get("latex") or "")) > 60,
                    label=str(formula.get("alt") or "Fórmula desplegada"),
                ),
            )
        )
    remaining = [block for i, block in enumerate(blocks) if i not in remove_blocks]
    return fragments, remaining


def _math_formula_blocks(blocks, math_formulas, chapter_id="seccion", eq_ids=None):
    """Sustituye fórmulas MathML nativas y aprobadas del inventario."""
    approved_frags, remaining = _approved_display_math_blocks(
        blocks, math_formulas, eq_ids
    )
    native_frags, remaining = _native_math_formula_blocks(
        remaining, math_formulas, chapter_id, eq_ids
    )
    return approved_frags + native_frags, remaining


def _native_math_formula_blocks(blocks, math_formulas, chapter_id="seccion", eq_ids=None):
    """Sustituye líneas de ecuación numeradas por MathML extraído del PDF.

    Se eliminan las líneas puramente matemáticas y, si el bloque mezcla prosa
    y fórmula, se conservan las líneas de prosa.
    """
    if eq_ids is None:
        eq_ids = set()
    if not math_formulas:
        return [], blocks
    candidates = []
    for index, block in enumerate(blocks):
        text = _block_text(block)
        match = _MATH_EQ_RE.search(text)
        if not match:
            continue
        fonts = [
            (span.get("font") or "")
            for line in block.get("lines", [])
            for span in line.get("spans", [])
        ]
        if not any("CambriaMath" in font for font in fonts):
            continue
        candidates.append((index, block, match.group(1)))

    display = [
        f for f in math_formulas
        if f.get("is_display") and f.get("mathml")
    ]
    if not candidates or not display:
        return [], blocks

    pairs = []
    if len(display) == len(candidates):
        pairs = list(zip(candidates, display))
    else:
        used: set[int] = set()
        for candidate in candidates:
            number = candidate[2]
            for pos, formula in enumerate(display):
                if pos in used:
                    continue
                if formula.get("number") == number:
                    pairs.append((candidate, formula))
                    used.add(pos)
                    break

    if not pairs:
        return [], blocks

    remove: set[int] = set()
    fragments = []
    for (index, block, number), formula in pairs:
        base_eq_id = "eq-%s-%s" % (
            re.sub(r"[^A-Za-z0-9_.-]+", "-", chapter_id or "seccion"),
            re.sub(r"[^A-Za-z0-9_.-]+", "-", number),
        )
        eq_id = base_eq_id
        suffix = 2
        while eq_id in eq_ids:
            eq_id = "%s-%d" % (base_eq_id, suffix)
            suffix += 1
        eq_ids.add(eq_id)
        # Quitar los bloques puramente matemáticos que preceden a la línea
        # numerada (la ecuación suele venir partida en varias líneas).
        start = index
        while start - 1 >= 0 and _is_formula_only_block(blocks[start - 1]):
            start -= 1
        for i in range(start, index):
            remove.add(i)

        lines = block.get("lines", [])
        kept = [line for line in lines if not _is_formula_line(line)]
        removed_lines = [line for line in lines if _is_formula_line(line)]
        if removed_lines:
            y0 = min(line["bbox"][1] for line in removed_lines)
            if kept:
                block["lines"] = kept
                block["bbox"] = (
                    min(line["bbox"][0] for line in kept),
                    min(line["bbox"][1] for line in kept),
                    max(line["bbox"][2] for line in kept),
                    max(line["bbox"][3] for line in kept),
                )
            else:
                remove.add(index)
        else:
            y0 = block["bbox"][1]
            remove.add(index)

        fragments.append(
            (y0, math_block_html(formula["mathml"], number=number, eq_id=eq_id))
        )

    remaining = [block for i, block in enumerate(blocks) if i not in remove]
    return fragments, remaining


def _apply_inline_math_fragments(fragments, math_formulas):
    """Sustituye fórmulas inline aprobadas por su MathML en los fragmentos HTML."""
    inline_formulas = [
        f for f in (math_formulas or [])
        if f.get("status", "approved") == "approved"
        and f.get("kind") == "inline"
        and f.get("mathml")
        and (f.get("source_text") or f.get("text"))
    ]
    if not inline_formulas:
        return fragments
    result = list(fragments)
    for formula in inline_formulas:
        needle_raw = str(formula.get("source_text") or formula.get("text") or "")
        if not needle_raw.strip():
            continue
        needle = _escape(needle_raw)
        replacement = math_inline_html(
            formula["mathml"], str(formula.get("id") or "")
        )
        for index, (y, html) in enumerate(result):
            if needle in html:
                result[index] = (y, html.replace(needle, replacement, 1))
                break
            flexible = re.compile(
                r"\s+".join(re.escape(part) for part in needle_raw.split())
            )
            new_html, count = flexible.subn(lambda _m: replacement, html, count=1)
            if count:
                result[index] = (y, new_html)
                break
    return result


