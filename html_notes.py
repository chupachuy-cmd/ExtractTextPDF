"""Autores y notas al pie: extracción de PyMuPDF y renderizado HTML.

Las funciones de renderizado importan ayudas de ``normalizer`` de forma
perezosa para evitar un ciclo de importación durante la carga inicial.
"""

from __future__ import annotations

import re

from pdf_page_utils import is_sc as _is_sc, page_dict as _page_dict
from rules import (
    AUTHOR_BOLD_FONT,
    AUTHOR_MARKER_RE,
    AUTHOR_NOTE_SIZE_MAX,
    CONTROL_RE,
    FIGURE_CAPTION_RE,
    FOOTER_MARGIN,
    FOOTNOTE_COMBINED_RE,
    FOOTNOTE_MARKER_TEXT_RE,
    FOOTNOTE_SUPERSCRIPT_MAX,
    FOOTNOTE_TOP,
    NOTE_ASTERISK_RE,
    NOTE_FONT,
    NOTE_FONT_SHORT,
    NOTE_MARKER_SIZE_MIN,
    NOTE_SIZE_MAX,
    NOTE_SIZE_MIN,
    SC_TOKEN,
    TABLE_CAPTION_RE,
)


def _clean_note_text(text):
    text = text.replace("\xa0", " ")
    text = CONTROL_RE.sub("", text)
    text = text.replace("\xad", "")
    return re.sub(r"\s+", " ", text).strip()


def _author_line(line):
    """(nombre, marcador) de una línea de autor, o (None, None).

    El marcador puede ser de asteriscos ("Nombre**") o numérico en superíndice
    ("Juan Vega Carreón1"), como en cc461. En el segundo caso solo se separa si
    el dígito final está en un span superíndice, para no cortar un número que
    forme parte del nombre.
    """
    spans = [s for s in line.get("spans", []) if s.get("text", "").strip()]
    text = "".join(s.get("text", "") for s in spans)
    text = re.sub(r"\s+", " ", text).strip()
    if not text:
        return None, None
    m = AUTHOR_MARKER_RE.match(text)
    if m:
        return m.group(1).strip(), m.group(2)

    marker_spans = []
    for s in reversed(spans):
        stripped = s.get("text", "").strip()
        if stripped.isdigit() and (
            (s.get("flags", 0) & 1)
            or s.get("size", 0) <= FOOTNOTE_SUPERSCRIPT_MAX
        ):
            marker_spans.insert(0, stripped)
            continue
        break
    if marker_spans:
        name = "".join(
            s.get("text", "")
            for s in spans[: len(spans) - len(marker_spans)]
        )
        name = re.sub(r"\s+", " ", name).strip()
        if name:
            return name, "".join(marker_spans)
    return text, None


def _extract_authors_sc(page):
    """Autores en versalitas (fuente 'SC'), p. ej. MyriadPro-Regular-SC700."""
    authors = []
    for block in _page_dict(page).get("blocks", []):
        if block.get("type", 0) != 0:
            continue
        spans = [s for line in block.get("lines", []) for s in line.get("spans", [])]
        if not any(SC_TOKEN in (s.get("font") or "") for s in spans):
            continue
        for line in block.get("lines", []):
            name, marker = _author_line(line)
            if name:
                authors.append((name, marker))
    return authors


def _extract_authors_bold(page):
    """Autores en negrita (p. ej. GillSans-Bold) cuando no hay versalitas."""
    authors = []
    for block in _page_dict(page).get("blocks", []):
        if block.get("type", 0) != 0:
            continue
        spans = [s for line in block.get("lines", []) for s in line.get("spans", [])]
        if not any(AUTHOR_BOLD_FONT in (s.get("font") or "") for s in spans):
            continue
        for line in block.get("lines", []):
            name, marker = _author_line(line)
            if name:
                authors.append((name, marker))
    return authors


