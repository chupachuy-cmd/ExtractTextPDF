"""Normalización de bloques/spans de PyMuPDF y generación de HTML limpio.

Las etiquetas resultantes son semánticas y limpias (sin tipos de letra ni
estilos): <h1>, <h2>, <p>, <strong>, <em>. Los autores van en
<p class="versalitas"> y las notas al pie en <aside class="notas">.

Los umbrales, fuentes y patrones se importan de `rules`.
"""

import html as html_lib
import io
import re
import unicodedata

import pymupdf
from PIL import Image, ImageFilter

from code_blocks import render_code_html, split_code_blocks
from mathml_builder import math_block_html, math_inline_html
from language_tagger import TagOptions, tag_html
from html_notes import (
    _author_line,
    _collect_footnotes,
    _extract_authors,
    _page_footnotes,
    _render_authors,
    _render_notes,
)
from pdf_page_utils import (
    clear_page_cache,
    is_sc as _is_sc,
    mupdf_quiet,
    page_dict as _page_dict,
    page_text as _page_get_text,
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


from epub_semantics import semantic_attrs


def _semantic_html_attrs(term, element):
    """Atributos HTML (data-epub-type + role) según la tabla central."""
    attrs = semantic_attrs(term, element, "html")
    return " ".join('%s="%s"' % (key, _escape(value)) for key, value in attrs.items())


def _semantic_html_data_attrs(term, element):
    """Solo ``data-epub-type``; para roles condicionados a una estructura."""
    attrs = semantic_attrs(term, element, "html")
    attrs.pop("role", None)
    return " ".join('%s="%s"' % (key, _escape(value)) for key, value in attrs.items())

from rules import (
    AUTHOR_BOLD_FONT,
    AUTHOR_MARKER_RE,
    BODY_FONT,
    BOLD_TOKENS,
    COMITE_HEADER_RE,
    CONTROL_RE,
    DISCLAIMER_LOGO_ZONE,
    DISCLAIMER_PAGE,
    DOI_LINE_RE,
    DOI_ORG_RE,
    EMAIL_RE,
    FIGURE_CAPTION_RE,
    FIGURE_CAPTION_SIZE,
    FIGURE_CAPTION_TOL,
    FIGURE_NUM_RE,
    FIGURE_SOURCE_SIZE,
    external_links_new_tab,
    is_bibliography_heading_text,
    is_known_matter_title,
    FIGURE_SOURCE_TOL,
    FOOTER_MARGIN,
    FOOTNOTE_ANCHOR_MAX_SIZE,
    FOOTNOTE_COMBINED_RE,
    FOOTNOTE_MARKER_TEXT_RE,
    FOOTNOTE_SUPERSCRIPT_MAX,
    FOOTNOTE_TOP,
    NOTE_MARKER_SIZE_MIN,
    HEADER_BAND,
    HYPHEN_BREAK_RE,
    IMAGE_DPI,
    COVER_WIDTH,
    IMAGE_PAGE_MAX_BLOCKS,
    IMAGE_PAGE_MAX_FONT_SIZE,
    IMAGE_PAGE_MAX_LINES,
    IMAGE_PAGE_MAX_TEXT,
    IMAGE_PAGE_MIN_COVERAGE,
    IMAGE_PAGE_MIN_HEIGHT,
    IMAGE_PAGE_MIN_IMAGE_AREA,
    IMAGE_PAGE_MIN_WIDTH,
    ITALIC_TOKENS,
    KEYWORDS_LABEL_RE,
    LEADING_NUM_RE,
    LEGALES_DOI_TYPO_RE,
    LEGALES_PAGE,
    LIST_CLASS,
    LIST_MARKERS,
    NOTE_ASTERISK_RE,
    NOTE_FONT,
    NOTE_FONT_SHORT,
    NOTE_SIZE_MAX,
    NOTE_SIZE_MIN,
    AUTHOR_NOTE_SIZE_MAX,
    ALT_DETAILS_MAX_CHARS,
    ALT_MAX_CHARS,
    ALT_MIN_WORDS,
    ALT_POLICY,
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
    ROMAN_VALUES,
    SC_BLOCK_MIN_SIZE,
    SC_TOKEN,
    SHARPEN_PERCENT,
    SIGLO_ROMAN_RE,
    SHARPEN_RADIUS,
    SHARPEN_THRESHOLD,
    SMALL_TEXT_SIZE,
    SUBSUP_MAX_SIZE,
    SUBSUP_MIN_SHIFT,
    SUBSCRIPT_UNICODE,
    SUPERSCRIPT_UNICODE,
    TABLE_CAPTION_RE,
    TABLE_SIZE_MAX,
    TABLE_SIZE_MIN,
    TITLE_MIN_SIZE,
    TITLE_PAGE,
    TITLE2_PAGE,
    TITLE2_SEARCH_LIMIT,
    TITLE_PAGE_LOGO_ZONE,
    TITLE_PAGE_MAIN_TOL,
    TITLE_PAGE_MIN_SIZE,
    TITLE_PAGE_ROLE_RE,
    TRANSCRIPTION_CITE_RE,
    TRANSCRIPTION_INDENT,
    TRANSCRIPTION_OFFSET,
    TRIPLE_BOND_CHAR,
    TRIPLE_BOND_ENTITY,
    TRIPLE_BOND_GAP_TOL,
    TRIPLE_BOND_MAX_GAP,
    TRIPLE_BOND_MAX_HEIGHT,
    TRIPLE_BOND_MAX_WIDTH,
    TRIPLE_BOND_MIN_GAP,
    TRIPLE_BOND_MIN_WIDTH,
    URL_FRAG_RE,
    URL_RE,
    merge_adjacent_em,
)

try:
    import pymupdf.layout  # noqa: F401  (activa detección de tablas sin líneas)
except ImportError:
    pass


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


# --------------------------------------------------------------------------- #
# Versalitas por glifos ".sc" (fuente serif del cuerpo, p. ej. MinionPro).
# A diferencia de las fuentes "SC700", aquí el nombre de fuente no cambia: los
# acrónimos se dibujan con glifos ".sc" (códigos no estándar) que PyMuPDF
# decodifica a minúsculas. Se detectan por el GID del glifo, obtenido del
# charset de la fuente CFF y de page.get_texttrace().
# --------------------------------------------------------------------------- #

_sc_gid_cache = {}


def clear_sc_cache():
    """Limpia las cachés de página y de GIDs '.sc' de un PDF nuevo."""
    _sc_gid_cache.clear()
    clear_page_cache()


def _read_index(buf, pos):
    """Lee una estructura CFF INDEX y devuelve (nueva_pos, [entradas])."""
    count = int.from_bytes(buf[pos:pos + 2], "big")
    pos += 2
    if count == 0:
        return pos, []
    off_size = buf[pos]
    pos += 1
    raw = buf[pos:pos + (count + 1) * off_size]
    pos += (count + 1) * off_size
    offsets = [int.from_bytes(raw[i * off_size:(i + 1) * off_size], "big") for i in range(count + 1)]
    base = pos
    entries = [buf[base + offsets[i] - 1:base + offsets[i + 1] - 1] for i in range(count)]
    return base + offsets[-1] - 1, entries


def _cff_dict(data):
    """Parsea un DICT CFF (Top DICT) en {operador: [operandos]}."""
    out = {}
    operands = []
    i = 0
    n = len(data)
    while i < n:
        b0 = data[i]
        if b0 == 12:
            op = (12, data[i + 1])
            i += 2
        elif b0 <= 21:
            op = b0
            i += 1
        else:
            if 32 <= b0 <= 246:
                v = b0 - 139
                i += 1
            elif 247 <= b0 <= 250:
                v = (b0 - 247) * 256 + data[i + 1] + 108
                i += 2
            elif 251 <= b0 <= 254:
                v = -(b0 - 251) * 256 - data[i + 1] - 108
                i += 2
            elif b0 == 28:
                v = int.from_bytes(data[i + 1:i + 3], "big", signed=True)
                i += 3
            elif b0 == 29:
                v = int.from_bytes(data[i + 1:i + 5], "big", signed=True)
                i += 5
            elif b0 == 30:
                j = i + 1
                while j < n:
                    b = data[j]
                    if (b & 0x0F) == 0x0F or (b >> 4) == 0x0F:
                        j += 1
                        break
                    j += 1
                v = 0
                i = j
            else:
                raise ValueError("byte DICT inválido: %d" % b0)
            operands.append(v)
            continue
        out[op] = operands
        operands = []
    return out


def _cff_sc_gids(buf):
    """Conjunto de GIDs con nombre de glifo terminado en '.sc' (fuente CFF)."""
    pos = buf[2]  # hdrSize
    pos, _name = _read_index(buf, pos)
    pos, top = _read_index(buf, pos)
    pos, strings = _read_index(buf, pos)
    _pos, _gsubr = _read_index(buf, pos)

    td = _cff_dict(top[0])
    charset_off = td.get(15)
    charstrings_off = td.get(17)
    if charset_off is None or charstrings_off is None:
        return set()

    _pos, charstrings = _read_index(buf, charstrings_off[0])
    n_glyphs = len(charstrings)

    fmt = buf[charset_off[0]]
    pos = charset_off[0] + 1
    sids = []
    if fmt == 0:
        for _ in range(n_glyphs - 1):
            sids.append(int.from_bytes(buf[pos:pos + 2], "big"))
            pos += 2
    elif fmt == 1:
        while len(sids) < n_glyphs - 1:
            first = int.from_bytes(buf[pos:pos + 2], "big")
            pos += 2
            n_left = buf[pos]
            pos += 1
            sids.extend(range(first, first + n_left + 1))
    elif fmt == 2:
        while len(sids) < n_glyphs - 1:
            first = int.from_bytes(buf[pos:pos + 2], "big")
            pos += 2
            n_left = int.from_bytes(buf[pos:pos + 2], "big")
            pos += 2
            sids.extend(range(first, first + n_left + 1))
    else:
        return set()

    sc_gids = set()
    for gid, sid in enumerate(sids, start=1):
        # SIDs 391+ son las cadenas propias del String INDEX.
        if sid >= 391:
            idx = sid - 391
            if idx < len(strings) and strings[idx].endswith(b".sc"):
                sc_gids.add(gid)
    return sc_gids


def _font_sc_gids(doc, xref):
    """GIDs versalita ('.sc') de una fuente CFF, cacheados por (id(doc), xref)."""
    key = (id(doc), xref)
    if key in _sc_gid_cache:
        return _sc_gid_cache[key]
    gids = set()
    try:
        with mupdf_quiet():
            font_data = doc.extract_font(xref)
        gids = _cff_sc_gids(font_data[3])
    except Exception:  # noqa: BLE001
        gids = set()
    _sc_gid_cache[key] = gids
    return gids


def _page_sc_bboxes(page):
    """Bboxes (x0,x1 redondeados) de los glifos '.sc' (versalitas serif) de la página."""
    doc = getattr(page, "parent", None)
    if doc is None:
        return frozenset()

    try:
        font_list = page.get_fonts()
    except Exception:  # noqa: BLE001
        return frozenset()

    fonts = {}
    for xref, ext, _ftype, basefont, _ref, _enc in font_list:
        if ext != "cff":
            continue
        key = basefont.split("+")[-1]
        if key in fonts:
            continue
        gids = _font_sc_gids(doc, xref)
        if gids:
            fonts[key] = gids
    if not fonts:
        return frozenset()

    try:
        with mupdf_quiet():
            text_traces = list(page.get_texttrace())
    except Exception:  # noqa: BLE001
        # La detección de versalitas es una mejora tipográfica: si MuPDF no
        # puede leer la traza por una fuente dañada, se sigue sin ellas.
        return frozenset()

    result = set()
    for t in text_traces:
        gids = fonts.get(t.get("font", ""))
        if not gids:
            continue
        for code, gid, _origin, bbox in t.get("chars", []):
            if chr(code).islower() and gid in gids:
                result.add((round(bbox[0], 1), round(bbox[2], 1)))
    return frozenset(result)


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

def _block_text(block):
    return re.sub(
        r"\s+", " ",
        "".join(s.get("text", "") for line in block.get("lines", []) for s in line.get("spans", [])).replace("\xa0", " "),
    ).strip()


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
    if b[-1] in ".!?»”\"')\]]":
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

def _is_figure_caption(block):
    spans = [s for line in block.get("lines", []) for s in line.get("spans", [])]
    if not spans:
        return False
    sizes = [round(s.get("size", 0), 1) for s in spans]
    mode = max(set(sizes), key=sizes.count)
    if abs(mode - FIGURE_CAPTION_SIZE) > FIGURE_CAPTION_TOL:
        return False
    return bool(FIGURE_CAPTION_RE.match(_block_text(block)))


def _is_figure_source(block):
    spans = [s for line in block.get("lines", []) for s in line.get("spans", [])]
    if not spans:
        return False
    sizes = [round(s.get("size", 0), 1) for s in spans]
    mode = max(set(sizes), key=sizes.count)
    if abs(mode - FIGURE_SOURCE_SIZE) > FIGURE_SOURCE_TOL:
        return False
    return _block_text(block).lower().startswith("fuente")


def _figure_number(block):
    m = FIGURE_NUM_RE.search(_block_text(block))
    return m.group(1) if m else "0"


def _render_block_inner(block, note_ids, note_back_ids=None):
    html = _render_paragraph(block, note_ids, note_back_ids=note_back_ids).strip()
    if html.startswith("<p>") and html.endswith("</p>"):
        return html[3:-4]
    return html


def _page_is_blank(page):
    """True si la página no tiene texto, imágenes ni tinta apreciable."""
    if page.get_text().strip():
        return False
    if page.get_images(full=True):
        return False
    with mupdf_quiet():
        pix = page.get_pixmap(
            matrix=pymupdf.Matrix(0.5, 0.5), colorspace=pymupdf.csGRAY, alpha=False
        )
    data = pix.samples
    if not data:
        return True
    ink = sum(1 for value in data if value < 245)
    return ink / max(1, len(data)) < 0.01


def cover_image(doc, images_list):
    """Captura la portada del PDF como ``cover.jpg``.

    Se prueba la primera página y, si está en blanco, la segunda. La imagen se
    renderiza a resolución de imagen de página y queda disponible para el
    conversor EPUB, que la detecta como ``image/cover.jpg``.
    """
    for page_index in (0, 1):
        if page_index >= doc.page_count:
            break
        page = doc[page_index]
        if _page_is_blank(page):
            continue
        # Ancho fijo de 1500 px; alto proporcional a la página.
        z = COVER_WIDTH / page.rect.width
        with mupdf_quiet():
            pix = page.get_pixmap(matrix=pymupdf.Matrix(z, z), alpha=False)
        img = Image.open(io.BytesIO(pix.tobytes("png"))).convert("RGB")
        if img.width != COVER_WIDTH:
            height = max(1, round(img.height * COVER_WIDTH / img.width))
            img = img.resize((COVER_WIDTH, height), Image.LANCZOS)
        buf = io.BytesIO()
        dpi = 72.0 * COVER_WIDTH / page.rect.width
        img.save(buf, format="JPEG", quality=92, dpi=(round(dpi), round(dpi)))
        images_list.insert(0, ("cover.jpg", buf.getvalue()))
        return "cover.jpg"
    return None


def _save_page_image(page, rect, name, images_list):
    """Recorta una zona de la página como PNG y la agrega a ``images_list``."""
    z = IMAGE_DPI / 72.0
    with mupdf_quiet():
        pix = page.get_pixmap(clip=rect, matrix=pymupdf.Matrix(z, z))

    img = Image.open(io.BytesIO(pix.tobytes("png")))
    img = img.filter(ImageFilter.UnsharpMask(
        radius=SHARPEN_RADIUS, percent=int(SHARPEN_PERCENT), threshold=int(SHARPEN_THRESHOLD)
    ))
    buf = io.BytesIO()
    img.save(buf, format="PNG", dpi=(IMAGE_DPI, IMAGE_DPI))
    images_list.append((name, buf.getvalue()))


def _page_number_text(text):
    return bool(re.fullmatch(r"\[?\s*\d{1,4}\s*\]?", (text or "").strip()))


_ALT_LABEL_RE = re.compile(
    r"^(?:Figura|Imagen|Fotografía|Foto|Gráfica|Gráfico|Cuadro|Mapa|Lámina|"
    r"Esquema|Diagrama|Figure|Image|Graphic|Table)\s*\d+(?:\.\d+)*[.:]?\s*",
    re.IGNORECASE,
)
_ALT_PAGE_RE = re.compile(r"^\[?\s*\d{1,4}\s*\]?\s*")
_ALT_CREDIT_RE = re.compile(
    r"^(?:fuente|archivo|cortes[ií]a|colecci[oó]n|foto\s+y\s+cortes[ií]a)\b",
    re.IGNORECASE,
)
_ALT_SOURCE_CUT_RE = re.compile(
    r"\s+(?:Fuente|Source|Archivo|Cortes[ií]a|Colecci[oó]n)\b.*$"
)
_ALT_NUMBER_RE = re.compile(
    r"^(?:Figura|Imagen|Fotografía|Foto|Gráfica|Gráfico|Cuadro|Mapa|Lámina|"
    r"Esquema|Diagrama|Figure|Image|Graphic|Table)\s+(\d+(?:\.\d+)*)",
    re.IGNORECASE,
)


def _alt_norm(text):
    text = unicodedata.normalize("NFKD", text or "")
    text = "".join(c for c in text if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", text).strip().lower()


def _alt_words(text):
    return re.findall(r"[^\W\d_]+", text or "", re.UNICODE)


def _alt_is_useful(text):
    text = (text or "").strip()
    if len(text) < 4 or _ALT_CREDIT_RE.match(text):
        return False
    words = re.findall(r"\w+", text, re.UNICODE)
    letters = _alt_words(text)
    if not words or not letters:
        return False
    if all(len(word) <= 1 for word in letters):
        return False
    return len(words) >= ALT_MIN_WORDS


def _alt_sentences(text):
    parts = re.split(
        r"(?<=[.!?])\s+(?=[A-ZÁÉÍÓÚÑÜ¿¡«“\"'])",
        (text or "").strip(),
    )
    return [part.strip() for part in parts if part.strip()]


def _alt_first_sentence(text):
    match = re.match(r"^(.{8,}?[.!?])(?:\s|$)", text or "")
    return match.group(1).strip() if match else (text or "").strip()


def _alt_truncate(text, limit):
    text = re.sub(r"\s+", " ", text or "").strip()
    if len(text) <= limit:
        return text
    cut = text[: limit + 1]
    cut = cut.rsplit(" ", 1)[0].rstrip(" ,;:.-–—")
    return cut + "…"


def _clean_alt_text(text, limit=ALT_MAX_CHARS, first_sentence=True):
    text = re.sub(r"\s+", " ", text or "").strip()
    text = _ALT_PAGE_RE.sub("", text)
    text = _ALT_LABEL_RE.sub("", text)
    text = _ALT_SOURCE_CUT_RE.sub("", text)
    text = URL_RE.sub("", text)
    text = EMAIL_RE.sub("", text)
    text = text.strip(" .;:,-–—")
    if first_sentence:
        text = _alt_first_sentence(text)
    return _alt_truncate(text, limit)


def _alt_kind_label(kind_hint, caption_text="", language="es"):
    language = (language or "es").lower()
    english = language.startswith("en")
    match = re.match(
        r"^(Figura|Imagen|Fotografía|Foto|Gráfica|Gráfico|Cuadro|Mapa|Lámina|"
        r"Esquema|Diagrama|Figure|Image|Graphic|Table)\b",
        (caption_text or "").strip(),
        re.IGNORECASE,
    )
    if match:
        word = match.group(1)
        if word.lower() == "foto":
            return "Photo" if english else "Fotografía"
        return word
    return {
        "figura": "Figure" if english else "Figura",
        "lamina": "Plate" if english else "Lámina",
    }.get(kind_hint, "Image" if english else "Imagen")


def _alt_fallback(kind_label, page_number, heading, language="es"):
    english = (language or "es").lower().startswith("en")
    heading = re.sub(r"\s+", " ", heading or "").strip()
    if heading:
        if english:
            return "%s in section “%s”" % (kind_label, heading)
        return "%s del apartado «%s»" % (kind_label, heading)
    if english:
        return "%s on page %d" % (kind_label, page_number)
    return "%s de la página %d" % (kind_label, page_number)


def _build_alt_text(caption_text, context_text, heading, kind_hint, page_number,
                    policy=ALT_POLICY, has_figcaption=True, language="es"):
    """Devuelve (alt, fuente) a partir del texto del PDF."""
    caption_clean = _clean_alt_text(caption_text)
    context_clean = _clean_alt_text(context_text)
    kind_label = _alt_kind_label(kind_hint, caption_text, language)

    if _alt_is_useful(caption_clean):
        alt = caption_clean
        source = "caption"
    elif _alt_is_useful(context_clean):
        alt = context_clean
        source = "body"
    else:
        number_match = _ALT_NUMBER_RE.match((caption_text or "").strip())
        if number_match:
            alt = "%s %s" % (kind_label, number_match.group(1))
        else:
            alt = _alt_fallback(kind_label, page_number, heading, language)
        source = "fallback"

    if policy == "accessible" and has_figcaption and _alt_is_useful(caption_clean):
        return "", "caption"

    full_caption = _clean_alt_text(caption_text, limit=10000, first_sentence=False)
    if alt and _alt_norm(alt) == _alt_norm(full_caption):
        alt = "%s: %s" % (kind_label, alt)
    return _alt_truncate(alt, ALT_MAX_CHARS), source


def _build_aria_description(caption_text, context_text, alt):
    """Devuelve (resumen para aria-describedby, detalle para aria-details)."""
    context_clean = _clean_alt_text(
        context_text, limit=ALT_DETAILS_MAX_CHARS, first_sentence=False
    )
    if not _alt_is_useful(context_clean):
        return None, None
    if (
        _alt_norm(context_clean) in _alt_norm(caption_text)
        or _alt_norm(context_clean) == _alt_norm(alt)
    ):
        return None, None

    sentences = _alt_sentences(context_clean)
    description = sentences[0] if sentences else context_clean
    description = _alt_truncate(description, ALT_MAX_CHARS)
    details = None
    if len(sentences) > 1 or len(context_clean) > 200:
        details = _alt_truncate(context_clean, ALT_DETAILS_MAX_CHARS)
        if _alt_norm(details) == _alt_norm(description):
            details = None
    return description, details


def _context_around_match(sentence, match):
    """Recorta una ventana alrededor de la referencia a la figura."""
    start = max(0, match.start() - 140)
    end = min(len(sentence), match.end() + 260)
    fragment = sentence[start:end]
    if start > 0 and " " in fragment:
        fragment = fragment.split(" ", 1)[1]
    if end < len(sentence) and " " in fragment:
        fragment = fragment.rsplit(" ", 1)[0]
    return fragment.strip(" ,;:.-–—")


def _find_alt_context(page_texts, page_index, number="", caption_text="",
                      language="es"):
    """Busca una oración del cuerpo que explique la imagen."""
    if not page_texts or page_index < 0:
        return ""
    number = (number or "").strip()
    patterns = []
    if number:
        if "." in number:
            number_re = re.escape(number)
        else:
            number_re = re.escape(number) + r"(?!\.\d)"
        patterns.append(re.compile(
            r"\b(?:figura|figuras|imagen|gr[áa]fica|mapa|cuadro|l[áa]mina|"
            r"figure|image|graphic|map)\s+%s\b" % number_re,
            re.IGNORECASE,
        ))
        order = [page_index]
        for distance in (1, 2):
            order.extend([page_index - distance, page_index + distance])
        seen = set(order)
        order.extend(index for index in range(len(page_texts)) if index not in seen)
    else:
        english = (language or "es").lower().startswith("en")
        generic = (
            r"\b(?:this\s+image|the\s+figure|the\s+image|the\s+photo|the\s+map|the\s+chart)\b"
            if english else
            r"\b(?:esta\s+imagen|la\s+imagen|la\s+fotograf[íi]a|la\s+foto|el\s+mapa|"
            r"la\s+gr[áa]fica|el\s+cuadro|la\s+l[áa]mina)\b"
        )
        patterns.append(re.compile(generic, re.IGNORECASE))
        order = [page_index, page_index - 1, page_index + 1]

    caption_norm = _alt_norm(caption_text)
    for index in order:
        if not (0 <= index < len(page_texts)):
            continue
        page_sentences = _alt_sentences(page_texts[index])
        for position, sentence in enumerate(page_sentences):
            if len(sentence) < 30:
                continue
            if caption_norm and _alt_norm(sentence) in caption_norm:
                continue
            for pattern in patterns:
                match = pattern.search(sentence)
                if match:
                    fragment = _context_around_match(sentence, match)
                    extras = page_sentences[position + 1:position + 3]
                    if extras and not fragment.endswith((".", "!", "?")):
                        fragment += "."
                    context = " ".join([fragment] + extras).strip()
                    if len(context) >= 30:
                        return context
    return ""


def _looks_like_running_header(text):
    """True para encabezados vivos en versalitas espaciadas o con \\x08."""
    text = text or ""
    if "\x08" in text:
        return True
    tokens = text.split()
    if len(tokens) >= 4:
        singles = sum(1 for token in tokens if len(token) == 1)
        if singles / len(tokens) >= 0.5:
            return True
    return False


def _page_text_for_alt(page):
    """Texto de la página sin encabezado vivo, folio ni pie de página."""
    page_height = page.rect.height
    lines = []
    for block in _page_dict(page).get("blocks", []):
        if block.get("type", 0) != 0:
            continue
        if block["bbox"][3] < HEADER_BAND or block["bbox"][1] > page_height - FOOTER_MARGIN:
            continue
        for line in block.get("lines", []):
            spans = [s for s in line.get("spans", []) if s.get("text", "").strip()]
            if not spans:
                continue
            text = re.sub(
                r"\s+", " ", "".join(s.get("text", "") for s in spans)
            ).strip()
            if not text or _page_number_text(text) or _looks_like_running_header(text):
                continue
            lines.append(text)
    return re.sub(r"\s+", " ", " ".join(lines)).strip()


def _image_page_text_blocks(page, blocks):
    """Bloques de texto que acompañan a una posible lámina (pie/fuente)."""
    page_height = page.rect.height
    found = []
    for block in blocks:
        if block.get("type", 0) != 0:
            continue
        if block["bbox"][3] < HEADER_BAND or block["bbox"][1] > page_height - FOOTER_MARGIN:
            continue
        lines = []
        sizes = []
        for line in block.get("lines", []):
            spans = [s for s in line.get("spans", []) if s.get("text", "").strip()]
            if not spans:
                continue
            text = re.sub(
                r"\s+", " ", "".join(s.get("text", "") for s in spans)
            ).strip()
            if not text or _page_number_text(text) or _looks_like_running_header(text):
                continue
            lines.append(text)
            sizes.append(max(float(s.get("size", 0)) for s in spans))
        if lines:
            found.append({
                "block": block,
                "text": " ".join(lines),
                "lines": len(lines),
                "sizes": sizes,
            })
    return found


def detect_image_page(page, blocks=None):
    """Detecta una página-lámina dominada por una imagen.

    Devuelve ``None`` o un dict con ``rect`` (zona a recortar), ``coverage``,
    ``text`` y ``blocks`` (los bloques de pie/fuente que hay que extraer aparte
    para no renderizarlos dos veces).

    La regla busca páginas que hoy se perderían: fotos, escaneos o mapas a
    página completa sin un pie "Figura N". Exige que la imagen cubra al menos
    el 30 % de la página y que el texto restante sea breve y pequeño.
    """
    if page.number == 0:
        return None

    page_w = page.rect.width
    page_h = page.rect.height
    page_area = page_w * page_h
    rects = []
    for info in page.get_image_info():
        rect = pymupdf.Rect(info["bbox"])
        area = max(0.0, rect.width) * max(0.0, rect.height)
        if page_area and area / page_area >= IMAGE_PAGE_MIN_IMAGE_AREA:
            rects.append(rect)
    if not rects:
        return None

    rect = rects[0]
    for other in rects[1:]:
        rect |= other
    coverage = (rect.width * rect.height) / page_area if page_area else 0.0
    if coverage < IMAGE_PAGE_MIN_COVERAGE:
        return None
    if (
        rect.width < page_w * IMAGE_PAGE_MIN_WIDTH
        or rect.height < page_h * IMAGE_PAGE_MIN_HEIGHT
    ):
        return None

    if blocks is None:
        raw_blocks = [
            b for b in _page_dict(page).get("blocks", [])
            if b.get("type", 0) == 0
        ]
        blocks = _merge_blocks(raw_blocks)

    text_blocks = _image_page_text_blocks(page, blocks)
    text = " ".join(item["text"] for item in text_blocks).strip()
    if len(text) > IMAGE_PAGE_MAX_TEXT:
        return None
    if len(text_blocks) > IMAGE_PAGE_MAX_BLOCKS:
        return None
    if sum(item["lines"] for item in text_blocks) > IMAGE_PAGE_MAX_LINES:
        return None
    if text_blocks and max(max(item["sizes"]) for item in text_blocks) > IMAGE_PAGE_MAX_FONT_SIZE:
        return None
    if FIGURE_CAPTION_RE.search(text) or TABLE_CAPTION_RE.search(text):
        return None

    return {
        "rect": rect,
        "coverage": coverage,
        "text": text,
        "blocks": text_blocks,
        "images": len(rects),
    }


def _render_image_page(page, info, image_stem, images_list, context=None,
                       language="es", alt_policy=ALT_POLICY):
    """Figura a página completa para una lámina sin pie de figura."""
    page_number = page.number + 1
    name = "%s-lamina-%d.png" % (image_stem, page_number)
    _save_page_image(page, info["rect"], name, images_list)

    caption_parts = []
    source_parts = []
    caption_texts = []
    for item in info["blocks"]:
        html = _render_block_inner(item["block"], {})
        if _is_figure_source(item["block"]) or item["text"].lower().startswith("fuente"):
            source_parts.append(html)
        else:
            caption_parts.append(html)
            caption_texts.append(item["text"])
    caption_text = " ".join(caption_texts).strip()

    heading = (context or {}).get("heading", "")
    page_texts = (context or {}).get("page_texts") or []
    first_page = (context or {}).get("first_page")
    page_index = page.number - first_page if first_page is not None else -1
    context_text = _find_alt_context(
        page_texts, page_index, "", caption_text, language
    )

    alt, _alt_source = _build_alt_text(
        caption_text,
        context_text,
        heading,
        "lamina",
        page_number,
        policy=alt_policy,
        has_figcaption=bool(caption_parts),
        language=language,
    )
    aria_description, aria_details = _build_aria_description(
        caption_text, context_text, alt
    )

    base_id = "%s-lamina-%d" % (image_stem, page_number)
    desc_id = base_id + "-desc"
    details_id = base_id + "-detalle"
    img_attrs = ""
    if aria_description:
        img_attrs += ' aria-describedby="%s"' % _escape(desc_id)
    if aria_details:
        img_attrs += ' aria-details="%s"' % _escape(details_id)

    parts = ['<figure class="imagen imagen-pagina">\n']
    if caption_parts:
        parts.append("<figcaption>%s</figcaption>\n" % " ".join(caption_parts))
    else:
        parts.append(
            '<figcaption class="sr-only">Página %d</figcaption>\n'
            % page_number
        )
    parts.append(
        '<img src="image/%s" alt="%s"%s />\n'
        % (_escape(name), _escape(alt), img_attrs)
    )
    if aria_description:
        parts.append(
            '<div class="sr-only" id="%s">%s</div>\n'
            % (_escape(desc_id), _escape(aria_description))
        )
    if aria_details:
        parts.append(
            '<div class="descripcion-larga" id="%s">\n<p>%s</p>\n</div>\n'
            % (_escape(details_id), _escape(aria_details))
        )
    for source in source_parts:
        parts.append('<p class="fuente">%s</p>\n' % source)
    parts.append("</figure>\n")
    return "".join(parts)


def image_page_html(page, info, image_stem, title=None, css_href=None,
                    language="es", detect_languages=True,
                    language_candidates=("en", "fr", "it"), images_list=None,
                    context=None, alt_policy=ALT_POLICY):
    """Documento HTML autónomo para una página-lámina fuera de los capítulos.

    Se usa cuando la página no cae dentro de ningún capítulo seleccionado (por
    ejemplo, materia frontal sin DOI). Dentro de un capítulo la lámina se
    inserta como figura y no se crea un archivo aparte.
    """
    if images_list is None:
        images_list = []
    page_number = page.number + 1
    title = (title or info.get("text") or "Página %d" % page_number).strip()
    section_id = "lamina-%d" % page_number
    figure_html = _render_image_page(
        page, info, image_stem, images_list,
        context=context, language=language, alt_policy=alt_policy,
    )

    parts = [
        "<!DOCTYPE html>\n<html lang=\"%s\">\n<head>\n" % _escape(language or "es"),
        "<meta charset=\"utf-8\">\n",
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n',
        "<title>%s</title>\n" % _escape(title),
    ]
    if css_href:
        parts.append('<link rel="stylesheet" href="%s">\n' % _escape(css_href))
    parts.append(
        "</head>\n<body %s>\n<main id=\"contenido\">\n"
        % _semantic_html_attrs("bodymatter", "body")
    )
    parts.append(
        '<section class="portadilla-lamina" aria-labelledby="%s">\n'
        % _escape(section_id)
    )
    parts.append(
        '<h1 id="%s" class="sr-only">%s</h1>\n'
        % (_escape(section_id), _escape(title))
    )
    parts.append(figure_html)
    parts.append("</section>\n</main>\n</body>\n</html>\n")
    html = "".join(parts)
    html = merge_adjacent_em(html)
    if detect_languages:
        html, _report = tag_html(
            html,
            language or "es",
            options=TagOptions(candidates=tuple(language_candidates)),
        )
    return external_links_new_tab(html), images_list


def _detect_figures(page, blocks):
    captions = sorted([b for b in blocks if _is_figure_caption(b)], key=lambda b: b["bbox"][1])
    sources = sorted([b for b in blocks if _is_figure_source(b)], key=lambda b: b["bbox"][1])
    image_rects = [pymupdf.Rect(x["bbox"]) for x in page.get_image_info()]

    page_w = page.rect.width
    page_h = page.rect.height
    figures = []
    n = len(captions)
    for i, cap in enumerate(captions):
        cap_y0 = cap["bbox"][1]
        cap_y1 = cap["bbox"][3]
        next_cap = captions[i + 1] if i + 1 < n else None
        next_y = next_cap["bbox"][1] if next_cap else page_h
        src = next((s for s in sources if cap_y0 <= s["bbox"][1] < next_y), None)

        # La fuente puede continuar en bloques siguientes (texto pequeño ~8pt
        # inmediatamente debajo, sin ser otro caption/fuente). Se anexan.
        if src is not None:
            merged = list(src["lines"])
            for b in blocks:
                if _is_figure_caption(b) or _is_figure_source(b):
                    continue
                by0 = b["bbox"][1]
                if src["bbox"][3] - 2 <= by0 < next_y:
                    spans = [s for line in b.get("lines", []) for s in line.get("spans", [])]
                    if spans and max(s.get("size", 0) for s in spans) <= SMALL_TEXT_SIZE:
                        merged.extend(b["lines"])
            if len(merged) > len(src["lines"]):
                src = _seg_block(src, merged)

        # Límite vertical de la imagen: la fuente, o el caption siguiente solo
        # si está apilado (no lado a lado), o el pie de página.
        src_top = src["bbox"][1] if src is not None else None
        if src_top is not None:
            v_limit = src_top
        elif next_cap is not None and next_cap["bbox"][1] > cap_y1 + 10:
            v_limit = next_cap["bbox"][1]
        else:
            v_limit = page_h - FOOTER_MARGIN

        # Rect de la figura = unión de las imágenes que solapan horizontalmente
        # el caption (maneja figuras lado a lado) y quedan entre el caption y
        # el límite vertical. Así la última figura no se extiende hasta abajo y
        # no se traga bloques posteriores (p. ej. las referencias).
        cx0, cx1 = cap["bbox"][0], cap["bbox"][2]
        cand = [ir for ir in image_rects
                if ir.x1 > cx0 and ir.x0 < cx1 and ir.y1 > cap_y1 and ir.y0 < v_limit]
        if cand:
            rect = cand[0]
            for ir in cand[1:]:
                rect |= ir
        else:
            y0 = cap_y1
            y1 = min(v_limit, cap_y1 + 220)
            rect = pymupdf.Rect(45, y0, page_w - 45, y1)

        if rect.height < 10:
            continue
        figures.append({"caption": cap, "rect": rect, "source": src})
    return figures


def _render_figure(page, figure, image_stem, images_list, fig_counter,
                   context=None, language="es", alt_policy=ALT_POLICY):
    fig_counter[0] += 1
    num = str(fig_counter[0])
    cap_html = _render_block_inner(figure["caption"], {})
    cap_text = re.sub(r"<[^>]+>", "", cap_html).strip()

    page_number = page.number + 1
    heading = (context or {}).get("heading", "")
    page_texts = (context or {}).get("page_texts") or []
    first_page = (context or {}).get("first_page")
    page_index = page.number - first_page if first_page is not None else -1
    number_match = _ALT_NUMBER_RE.match(cap_text)
    figure_number = number_match.group(1) if number_match else ""
    context_text = _find_alt_context(
        page_texts, page_index, figure_number, cap_text, language
    )

    alt, _alt_source = _build_alt_text(
        cap_text,
        context_text,
        heading,
        "figura",
        page_number,
        policy=alt_policy,
        has_figcaption=True,
        language=language,
    )
    aria_description, aria_details = _build_aria_description(
        cap_text, context_text, alt
    )

    base_id = "%s-fig-%s" % (image_stem, num)
    desc_id = base_id + "-desc"
    details_id = base_id + "-detalle"
    img_attrs = ""
    if aria_description:
        img_attrs += ' aria-describedby="%s"' % _escape(desc_id)
    if aria_details:
        img_attrs += ' aria-details="%s"' % _escape(details_id)

    rect = figure["rect"]
    name = "%s-%s.png" % (image_stem, num)
    _save_page_image(page, rect, name, images_list)

    parts = ['<figure class="imagen">\n<figcaption>%s</figcaption>\n' % cap_html]
    parts.append(
        '<img src="image/%s" alt="%s"%s />\n'
        % (_escape(name), _escape(alt), img_attrs)
    )
    if aria_description:
        parts.append(
            '<div class="sr-only" id="%s">%s</div>\n'
            % (_escape(desc_id), _escape(aria_description))
        )
    if aria_details:
        parts.append(
            '<div class="descripcion-larga" id="%s">\n<p>%s</p>\n</div>\n'
            % (_escape(details_id), _escape(aria_details))
        )
    if figure["source"] is not None:
        parts.append('<p class="fuente">%s</p>\n' % _render_block_inner(figure["source"], {}))
    parts.append("</figure>\n")
    return "".join(parts)


# --------------------------------------------------------------------------- #
# Listas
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


def render_page(page, note_ids, pending_block=None, body_size=None, image_stem=None, images_list=None, fig_counter=None, chapter_id="seccion", counters=None, biblio=None, math_formulas=None, eq_ids=None, note_back_ids=None, table_counter=None, context=None, language="es", alt_policy=ALT_POLICY, chapter_start=False, page_number=None, pagination=None):
    """Devuelve (fragmentos HTML, bloque pendiente) en orden de lectura.

    El último bloque de párrafo/referencia NO se renderiza aquí: se devuelve
    como `bloque pendiente` para unirlo (o no) al primer bloque de la página
    siguiente, evitando duplicar texto por el salto de página.
    """
    if images_list is None:
        images_list = []
    if fig_counter is None:
        fig_counter = [0]

    page_height = page.rect.height
    sc_bboxes = _page_sc_bboxes(page)
    try:
        data = _page_get_text(page, "rawdict")
    except RuntimeError:
        # Si rawdict falla, se intenta el modo "dict" antes de rendirse.
        data = _page_dict(page)
    # rawdict no trae "text" por span (usa "chars"); se reconstruye para el resto,
    # y se anotan las banderas '.sc' por carácter (viajan con el span aunque el
    # bloque se difiera a la página siguiente).
    for b in data.get("blocks", []):
        if b.get("type", 0) != 0:
            continue
        for line in b.get("lines", []):
            for span in line.get("spans", []):
                chars = span.get("chars", [])
                if chars:
                    span["text"] = "".join(ch["c"] for ch in chars)
                    span["_sc_flags"] = [
                        bool(ch.get("bbox"))
                        and (round(ch["bbox"][0], 1), round(ch["bbox"][2], 1)) in sc_bboxes
                        for ch in chars
                    ]
                else:
                    span["_sc_flags"] = [False] * len(span.get("text") or "")
                span["_origin_y"] = span["origin"][1]
    blocks = [b for b in data.get("blocks", []) if b.get("type", 0) == 0]
    blocks = [b for b in blocks if b["bbox"][3] >= HEADER_BAND and b["bbox"][1] <= page_height - FOOTER_MARGIN]
    # Listados de código (p. ej. VHDL): se separan antes de unir párrafos para
    # no mezclarlos con la prosa y se emiten como <pre><code> accesible.
    code_regions, blocks = split_code_blocks(blocks)
    code_frags = []
    chapter_slug = re.sub(r"[^A-Za-z0-9_.-]+", "-", chapter_id or "seccion")
    for code_index, region in enumerate(code_regions, start=1):
        code_id = "codigo-%s-%s-%d" % (chapter_slug, page_number or 0, code_index)
        code_frags.append(
            (
                float(region["bbox"][1]),
                render_code_html(
                    region.get("text") or "",
                    language=region.get("language") or "",
                    block_id=code_id,
                ),
            )
        )
    blocks = _merge_blocks(blocks)
    blocks = _split_bibliography_heading(blocks)
    math_frags, blocks = _math_formula_blocks(blocks, math_formulas, chapter_id, eq_ids)
    _inject_triple_bonds(blocks, _detect_triple_bonds(page))

    # Páginas-lámina (fotos/escaneos/mapas a página completa sin pie
    # "Figura N"): se detectan antes de renderizar el texto para que su pie no
    # se duplique como párrafo.
    image_page = detect_image_page(page, blocks) if image_stem else None
    if image_page:
        caption_ids = {id(item["block"]) for item in image_page["blocks"]}
        blocks = [b for b in blocks if id(b) not in caption_ids]

    spans = [s for b in blocks for line in b.get("lines", []) for s in line.get("spans", [])]

    tables = []
    if any(TABLE_SIZE_MIN <= (s.get("size") or 0) <= TABLE_SIZE_MAX for s in spans):
        try:
            with mupdf_quiet():
                tables = list(page.find_tables().tables)
        except Exception:  # noqa: BLE001
            tables = []

    table_regions = []
    table_frags = []
    for t in tables:
        bbox = pymupdf.Rect(t.bbox)
        caption = _find_caption(blocks, bbox)
        source = _find_source(blocks, bbox)
        top = caption["y0"] if caption else bbox.y0
        bottom = source["y1"] if source else bbox.y1
        table_regions.append(pymupdf.Rect(bbox.x0 - 3, top - 3, bbox.x1 + 3, bottom + 3))
        table_frags.append((top, _render_table(
            spans, page, t, caption, source, note_ids, chapter_id, table_counter
        )))

    # Figuras (imágenes con título y pie).
    figure_frags = []
    figure_regions = []
    if image_stem:
        for fig in _detect_figures(page, blocks):
            figure_regions.append(fig["rect"])
            figure_frags.append((
                fig["caption"]["bbox"][1],
                _render_figure(
                    page, fig, image_stem, images_list, fig_counter,
                    context=context, language=language, alt_policy=alt_policy,
                ),
            ))
        if image_page:
            figure_regions.append(image_page["rect"])
            figure_frags.append((
                image_page["rect"].y0,
                _render_image_page(
                    page, image_page, image_stem, images_list,
                    context=context, language=language, alt_policy=alt_policy,
                ),
            ))

    # Estado de bibliografía al inicio de la página: al reclasificar un bloque
    # que viene de la página anterior no debe contaminarse con la cabecera
    # "Referencias" que pueda aparecer más abajo en esta misma página.
    biblio_at_start = [biblio[0]] if biblio is not None else None
    kinds = [_block_kind(b, page_height, table_regions, figure_regions, biblio) for b in blocks]
    blocks, kinds = _merge_reference_blocks(blocks, kinds)
    blocks, kinds = _reflow_lists(blocks, kinds)
    # El reflow puede separar espacios sueltos (p. ej. un espacio en cursiva
    # antes del nombre de autor) en bloques vacíos; se omiten para no generar
    # <p class="transcripcion"></p> vacíos.
    for _i in range(len(kinds)):
        if kinds[_i] == "paragraph" and not _block_text(blocks[_i]):
            kinds[_i] = "skip"
    blocks, kinds = _merge_transcription_continuations(blocks, kinds, body_size)
    blocks, kinds = _mark_citations(blocks, kinds, body_size, chapter_start=chapter_start)

    # Último bloque de párrafo/referencia: se difiere a la página siguiente.
    deferred_idx = None
    for i, kind in enumerate(kinds):
        if kind in ("paragraph", "reference"):
            deferred_idx = i

    # Si hay contenido de figura/tabla debajo del bloque diferido, éste no es
    # la última línea del párrafo (hay una figura abajo): no diferir.
    if deferred_idx is not None:
        d_y1 = blocks[deferred_idx]["bbox"][3]
        if any(r.y0 > d_y1 - 2 for r in table_regions + figure_regions):
            deferred_idx = None

    deferred_block = blocks[deferred_idx] if deferred_idx is not None else None

    fragments = []

    # Bloque pendiente de la página anterior.
    pending_boundary = None
    if pending_block is not None:
        if blocks and _block_continues(pending_block, blocks[0]):
            pending_boundary = len(pending_block.get("lines", []))
            blocks[0] = _concat_blocks(pending_block, blocks[0])
            kinds[0] = _block_kind(blocks[0], page_height, table_regions, None, biblio_at_start)
            if deferred_idx == 0:
                deferred_block = blocks[0]
        elif blocks and _lists_continue(pending_block, blocks[0]):
            pending_boundary = len(pending_block.get("lines", []))
            blocks[0] = _concat_blocks(pending_block, blocks[0])
            kinds[0] = _block_kind(blocks[0], page_height, table_regions, None, biblio_at_start)
            if deferred_idx == 0:
                deferred_block = blocks[0]
        elif blocks and _is_reference_block(pending_block) and _is_reference_block(blocks[0]):
            pending_boundary = len(pending_block.get("lines", []))
            blocks[0] = _concat_blocks(pending_block, blocks[0])
            kinds[0] = "reference"
            if deferred_idx == 0:
                deferred_block = blocks[0]
        elif (
            blocks
            and biblio_at_start
            and biblio_at_start[0]
            and kinds[0] == "reference"
        ):
            # Bibliografía con una tipografía distinta a la estándar: el bloque
            # pendiente y el primero de esta página son la misma lista. Se
            # fusionan y el separador de referencias volverá a dividirlos.
            pending_boundary = len(pending_block.get("lines", []))
            blocks[0] = _concat_blocks(pending_block, blocks[0])
            kinds[0] = "reference"
            if deferred_idx == 0:
                deferred_block = blocks[0]
        else:
            p_kind = "reference" if (
                _is_reference_block(pending_block)
                or (biblio_at_start and biblio_at_start[0])
            ) else "paragraph"
            leading = 0
            for html in _render_block(pending_block, p_kind, note_ids, body_size, chapter_id, counters, note_back_ids):
                fragments.append((0.0, html))
                leading += 1
            if pagination is not None and leading:
                pagination["leading_frags"] = leading

    # Si el bloque pendiente se fusionó, la marca de esta página va dentro del
    # bloque, en la línea donde empieza la página. Se admite en párrafos,
    # referencias y listas; en otros contenedores se conserva la marca suelta.
    if pending_boundary is not None and blocks and page_number is not None:
        supports_breaks = kinds[0] in ("paragraph", "reference") or bool(
            _split_list_items(blocks[0])
        )
        if supports_breaks:
            blocks[0].setdefault("_page_breaks", []).append(
                (pending_boundary, _pagebreak_span(page_number, chapter_id))
            )
            if pagination is not None:
                pagination["absorbed_page"] = page_number

    for i, block in enumerate(blocks):
        if i == deferred_idx:
            continue
        kind = kinds[i]
        if kind == "skip":
            continue
        y0 = block["bbox"][1]
        for html in _render_block(block, kind, note_ids, body_size, chapter_id, counters, note_back_ids):
            fragments.append((y0, html))

    fragments.extend(table_frags)
    fragments.extend(figure_frags)
    fragments.extend(math_frags)
    fragments.extend(code_frags)
    fragments.sort(key=lambda item: item[0])

    fragments = _apply_inline_math_fragments(fragments, math_formulas)
    return [html for _y, html in fragments], deferred_block


def _chapter_semantic(title):
    """Clasifica el documento de capítulo según su título."""
    text = _normalize_heading_text(title)
    text = re.sub(r"^\d+[.)\s-]*", "", text).strip()
    if re.match(
        r"^(?:parte\b|primera parte\b|segunda parte\b|tercera parte\b|"
        r"cuarta parte\b|quinta parte\b)",
        text,
    ):
        return "part"
    if text.startswith(("glosario", "glossary")):
        return "glossary"
    if text.startswith("indice") or text.startswith("index"):
        if text.startswith("index"):
            return "index"
        if any(
            key in text
            for key in ("analitico", "onomastico", "materias", "tematico",
                        "nombres", "autores")
        ):
            return "index"
        return "toc"
    if text.startswith(("contents", "table of contents")):
        return "toc"
    if text.startswith(
        ("anexo", "anexos", "apendice", "apendices", "appendix", "appendices")
    ):
        return "appendix"
    if text.startswith(
        ("conclusion", "reflexiones finales", "consideraciones finales",
         "a manera de conclusion", "para terminar", "concluding remarks",
         "final considerations")
    ):
        return "conclusion"
    if text.startswith(("introduccion", "introduction")):
        return "introduction"
    if text.startswith(("prologo", "prologue")):
        return "prologue"
    if text.startswith(("prefacio", "presentacion", "foreword", "preface",
                        "nota preliminar", "nota introductoria",
                        "palabras preliminares", "estudio introductorio",
                        "mensaje introductorio", "obituario")):
        return "preface"
    if text.startswith(("resumen", "abstract")):
        return "abstract"
    if text.startswith(("sobre los autores", "sobre las autoras",
                        "sobre el autor", "sobre la autora",
                        "autores", "autoras", "colaboradores",
                        "about the author", "about the authors",
                        "sobre todos los autores", "instituciones")):
        return "contributors"
    if text.startswith(("agradecimientos", "agradecimiento",
                        "reconocimientos", "reconocimiento",
                        "acknowledgements", "acknowledgments")):
        return "acknowledgments"
    if text.startswith("dedicatoria"):
        return "dedication"
    if text.startswith(("epilogo", "epilogue")):
        return "epilogue"
    if text.startswith(("comite editorial", "comité editorial", "directorio")):
        return "other-credits"
    if text.startswith(("colofon", "colophon")):
        return "colophon"
    if text.startswith("creditos"):
        return "credits"
    return "chapter"


def _chapter_body_semantic(semantic, title, partition=None):
    """Partición del documento (frontmatter/bodymatter/backmatter)."""
    if partition == "front":
        return "frontmatter"
    if partition == "back":
        return "backmatter"
    if partition == "body":
        text = _normalize_heading_text(title)
        if text.startswith(("referencias", "bibliografia")):
            return "backmatter"
        return "bodymatter"
    if semantic in {
        "abstract", "acknowledgments", "dedication", "foreword", "preface",
        "prologue", "introduction", "toc", "titlepage", "copyright-page",
        "other-credits",
    }:
        return "frontmatter"
    if semantic in {
        "appendix", "afterword", "colophon", "contributors", "credits",
        "errata", "glossary", "index",
    }:
        return "backmatter"
    text = _normalize_heading_text(title)
    if text.startswith(("referencias", "bibliografia")):
        return "backmatter"
    return "bodymatter"


def chapter_html(doc, chapter, css_href=None, image_stem=None, math_formulas=None,
                 language="es", detect_languages=True,
                 language_candidates=("en", "fr", "it"),
                 alt_policy=ALT_POLICY):
    """Genera el documento HTML completo para un capítulo.

    Devuelve (html, imágenes) donde `imágenes` es una lista de (nombre, bytes).
    `math_formulas` contiene las fórmulas MathML extraídas del PDF.
    """
    title = chapter["title"]
    head_title = LEADING_NUM_RE.sub("", title).strip()
    chapter_id = chapter.get("chapter_id", "seccion")
    section_semantic = _chapter_semantic(title)
    body_semantic = _chapter_body_semantic(
        section_semantic, title, chapter.get("_partition")
    )

    authors = _extract_authors(doc[chapter["start"]])
    author_markers = {marker for _name, marker in authors if marker}
    notes = _collect_footnotes(doc, chapter["start"], chapter["end"], author_markers)
    body_size = _body_size(doc, chapter["start"], chapter["end"])
    page_texts = [
        _page_text_for_alt(doc[page_index])
        for page_index in range(chapter["start"], chapter["end"] + 1)
    ]
    context = {
        "page_texts": page_texts,
        "first_page": chapter["start"],
        "chapter_title": head_title,
        "heading": head_title,
        "language": language,
    }
    images = []
    math_by_page = {}
    for formula in math_formulas or []:
        page = formula.get("page")
        if page:
            math_by_page.setdefault(page, []).append(formula)

    note_ids = {}
    for i, (marker, _text) in enumerate(notes):
        note_ids.setdefault(marker, "nota-%d" % (i + 1))

    author_markers = {marker for _name, marker in authors if marker}
    note_back_ids = set()
    title_note_ids = set()

    parts = [
        "<!DOCTYPE html>\n<html lang=\"%s\">\n<head>\n" % _escape(language or "es"),
        "<meta charset=\"utf-8\">\n",
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n',
        "<title>%s</title>\n" % _escape(head_title),
    ]
    if css_href:
        parts.append('<link rel="stylesheet" href="%s">\n' % _escape(css_href))
    parts.append(
        "</head>\n<body %s>\n<main id=\"contenido\">\n<section %s aria-labelledby=\"%s\">\n"
        % (
            _semantic_html_attrs(body_semantic, "body"),
            _semantic_html_attrs(section_semantic, "section"),
            _escape(chapter_id),
        )
    )
    h1 = _escape(title)
    for marker in chapter.get("title_footnotes", []):
        if marker in note_ids:
            note_id = note_ids[marker]
            back_id = _note_back_id(note_id, note_back_ids)
            title_note_ids.add(note_id)
            h1 += ('<a class="header-notes" id="%s" href="#%s" '
                   'aria-label="Ir a la nota %s" %s><sup>%s</sup></a>') % (
                       back_id, note_id, _escape(marker),
                       _semantic_html_attrs("noteref", "a"),
                       _escape(marker)
                   )
    if chapter.get("start") is not None:
        parts.append(_pagebreak_span(chapter["start"] + 1, chapter_id))
    parts.append('<h1 id="%s">%s</h1>\n'
                 % (_escape(chapter.get("chapter_id", "seccion")), h1))
    parts.append(_render_authors(authors, note_ids, note_back_ids))
    doi = chapter.get("doi")
    if doi:
        parts.append('<p class="doi"><a href="https://doi.org/%s">DOI: https://doi.org/%s</a></p>\n'
                     % (_escape(doi), _escape(doi)))

    prev_block = None
    page_frags = []
    fig_counter = [0]
    counters = {"h2": 0, "h3": 0, "h4": 0, "headings": []}
    biblio = [False]
    eq_ids = set()
    table_counter = [0]
    opening = True
    for page_index in range(chapter["start"], chapter["end"] + 1):
        page_number = page_index + 1
        context["heading"] = head_title
        for _level, _hid, text in reversed(counters["headings"]):
            if not is_bibliography_heading_text(text):
                context["heading"] = text
                break
        page_break = _pagebreak_span(page_number, chapter_id)
        pagination = {}
        frags, prev_block = render_page(
            doc[page_index], note_ids, prev_block, body_size, image_stem, images, fig_counter,
            chapter_id, counters, biblio, math_by_page.get(page_index + 1), eq_ids, note_back_ids,
            table_counter, context=context, language=language, alt_policy=alt_policy,
            chapter_start=opening, page_number=page_number, pagination=pagination,
        )
        if page_index == chapter["start"]:
            # La marca de la primera página ya se emitió antes del <h1>.
            page_frags.extend(frags)
        elif pagination.get("absorbed_page") == page_number:
            # La marca viaja dentro del bloque fusionado.
            page_frags.extend(frags)
        elif pagination.get("leading_frags"):
            # El bloque pendiente pertenece a la página anterior: la marca va
            # después de ese bloque y antes del contenido de esta página.
            leading = pagination["leading_frags"]
            page_frags.extend(frags[:leading])
            page_frags.append(page_break)
            page_frags.extend(frags[leading:])
        else:
            page_frags.append(page_break)
            page_frags.extend(frags)
        if opening and any(re.match(r"\s*<h[2-4][\s>]", frag) for frag in frags):
            opening = False

    # Último bloque diferido (la bibliografía suele terminar exactamente en la
    # última página del capítulo y nunca llega a renderizarse en una página
    # siguiente). Se renderiza aquí para no perderlo.
    if prev_block is not None:
        kind = "reference" if (_is_reference_block(prev_block) or biblio[0]) else "paragraph"
        page_frags.extend(_render_block(prev_block, kind, note_ids, body_size, chapter_id, counters, note_back_ids))

    page_frags = _move_pagebreaks_before_headings(page_frags)
    page_frags = _merge_keyword_paragraphs(page_frags)
    page_frags = _split_inline_citations(page_frags, opening_end=_chapter_opening_end(page_frags))
    page_frags = _group_transcription_paragraphs(page_frags)
    parts.extend(_wrap_bibliography(page_frags))

    # Notas de cuerpo que sí tienen ancla de retorno en el texto (superíndice
    # enlazado), para que `_render_notes` no deje enlaces rotos.
    back_note_ids = set()
    for frag in page_frags:
        for m in re.finditer(r'id="(nota-\d+)-back"', frag):
            back_note_ids.add(m.group(1))
    # Las notas de autor también tienen ancla de retorno (en el <noteref> del
    # autor), que está en `parts` y no en `page_frags`.
    for marker in author_markers:
        if marker in note_ids:
            back_note_ids.add(note_ids[marker])
    back_note_ids.update(title_note_ids)

    author_names = {marker: name for name, marker in authors if marker}
    parts.append(_render_notes(notes, note_ids, author_markers, back_note_ids, author_names))
    parts.append("</section>\n</main>\n</body>\n</html>\n")
    html = "".join(parts).replace(TRIPLE_BOND_CHAR, TRIPLE_BOND_ENTITY)
    html = merge_adjacent_em(html)
    if detect_languages:
        html, _report = tag_html(
            html,
            language or "es",
            options=TagOptions(candidates=tuple(language_candidates)),
        )
    return external_links_new_tab(html), images, counters["headings"]


# --------------------------------------------------------------------------- #
# Páginas de título (portadilla / portada)
# --------------------------------------------------------------------------- #


def _title_page_lines(page, min_size=TITLE_PAGE_MIN_SIZE):
    """Líneas de texto de una página, ordenadas por posición visual."""
    lines = []
    for block in _page_dict(page).get("blocks", []):
        if block.get("type", 0) != 0:
            continue
        for line in block.get("lines", []):
            spans = [s for s in line.get("spans", []) if s.get("text", "").strip()]
            if not spans:
                continue
            text = "".join(s.get("text", "") for s in spans)
            text = text.replace("\xa0", " ").replace("\xad", "")
            text = CONTROL_RE.sub("", text)
            text = re.sub(r"\s+", " ", text).strip()
            if not text:
                continue
            size = max(s.get("size", 0) for s in spans)
            if size < min_size:
                continue
            lines.append({
                "text": text,
                "size": size,
                "y": line["bbox"][1],
                "x": line["bbox"][0],
            })
    lines.sort(key=lambda item: (round(item["y"], 1), item["x"]))
    return lines


def _title_norm(text):
    """Normaliza un título para comparar líneas entre dos páginas."""
    t = unicodedata.normalize("NFKD", text or "")
    t = "".join(c for c in t if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", "", t.lower())


def _title_split(lines):
    """Separa las líneas del título principal y del subtítulo."""
    if not lines:
        return [], []
    max_size = max(line["size"] for line in lines)
    main = [line for line in lines if line["size"] >= max_size - TITLE_PAGE_MAIN_TOL]
    sub = [line for line in lines if line["size"] < max_size - TITLE_PAGE_MAIN_TOL]
    if not main:
        return sub, []
    return main, sub


def _render_title_lines(lines, tag, cls, element_id=""):
    text = " ".join(line["text"] for line in lines).strip()
    if not text:
        return ""
    id_attr = ' id="%s"' % element_id if element_id else ""
    return '<%s class="%s"%s>%s</%s>\n' % (tag, cls, id_attr, _escape(text), tag)


def _render_logos_image(page, rects, image_stem, images):
    """Renderiza la unión de varios rectángulos como una sola imagen."""
    if not rects:
        return ""

    union = pymupdf.Rect(rects[0])
    for rect in rects[1:]:
        union |= rect
    union = pymupdf.Rect(union.x0 - 4, union.y0 - 4, union.x1 + 4, union.y1 + 4)
    union &= page.rect
    if union.is_empty or union.width <= 0 or union.height <= 0:
        return ""

    z = IMAGE_DPI / 72.0
    with mupdf_quiet():
        pix = page.get_pixmap(clip=union, matrix=pymupdf.Matrix(z, z), alpha=False)
    name = "%s-logos.png" % image_stem
    images.append((name, pix.tobytes("png")))
    return '<div class="logos"><img src="image/%s" alt="Logotipos" /></div>\n' % _escape(name)


def _title_page_logos(page, image_stem, images):
    """Extrae todos los logotipos de la zona inferior como una sola imagen."""
    rects = []
    for info in page.get_image_info():
        rect = pymupdf.Rect(info["bbox"])
        if rect.width < 10 or rect.height < 5:
            continue
        if rect.y0 < page.rect.height * TITLE_PAGE_LOGO_ZONE:
            continue
        rects.append(rect)
    return _render_logos_image(page, rects, image_stem, images)


def _disclaimer_logos(page, image_stem, images):
    """Logotipos del disclaimer como una sola imagen, sin incluir el QR.

    Los logotipos combinan imágenes raster y trazados vectoriales, por eso se
    toman ambos. La zona empieza por debajo del QR.
    """
    zone = page.rect.height * DISCLAIMER_LOGO_ZONE
    rects = []
    for info in page.get_image_info():
        rect = pymupdf.Rect(info["bbox"])
        if rect.width < 5 or rect.height < 5:
            continue
        if rect.y0 < zone:
            continue
        rects.append(rect)
    for drawing in page.get_drawings():
        rect = pymupdf.Rect(drawing["rect"])
        if rect.width < 2 or rect.height < 2:
            continue
        if rect.y0 < zone:
            continue
        rects.append(rect)
    return _render_logos_image(page, rects, image_stem, images)


def _title_document(title, cls, content, css_href=None, language="es",
                    detect_languages=True, language_candidates=("en", "fr", "it"),
                    semantic=None):
    parts = [
        "<!DOCTYPE html>\n<html lang=\"%s\">\n<head>\n" % _escape(language or "es"),
        "<meta charset=\"utf-8\">\n",
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n',
        "<title>%s</title>\n" % _escape(title),
    ]
    if css_href:
        parts.append('<link rel="stylesheet" href="%s">\n' % _escape(css_href))
    parts.append("</head>\n<body %s>\n<main id=\"contenido\">\n"
                 % _semantic_html_attrs("frontmatter", "body"))
    section_attrs = ' aria-labelledby="titulo-libro"' if 'id="titulo-libro"' in content else ""
    if semantic:
        section_attrs += " " + _semantic_html_attrs(semantic, "section")
    parts.append('<section class="%s"%s>\n' % (cls, section_attrs))
    parts.append(content)
    parts.append("</section>\n</main>\n</body>\n</html>\n")
    html = "".join(parts)
    html = merge_adjacent_em(html)
    if detect_languages:
        html, _report = tag_html(
            html,
            language or "es",
            options=TagOptions(candidates=tuple(language_candidates)),
        )
    return external_links_new_tab(html)


def _matching_title_lines(page, ref_norm):
    """Líneas iniciales de `page` que forman el título de la página de referencia.

    Devuelve (líneas_del_título, resto_de_líneas). Si la página no empieza con
    el mismo título (p. ej. una página de comité), devuelve ([], []).
    """
    lines = _title_page_lines(page, 10.0)
    title_lines = []
    accumulated = ""
    for line in lines:
        candidate = (accumulated + " " + line["text"]).strip()
        candidate_norm = _title_norm(candidate)
        if candidate_norm and ref_norm.startswith(candidate_norm):
            title_lines.append(line)
            accumulated = candidate
        else:
            break
    if not title_lines:
        return [], []
    return title_lines, lines[len(title_lines):]


def find_title2_page(doc):
    """Página (0-based) de la segunda página de título, o None.

    Normalmente es la 5 visible (`doc[4]`). En cc433 esa página es el comité
    editorial y la portada real está en la 7, por eso se busca hacia delante.
    """
    if doc.page_count <= TITLE_PAGE:
        return None
    ref_lines = _title_page_lines(doc[TITLE_PAGE], TITLE_PAGE_MIN_SIZE)
    ref_norm = _title_norm(" ".join(line["text"] for line in ref_lines))
    if not ref_norm:
        return None
    end = min(doc.page_count, TITLE2_PAGE + TITLE2_SEARCH_LIMIT)
    for page_index in range(TITLE2_PAGE, end):
        title_lines, _rest = _matching_title_lines(doc[page_index], ref_norm)
        if title_lines:
            return page_index
    return None


def section_html(section, css_href=None, language="es", detect_languages=True,
                 language_candidates=("en", "fr", "it")):
    """Documento HTML de una portadilla de sección/parte.

    Estructura editorial acordada:

        <h1 id="seccion-1"><small>Primera Sección</small><br />ORÍGENES Y LEGADO</h1>
    """
    label = (section.get("label") or "").strip()
    title = (section.get("title") or "").strip()
    section_id = (section.get("section_id") or "seccion-1").strip()
    display_title = (section.get("display_title") or "").strip()
    if not display_title:
        display_title = (
            "%s. %s" % (label, title) if label and title else (label or title)
        )

    parts = [
        "<!DOCTYPE html>\n<html lang=\"%s\">\n<head>\n" % _escape(language or "es"),
        "<meta charset=\"utf-8\">\n",
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n',
        "<title>%s</title>\n" % _escape(display_title),
    ]
    if css_href:
        parts.append('<link rel="stylesheet" href="%s">\n' % _escape(css_href))
    parts.append(
        "</head>\n<body %s>\n<main id=\"contenido\">\n"
        % _semantic_html_attrs("bodymatter", "body")
    )
    parts.append(
        '<section class="portadilla-seccion" aria-labelledby="%s" %s>\n'
        % (_escape(section_id), _semantic_html_attrs("part", "section"))
    )
    parts.append(
        '<h1 id="%s"><small>%s</small><br />%s</h1>\n'
        % (_escape(section_id), _escape(label), _escape(title))
    )
    parts.append("</section>\n</main>\n</body>\n</html>\n")
    html = "".join(parts)
    html = merge_adjacent_em(html)
    if detect_languages:
        html, _report = tag_html(
            html,
            language or "es",
            options=TagOptions(candidates=tuple(language_candidates)),
        )
    return external_links_new_tab(html)


def title_html(doc, title, css_href=None, image_stem="title", language="es",
               detect_languages=True, language_candidates=("en", "fr", "it")):
    """Genera title.html a partir de la página 3 visible."""
    if doc.page_count <= TITLE_PAGE:
        return None, []
    page = doc[TITLE_PAGE]
    lines = _title_page_lines(page, TITLE_PAGE_MIN_SIZE)
    if not lines:
        return None, []

    main, sub = _title_split(lines)
    images = []
    content = _render_title_lines(main, "h1", "titulo-libro", "titulo-libro")
    content += _render_title_lines(sub, "p", "subtitulo")
    content += _title_page_logos(page, image_stem, images)
    return _title_document(
        title, "title-page", content, css_href,
        language=language, detect_languages=detect_languages,
        language_candidates=language_candidates,
        semantic="titlepage",
    ), images


def title2_html(doc, title, page_index=None, css_href=None, image_stem="title-2",
                language="es", detect_languages=True,
                language_candidates=("en", "fr", "it")):
    """Genera title-2.html a partir de la segunda página de título.

    Devuelve (html, imágenes, página_0_based). Si la página no es una página de
    título, devuelve (None, [], None).
    """
    if page_index is None:
        page_index = find_title2_page(doc)
    if page_index is None or page_index >= doc.page_count:
        return None, [], None

    ref_lines = _title_page_lines(doc[TITLE_PAGE], TITLE_PAGE_MIN_SIZE)
    ref_norm = _title_norm(" ".join(line["text"] for line in ref_lines))
    if not ref_norm:
        return None, [], None

    page = doc[page_index]
    title_lines, rest = _matching_title_lines(page, ref_norm)
    if not title_lines:
        return None, [], None

    main, sub = _title_split(title_lines)
    images = []
    content = _render_title_lines(main, "h1", "titulo-libro", "titulo-libro")
    content += _render_title_lines(sub, "p", "subtitulo")

    role = None
    authors = []
    for line in rest:
        text = line["text"].strip()
        if TITLE_PAGE_ROLE_RE.match(text):
            role = text
        elif text:
            authors.append(text)

    for text in authors:
        content += '<p class="autor">%s</p>\n' % _escape(text)
    if role:
        content += '<p class="rol">%s</p>\n' % _escape(role)
    content += _title_page_logos(page, image_stem, images)
    return _title_document(
        title, "title-page title-page-2", content, css_href,
        language=language, detect_languages=detect_languages,
        language_candidates=language_candidates,
        semantic="titlepage",
    ), images, page_index


def legales_html(doc, title, css_href=None, language="es", detect_languages=True,
                 language_candidates=("en", "fr", "it"), page_number=None):
    """Genera el HTML de la página de legales (créditos + ficha catalográfica).

    Devuelve un documento HTML completo con el contenido envuelto en
    <section class="legales">, sin título <h1> ni notas (es front matter).
    ``page_number`` es la página visible 1-based; por defecto, la histórica
    ``LEGALES_PAGE`` (página 6).
    """
    if page_number is not None:
        page_index = int(page_number) - 1
        if page_index < 0 or page_index >= doc.page_count:
            raise ValueError("Página de legales fuera de rango: %s" % page_number)
    else:
        page_index = LEGALES_PAGE
    page = doc[page_index]
    page_height = page.rect.height

    blocks = [b for b in _page_dict(page).get("blocks", []) if b.get("type", 0) == 0]
    # No se descarta la banda superior: en algunas fichas (p. ej. cc452) el
    # título del libro está a la altura del encabezado y forma parte de la
    # ficha catalográfica.
    blocks = [b for b in blocks if b["bbox"][1] <= page_height - FOOTER_MARGIN]
    # En cc448 la ficha catalográfica está al inicio de la página, pero el PDF
    # la guarda al final del flujo de contenido. Se ordena por posición visual
    # para que el HTML conserve el orden de lectura de la página.
    blocks.sort(key=lambda b: (round(b["bbox"][1], 1), b["bbox"][0]))
    blocks = _merge_blocks(blocks)

    frags = []
    for b in blocks:
        if not _block_text(b):
            continue
        frags.append(_render_paragraph(b, {}))

    content = LEGALES_DOI_TYPO_RE.sub(r"10.52501/cc.", "".join(frags))
    content = content.replace(TRIPLE_BOND_CHAR, TRIPLE_BOND_ENTITY)

    parts = [
        "<!DOCTYPE html>\n<html lang=\"%s\">\n<head>\n" % _escape(language or "es"),
        "<meta charset=\"utf-8\">\n",
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n',
        "<title>%s</title>\n" % _escape(title),
    ]
    if css_href:
        parts.append('<link rel="stylesheet" href="%s">\n' % _escape(css_href))
    parts.append("</head>\n<body %s>\n<main id=\"contenido\">\n"
                 % _semantic_html_attrs("frontmatter", "body"))
    parts.append('<section class="legales" aria-labelledby="legales-title" %s>\n'
                 % _semantic_html_attrs("copyright-page", "section"))
    parts.append('<h1 id="legales-title">Créditos y datos de la obra</h1>\n')
    parts.append(content)
    parts.append("</section>\n</main>\n</body>\n</html>\n")
    html = "".join(parts)
    html = merge_adjacent_em(html)
    if detect_languages:
        html, _report = tag_html(
            html,
            language or "es",
            options=TagOptions(candidates=tuple(language_candidates)),
        )
    return external_links_new_tab(html)


_NAME_RE = re.compile(r"^(Dr\.|Dra\.|Mtro\.|Mtra\.)\s+", re.IGNORECASE)
_AREA_RE = re.compile(r"ÁREA|AREA")


def _line_text(line):
    return "".join(s.get("text", "") for s in line.get("spans", [])).strip()


def _extract_comite(blocks):
    """Comité editorial (si existe): {header, area, members, blocks, y}.

    Los miembros son pares (nombre, institución). La institución va justo
    debajo del nombre (misma columna, ~11 pt), o en la segunda línea del mismo
    bloque. Devuelve None si no hay comité.
    """
    header = None
    header_idx = None
    area = None
    area_idx = None
    for i, b in enumerate(blocks):
        txt = _block_text(b)
        if COMITE_HEADER_RE.search(txt):
            header = txt
            header_idx = i
        elif _AREA_RE.search(txt):
            area = txt
            area_idx = i

    members = []
    skip = set()
    if header_idx is not None:
        skip.add(header_idx)
    if area_idx is not None:
        skip.add(area_idx)

    for i, b in enumerate(blocks):
        lines = b.get("lines", [])
        if not lines:
            continue
        name = _line_text(lines[0])
        if not _NAME_RE.match(name):
            continue
        inst = None
        if len(lines) >= 2:
            inst = _line_text(lines[1])
        else:
            nx0 = b["bbox"][0]
            ny0 = b["bbox"][1]
            # Institución = bloque directamente debajo (~11 pt), el más cercano
            # en x (la institución va sangrada a la derecha del nombre).
            candidates = [
                (abs(c["bbox"][0] - nx0), j)
                for j, c in enumerate(blocks)
                if j != i
                and not _NAME_RE.match(_block_text(c))
                and 4 <= c["bbox"][1] - ny0 <= 25
            ]
            if candidates:
                candidates.sort()
                _, j = candidates[0]
                inst = _block_text(blocks[j])
                skip.add(j)
        if inst:
            members.append((name, inst))
            skip.add(i)

    if not members and header is None:
        return None

    y = blocks[header_idx]["bbox"][1] if header_idx is not None else (
        blocks[min(skip)]["bbox"][1] if skip else None
    )
    return {"header": header, "area": area, "members": members, "blocks": skip, "y": y}


def _render_comite(comite):
    parts = ['<div class="comite">\n<h2>Comité editorial</h2>\n']
    if comite["area"]:
        parts.append('<p class="area">%s</p>\n' % _escape(comite["area"]))
    parts.append("<ul>\n")
    for name, inst in comite["members"]:
        parts.append(
            '<li><span class="nombre">%s</span> <span class="institucion">%s</span></li>\n'
            % (_escape(name), _escape(inst))
        )
    parts.append("</ul>\n</div>\n")
    return "".join(parts)


def disclaimer_html(doc, title, css_href=None, images_list=None, language="es",
                    detect_languages=True,
                    language_candidates=("en", "fr", "it")):
    """Genera el HTML de la página de disclaimer (presentación editorial).

    El texto se extrae como HTML; el comité editorial, si existe, se renderiza
    de forma estructurada y el DOI se enlaza. Los logotipos del pie se agregan
    como una sola imagen, excluyendo el QR.
    """
    page = doc[DISCLAIMER_PAGE]
    page_height = page.rect.height

    blocks = [b for b in _page_dict(page).get("blocks", []) if b.get("type", 0) == 0]
    blocks = [b for b in blocks if b["bbox"][3] >= HEADER_BAND and b["bbox"][1] <= page_height - FOOTER_MARGIN]

    comite = _extract_comite(blocks)

    frags = []
    for i, b in enumerate(blocks):
        if comite and i in comite["blocks"]:
            continue
        if not _block_text(b):
            continue
        frags.append((b["bbox"][1], _render_paragraph(b, {})))

    if comite and comite["members"]:
        frags.append((comite["y"] or 0.0, _render_comite(comite)))

    frags.sort(key=lambda t: t[0])
    content = "".join(html for _y, html in frags)
    content = DOI_ORG_RE.sub(
        lambda m: '<a href="https://doi.org/%s">%s%s</a>' % (m.group(2), m.group(1), m.group(2)),
        content,
    )
    content = content.replace(TRIPLE_BOND_CHAR, TRIPLE_BOND_ENTITY)

    if images_list is None:
        images_list = []
    content += _disclaimer_logos(page, "disclaimer", images_list)

    parts = [
        "<!DOCTYPE html>\n<html lang=\"%s\">\n<head>\n" % _escape(language or "es"),
        "<meta charset=\"utf-8\">\n",
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n',
        "<title>%s</title>\n" % _escape(title),
    ]
    if css_href:
        parts.append('<link rel="stylesheet" href="%s">\n' % _escape(css_href))
    parts.append("</head>\n<body %s>\n<main id=\"contenido\">\n"
                 % _semantic_html_attrs("frontmatter", "body"))
    parts.append('<section class="disclaimer" aria-labelledby="disclaimer-title" %s>\n'
                 % _semantic_html_attrs("preface", "section"))
    parts.append('<h1 id="disclaimer-title">Presentación editorial</h1>\n')
    parts.append(content)
    parts.append("</section>\n</main>\n</body>\n</html>\n")
    html = "".join(parts)
    html = merge_adjacent_em(html)
    if detect_languages:
        html, _report = tag_html(
            html,
            language or "es",
            options=TagOptions(candidates=tuple(language_candidates)),
        )
    return external_links_new_tab(html)
