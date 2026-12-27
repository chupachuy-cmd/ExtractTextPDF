"""Pipeline de renderizado HTML (inline, párrafos, listas, bloques).

Extraído de ``normalizer``; ``normalizer`` reexporta estas funciones para
mantener la compatibilidad.
"""

from __future__ import annotations

import html as html_lib
import re
import unicodedata

import pymupdf

from normalizer_citations import (
    _is_reference_block,
    _render_citation,
    _render_references,
)
from normalizer_images import _render_block_inner
from normalizer_math import (
    _attr_escape,
    _block_mode_size,
    _block_text,
    _escape,
    _line_mode_size,
    _seg_block,
    _semantic_html_attrs,
    _semantic_html_data_attrs,
    _wrap_siglo_romans,
    _wrap_subsup_unicode,
    is_bold,
    is_italic,
)
from pdf_page_utils import is_sc as _is_sc
from pdf_page_utils import page_dict as _page_dict
from rules import (
    BODY_FONT,
    CONTROL_RE,
    DOI_LINE_RE,
    EMAIL_RE,
    FOOTER_MARGIN,
    FOOTNOTE_ANCHOR_MAX_SIZE,
    FOOTNOTE_TOP,
    HEADER_BAND,
    HYPHEN_BREAK_RE,
    KEYWORDS_LABEL_RE,
    LIST_CLASS,
    LIST_MARKERS,
    NOTE_ASTERISK_RE,
    ROMAN_VALUES,
    SC_BLOCK_MIN_SIZE,
    SC_TOKEN,
    SMALL_TEXT_SIZE,
    SUBSUP_MAX_SIZE,
    SUBSUP_MIN_SHIFT,
    SUBSCRIPT_UNICODE,
    SUPERSCRIPT_UNICODE,
    TITLE_MIN_SIZE,
    TRANSCRIPTION_CITE_RE,
    TRANSCRIPTION_INDENT,
    TRANSCRIPTION_OFFSET,
    URL_FRAG_RE,
    URL_RE,
    is_bibliography_heading_text,
    is_known_matter_title,
)


def _clean_span_text(text):
    text = text.replace("\xa0", " ")
    text = CONTROL_RE.sub("", text)
    return text


def _clean_note_text(text):
    text = text.replace("\xa0", " ")
    text = CONTROL_RE.sub("", text)
    text = text.replace("\xad", "")
    return re.sub(r"\s+", " ", text).strip()


def _clean_url_text(text):
    return text.replace(" ", "").replace("\xa0", "").replace("\xad", "")


def _looks_like_url_continuation(token):
    """True si `token` parece la continuación de una URL cortada por un espacio."""
    if not token:
        return False
    if re.search(r"\.(?:pdf|asp|aspx|html?|xhtml|php|jpe?g|png|gif|docx?|xlsx?|zip)\b",
                 token, re.IGNORECASE):
        return True
    if "/" in token or "_" in token:
        return True
    if token[0].islower():
        return True
    if re.match(r"^[A-Z0-9]{2,}[.\-]\d", token):
        return True
    if re.match(r"^[A-Z]\d", token):
        return True
    if re.match(r"^[A-ZÁÉÍÓÚÑÜ][^\s,]*-[^\s,]+$", token):
        return True
    return False


# URL cortada por un salto de línea: ".../1/ Documento1.pdf" -> ".../1/Documento1.pdf".
_BROKEN_URL_FRAG_RE = re.compile(
    r"(?P<url>(?:https?://|www\.)[^\s<]*?)\s+(?P<cont>[A-Za-z0-9][^\s<]*)"
)


def _join_broken_url_fragments(html):
    """Recompone URLs que el PDF partió en dos líneas con un espacio interno.

    Solo une cuando el fragmento siguiente parece parte de la ruta (extensión,
    ``/``, ``_``, dígitos, etc.); si parece el inicio de otra referencia, se
    deja separado.
    """
    html = re.sub(r"h\s*t\s*t\s*p\s*s?\s*:\s*/\s*/", "https://", html, flags=re.IGNORECASE)
    html = re.sub(r"w\s*w\s*w\s*\.", "www.", html, flags=re.IGNORECASE)

    def _repl(m):
        cont = m.group("cont")
        if not _looks_like_url_continuation(cont):
            return m.group(0)
        return m.group("url") + cont

    return _BROKEN_URL_FRAG_RE.sub(_repl, html)


def _wrap_urls(html):
    def _repl(m):
        raw = html_lib.unescape(m.group("url"))
        # Un ';' seguido de espacio cierra la URL: es un separador de oración
        # (p. ej. "ORCID: https://…761X; correo electrónico: …"), no parte de la
        # URL. Sin este corte el patrón arrastra el texto posterior al ';'. El
        # texto recortado se devuelve tal cual para no perderlo.
        suffix = ""
        idx = raw.find("; ")
        if idx != -1:
            suffix = raw[idx:]
            raw = raw[:idx]
        url = _clean_url_text(raw).rstrip(".,;:)!")
        if not url:
            return m.group(0)
        prefix = ("www.", "doi.org", "orcid.org")
        href = "https://" + url if url.lower().startswith(prefix) else url
        return '<a href="%s">%s</a>' % (_attr_escape(href), _escape(url)) + suffix
    return URL_RE.sub(_repl, html)


_SPLIT_URL_LINK_RE = re.compile(
    r'(?P<open><a\s+href="(?P<href>[^"]+)"[^>]*>)(?P<text>[^<]*)(?P<close></a>)'
    r'\s+(?P<cont>[A-Za-z0-9][^\s<]*)'
)


def _repair_split_url_links(html):
    """Recompone un enlace cuya URL quedó partida antes del cierre del <a>."""
    def _repl(m):
        href = m.group("href")
        text = m.group("text")
        cont = m.group("cont")
        if not (href.endswith("/") or href.endswith("://")):
            return m.group(0)
        if not _looks_like_url_continuation(cont):
            return m.group(0)
        new_href = href + cont
        new_text = text + cont
        return "%s%s%s" % (
            '<a href="%s">' % _attr_escape(new_href),
            _escape(new_text),
            "</a>",
        )

    return _SPLIT_URL_LINK_RE.sub(_repl, html)


def _wrap_emails(html):
    def _repl(m):
        email = _clean_url_text(m.group("email")).rstrip(".,;:)!")
        if not email:
            return m.group(0)
        return '<a href="mailto:%s">%s</a>' % (_attr_escape(email), _escape(email))
    return EMAIL_RE.sub(_repl, html)


