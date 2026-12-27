"""Localización y renderizado de tablas extraído de ``normalizer``.

``normalizer`` reexporta estas funciones para mantener la compatibilidad.
"""

from __future__ import annotations

import re

import pymupdf

from normalizer_math import (
    _block_text,
    _escape,
    _wrap_siglo_romans,
    _wrap_subsup_unicode,
    is_bold,
)
from rules import CONTROL_RE, TABLE_CAPTION_RE


def _text_in_rect(spans, rect):
    r = pymupdf.Rect(rect)
    out = ""
    for s in spans:
        sb = pymupdf.Rect(s["bbox"])
        cx = (sb.x0 + sb.x1) / 2
        cy = (sb.y0 + sb.y1) / 2
        if r.contains(pymupdf.Point(cx, cy)):
            out += s.get("text", "")
    out = out.replace("\xa0", " ").replace("\u2002", " ").replace("\u2009", " ")
    out = CONTROL_RE.sub("", out)
    out = out.replace("\xad", "")
    return re.sub(r"\s+", " ", out).strip()


def _text_in_rect_lines(spans, rect):
    """Igual que `_text_in_rect`, pero preserva los saltos de línea.

    Devuelve una lista de textos, uno por línea (agrupando spans por su y).
    Útil en tablas tipo "lista", donde cada celda tiene varios elementos
    apilados (p. ej. caracterización de encuestados).
    """
    r = pymupdf.Rect(rect)
    lines = []
    for s in spans:
        sb = pymupdf.Rect(s["bbox"])
        cx = (sb.x0 + sb.x1) / 2
        cy = (sb.y0 + sb.y1) / 2
        if not r.contains(pymupdf.Point(cx, cy)):
            continue
        t = s.get("text", "")
        t = t.replace("\xa0", " ").replace("\u2002", " ").replace("\u2009", " ")
        t = CONTROL_RE.sub("", t).replace("\xad", "")
        t = re.sub(r"\s+", " ", t).strip()
        if not t:
            continue
        y = round(s["bbox"][1], 1)
        if lines and abs(lines[-1][0] - y) <= 2.0:
            lines[-1] = (lines[-1][0], (lines[-1][1] + " " + t).strip())
        else:
            lines.append((y, t))
    return [t for _y, t in lines]


def _rect_has_bold(spans, rect):
    r = pymupdf.Rect(rect)
    for s in spans:
        sb = pymupdf.Rect(s["bbox"])
        cx = (sb.x0 + sb.x1) / 2
        cy = (sb.y0 + sb.y1) / 2
        if r.contains(pymupdf.Point(cx, cy)) and is_bold(s):
            return True
    return False


def _find_caption(blocks, table_bbox):
    best = None
    for b in blocks:
        x0, y0, x1, y1 = b["bbox"]
        if y1 > table_bbox.y0 + 3:
            continue
        raw = _block_text(b)
        if TABLE_CAPTION_RE.match(raw):
            if best is None or y1 > best["y1"]:
                best = {"text": raw, "y0": y0, "y1": y1, "block": b}
    return best


def _find_source(blocks, table_bbox):
    best = None
    for b in blocks:
        x0, y0, x1, y1 = b["bbox"]
        if y0 < table_bbox.y1 - 3:
            continue
        raw = _block_text(b)
        if raw.lower().startswith("fuente"):
            if best is None or y0 < best["y0"]:
                best = {"text": raw, "y0": y0, "y1": y1}
    return best


