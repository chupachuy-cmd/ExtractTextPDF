"""Citas, referencias y bibliografía extraídas de ``normalizer``.

``normalizer`` reexporta estas funciones para mantener la compatibilidad.
Las funciones que necesitan ``_render_paragraph`` lo importan de forma
perezosa para evitar una importación circular.
"""

from __future__ import annotations

import html as html_lib
import re

from normalizer_math import _block_mode_size, _block_text, _escape
from rules import (
    NOTE_FONT,
    REF_ACRONYM_BOUNDARY_RE,
    REF_ACRONYM_YEAR_RE,
    REF_AUTHOR_START_RE,
    REF_BOUNDARY_RE,
    REF_CONJ_END_RE,
    REF_DASH_YEAR_RE,
    REF_END_PAGES_RE,
    REF_END_URL_RE,
    REF_INITIALS_END_RE,
    REF_INST_YEAR_RE,
    REF_START_NEG_RE,
    REF_YEAR_TOKEN_RE,
    REFERENCE_SIZE,
    REFERENCE_SIZE_TOL,
)


_CITE_OPEN = "“‘«\""
_CITE_CLOSE = "”’»\""
_CITE_MIN_CHARS = 60
# Una cita puede ser hasta 2 pt menor que el cuerpo; más pequeña suele ser
# tabla, pie de figura o término de búsqueda.
_CITE_MAX_SIZE_DROP = 2.0

# Autor después de la cita: "Salvador Allende", "— Allende", "(Allende, 1970)",
# "(Martina, comunicación personal, 2023)", "en Tribuna de la Bahía, 1994.".
_CITE_PAREN_AUTHOR_RE = re.compile(
    r"^\([^)]{2,140}\)\.?$"
)
_CITE_LABEL_RE = re.compile(r"^[A-ZÁÉÍÓÚÑÜ][^:]{1,60}:$")
_CITE_NAME_RE = re.compile(
    r"^(?:[A-ZÁÉÍÓÚÑÜ][\w'’.\-]+\s*){1,6}$"
)
_CITE_SOURCE_RE = re.compile(r"^(?:en|En|Fuente|Fuente:)\s+\S", re.IGNORECASE)
_CITE_YEAR_RE = re.compile(r"(?:19|20)\d{2}|comunicaci[oó]n personal", re.IGNORECASE)


def _is_citation_text(text):
    """True si el texto es un bloque entrecomillado apto para <div class=\"cite\">."""
    t = re.sub(r"\s+", " ", text or "").strip()
    if len(t) < _CITE_MIN_CHARS:
        return False
    t = t.rstrip(" .,;:")
    if not t or t[0] not in _CITE_OPEN or t[-1] not in _CITE_CLOSE:
        return False
    # Términos de búsqueda: “x” OR “y” OR “z”.
    if re.search(r"\bOR\b", t, re.IGNORECASE) and len(re.findall(r"[“«\"]", t)) >= 2:
        return False
    return True


def _citation_author(text):
    """Devuelve el texto de atribución si `text` parece autor/fuente de una cita."""
    t = re.sub(r"\s+", " ", text or "").strip()
    if not t:
        return None
    if re.match(r"^[—–-]\s*\S", t):
        return t
    if _CITE_PAREN_AUTHOR_RE.match(t) and _CITE_YEAR_RE.search(t):
        return t
    if _CITE_LABEL_RE.match(t) and len(t.split()) <= 8:
        return t
    if _CITE_NAME_RE.match(t) and len(t.split()) <= 6 and not t.endswith("."):
        return t
    if _CITE_SOURCE_RE.match(t) and len(t.split()) <= 12:
        return t
    return None


def _is_citation_block(block, body_size):
    """True si el bloque es una cita entrecomillada y no una tabla/búsqueda."""
    text = _block_text(block)
    if not _is_citation_text(text):
        return False
    size = _block_mode_size(block)
    if body_size is not None and size is not None and size < body_size - _CITE_MAX_SIZE_DROP:
        return False
    return True