def _extract_authors_caps(page):
    """Autores en MAYÚSCULAS con marcador superíndice (p. ej. 'LIZBETH …1').

    Cubre obras donde el autor no va en versalitas ni negrita, sino en la
    fuente de notas en mayúsculas seguida de un superíndice numérico.
    """
    authors = []
    for block in _page_dict(page).get("blocks", []):
        if block.get("type", 0) != 0:
            continue
        for line in block.get("lines", []):
            spans = line.get("spans", [])
            if not spans:
                continue
            sup_digits = [
                s.get("text", "").strip()
                for s in spans
                if (s.get("flags", 0) & 1) and s.get("text", "").strip().isdigit()
            ]
            if not sup_digits:
                continue
            fonts = {s.get("font") or "" for s in spans}
            if not any(
                NOTE_FONT in f
                and SC_TOKEN not in f
                and "Bold" not in f
                and "Semibold" not in f
                for f in fonts
            ):
                continue
            name = "".join(
                s.get("text", "")
                for s in spans
                if not (
                    (s.get("flags", 0) & 1)
                    and s.get("text", "").strip().isdigit()
                )
            )
            name = re.sub(r"\s+", " ", name).strip()
            if name and name.upper() == name and " " in name:
                authors.append((name, "".join(sup_digits)))
    return authors


def _extract_authors(page):
    """Autores de la primera página: lista de (nombre, marcador).

    El marcador puede ser de asteriscos ("Nombre**") o numérico en superíndice
    ("Nombre1", como en cc461).

    Regla condicional (en cascada):
    1. versalitas ('SC'); si no,
    2. negrita (GillSans-Bold); si no,
    3. MAYÚSCULAS con superíndice (fuente de notas).
    """
    return (
        _extract_authors_sc(page)
        or _extract_authors_bold(page)
        or _extract_authors_caps(page)
    )


def _append_note_fragment(cur, piece, is_sc):
    if not cur["fragments"]:
        cur["fragments"].append((piece, is_sc))
        return
    last_text, last_sc = cur["fragments"][-1]
    if cur["soft_end"] and last_sc == is_sc:
        # Guion de corte entre fragmentos en mayúsculas ("OR-CID" -> "ORCID"):
        # es una sigla partida por el salto de línea, no un compuesto con guion
        # (p. ej. "Sánchez-Colón" termina en minúscula y conserva el guion).
        if (
            last_text.endswith("-")
            and len(last_text) >= 2
            and last_text[-2].isupper()
            and piece[:1].isupper()
        ):
            last_text = last_text[:-1]
        cur["fragments"][-1] = (last_text + piece, is_sc)
    else:
        cur["fragments"].append((piece, is_sc))