def _table_rulings(page, bbox, pad=12.0):
    """Rayado horizontal de una tabla: bordes de fila/columna y presencia.

    Devuelve (y_edges, x_edges, presence) o None si no hay rayado utilizable:
    - y_edges: coordenadas y de las líneas horizontales (bordes de fila).
    - x_edges: coordenadas x de los límites de columna.
    - presence: set de (índice_y, índice_col) donde la columna tiene línea
      horizontal en ese borde. Una ausencia en un borde interno indica una
      celda fusionada verticalmente (rowspan).
    """
    bx0, by0, bx1, by1 = bbox
    segs = []
    for dr in page.get_drawings():
        for it in dr.get("items", []):
            if it[0] != "l":
                continue
            p1, p2 = it[1], it[2]
            if abs(p1.y - p2.y) >= 0.5:
                continue  # solo horizontales
            y = (p1.y + p2.y) / 2
            x0 = min(p1.x, p2.x)
            x1 = max(p1.x, p2.x)
            if by0 - pad <= y <= by1 + pad and bx0 - pad <= x0 and x1 <= bx1 + pad:
                segs.append((y, x0, x1))
    if len(segs) < 3:
        return None

    ys = sorted({round(y, 1) for y, _x0, _x1 in segs})
    merged = []
    for y in ys:
        if merged and y - merged[-1] <= 1.5:
            merged[-1] = (merged[-1] + y) / 2
        else:
            merged.append(y)
    ys = merged

    xs_raw = sorted({round(x, 1) for _y, x0, x1 in segs for x in (x0, x1)})
    xs = []
    for x in xs_raw:
        if xs and x - xs[-1] <= 1.5:
            xs[-1] = (xs[-1] + x) / 2
        else:
            xs.append(x)
    if len(xs) < 3:
        return None  # sin separación de columnas por líneas; no hay rowspan

    # Solo se reconstruye si la retícula es limpia: cada línea horizontal debe
    # cubrir exactamente una columna. Un segmento que abarca varias columnas
    # indica celdas fusionadas horizontalmente (colspan), que este renderizador
    # no soporta (p. ej. formularios con rayado irregular); en ese caso se cae
    # al renderizado por celdas de `find_tables`.
    def _idx(x):
        return min(range(len(xs)), key=lambda i: abs(xs[i] - x))

    for _y, x0, x1 in segs:
        i0 = _idx(x0)
        i1 = _idx(x1)
        if abs(xs[i0] - x0) > 2.0 or abs(xs[i1] - x1) > 2.0 or i1 != i0 + 1:
            return None

    presence = set()
    for y, x0, _x1 in segs:
        yi = min(range(len(ys)), key=lambda i: abs(ys[i] - y))
        presence.add((yi, _idx(x0)))
    return ys, xs, presence


def _caption_text(caption, fallback="Tabla"):
    """Texto plano del caption, para el nombre accesible de la región."""
    if not caption:
        return fallback
    if caption.get("block") is not None:
        text = _block_text(caption["block"])
    else:
        text = caption.get("text") or ""
    text = re.sub(r"\s+", " ", text).strip()
    return text or fallback


def _table_caption_id(chapter_id, table_counter):
    table_counter[0] += 1
    safe_chapter = re.sub(r"[^A-Za-z0-9_.-]+", "-", chapter_id or "seccion")
    return "tabla-%s-%d" % (safe_chapter, table_counter[0])


def _external_table_header(spans, table_bbox, x_edges):
    """Recupera una fila de encabezado que quedó fuera del recuadro de la tabla.

    ``find_tables`` suele excluir la fila de títulos cuando no tiene línea
    superior (p. ej. Tabla 6.2 de cc448). Se busca texto en negrita en una
    banda de 30 pt inmediatamente encima de la tabla y se alinea por columnas.
    """
    if not x_edges or len(x_edges) < 3:
        return None
    top = pymupdf.Rect(table_bbox).y0
    band_top = top - 30.0
    band_bottom = top - 0.5
    cells = ["" for _ in range(len(x_edges) - 1)]
    filled = 0
    for c in range(len(x_edges) - 1):
        rect = (x_edges[c] + 0.5, band_top, x_edges[c + 1] - 0.5, band_bottom)
        text = _text_in_rect(spans, rect)
        if not text:
            continue
        if not _rect_has_bold(spans, rect):
            return None
        if len(text.split()) > 10:
            return None
        if text.lower().startswith("tabla "):
            return None
        # Une etiquetas apiladas ("NCP" + "Categoría" -> "NCP Categoría").
        text = re.sub(
            r"(?<=[A-ZÁÉÍÓÚÑ])(?=[A-ZÁÉÍÓÚÑ][a-záéíóúñ])", " ", text
        )
        cells[c] = text
        filled += 1
    return cells if filled >= 2 else None


