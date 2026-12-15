"""Detección y renderizado accesible de bloques de código en PDFs.

Detecta líneas de código (por fuente monoespaciada, numeración de línea y
palabras clave de lenguajes como VHDL), las agrupa por región y las convierte
en HTML semántico ``<pre><code>``. Conserva sangrías, líneas en blanco y
comentarios; elimina solo los números de línea del listado.
"""

from __future__ import annotations

import html as html_lib
import re
import statistics
from itertools import groupby

MONO_FONT_RE = re.compile(
    r"(cmtt|courier|mono|consolas|lucida ?console|fixedsys|typewriter|menlo|"
    r"inconsolata|source ?code|fira ?code|dejavu ?sans ?mono|liberation ?mono|"
    r"andal[eé] ?mono|noto ?sans ?mono)",
    re.IGNORECASE,
)
CODE_KEYWORD_RE = re.compile(
    r"\b(library|entity|architecture|begin|end|process|signal|std_logic|"
    r"std_logic_vector|downto|port|generic|component|constant|variable|if|then|"
    r"else|elsif|case|when|for|loop|wait|rising_edge|map|is|in|out|inout|"
    r"buffer|type|subtype|package|body|function|procedure|return|generate|"
    r"others|def|import|from|class|return|public|private|void|int|printf)\b",
    re.IGNORECASE,
)
COMMENT_PREFIX_RE = re.compile(r"^\s*(?:--|//|#|/\*|\*)")
VHDL_RE = re.compile(
    r"\b(library|entity|architecture|std_logic|std_logic_vector|downto|"
    r"rising_edge|process|signal|component)\b|<=|:=",
    re.IGNORECASE,
)


def _local_font(span: dict) -> str:
    font = str(span.get("font") or "")
    return font.split("+")[-1]


def _span_text(span: dict) -> str:
    if "text" in span and span.get("text") is not None:
        return str(span.get("text") or "")
    chars = span.get("chars") or []
    return "".join(str(ch.get("c") or "") for ch in chars if isinstance(ch, dict))


def _bbox(span_or_line: dict) -> tuple[float, float, float, float] | None:
    value = span_or_line.get("bbox")
    if isinstance(value, (list, tuple)) and len(value) >= 4:
        try:
            return (float(value[0]), float(value[1]), float(value[2]), float(value[3]))
        except (TypeError, ValueError):
            return None
    return None


def _overlap_ratio(inner, outer) -> float:
    if not inner or not outer or len(inner) < 4 or len(outer) < 4:
        return 0.0
    x0 = max(float(inner[0]), float(outer[0]))
    y0 = max(float(inner[1]), float(outer[1]))
    x1 = min(float(inner[2]), float(outer[2]))
    y1 = min(float(inner[3]), float(outer[3]))
    inter = max(0.0, x1 - x0) * max(0.0, y1 - y0)
    area = max(0.0, (float(inner[2]) - float(inner[0])) * (float(inner[3]) - float(inner[1])))
    return inter / area if area > 0 else 0.0