def _page_footnotes(page, author_markers=()):
    """Notas al pie de una página.

    Devuelve (leading, notes):
    - leading: lista [(texto, is_sc, soft_end)] de fragmentos huérfanos
      (continuación de la nota de la página anterior, sin marcador propio).
    - notes: lista de dicts {"marker", "fragments", "soft_end"}.

    `author_markers` permite reconocer notas de autor con marcador numérico
    (p. ej. "1" en cc461) y aceptar su texto algo mayor que el de una nota
    numérica de cuerpo.
    """
    author_markers = set(author_markers)
    page_height = page.rect.height
    spans = []
    for block in _page_dict(page).get("blocks", []):
        if block.get("type", 0) != 0:
            continue
        for line in block.get("lines", []):
            ly0 = line["bbox"][1]
            if ly0 < FOOTNOTE_TOP or ly0 > page_height - FOOTER_MARGIN:
                continue
            line_spans = [s for s in line.get("spans", []) if s.get("text", "").strip()]
            if not line_spans:
                continue
            # Captions de tabla/figura (p. ej. "Tabla 2.1. …") caen en la zona y
            # tamaño de nota y no deben tratarse como continuación de una nota.
            line_text = "".join(s.get("text", "") for s in line_spans).strip()
            is_caption = bool(
                TABLE_CAPTION_RE.match(line_text)
                or FIGURE_CAPTION_RE.match(line_text)
            )
            lx0 = line["bbox"][0]
            for s in line_spans:
                spans.append((ly0, lx0, s, is_caption))
    spans.sort(key=lambda t: (t[0], t[1]))

    notes = []
    leading = []
    cur = None
    for _ly0, _lx0, s, is_caption in spans:
        if is_caption:
            continue
        text = s.get("text", "")
        size = s.get("size", 0)
        font = s.get("font") or ""
        stripped = text.strip()
        is_sc = _is_sc(s)

        # Etiqueta numérica de nota del cuerpo (superíndice al pie).
        if size <= FOOTNOTE_SUPERSCRIPT_MAX and stripped.isdigit():
            if cur is not None:
                notes.append(cur)
            cur = {
                "marker": stripped,
                "fragments": [],
                "soft_end": False,
                "author": stripped in author_markers,
            }
            continue

        # Nota con marcador y texto en un solo span ("1\t texto de la nota").
        m = FOOTNOTE_COMBINED_RE.match(stripped)
        if m:
            if cur is not None:
                notes.append(cur)
            first = _clean_note_text(m.group(2))
            cur = {
                "marker": m.group(1),
                "fragments": [(first, False)] if first else [],
                "soft_end": m.group(2).rstrip().endswith(("\xad", "-")),
                "author": m.group(1) in author_markers,
            }
            continue

        # Marcador numérico y texto en el mismo span separados por espacios
        # ("1 Doctor en…", cc391).
        m = FOOTNOTE_MARKER_TEXT_RE.match(stripped)
        if (
            m
            and NOTE_MARKER_SIZE_MIN <= size <= AUTHOR_NOTE_SIZE_MAX
            and NOTE_FONT_SHORT in font
        ):
            if cur is not None:
                notes.append(cur)
            first = _clean_note_text(m.group(2))
            cur = {
                "marker": m.group(1),
                "fragments": [(first, False)] if first else [],
                "soft_end": m.group(2).rstrip().endswith(("\xad", "-")),
                "author": m.group(1) in author_markers,
            }
            continue

        # Marcador de nota de autor (MyriadPro con asteriscos al inicio).
        m = NOTE_ASTERISK_RE.match(text)
        if (
            m
            and NOTE_MARKER_SIZE_MIN <= size <= AUTHOR_NOTE_SIZE_MAX
            and NOTE_FONT_SHORT in font
        ):
            if cur is not None:
                notes.append(cur)
            first = _clean_note_text(m.group(2))
            cur = {
                "marker": m.group(1),
                "fragments": [(first, False)] if first else [],
                "soft_end": m.group(2).rstrip().endswith(("\xad", "-")),
                "author": True,
            }
            continue

        # Texto de nota (versalitas o normal) sin marcador previo:
        # continuación de la nota de la página anterior.
        if cur is None:
            if NOTE_SIZE_MIN <= size <= NOTE_SIZE_MAX and NOTE_FONT_SHORT in font:
                piece = _clean_note_text(stripped)
                if piece:
                    leading.append(
                        (
                            piece,
                            is_sc,
                            stripped.rstrip().endswith(("\xad", "-")),
                        )
                    )
            continue

        # Sigla/romano en versalitas dentro de la nota.
        if is_sc:
            piece = _clean_note_text(stripped)
            if piece:
                _append_note_fragment(cur, piece, True)
            continue

        # Texto de nota normal. Las notas de autor aceptan un tamaño mayor.
        size_max = AUTHOR_NOTE_SIZE_MAX if cur.get("author") else NOTE_SIZE_MAX
        if NOTE_SIZE_MIN <= size <= size_max and NOTE_FONT_SHORT in font:
            piece = _clean_note_text(stripped)
            if piece:
                _append_note_fragment(cur, piece, False)
            cur["soft_end"] = stripped.rstrip().endswith(("\xad", "-"))

    if cur is not None:
        notes.append(cur)
    return leading, notes