def _plain_subsup_unicode(text):
    """Traduce caracteres Unicode de sub/superíndice a su dígito ASCII plano.

    Se usa cuando el span completo ya va envuelto en <sub>/<sup> (por ser un
    span "bajado"/"elevado"), para no anidar dos etiquetas.
    """
    return "".join(
        SUBSCRIPT_UNICODE.get(c, SUPERSCRIPT_UNICODE.get(c, c)) for c in text
    )


def _strip_trailing_hyphen(html):
    if html.endswith("-"):
        return html[:-1]
    return re.sub(r"-(</[a-zA-Z][a-zA-Z0-9]*>)?$", r"\1", html)


def _remove_hyphenation_breaks(html):
    """Quita guiones de corte de palabra, excepto dentro de <a> (URLs/emails)."""
    parts = []
    pos = 0
    for m in re.finditer(r"<a\b[^>]*>.*?</a>", html, re.DOTALL):
        parts.append(HYPHEN_BREAK_RE.sub("", html[pos:m.start()]))
        parts.append(m.group(0))
        pos = m.end()
    parts.append(HYPHEN_BREAK_RE.sub("", html[pos:]))
    return "".join(parts)


def _render_inline_chars(chars, sc_flags, bold, italic):
    """Renderiza un span por caracteres, envolviendo glifos '.sc' en versalitas."""
    parts = []
    run = []
    run_sc = None

    def flush():
        if not run:
            return
        s = _wrap_subsup_unicode(_escape("".join(run)))
        if run_sc:
            parts.append('<span class="versalitas">%s</span>' % s)
        elif bold and italic:
            parts.append("<strong><em>%s</em></strong>" % s)
        elif bold:
            parts.append("<strong>%s</strong>" % s)
        elif italic:
            parts.append("<em>%s</em>" % s)
        else:
            parts.append(s)

    for ch, is_sc in zip(chars, sc_flags):
        c = _clean_span_text(ch.get("c", "")).replace("\xad", "")
        if not c:
            continue
        if run and is_sc != run_sc:
            flush()
            run = []
        if not run:
            run_sc = is_sc
        run.append(c)

    flush()
    return "".join(parts)