def _render_ruled_table(spans, rulings, caption, source, note_ids=None,
                        chapter_id="seccion", table_counter=None,
                        table_bbox=None):
    """Renderiza una tabla con rayado, emitiendo `rowspan` en celdas fusionadas.

    Las celdas fusionadas verticalmente se detectan por la ausencia de línea
    horizontal en esa columna en los bordes internos de fila (p. ej. la columna
    "Orden" de la tabla 4.1 en cc448).
    """
    from normalizer import _render_block_inner

    if table_counter is None:
        table_counter = [0]
    y_edges, x_edges, presence = rulings
    n_rows = len(y_edges) - 1
    n_cols = len(x_edges) - 1
    if n_rows < 1 or n_cols < 1:
        return ""

    # Rowspan: filas consecutivas sin línea horizontal en la misma columna.
    rowspan = [[1] * n_cols for _ in range(n_rows)]
    for c in range(n_cols):
        for r in range(n_rows):
            k = r
            while k + 1 < n_rows and (k + 1, c) not in presence:
                k += 1
            rowspan[r][c] = k - r + 1

    # Una celda se emite solo si arranca su span (borde superior con línea).
    def _is_start(r, c):
        return r == 0 or (r, c) in presence

    # El texto se extrae sobre el rect completo del span: en una celda fusionada
    # verticalmente la etiqueta suele ir centrada (p. ej. "Hemíptera"), no en la
    # primera fila del grupo.
    grid = [["" for _ in range(n_cols)] for _ in range(n_rows)]
    bold = [[False for _ in range(n_cols)] for _ in range(n_rows)]
    for r in range(n_rows):
        for c in range(n_cols):
            if not _is_start(r, c):
                continue
            rs = rowspan[r][c]
            rect = (x_edges[c], y_edges[r], x_edges[c + 1], y_edges[r + rs])
            grid[r][c] = _text_in_rect(spans, rect)
            bold[r][c] = _rect_has_bold(spans, rect)

    header_rows = 0
    for r in range(n_rows):
        non_empty = [c for c in range(n_cols) if grid[r][c]]
        if non_empty and all(bold[r][c] for c in non_empty):
            header_rows += 1
        else:
            break
    external_header = None
    if header_rows == 0 and table_bbox is not None:
        external_header = _external_table_header(spans, table_bbox, x_edges)

    def _cell(cell):
        return _wrap_subsup_unicode(_wrap_siglo_romans(_escape(cell))) if cell else ""

    cap_text = _caption_text(caption)
    caption_id = _table_caption_id(chapter_id, table_counter) if caption else ""
    region_name = (
        'aria-labelledby="%s"' % _escape(caption_id)
        if caption_id
        else 'aria-label="%s"' % _escape(cap_text)
    )
    parts = ['<figure class="figure">\n',
             '<div class="table-scroll" role="region" tabindex="0" %s>\n'
             % region_name,
             '<table class="table">\n']
    if caption:
        if caption.get("block") is not None:
            cap_html = _render_block_inner(caption["block"], note_ids or {})
        else:
            cap_html = _wrap_subsup_unicode(_wrap_siglo_romans(_escape(caption["text"])))
        parts.append('<caption id="%s">%s</caption>\n' % (_escape(caption_id), cap_html))
    parts.append("<thead>\n")
    if external_header:
        parts.append("<tr>")
        for text in external_header:
            parts.append('<th scope="col">%s</th>' % _cell(text))
        parts.append("</tr>\n")
    for r in range(min(header_rows, n_rows)):
        parts.append("<tr>")
        for c in range(n_cols):
            if not _is_start(r, c):
                continue
            rs = rowspan[r][c]
            attr = ' rowspan="%d"' % rs if rs > 1 else ""
            parts.append('<th scope="col"%s>%s</th>' % (attr, _cell(grid[r][c])))
        parts.append("</tr>\n")
    parts.append("</thead>\n<tbody>\n")
    for r in range(header_rows, n_rows):
        parts.append("<tr>")
        for c in range(n_cols):
            if not _is_start(r, c):
                continue
            rs = rowspan[r][c]
            attr = ' rowspan="%d"' % rs if rs > 1 else ""
            if c == 0 and rs > 1:
                # Primera columna fusionada: etiqueta del grupo de filas
                # (p. ej. "Ortoptera" en la tabla 4.1 de cc448).
                parts.append('<th scope="rowgroup"%s>%s</th>' % (attr, _cell(grid[r][c])))
            else:
                parts.append('<td%s>%s</td>' % (attr, _cell(grid[r][c])))
        parts.append("</tr>\n")
    parts.append("</tbody>\n</table>\n</div>\n")
    if source:
        parts.append('<figcaption>%s</figcaption>\n' % _wrap_subsup_unicode(_wrap_siglo_romans(_escape(source["text"]))))
    parts.append("</figure>\n")
    return "".join(parts)