def _collect_footnotes(doc, start, end, author_markers=()):
    notes = []
    for page_index in range(start, end + 1):
        leading, page_notes = _page_footnotes(doc[page_index], author_markers)
        if leading and notes:
            last = notes[-1]
            for piece, is_sc, soft_end in leading:
                _append_note_fragment(last, piece, is_sc)
                last["soft_end"] = soft_end
        notes.extend(page_notes)
    return [(n["marker"], n["fragments"]) for n in notes]


def _render_authors(authors, note_ids, note_back_ids=None):
    if not authors:
        return ""
    from normalizer import _escape, _note_back_id, _semantic_html_attrs

    parts = ['<div class="autores-doi">\n']
    for name, marker in authors:
        content = _escape(name)
        if marker:
            if marker in note_ids:
                content += (
                    '<a class="header-notes" id="%s" href="#%s" '
                    'aria-label="%s" %s><sup>%s</sup></a>'
                ) % (
                    _note_back_id(note_ids[marker], note_back_ids),
                    note_ids[marker],
                    _escape(_author_note_label(name)),
                    _semantic_html_attrs("noteref", "a"),
                    _escape(marker),
                )
            else:
                content += _escape(marker)
        parts.append('<p class="versalitas">%s</p>\n' % content)
    parts.append("</div>\n")
    return "".join(parts)


def _author_note_label(name="", back=False):
    """Nombre accesible de una referencia a nota de autor."""
    action = (
        "Volver a la referencia de la nota del autor"
        if back
        else "Ir a la nota del autor"
    )
    name = (name or "").strip()
    return "%s: %s" % (action, name) if name else action


def _render_notes(notes, note_ids, author_markers=(), back_note_ids=(), author_names=None):
    if not notes:
        return ""
    from normalizer import (
        _escape,
        _remove_hyphenation_breaks,
        _semantic_html_attrs,
        _wrap_emails,
        _wrap_siglo_romans,
        _wrap_subsup_unicode,
        _wrap_urls,
    )

    author_markers = set(author_markers)
    author_names = author_names or {}
    back_note_ids = set(back_note_ids)
    parts = [
        '<section class="notas" aria-label="Notas" %s>\n'
        % _semantic_html_attrs("endnotes", "section"),
        '<ol class="notas-lista">\n',
    ]
    for i, (marker, fragments) in enumerate(notes):
        note_id = note_ids.get(marker, "nota-%d" % (i + 1))
        body = " ".join(
            ('<span class="versalitas">%s</span>' % _escape(t)) if sc else _escape(t)
            for t, sc in fragments
        )
        # El número de una nota de cuerpo enlaza de regreso al texto.
        if (
            marker
            and marker.isdigit()
            and marker not in author_markers
            and note_id in back_note_ids
        ):
            marker_html = (
                '<sup><a href="#%s-back" '
                'aria-label="Volver a la referencia de la nota %s" '
                '%s>%s</a></sup>'
            ) % (
                note_id,
                _escape(marker),
                _semantic_html_attrs("backlink", "a"),
                _escape(marker),
            )
            content = ("%s %s" % (marker_html, body)).strip()
        elif marker and marker in author_markers and note_id in back_note_ids:
            marker_html = (
                '<sup><a href="#%s-back" '
                'aria-label="%s" '
                '%s>%s</a></sup>'
            ) % (
                note_id,
                _escape(_author_note_label(author_names.get(marker, ""), back=True)),
                _semantic_html_attrs("backlink", "a"),
                _escape(marker),
            )
            content = ("%s %s" % (marker_html, body)).strip()
        else:
            content = ("%s %s" % (marker, body)).strip() if marker else body
        content = _wrap_emails(_wrap_urls(content))
        content = _wrap_subsup_unicode(
            _wrap_siglo_romans(_remove_hyphenation_breaks(content))
        )
        parts.append('<li id="%s">%s</li>\n' % (note_id, content))
    parts.append("</ol>\n</section>\n")
    return "".join(parts)