def _split_inline_citations(frags, opening_end=None):
    """Separa una cita entrecomillada dentro de un <p> en <div class="cite">.

    Solo actúa sobre el arranque del capítulo (antes del primer subtítulo) y
    sobre párrafos que empiezan por la cita. Una cita incrustada en la prosa
    normal —«Como dice X: “…”»— nunca se convierte en bloque: las citas en
    bloque son epígrafes situados justo después del <h1>.

    `opening_end` es el índice del primer fragmento que ya no pertenece al
    arranque del capítulo; los fragmentos a partir de ahí se dejan intactos.
    Las citas que ocupan todo el bloque se resuelven en `_mark_citations`.
    """
    out = []
    for index, frag in enumerate(frags):
        if opening_end is not None and index >= opening_end:
            out.append(frag)
            continue
        if (
            not frag.startswith("<p")
            or 'class="cite"' in frag
            or 'class="referencia"' in frag
            or "“" not in frag
        ):
            out.append(frag)
            continue
        p_open = re.match(r"^<p(?:\s[^>]*)?>", frag)
        if not p_open or not frag.rstrip().endswith("</p>"):
            out.append(frag)
            continue
        open_tag = p_open.group(0)
        inner = frag[len(open_tag):].rstrip()[:-4]
        m = re.search(r"“([^”]{60,})”", inner)
        if not m:
            out.append(frag)
            continue

        before = inner[:m.start()].strip()
        quote = m.group(1)
        rest = inner[m.end():]
        # Cita dentro de una frase: es prosa normal, no block quote.
        if before:
            out.append(frag)
            continue

        author = None
        am = re.match(r"^\s*\(([^)]{2,140})\)\.?", rest)
        if am and _CITE_YEAR_RE.search(am.group(1)):
            author = re.sub(r"<[^>]+>", "", am.group(1)).strip()
            rest = rest[am.end():]
        else:
            dm = re.match(r"^\s*[—–-]\s*([^<]{2,80})", rest)
            if dm:
                author = re.sub(r"<[^>]+>", "", dm.group(1)).strip()
                rest = rest[dm.end():]
            else:
                sm = re.match(r"^\s*((?:en|En|Fuente:)\s+[^<]{2,120}\.)", rest)
                if sm:
                    author = re.sub(r"<[^>]+>", "", sm.group(1)).strip()
                    rest = rest[sm.end():]

        after = rest.strip()
        qtext = "“%s”" % quote
        if not author and len(quote) < 120:
            out.append(frag)
            continue
        if qtext.startswith("“¿") and qtext.rstrip().endswith("?”") and not author:
            out.append(frag)
            continue
        if not before and not after and not author:
            out.append(frag)
            continue

        out.append('<div class="cite">\n<p class="cite-text">%s</p>\n' % qtext)
        if author:
            out.append('<p class="cite-author">%s</p>\n' % _escape(author))
        out.append("</div>\n")
        if after:
            out.append("%s%s</p>\n" % (open_tag, after))
    return out


def _mark_citations(blocks, kinds, body_size, chapter_start=True):
    """Marca bloques de cita y consume el bloque de autor anterior o siguiente.

    Solo el arranque del capítulo —antes del primer subtítulo— admite citas en
    bloque: en estos libros el block quote es el epígrafe que va justo después
    del <h1>. En el resto de la prosa las comillas son citas textuales normales
    y deben quedar dentro del párrafo.

    Devuelve (blocks, kinds) con kind="cite" para la cita y kind="skip" para
    la atribución consumida.
    """
    out_blocks = list(blocks)
    out_kinds = list(kinds)
    if not chapter_start:
        return out_blocks, out_kinds
    limit = len(out_blocks)
    for i, kind in enumerate(out_kinds):
        if kind == "heading":
            limit = i
            break
    for i, block in enumerate(out_blocks):
        if i >= limit:
            break
        if out_kinds[i] != "paragraph":
            continue
        if not _is_citation_block(block, body_size):
            continue

        text = _block_text(block)
        before = None
        after = None

        if i > 0 and out_kinds[i - 1] in ("paragraph", "heading"):
            prev_text = _block_text(out_blocks[i - 1]).strip()
            if (
                prev_text.endswith(":")
                and len(prev_text.split()) <= 8
                and _citation_author(prev_text)
            ):
                before = prev_text
                out_kinds[i - 1] = "skip"

        if i + 1 < len(out_blocks) and before is None:
            nxt_text = _block_text(out_blocks[i + 1]).strip()
            author = _citation_author(nxt_text)
            if author:
                after = author
                out_kinds[i + 1] = "skip"

        # Preguntas de investigación entrecomilladas: sin autor no son citas.
        t = text.strip()
        if t.startswith(("¿", "¡")) and t.rstrip().endswith(("?", "!")) and not (before or after):
            continue

        # Cita suelta sin atribución: exigir longitud de block quote para no
        # confundir frases entrecomilladas de una tabla o de un listado.
        if not before and not after and len(t) < 120:
            continue

        block["_citation"] = {"before": before, "after": after}
        out_kinds[i] = "cite"
    return out_blocks, out_kinds


def _render_citation(block, note_ids, note_back_ids=None):
    """Renderiza una cita como <div class=\"cite\">."""
    from normalizer import _render_paragraph

    html = _render_paragraph(block, note_ids, None, note_back_ids).strip()
    if html.startswith("<p>") and html.endswith("</p>"):
        inner = html[3:-4]
    else:
        inner = html
    info = block.get("_citation") or {}
    parts = ['<div class="cite">\n']
    if info.get("before"):
        parts.append('<p class="cite-author">%s</p>\n' % _escape(info["before"]))
    parts.append('<p class="cite-text">%s</p>\n' % inner)
    if info.get("after"):
        parts.append('<p class="cite-author">%s</p>\n' % _escape(info["after"]))
    parts.append("</div>\n")
    return "".join(parts)