def _cluster_rows(raw_blocks: list[dict]) -> list[dict]:
    """Agrupa fragmentos de línea de distintos bloques en filas visuales."""
    fragments = []
    for block in raw_blocks:
        if block.get("type", 0) != 0:
            continue
        for line in block.get("lines", []):
            bbox = _bbox(line)
            if not bbox:
                continue
            spans = []
            for span in line.get("spans", []):
                text = _span_text(span)
                span_bbox = _bbox(span) or bbox
                if not text:
                    continue
                spans.append(
                    {
                        "text": text,
                        "font": _local_font(span),
                        "bbox": span_bbox,
                        "mono": bool(MONO_FONT_RE.search(_local_font(span))),
                    }
                )
            if not spans:
                continue
            height = max(1.0, bbox[3] - bbox[1])
            fragments.append(
                {
                    "bbox": bbox,
                    "y0": bbox[1],
                    "y1": bbox[3],
                    "yc": (bbox[1] + bbox[3]) / 2,
                    "height": height,
                    "spans": spans,
                }
            )
    if not fragments:
        return []
    fragments.sort(key=lambda item: (item["yc"], item["bbox"][0]))
    median_height = statistics.median(item["height"] for item in fragments)
    tolerance = max(3.0, median_height * 0.45)

    rows = []
    for _key, group in groupby(
        fragments, key=lambda item: round(item["yc"] / tolerance)
    ):
        group_list = list(group)
        spans = [span for item in group_list for span in item["spans"]]
        spans.sort(key=lambda span: (span["bbox"][0], span["bbox"][1]))
        y0 = min(item["y0"] for item in group_list)
        y1 = max(item["y1"] for item in group_list)
        x0 = min(item["bbox"][0] for item in group_list)
        x1 = max(item["bbox"][2] for item in group_list)
        rows.append(
            {
                "bbox": (x0, y0, x1, y1),
                "y0": y0,
                "y1": y1,
                "spans": spans,
                "height": max(1.0, median_height),
            }
        )
    # Reordenar por y real (el redondeo puede agrupar filas cercanas).
    rows.sort(key=lambda row: (row["y0"], row["bbox"][0]))

    # Fusionar filas que cayeron en cubos contiguos pero se solapan en y.
    merged_rows = []
    for row in rows:
        if merged_rows and row["y0"] <= merged_rows[-1]["y1"] - 1.0:
            prev = merged_rows[-1]
            prev["spans"].extend(row["spans"])
            prev["spans"].sort(key=lambda span: (span["bbox"][0], span["bbox"][1]))
            prev["bbox"] = (
                min(prev["bbox"][0], row["bbox"][0]),
                min(prev["bbox"][1], row["bbox"][1]),
                max(prev["bbox"][2], row["bbox"][2]),
                max(prev["bbox"][3], row["bbox"][3]),
            )
            prev["y0"] = prev["bbox"][1]
            prev["y1"] = prev["bbox"][3]
        else:
            merged_rows.append(row)
    return merged_rows


def _analyze_row(row: dict) -> dict:
    spans = row["spans"]
    first_nonempty_index = next(
        (i for i, span in enumerate(spans) if span["text"].strip()), None
    )
    line_no = None
    number_span = None
    content_spans = list(spans)
    if first_nonempty_index is not None:
        candidate = spans[first_nonempty_index]
        numeric = candidate["text"].strip().rstrip(".:")
        if numeric.isdigit() and 1 <= len(numeric) <= 4:
            # Es número de línea si hay contenido a su derecha o si es una
            # línea en blanco numerada (sin otro texto en la fila).
            other_spans = spans[first_nonempty_index + 1:]
            has_content_right = any(
                span["text"].strip() and span["bbox"][0] > candidate["bbox"][2] - 1
                for span in other_spans
            )
            if has_content_right or not any(span["text"].strip() for span in other_spans):
                line_no = int(numeric)
                number_span = candidate
                content_spans = spans[:first_nonempty_index] + other_spans
    content_spans = [
        span for span in content_spans
        if not (number_span is not None and span is number_span)
    ]
    nonempty = [span for span in content_spans if span["text"].strip()]
    text_joined = "".join(span["text"] for span in nonempty).strip()
    nonspace_chars = sum(len(span["text"].replace(" ", "")) for span in content_spans)
    mono_chars = sum(
        len(span["text"].replace(" ", ""))
        for span in content_spans
        if span["mono"]
    )
    mono_ratio = mono_chars / max(1, nonspace_chars) if nonspace_chars else 0.0
    has_keyword = bool(CODE_KEYWORD_RE.search(text_joined))
    is_comment = bool(COMMENT_PREFIX_RE.match(text_joined))
    has_line_number = line_no is not None
    candidate = False
    if has_line_number:
        # Listados numerados (VHDL de 339): código monoespaciado, comentarios
        # con otra tipografía o líneas en blanco entre líneas. No basta una
        # palabra clave para evitar falsos positivos en listas numeradas.
        if not text_joined or mono_ratio >= 0.35 or is_comment:
            candidate = True
    elif mono_ratio >= 0.6 and (has_keyword or len(text_joined.split()) <= 14):
        candidate = True
    elif mono_ratio >= 0.4 and has_keyword and len(text_joined.split()) <= 12:
        candidate = True
    return {
        "bbox": row["bbox"],
        "y0": row["y0"],
        "y1": row["y1"],
        "height": row["height"],
        "line_no": line_no,
        "content_spans": [span for span in content_spans if span["text"].strip()],
        "text": text_joined,
        "mono_ratio": mono_ratio,
        "candidate": candidate,
        "mono": mono_ratio > 0,
    }