def _render_table(spans, page, table, caption, source, note_ids=None,
                  chapter_id="seccion", table_counter=None):
    from normalizer import _render_block_inner

    if table_counter is None:
        table_counter = [0]
    cells = list(table.cells)
    if not cells:
        return ""

    # Tabla con rayado horizontal: reconstruir la retícula y las fusiones
    # verticales (rowspan) a partir de las líneas, para no aplanar las celdas
    # fusionadas (p. ej. la columna "Orden" de la tabla 4.1 en cc448).
    rulings = _table_rulings(page, pymupdf.Rect(table.bbox))
    if rulings is not None:
        ruled = _render_ruled_table(
            spans, rulings, caption, source, note_ids, chapter_id, table_counter,
            table_bbox=pymupdf.Rect(table.bbox),
        )
        if ruled:
            return ruled

    # Reconstruir la retícula a partir de los bordes únicos de las celdas
    # (más robusto que confiar en row_count/col_count, que a veces no cuadra).
    y_edges = sorted({round(c[1], 1) for c in cells})
    x_edges = sorted({round(c[0], 1) for c in cells})
    n_rows = len(y_edges)
    n_cols = len(x_edges)

    def _row_col(c):
        r = min(range(n_rows), key=lambda i: abs(round(c[1], 1) - y_edges[i]))
        col = min(range(n_cols), key=lambda i: abs(round(c[0], 1) - x_edges[i]))
        return r, col

    grid = [["" for _ in range(n_cols)] for _ in range(n_rows)]
    bold = [[False for _ in range(n_cols)] for _ in range(n_rows)]
    for c in cells:
        r, col = _row_col(c)
        txt = _text_in_rect(spans, c)
        if txt:
            grid[r][col] = (grid[r][col] + " " + txt).strip() if grid[r][col] else txt
        if _rect_has_bold(spans, c):
            bold[r][col] = True

    # Filas de encabezado (celdas no vacías en negrita).
    header_rows = 0
    for r in range(n_rows):
        non_empty = [c for c in range(n_cols) if grid[r][c]]
        if non_empty and all(bold[r][c] for c in non_empty):
            header_rows += 1
        else:
            break
    external_header = None
    if header_rows == 0:
        external_header = _external_table_header(
            spans, pymupdf.Rect(table.bbox), x_edges
        )

    # Tabla tipo "lista": la primera columna es más corta que las demás, así que
    # sus celdas vacías quedan contiguas al final. En una grilla con celdas que
    # se envuelven, los vacíos quedan intercalados (no al final), y no es lista.
    empty_col0 = [r for r in range(n_rows) if not grid[r][0]]
    is_list = bool(empty_col0) and empty_col0 == list(range(n_rows - len(empty_col0), n_rows))

    def _cell_html(cell, header=False):
        # `cell` es una lista de líneas (tabla tipo lista) o un string (grilla).
        if isinstance(cell, list):
            if not cell:
                return ""
            if len(cell) == 1:
                return _wrap_subsup_unicode(_wrap_siglo_romans(_escape(cell[0])))
            if header:
                # Encabezado: etiqueta única que se envuelve; unir con espacio.
                return _wrap_subsup_unicode(_wrap_siglo_romans(_escape(" ".join(cell))))
            return "<ul>%s</ul>" % "".join(
                "<li>%s</li>" % _wrap_subsup_unicode(_wrap_siglo_romans(_escape(line)))
                for line in cell
            )
        return _wrap_subsup_unicode(_wrap_siglo_romans(_escape(cell))) if cell else ""

    if is_list:
        list_grid = [[[] for _ in range(n_cols)] for _ in range(n_rows)]
        for c in cells:
            r, col = _row_col(c)
            list_grid[r][col].extend(_text_in_rect_lines(spans, c))
        merged = []
        for r in range(n_rows):
            row = list_grid[r]
            if merged and not row[0] and merged[-1][0]:
                for col in range(n_cols):
                    if row[col]:
                        merged[-1][col].extend(row[col])
            else:
                merged.append([list(x) for x in row])
        rows = merged
    else:
        # Fusionar filas de continuación (primera columna vacía).
        merged = []
        for r in range(n_rows):
            row = grid[r]
            if merged and not row[0] and merged[-1][0]:
                for c in range(n_cols):
                    if row[c]:
                        merged[-1][c] = (merged[-1][c] + " " + row[c]).strip()
            else:
                merged.append(row[:])
        rows = merged

    cap_text = _caption_text(caption)
    caption_id = _table_caption_id(chapter_id, table_counter) if caption else ""
    region_name = (
        'aria-labelledby="%s"' % _escape(caption_id)
        if caption_id
        else 'aria-label="%s"' % _escape(cap_text)
    )
    parts = ['<figure class="figure">\n',
             '<div class="table-scroll" role="region" tabindex="0" %s>\n'
             % region_name,
             '<table class="table">\n']
    if caption:
        if caption.get("block") is not None:
            cap_html = _render_block_inner(caption["block"], note_ids or {})
        else:
            cap_html = _wrap_subsup_unicode(_wrap_siglo_romans(_escape(caption["text"])))
        parts.append('<caption id="%s">%s</caption>\n' % (_escape(caption_id), cap_html))
    parts.append("<thead>\n")
    if external_header:
        parts.append("<tr>")
        for text in external_header:
            parts.append('<th scope="col">%s</th>' % _cell_html(text, header=True))
        parts.append("</tr>\n")
    for r in range(min(header_rows, len(rows))):
        parts.append("<tr>")
        for cell in rows[r]:
            parts.append('<th scope="col">%s</th>' % _cell_html(cell, header=True))
        parts.append("</tr>\n")
    parts.append("</thead>\n<tbody>\n")
    for r in range(header_rows, len(rows)):
        parts.append("<tr>")
        for cell in rows[r]:
            parts.append("<td>%s</td>" % _cell_html(cell))
        parts.append("</tr>\n")
    parts.append("</tbody>\n</table>\n</div>\n")
    if source:
        parts.append('<figcaption>%s</figcaption>\n' % _wrap_subsup_unicode(_wrap_siglo_romans(_escape(source["text"]))))
    parts.append("</figure>\n")
    return "".join(parts)