def _is_reference_block(block):
    """True si el bloque es bibliografía (fuente de notas ~10pt)."""
    spans = [s for line in block.get("lines", []) for s in line.get("spans", [])]
    if not spans:
        return False
    sizes = [round(s.get("size", 0), 1) for s in spans]
    mode = max(set(sizes), key=sizes.count)
    if abs(mode - REFERENCE_SIZE) > REFERENCE_SIZE_TOL:
        return False
    fonts = [s.get("font") or "" for s in spans]
    mode_font = max(set(fonts), key=fonts.count)
    return NOTE_FONT in mode_font


def _html_text_map(html):
    """Texto plano del HTML y mapa carácter -> posición en el HTML."""
    text = []
    positions = []
    i = 0
    n = len(html)
    while i < n:
        ch = html[i]
        if ch == "<":
            end = html.find(">", i)
            if end == -1:
                break
            i = end + 1
            continue
        if ch == "&":
            end = html.find(";", i)
            if end != -1 and end - i <= 10:
                entity = html[i:end + 1]
                for decoded in html_lib.unescape(entity):
                    text.append(decoded)
                    positions.append(i)
                i = end + 1
                continue
        text.append(ch)
        positions.append(i)
        i += 1
    return "".join(text), positions


def _looks_like_reference_start(text, pos):
    """True si en `pos` empieza una referencia bibliográfica nueva."""
    chunk = text[pos:pos + 400]
    if not chunk:
        return False
    if not (chunk[0].isupper() or chunk[0] in "—–-"):
        return False
    if REF_START_NEG_RE.match(chunk):
        return False
    year = REF_YEAR_TOKEN_RE.search(chunk[:300])
    if not year:
        return False
    if REF_DASH_YEAR_RE.match(chunk):
        return True
    if REF_AUTHOR_START_RE.match(chunk):
        return True
    m = REF_INST_YEAR_RE.match(chunk)
    if m:
        matched = m.group(0)
        # Un título seguido de otra firma ("… Springer Verlan. Cohen, E. R.
        # (1970)") o de otro título no es una institución.
        if re.search(r",\s*[A-ZÁÉÍÓÚÑÜ]\.", matched):
            return False
        if re.search(r"\.\s+[A-ZÁÉÍÓÚÑÜ]", matched):
            return False
        return True
    if REF_ACRONYM_YEAR_RE.match(chunk):
        return True
    return False


def _ends_reference(text):
    """True si `text` termina donde puede empezar otra referencia."""
    b = text.rstrip()
    if not b:
        return False
    if REF_CONJ_END_RE.search(b) or REF_INITIALS_END_RE.search(b):
        return False
    if b[-1] in r".!?»”\"')\]]":
        return True
    return bool(REF_END_URL_RE.search(b) or REF_END_PAGES_RE.search(b))


def _reference_split_positions(text):
    """Posiciones de inicio de referencias dentro de un texto plano."""
    positions = []
    for match in re.finditer(r"\s+", text):
        pos = match.end()
        if pos >= len(text):
            continue
        if not _ends_reference(text[:match.start()]):
            continue
        if not _looks_like_reference_start(text, pos):
            continue
        if positions and pos <= positions[-1]:
            continue
        positions.append(pos)
    return positions


def _split_reference_html(inner):
    """Divide el HTML de un bloque de bibliografía en referencias individuales."""
    text, index_map = _html_text_map(inner)
    positions = _reference_split_positions(text)
    if not positions:
        return [inner]
    cuts = [index_map[p] for p in positions if p < len(index_map)]
    parts = []
    last = 0
    for cut in cuts:
        parts.append(inner[last:cut])
        last = cut
    parts.append(inner[last:])
    return [part.strip() for part in parts if part.strip()]


def _render_references(block, note_ids, note_back_ids=None):
    """Renderiza un bloque de bibliografía dividiéndolo en referencias individuales."""
    from normalizer import _render_paragraph

    html = _render_paragraph(block, note_ids, note_back_ids=note_back_ids).strip()
    if html.startswith("<p>") and html.endswith("</p>"):
        html = html[3:-4]
    segments = _split_reference_html(html)
    if len(segments) <= 1:
        # Respaldo con las reglas históricas si el escáner no encontró cortes.
        refs = REF_BOUNDARY_RE.split(html)
        segments = [seg for ref in refs for seg in REF_ACRONYM_BOUNDARY_RE.split(ref)]
    out = []
    for ref in segments:
        ref = ref.strip()
        if not ref:
            continue
        plain = re.sub(r"<[^>]+>", "", ref).strip()
        # Números de página colados en la bibliografía.
        if re.fullmatch(r"\d{1,4}", plain):
            continue
        out.append('<p class="referencia">%s</p>\n' % ref)
    return out