def _reconstruct_line(content_spans: list[dict], base_x: float, char_width: float) -> str:
    nonempty = [span for span in content_spans if span["text"].strip()]
    if not nonempty:
        return ""
    first_x = nonempty[0]["bbox"][0]
    indent = max(0, int(round((first_x - base_x) / max(0.1, char_width))))
    parts = [" " * indent]
    cursor_x = first_x
    for index, span in enumerate(nonempty):
        text = span["text"].replace("\u00a0", " ").replace("\u2019", "'").replace("\u2018", "'")
        if index == 0:
            parts.append(text)
            cursor_x = span["bbox"][2]
            continue
        gap = span["bbox"][0] - cursor_x
        spaces = max(0, int(round(gap / max(0.1, char_width)))) if gap > 0.5 else 0
        if spaces == 0 and gap > char_width * 0.35 and not "".join(parts).endswith((" ", "\t")):
            spaces = 1
        if spaces:
            parts.append(" " * spaces)
        parts.append(text)
        cursor_x = span["bbox"][2]
    return "".join(parts).rstrip()


def _guess_language(text: str) -> str:
    if VHDL_RE.search(text or ""):
        return "vhdl"
    folded = (text or "").lower()
    if re.search(r"\b(def|import|from|class)\b", folded) and ":" in folded:
        return "python"
    if re.search(r"\b(function|const|let|var|console\.log)\b", folded):
        return "javascript"
    if re.search(r"#include|int main\s*\(", folded):
        return "c"
    return ""


def _build_block(rows: list[dict]) -> dict | None:
    nonempty_rows = [row for row in rows if row.get("content_spans")]
    if not rows:
        return None
    if len(nonempty_rows) < 2:
        only = nonempty_rows[0] if nonempty_rows else None
        if not only or len(only.get("text") or "") < 10:
            return None
        if not (only.get("line_no") is not None or only.get("mono_ratio", 0) >= 0.6):
            return None

    # Anchura de carácter monoespaciada de la región.
    widths = []
    for row in rows:
        for span in row.get("content_spans") or []:
            text = span["text"]
            if not span.get("mono") or not text.strip():
                continue
            width = span["bbox"][2] - span["bbox"][0]
            if width > 0:
                widths.append(width / max(1, len(text)))
    char_width = statistics.median(widths) if widths else 5.0
    first_xs = [
        row["content_spans"][0]["bbox"][0]
        for row in rows
        if row.get("content_spans")
    ]
    base_x = min(first_xs) if first_xs else min(row["bbox"][0] for row in rows)
    lines = [_reconstruct_line(row.get("content_spans") or [], base_x, char_width) for row in rows]
    while lines and not lines[0].strip():
        lines.pop(0)
    while lines and not lines[-1].strip():
        lines.pop()
    if not lines:
        return None
    text = "\n".join(lines)
    bbox = (
        min(row["bbox"][0] for row in rows),
        min(row["bbox"][1] for row in rows),
        max(row["bbox"][2] for row in rows),
        max(row["bbox"][3] for row in rows),
    )
    line_numbers = [row["line_no"] for row in rows if row.get("line_no") is not None]
    return {
        "bbox": bbox,
        "text": text,
        "language": _guess_language(text),
        "lines": lines,
        "line_start": min(line_numbers) if line_numbers else None,
        "line_end": max(line_numbers) if line_numbers else None,
        "mono_ratio": max((row.get("mono_ratio", 0.0) for row in rows), default=0.0),
    }


def detect_code_blocks(raw_blocks: list[dict]) -> list[dict]:
    """Devuelve regiones de código detectadas en los bloques de una página."""
    rows = _cluster_rows(raw_blocks or [])
    if not rows:
        return []
    analyzed = [_analyze_row(row) for row in rows]
    blocks = []
    current: list[dict] = []
    prev: dict | None = None

    def flush():
        nonlocal current, prev
        if current:
            block = _build_block(current)
            if block:
                blocks.append(block)
        current = []
        prev = None

    for row in analyzed:
        if not row["candidate"]:
            flush()
            continue
        if prev is not None:
            height = max(prev.get("height") or 8.0, row.get("height") or 8.0)
            gap = row["y0"] - prev["y1"]
            if gap > max(height * 1.9, 12.0) or gap < -height * 1.5:
                flush()
        current.append(row)
        prev = row
    flush()
    return blocks