def _detect_subsup(spans):
    """Clasifica cada span de una línea como "sub", "sup" o None.

    Un sub/superíndice va en fuente menor y con la línea base desplazada
    respecto al texto principal: el subíndice baja (origin_y mayor) y el
    superíndice sube (origin_y menor). La línea base de referencia es la
    mediana del origin_y de los spans de tamaño normal de la línea.
    """
    tags = [None] * len(spans)
    if len(spans) < 2:
        return tags
    main = [
        s.get("_origin_y")
        for s in spans
        if (s.get("size", 0) or 0) > SUBSUP_MAX_SIZE and s.get("_origin_y") is not None
    ]
    if not main:
        return tags
    main_oy = sorted(main)[len(main) // 2]
    for i, s in enumerate(spans):
        oy = s.get("_origin_y")
        if oy is None or (s.get("size", 0) or 0) > SUBSUP_MAX_SIZE:
            continue
        shift = oy - main_oy
        if shift >= SUBSUP_MIN_SHIFT:
            tags[i] = "sub"
        elif shift <= -SUBSUP_MIN_SHIFT:
            tags[i] = "sup"
    return tags


def _note_back_id(note_id, used=None):
    """ID único para el ancla de retorno de una referencia a nota.

    Si una nota se cita varias veces, solo la primera conserva ``nota-N-back``;
    las siguientes reciben un sufijo para mantener IDs únicos. El enlace de
    retorno de la nota apunta siempre a la primera referencia.
    """
    base = "%s-back" % note_id
    if used is None:
        return base
    candidate = base
    suffix = 2
    while candidate in used:
        candidate = "%s-%d" % (base, suffix)
        suffix += 1
    used.add(candidate)
    return candidate


def _render_inline(span, note_ids, sub_sup=None, note_back_ids=None):
    text = _clean_span_text(span.get("text", "")).replace("\xad", "")
    if not text:
        return ""

    flags = span.get("flags", 0)
    size = span.get("size", 0)
    stripped = text.strip()

    # Spans solo-espacios (p. ej. espacio elevado tras un superíndice) se
    # conservan tal cual, sin envolver en <sub>/<sup>.
    if not stripped:
        return _escape(text)

    # Subíndice químico/matemático (p. ej. el '4' de 'CH4'). Va antes que la
    # ancla de nota para que un dígito subíndice no se confunda con una nota.
    if sub_sup == "sub":
        return "<sub>%s</sub>" % _plain_subsup_unicode(_escape(text))

    # Referencia a nota al pie (superíndice numérico), con enlace a la nota
    # y ancla de retorno. También se acepta un dígito pequeño sin bandera de
    # superíndice (algunos PDFs no la marcan, p. ej. cc324 pág. 112).
    if (
        stripped.isdigit()
        and stripped in note_ids
        and ((flags & 1) or size <= FOOTNOTE_ANCHOR_MAX_SIZE)
    ):
        note_id = note_ids[stripped]
        back_id = _note_back_id(note_id, note_back_ids)
        return ('<a class="header-notes" id="%s" href="#%s" '
                'aria-label="Ir a la nota %s" %s><sup>%s</sup></a>') % (
                    back_id, note_id, _escape(stripped),
                    _semantic_html_attrs("noteref", "a"),
                    _escape(stripped)
                )

    # Superíndice no ligado a nota (p. ej. el '3' de 'sp3').
    if sub_sup == "sup":
        return "<sup>%s</sup>" % _plain_subsup_unicode(_escape(text))

    # Sigla/romano en versalitas (small caps) por fuente 'SC'.
    if _is_sc(span):
        return '<span class="versalitas">%s</span>' % _escape(text)

    b = is_bold(span)
    i = is_italic(span)

    # Versalitas por glifos '.sc' (serif del cuerpo): render por caracteres.
    sc_flags = span.get("_sc_flags")
    chars = span.get("chars")
    if sc_flags is not None and chars:
        return _render_inline_chars(chars, sc_flags, b, i)

    text = _wrap_subsup_unicode(_escape(text))
    if b and i:
        return "<strong><em>%s</em></strong>" % text
    if b:
        return "<strong>%s</strong>" % text
    if i:
        return "<em>%s</em>" % text
    return text


_URL_RUN_RE = re.compile(r"(?:https?://|www\.|doi\.org|orcid\.org)[A-Za-z0-9._~:/?#\[\]@!$&'()*+,;=%\-]*")
_EMAIL_RUN_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+")
_URL_SAFE_RE = re.compile(r"^[A-Za-z0-9._~:/?#\[\]@!$&'()*+,;=%\-]+$")


def _merge_url_spans(spans):
    """Funde spans contiguos que son fragmentos de una misma URL/email.

    Algunos PDFs parten la URL en varios spans (p. ej. 'www.x' + '.' + 'com');
    las etiquetas <strong>/<em> de cada span rompen la URL y _wrap_urls no
    puede reconstruirla. Solo se funden spans del mismo estilo (fuente/tamaño)
    que solapan una URL/email detectada en el texto crudo de la línea.
    """
    if len(spans) < 2:
        return spans

    raw = "".join(s.get("text", "") for s in spans)
    ranges = [m.span() for m in _URL_RUN_RE.finditer(raw)]
    ranges += [m.span() for m in _EMAIL_RUN_RE.finditer(raw)]
    if not ranges:
        return spans

    offsets = []
    pos = 0
    for s in spans:
        n = len(s.get("text", ""))
        offsets.append((pos, pos + n))
        pos += n

    def _overlaps(a, b):
        return any(a < r1 and b > r0 for r0, r1 in ranges)

    def _frag(i):
        a, b = offsets[i]
        t = spans[i].get("text", "").strip()
        return bool(t) and bool(_URL_SAFE_RE.match(t)) and _overlaps(a, b)

    def _same_style(a, b):
        return a.get("font") == b.get("font") and a.get("size") == b.get("size")

    merged = []
    for i, s in enumerate(spans):
        if merged and _frag(i) and _frag(i - 1) and _same_style(merged[-1], s):
            prev = merged[-1]
            prev["text"] = prev["text"] + s.get("text", "")
            if prev.get("chars") and s.get("chars"):
                prev["chars"] = list(prev["chars"]) + list(s["chars"])
            if prev.get("_sc_flags") is not None and s.get("_sc_flags") is not None:
                prev["_sc_flags"] = list(prev["_sc_flags"]) + list(s["_sc_flags"])
            if "bbox" in prev and "bbox" in s:
                px0, py0, px1, py1 = prev["bbox"]
                sx0, sy0, sx1, sy1 = s["bbox"]
                prev["bbox"] = (min(px0, sx0), min(py0, sy0), max(px1, sx1), max(py1, sy1))
        else:
            merged.append(dict(s))
    return merged


def _render_paragraph(block, note_ids, cls=None, note_back_ids=None, keep_trailing_hyphen=False):
    lines = block.get("lines", [])
    rendered_lines = []
    for idx, line in enumerate(lines):
        spans = line.get("spans", [])
        raw = "".join(s.get("text", "") for s in spans)
        rstrip = raw.rstrip()

        join_next = rstrip.endswith("\xad")
        strip_hyphen = False
        if rstrip.endswith("-"):
            join_next = True
            # Conservar guion si es rango (dígito antes) o compuesto
            # (la siguiente línea empieza con mayúscula).
            keep = len(rstrip) >= 2 and rstrip[-2].isdigit()
            if not keep and idx + 1 < len(lines):
                nxt = "".join(s.get("text", "") for s in lines[idx + 1].get("spans", [])).lstrip()
                keep = bool(nxt) and nxt[0].isupper()
            elif not keep and idx + 1 == len(lines):
                # En palabras clave el guion puede ser una palabra partida
                # entre bloques o páginas; se conserva para poder unirla
                # después sin perder letras.
                keep = keep_trailing_hyphen
            strip_hyphen = not keep

        spans = _merge_url_spans(spans)
        sub_sup_tags = _detect_subsup(spans)
        line_html = "".join(
            _render_inline(s, note_ids, sub_sup_tags[i], note_back_ids) for i, s in enumerate(spans)
        ).strip()
        if strip_hyphen:
            line_html = _strip_trailing_hyphen(line_html)
        rendered_lines.append((line_html, join_next))

    out = ""
    breaks = {}
    for position, html_break in block.get("_page_breaks", []):
        breaks.setdefault(position, []).append(html_break)
    for idx, (line_html, _j) in enumerate(rendered_lines):
        if idx in breaks:
            out += "".join(breaks[idx])
        if idx == 0:
            out += line_html
        elif rendered_lines[idx - 1][1]:
            out += line_html
        else:
            out += " " + line_html

    out = _join_broken_url_fragments(out)
    out = _repair_split_url_links(_wrap_urls(out))
    out = _wrap_siglo_romans(_wrap_emails(out))
    tag = '<p class="%s">' % cls if cls else "<p>"
    return "%s%s</p>\n" % (tag, out)


def _heading_level(block):
    """Nivel de encabezado (2, 3 o 4) según el tamaño máximo de fuente."""
    spans = [s for line in block.get("lines", []) for s in line.get("spans", [])]
    size = max((s.get("size", 0) for s in spans), default=0)
    if size >= 12.5:
        return 2
    if size >= 10.5:
        return 3
    return 4


def _render_heading(block, chapter_id="seccion", counters=None, force_level=None):
    text = " ".join(
        _clean_span_text(s.get("text", "")).replace("\xad", "")
        for line in block.get("lines", [])
        for s in line.get("spans", [])
    )
    text = re.sub(r"\s+", " ", text).strip()
    level = force_level if force_level else _heading_level(block)
    content = _wrap_subsup_unicode(_wrap_siglo_romans(_escape(text)))
    if counters is None:
        return "<h%d>%s</h%d>\n" % (level, content, level)

    if level == 2:
        counters["h2"] += 1
        counters["h3"] = 0
        counters["h4"] = 0
        hid = "%s-%d" % (chapter_id, counters["h2"])
        eff = 2
    elif level == 3:
        if counters["h2"] == 0:
            # h3 antes del primer h2 (p. ej. "Resumen"): se promueve a nivel h2.
            level = 2
            counters["h2"] += 1
            counters["h3"] = 0
            counters["h4"] = 0
            hid = "%s-%d" % (chapter_id, counters["h2"])
            eff = 2
        else:
            counters["h3"] += 1
            counters["h4"] = 0
            hid = "%s-%d-%d" % (chapter_id, counters["h2"], counters["h3"])
            eff = 3
    else:
        if counters["h3"] == 0:
            # h4 antes de su h3: se promueve a nivel h3.
            level = 3
            counters["h3"] += 1
            counters["h4"] = 0
            hid = "%s-%d-%d" % (chapter_id, counters["h2"], counters["h3"])
            eff = 3
        else:
            counters["h4"] += 1
            hid = "%s-%d-%d-%d" % (chapter_id, counters["h2"], counters["h3"], counters["h4"])
            eff = 4
    if "headings" in counters:
        counters["headings"].append((eff, hid, text))
    return "<h%d id=\"%s\">%s</h%d>\n" % (level, hid, content, level)


def _normalize_heading_text(text):
    t = unicodedata.normalize("NFKD", text)
    t = "".join(c for c in t if not unicodedata.combining(c))
    return t.strip().lower()


def _is_bibliography_text(text):
    """True si el texto es un encabezado de bibliografía homologado."""
    return is_bibliography_heading_text(text)


def _is_bibliography_heading(frag):
    m = re.match(r"^<h([234])(?:\s[^>]*)?>(.*?)</h\1>\s*$", frag, re.DOTALL)
    if not m:
        return False
    return _is_bibliography_text(re.sub(r"<[^>]+>", "", m.group(2)))


def _wrap_bibliography(frags):
    for i, frag in enumerate(frags):
        if not _is_bibliography_heading(frag):
            continue

        heading = frag
        rest = frags[i + 1:]
        if not all(
            _PAGEBREAK_SPAN_RE.match(item)
            or (item.strip().startswith('<p class="referencia">')
                and item.strip().endswith("</p>"))
            for item in rest
        ):
            # Estructura no reconocida: se conserva el contenedor sin lista
            # para no romper el orden de lectura.
            attrs = _semantic_html_data_attrs("bibliography", "div")
            return frags[:i] + ['<div class="bibliografia" %s>\n' % attrs] + frags[i:] + ['</div>\n']

        items = []
        pending_breaks = []
        for item in rest:
            if _PAGEBREAK_SPAN_RE.match(item):
                pending_breaks.append(item)
                continue
            text = item.strip()
            inner = text[len('<p class="referencia">'):-len("</p>")]
            attrs = _semantic_html_attrs("biblioentry", "li")
            li = '<li %s>' % attrs
            if pending_breaks:
                li += "".join(pending_breaks)
                pending_breaks = []
            li += '<p class="referencia">%s</p></li>\n' % inner
            items.append(li)

        if not items:
            attrs = _semantic_html_data_attrs("bibliography", "div")
            return frags[:i] + ['<div class="bibliografia" %s>\n' % attrs] + frags[i:] + ['</div>\n']

        attrs = _semantic_html_attrs("bibliography", "div")
        out = ['<div class="bibliografia" %s>\n' % attrs, heading]
        out.append('<ol class="bibliografia-lista">\n')
        out.extend(items)
        out.append("</ol>\n")
        if pending_breaks:
            out.extend(pending_breaks)
        out.append("</div>\n")
        return frags[:i] + out
    return frags


# Párrafo de transcripción suelto y salto de página (puede separar dos
# párrafos transcriptos que pertenecen al mismo bloque).
_TRANSCRIPTION_P_RE = re.compile(r'^<p class="transcripcion">')
_PAGEBREAK_SPAN_RE = re.compile(r'^<span data-epub-type="pagebreak"')


def _pagebreak_span(page_number, chapter_id="seccion"):
    """Marca de página accesible (EPUB doc-pagebreak)."""
    return (
        '<span %s aria-label="Página %d" id="pag-%s-%d" title="%d"></span>'
        % (
            _semantic_html_attrs("pagebreak", "span"),
            page_number, _escape(chapter_id), page_number, page_number,
        )
    )


def _group_transcription_paragraphs(frags):
    """Agrupa dos o más párrafos de transcripción consecutivos.

    Regla de captura: un párrafo transcripto suelto se emite como
    ``<p class="transcripcion">``; dos o más seguidos (aunque los separe un
    salto de página) se envuelven en ``<div class="transcripcion">`` y sus
    párrafos pasan a ser ``<p>`` internos.
    """
    def is_trans(frag):
        return bool(_TRANSCRIPTION_P_RE.match(frag))

    def is_pagebreak(frag):
        return bool(_PAGEBREAK_SPAN_RE.match(frag))

    out = []
    i = 0
    n = len(frags)
    while i < n:
        if not is_trans(frags[i]):
            out.append(frags[i])
            i += 1
            continue

        run = [frags[i]]
        count = 1
        j = i + 1
        while j < n:
            if is_trans(frags[j]):
                run.append(frags[j])
                count += 1
                j += 1
            elif is_pagebreak(frags[j]) and j + 1 < n and is_trans(frags[j + 1]):
                run.append(frags[j])
                j += 1
            else:
                break

        if count >= 2:
            out.append('<div class="transcripcion">\n')
            for frag in run:
                if is_trans(frag):
                    out.append("<p>" + frag[len('<p class="transcripcion">'):])
                else:
                    out.append(frag)
            out.append("</div>\n")
        else:
            out.extend(run)
        i = j
    return out


# --------------------------------------------------------------------------- #
# Tablas
# --------------------------------------------------------------------------- #

def _block_last_line(block):
    lines = block.get("lines", [])
    if not lines:
        return ""
    return "".join(s.get("text", "") for s in lines[-1].get("spans", []))


def _block_first_line(block):
    lines = block.get("lines", [])
    if not lines:
        return ""
    return "".join(s.get("text", "") for s in lines[0].get("spans", []))


def _body_size(doc, start, end):
    """Tamaño de fuente del cuerpo: la moda de los spans no-bold.

    Prioriza la fuente del cuerpo configurada (MinionPro); si no aparece
    (p. ej. capítulos en otra fuente), cae a la moda global no-bold.
    """
    body_sizes = []
    fallback_sizes = []
    for page_index in range(start, end + 1):
        page = doc[page_index]
        for b in _page_dict(page).get("blocks", []):
            if b.get("type", 0) != 0:
                continue
            for line in b.get("lines", []):
                for s in line.get("spans", []):
                    f = s.get("font") or ""
                    size = round(s.get("size", 0), 1)
                    is_bold_font = ("Bold" in f) or ("Semibold" in f)
                    if BODY_FONT in f and not is_bold_font:
                        body_sizes.append(size)
                    elif not is_bold_font and "It" not in f and "Oblique" not in f and SC_TOKEN not in f:
                        fallback_sizes.append(size)
    if body_sizes:
        return round(max(set(body_sizes), key=body_sizes.count), 1)
    if fallback_sizes:
        return round(max(set(fallback_sizes), key=fallback_sizes.count), 1)
    return None


def _is_transcription(block, body_size):
    """True si el bloque es una cita/transcripción (~1pt menor que el cuerpo)."""
    if body_size is None:
        return False
    spans = [s for line in block.get("lines", []) for s in line.get("spans", [])]
    if not spans:
        return False
    sizes = [round(s.get("size", 0), 1) for s in spans]
    mode = max(set(sizes), key=sizes.count)
    if abs(mode - (body_size - TRANSCRIPTION_OFFSET)) > 0.3:
        return False
    fonts = [s.get("font") or "" for s in spans]
    return all(BODY_FONT in f and "Bold" not in f and "Semibold" not in f for f in fonts)


# --------------------------------------------------------------------------- #
# Citas / block quotes
# --------------------------------------------------------------------------- #

def _html_plain(inner):
    """Texto plano de un fragmento HTML, sin etiquetas ni entidades."""
    text = html_lib.unescape(re.sub(r"<[^>]+>", "", inner or ""))
    return re.sub(r"\s+", " ", text).strip()


def _is_keywords_html(inner):
    return bool(KEYWORDS_LABEL_RE.match(_html_plain(inner)))


def _keywords_continues(inner, nxt_inner):
    """True si `nxt_inner` continúa la lista de palabras clave de `inner`."""
    cur = _html_plain(inner).rstrip()
    nxt = _html_plain(nxt_inner).lstrip()
    if not cur or not nxt:
        return False
    # La lista ya cerró: no se absorbe el párrafo siguiente.
    if cur.endswith((".", "!", "?", "”", "»", '"', "'")):
        return False
    # Guion de palabra partida: "agro-" + "forestal".
    if cur.endswith(("-", "\xad")):
        return True
    # Tras coma, punto y coma o dos puntos la lista sigue.
    if cur.endswith((",", ";", ":")):
        return True
    # Continuación en minúscula o en cursiva (las palabras clave suelen ir
    # en cursiva y el párrafo de cuerpo, no).
    if nxt[0].islower():
        return True
    return nxt_inner.lstrip().startswith(("<em>", "<i>"))


def _merge_keyword_paragraphs(frags):
    """Une el párrafo de palabras clave con sus continuaciones.

    El PDF suele partir la lista en dos bloques (cambio de página, de
    tipografía o de palabra). El segundo bloque no empieza por «Palabras
    clave:», así que se unía como párrafo independiente.
    """
    out = []
    i = 0
    n = len(frags)
    while i < n:
        frag = frags[i]
        m = re.match(r"^(<p(?:\s[^>]*)?>)(.*)</p>\s*$", frag, re.S)
        if not m or not _is_keywords_html(m.group(2)):
            out.append(frag)
            i += 1
            continue
        open_tag, inner = m.group(1), m.group(2)
        j = i + 1
        while j < n:
            k = j
            pagebreaks = []
            while k < n and _PAGEBREAK_SPAN_RE.match(frags[k].strip()):
                pagebreaks.append(frags[k].strip())
                k += 1
            if k >= n:
                break
            nxt = re.match(r"^(<p(?:\s[^>]*)?>)(.*)</p>\s*$", frags[k], re.S)
            if not nxt or not _keywords_continues(inner, nxt.group(2)):
                break
            if _html_plain(inner).rstrip().endswith(("-", "\xad")):
                # Palabra partida: se quita el guion y no se añade espacio.
                inner = re.sub(r"[-‑](?=(?:<[^>]+>)*\s*$)", "", inner.rstrip())
                joiner = ""
            else:
                # Evita el doble espacio cuando el bloque ya traía uno antes
                # de cerrar la cursiva.
                inner = re.sub(r"\s+(?=</[^>]+>\s*$)", "", inner.rstrip())
                joiner = " "
            inner = inner.rstrip() + "".join(pagebreaks) + joiner + nxt.group(2).lstrip()
            j = k + 1
        out.append(open_tag + inner + "</p>\n")
        i = j
    return out


def _move_pagebreaks_before_headings(frags):
    """Evita una marca de página inmediatamente después de un encabezado.

    Si una página termina con un h1-h6 y la siguiente empieza con una marca,
    la marca se coloca antes del encabezado para que este abra la página nueva.
    """
    out = []
    for frag in frags:
        stripped = frag.strip()
        if _PAGEBREAK_SPAN_RE.match(stripped) and out:
            heading = out[-1]
            previous = heading.strip()
            if re.match(r"^<h[1-6][\s>]", previous) and re.search(
                r"</h[1-6]>\s*$", previous
            ):
                out.pop()
                out.append(frag)
                out.append(heading)
                continue
        out.append(frag)
    return out


def _chapter_opening_end(frags):
    """Índice del primer fragmento posterior al arranque del capítulo.

    El arranque es lo que va entre el <h1> y el primer subtítulo (h2-h4):
    ahí viven los epígrafes. Devuelve ``len(frags)`` si no hay subtítulos.
    """
    for index, frag in enumerate(frags):
        if re.match(r"\s*<h[2-4][\s>]", frag):
            return index
    return len(frags)


_TRANSCRIPTION_END_RE = re.compile(r"[.!?…»”\"')\]]$")


def _block_x0(block):
    """Sangría (x0) modal de las líneas de un bloque."""
    x0s = [round(line["bbox"][0], 1) for line in block.get("lines", [])]
    if not x0s:
        return None
    return max(set(x0s), key=x0s.count)


def _quote_continuation_after(cur, nxt_block):
    """True si `nxt_block` continúa la cita `cur` aunque arranque en mayúscula
    o tras punto: su primera línea conserva la sangría de la cita y el resto
    del bloque regresa a la sangría de cuerpo (la cita perdió tamaño/sangría
    a mitad de párrafo en el PDF).
    """
    tx0 = _block_x0(cur)
    lines = nxt_block.get("lines", [])
    if tx0 is None or len(lines) < 2:
        return False
    nx0 = lines[0]["bbox"][0]
    if abs(nx0 - tx0) > 2.0:
        return False
    body_x0s = [round(l["bbox"][0], 1) for l in lines[1:]]
    nbody = max(set(body_x0s), key=body_x0s.count)
    return nbody < tx0 - 2.0


def _merge_transcription_continuations(blocks, kinds, body_size):
    """Une una transcripción con el párrafo siguiente cuando la cita quedó
    partida a mitad de frase en el PDF.

    En algunos PDFs la cita pierde la sangría/tamaño reducido a mitad de
    párrafo, de modo que la continuación se extrae como párrafo de cuerpo
    normal (mismo tamaño, sin sangría). Se funde en un único
    <p class="transcripcion"> cuando la transcripción termina sin puntuación
    de cierre y el bloque siguiente empieza en minúscula, o cuando termina
    sin cierre y el bloque siguiente conserva la sangría de la cita en su
    primera línea (aunque empiece en mayúscula).
    """
    out_blocks = []
    out_kinds = []
    i = 0
    n = len(blocks)
    while i < n:
        cur = blocks[i]
        cur_kind = kinds[i]
        i += 1
        while (cur_kind == "paragraph"
               and (cur.get("_transcription") or _is_transcription(cur, body_size))
               and i < n
               and kinds[i] == "paragraph"
               and not _is_transcription(blocks[i], body_size)):
            t = _block_text(cur).rstrip()
            nxt = _block_text(blocks[i]).lstrip()
            ends_open = not _TRANSCRIPTION_END_RE.search(t)
            lower_cont = bool(t and nxt and ends_open and nxt[0].islower())
            # La continuación por sangría solo aplica si la cita quedó abierta:
            # un cierre con punto, coma o referencia de página ("[p. 45]")
            # indica que el bloque siguiente ya es prosa del cuerpo.
            indented_cont = ends_open and _quote_continuation_after(cur, blocks[i])
            if not (lower_cont or indented_cont):
                break
            merged = dict(cur)
            merged["lines"] = list(cur.get("lines", [])) + list(blocks[i].get("lines", []))
            ax0, ay0, ax1, ay1 = cur["bbox"]
            bx0, by0, bx1, by1 = blocks[i]["bbox"]
            merged["bbox"] = (min(ax0, bx0), ay0, max(ax1, bx1), by1)
            merged["_transcription"] = True
            cur = merged
            i += 1
        out_blocks.append(cur)
        out_kinds.append(cur_kind)
    return out_blocks, out_kinds


def _block_continues(block, next_block):
    """True si el bloque continúa en el siguiente (guion, URL o sangría)."""
    # Un marcador de lista (a), 1., I., •) inicia un ítem nuevo, no una
    # continuación: evita pegar la intro o el ítem anterior con el marcador.
    if _text_marker(_block_first_line(next_block).lstrip()) is not None:
        return False
    a = _block_last_line(block).rstrip()
    if a.endswith(("\xad", "-")):
        return True
    if a.endswith(("./", ":")) and URL_FRAG_RE.search(a):
        b = _block_first_line(next_block).lstrip()
        return bool(b) and (b[0].islower() or b[0].isdigit())
    # Sangría (primera línea / francesa): la continuación empieza en minúscula
    # y conserva el mismo tamaño de fuente (evita pegar citas/encabezados).
    b = _block_first_line(next_block).lstrip()
    if b and b[0].islower() and _block_mode_size(block) == _block_mode_size(next_block):
        return True
    return False


def _merge_blocks(blocks):
    merged = []
    for b in blocks:
        if merged and _block_continues(merged[-1], b):
            prev = merged[-1]
            prev["lines"] = list(prev.get("lines", [])) + list(b.get("lines", []))
            px0, py0, px1, py1 = prev["bbox"]
            bx0, by0, bx1, by1 = b["bbox"]
            prev["bbox"] = (min(px0, bx0), py0, max(px1, bx1), by1)
        else:
            merged.append(dict(b))
    return merged


def _concat_blocks(a, b):
    c = dict(a)
    c["lines"] = list(a.get("lines", [])) + list(b.get("lines", []))
    ax0, ay0, ax1, ay1 = a["bbox"]
    bx0, by0, bx1, by1 = b["bbox"]
    # La posición se toma del bloque de la página actual (b), para que el
    # bloque fusionado se ordene correctamente en esa página.
    c["bbox"] = (min(ax0, bx0), by0, max(ax1, bx1), by1)
    return c


def _split_bibliography_heading(blocks):
    """Separa el encabezado de bibliografía ("Referencias") de las referencias.

    En algunos PDFs (p. ej. cc375) el encabezado y la primera referencia van en
    el mismo bloque; se parte en dos para que el encabezado se renderice como
    <h2> y las referencias como entradas individuales.
    """
    out = []
    for b in blocks:
        lines = b.get("lines", [])
        split_at = None
        for li, line in enumerate(lines):
            lt = "".join(s.get("text", "") for s in line.get("spans", [])).strip()
            if lt and is_bibliography_heading_text(lt):
                split_at = li
                break
        if split_at is None or split_at + 1 >= len(lines):
            out.append(b)
            continue
        head = _seg_block(b, lines[:split_at + 1])
        rest = _seg_block(b, lines[split_at + 1:])
        if _block_text(rest):
            out.append(head)
            out.append(rest)
        else:
            out.append(b)
    return out


def _block_kind(block, page_height, table_regions, figure_regions=None, biblio=None):
    """Clasifica un bloque: 'skip' | 'heading' | 'reference' | 'paragraph'.

    `biblio` (lista mutable [bool]) activa el modo bibliografía: una vez que se
    ha visto el encabezado "Referencias", los bloques de texto posteriores se
    consideran referencias aunque no usen la fuente/tamaño estándar.
    """
    lines = block.get("lines", [])
    if not lines:
        return "skip"
    x0, y0, x1, y1 = block["bbox"]
    if y1 < HEADER_BAND or y0 > page_height - FOOTER_MARGIN:
        return "skip"
    if any(r.intersects(pymupdf.Rect(block["bbox"])) for r in table_regions):
        return "skip"
    if figure_regions and any(r.intersects(pymupdf.Rect(block["bbox"])) for r in figure_regions):
        return "skip"
    spans_blk = [s for line in lines for s in line.get("spans", [])]
    if not spans_blk:
        return "skip"
    sizes = [s.get("size", 0) for s in spans_blk]
    max_size = max(sizes)
    if max_size <= SMALL_TEXT_SIZE:
        return "skip"
    raw = re.sub(r"\s+", " ", "".join(s.get("text", "") for s in spans_blk).replace("\xa0", " ")).strip()
    if not raw:
        return "skip"
    # Números de página sueltos ("121") no son párrafos ni referencias.
    if re.fullmatch(r"\d{1,4}", raw):
        return "skip"
    # Nota de autor (asteriscos al inicio) en la zona de notas: no es referencia
    # ni párrafo del cuerpo (se renderiza aparte en <aside class="notas">).
    if y0 >= FOOTNOTE_TOP and NOTE_ASTERISK_RE.match(raw):
        return "skip"
    if _is_reference_block(block):
        return "reference"
    if any(_is_sc(s) and (s.get("size") or 0) >= SC_BLOCK_MIN_SIZE for s in spans_blk):
        return "skip"
    if DOI_LINE_RE.match(raw):
        return "skip"
    if raw.lower() == "comunicacion-cientifica.com":
        return "skip"
    if is_bibliography_heading_text(raw):
        if biblio is not None:
            biblio[0] = True
        return "heading"
    if (
        is_known_matter_title(raw)
        and len(raw.split()) <= 12
        and (y0 < page_height * 0.35 or all(is_bold(s) for s in spans_blk))
    ):
        # Agradecimientos, Glosario, Anexos… después de Referencias no son
        # bibliografía: la lista de referencias termina aquí.
        if biblio is not None:
            biblio[0] = False
        return "heading"
    if max_size >= TITLE_MIN_SIZE:
        return "skip"
    if _is_heading_block(block):
        return "heading"
    if _is_reference_block(block):
        return "reference"
    if biblio is not None and biblio[0]:
        return "reference"
    return "paragraph"


def _is_heading_block(block):
    spans = [s for line in block.get("lines", []) for s in line.get("spans", [])]
    if not spans or not all(is_bold(s) for s in spans):
        return False
    text = _block_text(block)
    return bool(text) and len(text.split()) <= 15


def _is_keywords_block(block):
    """True si el bloque empieza por 'Palabras clave:', 'Keywords:', etc."""
    return bool(KEYWORDS_LABEL_RE.match(_block_text(block).strip()))


def _render_block(block, kind, note_ids, body_size, chapter_id="seccion", counters=None,
                  note_back_ids=None):
    force_biblio = 2 if _is_bibliography_text(_block_text(block)) else None
    if kind == "heading":
        return [_render_heading(block, chapter_id, counters, force_level=force_biblio)]
    if kind == "reference":
        return _render_references(block, note_ids, note_back_ids)
    if kind == "cite":
        return [_render_citation(block, note_ids, note_back_ids)]
    items = _split_list_items(block)
    if items:
        ltype = items[0][1][0]
        if ltype == "bullet" or len(items) >= 2:
            return [_render_list(items, note_ids, note_back_ids, block.get("_page_breaks"))]
    if _is_heading_block(block):
        return [_render_heading(block, chapter_id, counters, force_level=force_biblio)]
    keywords = _is_keywords_block(block)
    if keywords:
        cls = "mt-1 no-indent"
    else:
        cls = "transcripcion" if (block.get("_transcription") or _is_transcription(block, body_size)) else None
    return [_render_paragraph(
        block, note_ids, cls, note_back_ids, keep_trailing_hyphen=keywords
    )]


# --------------------------------------------------------------------------- #
# Figuras / imágenes
# --------------------------------------------------------------------------- #

def _roman_to_int(token):
    total = 0
    prev = 0
    for ch in reversed(token.upper()):
        v = ROMAN_VALUES.get(ch)
        if v is None:
            return None
        if v < prev:
            total -= v
        else:
            total += v
            prev = v
    return total


def _text_marker(text):
    """(tipo, valor_secuencial, fin_del_marcador) si el texto empieza con un marcador."""
    norm = text.replace("\xa0", " ")
    for ltype, rx in LIST_MARKERS:
        m = rx.match(norm)
        if not m:
            continue
        if ltype == "decimal":
            val = int(m.group(1))
        elif ltype in ("upper-alpha", "lower-alpha"):
            val = ord(m.group(1).upper()) - ord("A")
        elif ltype in ("upper-roman", "lower-roman"):
            val = _roman_to_int(m.group(1))
            if val is None:
                continue
        else:
            val = None
        return ltype, val, m.end()
    return None


def _line_norm(line):
    return "".join(s.get("text", "") for s in line.get("spans", [])).replace("\xa0", " ")


def _line_marker(line):
    """(tipo, valor_secuencial, fin_del_marcador) si la línea empieza con un marcador."""
    return _text_marker(_line_norm(line))


def _split_list_items(block):
    """Divide un bloque en sus ítems de lista. [] si el bloque no empieza con marcador.

    Devuelve ``(línea_inicial, marcador, bloque_del_ítem)``.
    """
    lines = block.get("lines", [])
    if not lines or _line_marker(lines[0]) is None:
        return []
    items = []
    cur_marker = None
    cur_lines = []
    cur_start = 0
    for index, line in enumerate(lines):
        m = _line_marker(line)
        if m is not None:
            if cur_lines:
                items.append((cur_start, cur_marker, _seg_block(block, cur_lines)))
            cur_marker = m
            cur_lines = [line]
            cur_start = index
        else:
            cur_lines.append(line)
    if cur_lines:
        items.append((cur_start, cur_marker, _seg_block(block, cur_lines)))
    return items


def _strip_marker(block, end_norm):
    lines = block.get("lines", [])
    spans = lines[0].get("spans", [])
    remaining = end_norm
    new_spans = []
    for s in spans:
        t = s.get("text", "")
        if remaining >= len(t):
            remaining -= len(t)
            continue
        if remaining > 0:
            ns = dict(s)
            ns["text"] = t[remaining:]
            if s.get("chars"):
                ns["chars"] = s["chars"][remaining:]
            if s.get("_sc_flags"):
                ns["_sc_flags"] = s["_sc_flags"][remaining:]
            new_spans.append(ns)
            remaining = 0
        else:
            new_spans.append(s)
    if new_spans:
        new_lines = [dict(lines[0])]
        new_lines[0]["spans"] = new_spans
        new_lines.extend(list(lines[1:]))
    else:
        new_lines = list(lines[1:])
    nb = dict(block)
    nb["lines"] = new_lines
    return nb


def _render_list(items, note_ids, note_back_ids=None, page_breaks=None):
    ltype = items[0][1][0]
    val = items[0][1][1]
    cls = LIST_CLASS.get(ltype)
    tag = "ul" if ltype == "bullet" else "ol"
    attrs = []
    if cls:
        attrs.append('class="%s"' % cls)
    if tag == "ol" and val is not None:
        start = val + 1 if ltype in ("upper-alpha", "lower-alpha") else val
        if start > 1:
            attrs.append('start="%d"' % start)
    open_tag = "<%s%s>\n" % (tag, (" " + " ".join(attrs)) if attrs else "")
    parts = [open_tag]
    breaks = sorted(page_breaks or [], key=lambda item: item[0])
    used = set()
    for start, marker, seg in items:
        prefix = []
        item_breaks = []
        end = start + max(0, len(seg.get("lines", [])) - 1)
        for index, (position, html) in enumerate(breaks):
            if index in used:
                continue
            if position <= start:
                prefix.append(html)
                used.add(index)
            elif start < position <= end:
                item_breaks.append((position - start, html))
                used.add(index)
        stripped = _strip_marker(seg, marker[2])
        stripped.pop("_page_breaks", None)
        if item_breaks:
            removed = max(0, len(seg.get("lines", [])) - len(stripped.get("lines", [])))
            stripped["_page_breaks"] = [
                (max(0, position - removed), html)
                for position, html in item_breaks
            ]
        # Transcripción solo en listas de viñetas (no en listas numeradas/letradas,
        # que suelen ser descripciones: p. ej. las "dimensiones" de cc433).
        is_trans = (
            ltype == "bullet"
            and seg["bbox"][0] >= TRANSCRIPTION_INDENT
            and TRANSCRIPTION_CITE_RE.search(_block_text(stripped))
        )
        li_cls = ' class="transcripcion"' if is_trans else ""
        parts.append(
            "<li%s>%s%s</li>\n"
            % (li_cls, "".join(prefix), _render_block_inner(stripped, note_ids, note_back_ids))
        )
    # Marcas que caen después del último ítem.
    for index, (_position, html) in enumerate(breaks):
        if index not in used:
            parts.append(html)
    parts.append("</%s>\n" % tag)
    return "".join(parts)


def _lists_continue(a, b):
    """True si `b` continúa la lista de `a` (mismo tipo y valor secuencial)."""
    items_a = _split_list_items(a)
    items_b = _split_list_items(b)
    if not items_a or not items_b:
        return False
    type_a = items_a[0][1][0]
    type_b = items_b[0][1][0]
    if type_a != type_b:
        return False
    if type_a == "bullet":
        return True
    return items_b[0][1][1] == items_a[-1][1][1] + 1


def _group_lines_into_units(lines):
    """Agrupa líneas en unidades: (marcador_o_None, [líneas]).

    Un marcador inicia un ítem solo si es bullet o forma parte de una secuencia
    (vecino del mismo tipo con valor ±1), para no partir párrafos por falsos
    positivos (p. ej. "siglo xxi", "H. Ayuntamiento"). Dentro de un ítem, una
    línea sin marcador continúa si está a distinta sangría o (misma sangría y
    minúscula); si está al mismo nivel y empieza en mayúscula, inicia prosa.
    En prosa, una línea que empieza en mayúscula inicia un párrafo nuevo.
    """
    n = len(lines)
    markers = [_line_marker(line) for line in lines]

    # Determina qué marcadores son "reales". Los bullets y decimales se toman
    # siempre (fiables); letras y romanos solo si forman secuencia, para no
    # partir párrafos por falsos positivos (p. ej. "siglo xxi", "H. Ayuntamiento").
    real = [False] * n
    for i in range(n):
        m = markers[i]
        if m is None:
            continue
        if m[0] in ("bullet", "decimal"):
            real[i] = True
            continue
        j = i + 1
        while j < n and markers[j] is None:
            j += 1
        if j < n and markers[j] is not None and markers[j][0] == m[0] and markers[j][1] == m[1] + 1:
            real[i] = True
            continue
        k = i - 1
        while k >= 0 and markers[k] is None:
            k -= 1
        if k >= 0 and markers[k] is not None and markers[k][0] == m[0] and markers[k][1] == m[1] - 1:
            real[i] = True
            continue

    units = []
    cur_marker = None
    cur_lines = []
    cur_marker_x0 = None
    prev_x0 = None
    prev_size = None
    prev_bold = False
    for i, line in enumerate(lines):
        m = markers[i] if real[i] else None
        if m is not None:
            if cur_lines:
                units.append((cur_marker, cur_lines))
            cur_marker = m
            cur_lines = [line]
            cur_marker_x0 = line["bbox"][0]
        elif cur_marker is not None:
            same = abs(line["bbox"][0] - cur_marker_x0) <= 2.0
            text = _line_norm(line).lstrip()
            if same and text and text[0].isupper():
                units.append((cur_marker, cur_lines))
                cur_marker = None
                cur_marker_x0 = None
                cur_lines = [line]
            else:
                cur_lines.append(line)
        else:
            text = _line_norm(line).lstrip()
            line_bold = bool(line.get("spans")) and all(is_bold(s) for s in line.get("spans", []))
            line_size = _line_mode_size(line)
            new_para = (
                cur_lines
                and text
                and (
                    (text[0].isupper() and prev_x0 is not None and line["bbox"][0] - prev_x0 > 5.0)
                    or (prev_size is not None and line_size is not None and abs(line_size - prev_size) > 0.5)
                    or (text[0].isupper() and prev_bold and not line_bold)
                )
            )
            if not new_para and cur_lines and KEYWORDS_LABEL_RE.match(text):
                new_para = True
            # Una línea completa en negrita y corta (encabezado) inicia una
            # unidad propia, aunque esté pegada al cuerpo (p. ej. "Reflexión
            # final" en cc375). Solo la primera línea del encabezado (prev no
            # negrita) para no partir encabezados de varias líneas.
            if not new_para and cur_lines and line_bold and not prev_bold and 0 < len(text.split()) <= 15:
                new_para = True
            if new_para:
                units.append((None, cur_lines))
                cur_lines = [line]
            else:
                cur_lines.append(line)
        prev_x0 = line["bbox"][0]
        prev_size = _line_mode_size(line)
        prev_bold = bool(line.get("spans")) and all(is_bold(s) for s in line.get("spans", []))
    if cur_lines:
        units.append((cur_marker, cur_lines))
    return units


def _reflow_lists(blocks, kinds):
    """Reagrupa bloques 'paragraph' a nivel de línea.

    Separa prosa de ítems de lista y junta los ítems consecutivos del mismo
    tipo en un solo bloque, para que `_split_list_items` los detecte aunque
    PyMuPDF los haya repartido en varios bloques (sangría francesa).
    """
    new_blocks = []
    new_kinds = []
    i = 0
    n = len(blocks)
    while i < n:
        if kinds[i] != "paragraph":
            new_blocks.append(blocks[i])
            new_kinds.append(kinds[i])
            i += 1
            continue
        j = i
        group_lines = []
        while j < n and kinds[j] == "paragraph":
            group_lines.extend(blocks[j].get("lines", []))
            j += 1
        units = _group_lines_into_units(group_lines)
        k = 0
        while k < len(units):
            marker, ulines = units[k]
            if marker is None:
                new_blocks.append(_seg_block(blocks[i], ulines))
                new_kinds.append("paragraph")
                k += 1
            else:
                ltype = marker[0]
                combined = list(ulines)
                k += 1
                expected = None if ltype == "bullet" else marker[1] + 1
                while k < len(units) and units[k][0] is not None and units[k][0][0] == ltype:
                    if expected is not None and units[k][0][1] != expected:
                        break
                    combined.extend(units[k][1])
                    if expected is not None:
                        expected += 1
                    k += 1
                new_blocks.append(_seg_block(blocks[i], combined))
                new_kinds.append("paragraph")
        i = j
    return new_blocks, new_kinds


def _merge_reference_blocks(blocks, kinds):
    """Fusiona bloques 'reference' consecutivos en uno solo.

    Una referencia bibliográfica se reparte en varios bloques de PyMuPDF
    (la continuación empieza en mayúscula, por lo que _block_continues no la
    une). Al fusionarlos, _render_references puede volver a separar por autor.
    """
    out = []
    out_kinds = []
    for b, k in zip(blocks, kinds):
        if k == "reference" and out_kinds and out_kinds[-1] == "reference":
            prev = out[-1]
            prev["lines"] = list(prev.get("lines", [])) + list(b.get("lines", []))
            px0, py0, px1, py1 = prev["bbox"]
            bx0, by0, bx1, by1 = b["bbox"]
            prev["bbox"] = (min(px0, bx0), py0, max(px1, bx1), by1)
        else:
            out.append(dict(b))
            out_kinds.append(k)
    return out, out_kinds