def split_code_blocks(blocks: list[dict]) -> tuple[list[dict], list[dict]]:
    """Separa las líneas de código de los bloques de texto de una página.

    Devuelve ``(regiones_codigo, bloques_restantes)``. Las regiones tienen
    ``bbox`` y el texto reconstruido; los bloques restantes conservan solo las
    líneas que no pertenecen a ningún bloque de código.
    """
    regions = detect_code_blocks(blocks)
    if not regions:
        return [], blocks
    remaining = []
    for block in blocks:
        if block.get("type", 0) != 0:
            remaining.append(block)
            continue
        kept_lines = []
        removed_any = False
        for line in block.get("lines", []):
            line_bbox = _bbox(line)
            inside = False
            if line_bbox:
                for region in regions:
                    ratio = _overlap_ratio(line_bbox, region["bbox"])
                    cx = (line_bbox[0] + line_bbox[2]) / 2
                    cy = (line_bbox[1] + line_bbox[3]) / 2
                    bx0, by0, bx1, by1 = region["bbox"]
                    center_inside = (
                        bx0 - 2 <= cx <= bx1 + 2 and by0 - 2 <= cy <= by1 + 2
                    )
                    if ratio >= 0.45 or center_inside:
                        inside = True
                        break
            if inside:
                removed_any = True
            else:
                kept_lines.append(line)
        if not removed_any:
            remaining.append(block)
        elif kept_lines:
            new_block = dict(block)
            new_block["lines"] = kept_lines
            box = _bbox({"bbox": kept_lines[0].get("bbox")})
            boxes = [_bbox(line) for line in kept_lines if _bbox(line)]
            if boxes:
                new_block["bbox"] = (
                    min(b[0] for b in boxes),
                    min(b[1] for b in boxes),
                    max(b[2] for b in boxes),
                    max(b[3] for b in boxes),
                )
            remaining.append(new_block)
    return regions, remaining


def render_code_html(
    code: str,
    *,
    language: str = "",
    block_id: str = "",
    caption: str = "",
    scrollable: bool = False,
) -> str:
    """Renderiza un bloque de código accesible con ``<pre><code>``."""
    text = str(code or "").replace("\r\n", "\n").replace("\r", "\n")
    text = text.strip("\n")
    escaped = html_lib.escape(text, quote=False)
    lang_class = ""
    if language:
        safe_lang = re.sub(r"[^A-Za-z0-9_-]+", "-", language).strip("-")
        if safe_lang:
            lang_class = ' class="language-%s"' % safe_lang
    pre_attr = ""
    if block_id and not caption:
        pre_attr = ' id="%s"' % html_lib.escape(block_id, quote=True)
    pre_html = "<pre%s><code%s>%s\n</code></pre>" % (pre_attr, lang_class, escaped)
    if caption:
        caption_id = "%s-caption" % block_id if block_id else ""
        cap_attr = ' id="%s"' % html_lib.escape(caption_id, quote=True) if caption_id else ""
        fig_id = ' id="%s"' % html_lib.escape(block_id, quote=True) if block_id else ""
        cap_html = "<figcaption%s>%s</figcaption>" % (
            cap_attr,
            html_lib.escape(caption, quote=False),
        )
        if scrollable:
            label_attr = (
                ' aria-labelledby="%s"' % html_lib.escape(caption_id, quote=True)
                if caption_id
                else ' aria-label="Listado de código"'
            )
            body = (
                '<div class="code-scroll" role="region"%s tabindex="0">\n%s\n</div>'
                % (label_attr, pre_html)
            )
        else:
            body = pre_html
        return (
            '<figure class="codigo"%s>\n%s\n%s\n</figure>\n'
            % (fig_id, cap_html, body)
        )
    if scrollable:
        return (
            '<div class="code-scroll" role="region" aria-label="Listado de código" '
            'tabindex="0">\n%s\n</div>\n' % pre_html
        )
    return pre_html + "\n"
