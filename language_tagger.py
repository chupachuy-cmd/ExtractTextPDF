"""Detección y etiquetado del idioma de partes (``lang``) en HTML/XHTML.

El objetivo es cumplir WCAG 2.2 AA 3.1.2 sin cambiar el texto ni el aspecto:

* un bloque completo en otro idioma recibe ``lang`` en el propio bloque;
* un fragmento dentro de un bloque mixto se envuelve en ``<span lang="...">``;
* con ``TagOptions(tag_words=True)`` las palabras sueltas se contrastan con
  diccionarios Hunspell y con frecuencias de uso (``wordfreq``);
* la bibliografía no se etiqueta nunca;
* URLs, fórmulas, código, nombres propios y términos cortos se ignoran.

La detección de frases usa Lingua (offline). Si Lingua no está instalada, la
pasada de frases se omite; la pasada léxica puede seguir funcionando si están
los diccionarios y ``spylls``. En EPUB/XHTML, ``mirror_xml_lang`` copia cada
``lang`` a ``xml:lang``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

from lxml import etree, html as lxml_html

XML_LANG = "{http://www.w3.org/XML/1998/namespace}lang"
EPUB_NS = "http://www.idpf.org/2007/ops"

# Idiomas que Lingua puede cargar. Se puede ampliar sin tocar el resto del
# pipeline; el detector solo construye los modelos de los códigos pedidos.
try:  # pragma: no cover - depende del entorno
    from lingua import Language, LanguageDetectorBuilder

    _LINGUA_AVAILABLE = True
except Exception:  # noqa: BLE001
    Language = None  # type: ignore[assignment]
    LanguageDetectorBuilder = None  # type: ignore[assignment]
    _LINGUA_AVAILABLE = False

_LANGUAGE_BY_CODE = {}
if _LINGUA_AVAILABLE:
    _LANGUAGE_BY_CODE = {
        "es": Language.SPANISH,
        "en": Language.ENGLISH,
        "fr": Language.FRENCH,
        "it": Language.ITALIAN,
        "pt": Language.PORTUGUESE,
        "de": Language.GERMAN,
        "la": Language.LATIN,
        "nl": Language.DUTCH,
        "ca": Language.CATALAN,
        "eu": Language.BASQUE,
        "ro": Language.ROMANIAN,
        "ru": Language.RUSSIAN,
        "ar": Language.ARABIC,
        "zh": Language.CHINESE,
        "ja": Language.JAPANESE,
        "ko": Language.KOREAN,
    }

_CODE_BY_LANGUAGE = {
    "SPANISH": "es",
    "ENGLISH": "en",
    "FRENCH": "fr",
    "ITALIAN": "it",
    "PORTUGUESE": "pt",
    "GERMAN": "de",
    "LATIN": "la",
    "DUTCH": "nl",
    "CATALAN": "ca",
    "GALICIAN": "gl",
    "BASQUE": "eu",
    "ROMANIAN": "ro",
    "RUSSIAN": "ru",
    "ARABIC": "ar",
    "CHINESE": "zh",
    "JAPANESE": "ja",
    "KOREAN": "ko",
}

# Idiomas que se pueden detectar por defecto en las obras en español.
DEFAULT_CANDIDATES = ("en", "fr", "it")

_BLOCK_TAGS = {
    "p", "li", "td", "th", "dd", "dt", "caption", "figcaption",
    "blockquote", "h1", "h2", "h3", "h4", "h5", "h6",
}
_HEADING_TAGS = {"h1", "h2", "h3", "h4", "h5", "h6"}
_INLINE_TAGS = {
    "a", "abbr", "b", "cite", "em", "i", "mark", "q", "s", "small",
    "span", "strong", "u",
}
_SKIP_TAGS = {
    "math", "code", "pre", "kbd", "samp", "var", "script", "style",
    "sup", "sub", "img", "br", "hr", "input", "button", "select",
    "textarea", "svg", "audio", "video", "canvas", "iframe", "object",
    "embed", "map", "area", "link", "meta",
}
_SKIP_CLASSES = {
    "versalitas", "pagebreak", "nombre", "institucion", "autor",
    "autores", "autores-doi", "rol", "comite", "area",
}
_BIBLIO_CLASSES = {
    "bibliografia", "bibliografía", "referencias", "references",
    "bibliography", "referencia", "reference",
}

_HONORIFIC_RE = re.compile(
    r"^(?:Dr\.|Dra\.|Mtro\.|Mtra\.|Lic\.|Prof\.|Ph\.?\s?D\.)\s+",
    re.IGNORECASE,
)
_CITATION_RE = re.compile(
    r"^\([^()]*\b(?:19|20)\d{2}\b[^()]*\)\.?$",
    re.DOTALL,
)
_MATH_CHARS_RE = re.compile(
    r"[\U0001D400-\U0001D7FF=+−×÷·^_∫∑√∞≤≥≈±]"
)
_BIBLIO_HEADING_RE = re.compile(
    r"^(?:referencias|bibliograf[ií]a|references|bibliography)\b",
    re.IGNORECASE,
)

_QUOTE_RE = re.compile(
    r"“([^”]{8,})”"
    r"|«([^»]{8,})»"
    r"|\"([^\"]{8,})\""
    r"|‘([^’]{8,})’",
    re.DOTALL,
)
_SENTENCE_END_RE = re.compile(r"[.!?…]+(?:\s+|$)")
_URL_RE = re.compile(
    r"(?:https?://|www\.|doi\.org|orcid\.org|10\.\d{4,9}/)\S+",
    re.IGNORECASE,
)
_EMAIL_RE = re.compile(r"\S+@\S+\.\S+")
_WORD_RE = re.compile(r"[^\W\d_]+", re.UNICODE)
_LETTER_RE = re.compile(r"[^\W\d_]", re.UNICODE)

_KNOWN_HEADINGS = (
    # Inglés
    ("abstract", "en"),
    ("introduction", "en"),
    ("conclusion", "en"),
    ("conclusions", "en"),
    ("references", "en"),
    ("acknowledgements", "en"),
    ("acknowledgments", "en"),
    ("keywords", "en"),
    # Francés
    ("resume", "fr"),
    ("résumé", "fr"),
    ("introduction", "fr"),
    ("conclusion", "fr"),
    ("references", "fr"),
    ("références", "fr"),
    ("remerciements", "fr"),
    ("mots-cles", "fr"),
    ("mots-clés", "fr"),
    # Italiano
    ("riassunto", "it"),
    ("introduzione", "it"),
    ("conclusione", "it"),
    ("conclusioni", "it"),
    ("riferimenti", "it"),
    ("parole chiave", "it"),
)


@dataclass(frozen=True)
class TagOptions:
    """Umbrales y configuración del etiquetado."""

    candidates: tuple[str, ...] = DEFAULT_CANDIDATES
    block_confidence: float = 0.80
    block_margin: float = 0.15
    title_confidence: float = 0.85
    title_margin: float = 0.15
    inline_confidence: float = 0.90
    inline_margin: float = 0.20
    quote_confidence: float = 0.85
    quote_margin: float = 0.15
    min_chars: int = 24
    min_words: int = 4
    title_min_chars: int = 12
    title_min_words: int = 3
    inline_min_chars: int = 30
    inline_min_words: int = 5
    min_relative_distance: float = 0.15
    # Pasada de frases (Lingua) y pasada léxica (palabras sueltas).
    tag_phrases: bool = True
    tag_words: bool = False
    word_min_len: int = 3
    word_min_run: int = 1
    word_tag_capitalized: bool = False
    word_tag_all_caps: bool = False
    word_ignore: frozenset[str] = frozenset()
    word_dest: str | None = None
    word_use_frequency: bool = True
    word_min_freq: float = 3.0
    word_freq_margin: float = 1.0
    word_capitalized_freq_margin: float = 1.5
    word_skip_tables: bool = True
    word_skip_italic_names: bool = True


@dataclass
class LanguageGuess:
    lang: str
    confidence: float
    margin: float


@dataclass
class LanguageTag:
    lang: str
    text: str
    confidence: float
    margin: float
    kind: str
    element: str


@dataclass
class TagReport:
    tags: list[LanguageTag] = field(default_factory=list)
    skipped_bibliography: int = 0
    words_checked: int = 0
    words_tagged: int = 0

    @property
    def counts(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for tag in self.tags:
            counts[tag.lang] = counts.get(tag.lang, 0) + 1
        return counts


_detectors: dict[tuple[str, ...], object] = {}


def _detector(base_lang: str, candidates: Iterable[str]):
    if not _LINGUA_AVAILABLE:
        return None
    base = (base_lang or "es").split("-")[0].lower()
    codes = tuple(
        dict.fromkeys(
            code.split("-")[0].lower()
            for code in (base, *candidates)
            if code and code.split("-")[0].lower() in _LANGUAGE_BY_CODE
        )
    )
    # Si la obra no está en español, el español sigue siendo una parte
    # habitual (citas, títulos, referencias) y debe poder detectarse.
    if base != "es" and "es" in _LANGUAGE_BY_CODE and "es" not in codes:
        codes = tuple(dict.fromkeys((base, "es", *codes)))
    if len(codes) < 2:
        return None
    if codes not in _detectors:
        try:
            _detectors[codes] = (
                LanguageDetectorBuilder.from_languages(
                    *[_LANGUAGE_BY_CODE[code] for code in codes]
                )
                .with_preloaded_language_models()
                .build()
            )
        except Exception:  # noqa: BLE001
            return None
    return _detectors[codes]


def _normalize(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def _letters(text: str) -> int:
    return len(_LETTER_RE.findall(text or ""))


def _words(text: str) -> int:
    return len(_WORD_RE.findall(text or ""))


def _looks_neutral(text: str) -> bool:
    """True para texto que no debe etiquetarse (URL, correo, números, etc.)."""
    text = (text or "").strip()
    if not text:
        return True
    if _URL_RE.search(text) or _EMAIL_RE.search(text):
        return True
    if _HONORIFIC_RE.match(text):
        # Nombres de personas con tratamiento: no son una parte idiomática.
        return True
    if _CITATION_RE.match(text):
        # Cita parentética suelta: organización, año, etc.
        return True
    if len(_MATH_CHARS_RE.findall(text)) >= 3:
        # Fórmula o expresión matemática extraída como texto plano.
        return True
    if _letters(text) < 3:
        return True
    # Fórmulas, fechas, páginas, identificadores: mayoría de dígitos/símbolos.
    alnum = sum(1 for c in text if c.isalnum())
    if alnum and (sum(1 for c in text if c.isdigit()) / alnum) > 0.45:
        return True
    return False


def _eligible(text: str, *, min_chars: int, min_words: int) -> bool:
    text = _normalize(text)
    if len(text) < min_chars or _words(text) < min_words:
        return False
    return not _looks_neutral(text)


def detect_language(
    text: str,
    base_lang: str = "es",
    candidates: Iterable[str] = DEFAULT_CANDIDATES,
    *,
    min_chars: int = 24,
    min_words: int = 4,
) -> LanguageGuess | None:
    """Devuelve la mejor conjetura si el texto es suficientemente claro.

    No aplica umbrales de confianza: eso lo decide quien llama según el tipo de
    unidad (bloque, título, span inline, cita).
    """
    text = _normalize(text)
    if not _eligible(text, min_chars=min_chars, min_words=min_words):
        return None
    detector = _detector(base_lang, candidates)
    if detector is None:
        return None
    try:
        values = detector.compute_language_confidence_values(text)
    except Exception:  # noqa: BLE001
        return None
    if len(values) < 2:
        return None
    top = values[0]
    second = values[1]
    code = _CODE_BY_LANGUAGE.get(top.language.name, top.language.name.lower())
    margin = float(top.value) - float(second.value)
    return LanguageGuess(code, float(top.value), margin)


def lang_attr(
    text: str,
    base_lang: str = "es",
    candidates: Iterable[str] = DEFAULT_CANDIDATES,
) -> str:
    """Devuelve `` lang="xx"`` si el texto es extranjero, o cadena vacía."""
    base = (base_lang or "es").split("-")[0].lower()
    guess = detect_language(text, base_lang, candidates)
    if (
        guess
        and guess.lang != base
        and guess.confidence >= 0.85
        and guess.margin >= 0.15
    ):
        return ' lang="%s"' % guess.lang
    return ""


def _localname(el) -> str:
    if not isinstance(el.tag, str):
        return ""
    try:
        return etree.QName(el).localname.lower()
    except Exception:  # noqa: BLE001
        return el.tag.lower()


def _text_content(el) -> str:
    return "".join(el.itertext())


def _visible_text(el) -> str:
    """Texto del bloque excluyendo subárboles que nunca se etiquetan."""
    parts: list[str] = []
    if el.text:
        parts.append(el.text)
    for child in el:
        if _localname(child) not in _SKIP_TAGS:
            parts.append(_text_content(child))
        if child.tail:
            parts.append(child.tail)
    return "".join(parts)


def _classes(el) -> set[str]:
    return set((el.get("class") or "").lower().split())


def _has_lang(el) -> bool:
    return bool((el.get("lang") or el.get(XML_LANG) or "").strip())


def _has_lang_ancestor(el) -> bool:
    parent = el.getparent()
    while parent is not None:
        # El lang raíz es el idioma de la página, no de una parte.
        if _localname(parent) != "html" and _has_lang(parent):
            return True
        parent = parent.getparent()
    return False


def _has_lang_descendant(el) -> bool:
    for child in el.iterdescendants():
        if _has_lang(child):
            return True
    return False


def _has_bibliography_ancestor(el) -> bool:
    parent = el.getparent()
    while parent is not None:
        if _is_bibliography_element(parent):
            return True
        parent = parent.getparent()
    return False


def _is_bibliography_element(el) -> bool:
    if _localname(el) in {"bibliography", "references"}:
        return True
    etype = el.get("epub:type") or el.get("{%s}type" % EPUB_NS) or ""
    if "bibliography" in etype.split():
        return True
    return bool(_classes(el) & _BIBLIO_CLASSES)


def _is_bibliography(el) -> bool:
    return _is_bibliography_element(el) or _has_bibliography_ancestor(el)


def _has_block_child(el) -> bool:
    for child in el:
        if _localname(child) in _BLOCK_TAGS:
            return True
    return False


def _has_skip_class_ancestor(el) -> bool:
    parent = el.getparent()
    while parent is not None:
        if _classes(parent) & _SKIP_CLASSES:
            return True
        parent = parent.getparent()
    return False


def _has_table_ancestor(el, *, include_self: bool) -> bool:
    node = el if include_self else el.getparent()
    while node is not None:
        if _localname(node) in {"td", "th"}:
            return True
        node = node.getparent()
    return False


def _starts_with_capital(text: str) -> bool:
    match = re.match(r"\s*[^\W\d_]", text or "")
    return bool(match and match.group(0).isupper())


def _thresholds(kind: str) -> tuple[float, float, int, int]:
    """(confianza, margen, min_chars, min_words) según el tipo de unidad."""
    if kind in {"heading", "title", "caption"}:
        return (0.85, 0.15, 12, 3)
    if kind == "quote":
        return (0.85, 0.15, 20, 4)
    if kind in {"cell", "note"}:
        return (0.85, 0.15, 24, 4)
    if kind == "inline":
        return (0.90, 0.20, 30, 5)
    return (0.80, 0.15, 24, 4)


def _kind_for(el) -> str:
    name = _localname(el)
    if name in _HEADING_TAGS:
        return "heading"
    if name in {"caption", "figcaption"}:
        return "caption"
    if name in {"td", "th"}:
        return "cell"
    if name == "li" and _is_note_item(el):
        return "note"
    return "block"


def _is_note_item(el) -> bool:
    if (el.get("id") or "").startswith("nota-"):
        return True
    parent = el.getparent()
    while parent is not None:
        if "notas" in _classes(parent) or _localname(parent) == "aside":
            return True
        parent = parent.getparent()
    return False


def _accept(guess: LanguageGuess | None, base: str, kind: str) -> bool:
    if guess is None or guess.lang == base:
        return False
    conf, margin, _min_chars, _min_words = _thresholds(kind)
    return guess.confidence >= conf and guess.margin >= margin


def _record(report: TagReport, el, guess: LanguageGuess, kind: str, text: str) -> None:
    report.tags.append(
        LanguageTag(
            lang=guess.lang,
            text=_normalize(text)[:160],
            confidence=guess.confidence,
            margin=guess.margin,
            kind=kind,
            element=_localname(el),
        )
    )


def _set_lang(el, guess: LanguageGuess, report: TagReport, kind: str, text: str) -> None:
    el.set("lang", guess.lang)
    _record(report, el, guess, kind, text)


def _quote_content_span(match: re.Match) -> tuple[int, int] | None:
    for index in range(1, 6):
        if match.group(index) is not None:
            return match.span(index)
    return None


def _sentence_chunks(text: str) -> list[str]:
    """Divide en frases conservando el texto exacto (incluidos espacios)."""
    chunks: list[str] = []
    start = 0
    for match in _SENTENCE_END_RE.finditer(text):
        end = match.end()
        if end > start:
            chunks.append(text[start:end])
        start = end
    if start < len(text):
        chunks.append(text[start:])
    return chunks or [text]


def _has_quoted_foreign(text: str, base: str, options: TagOptions) -> bool:
    """True si hay una cita extranjera dentro de un texto base.

    En ese caso conviene etiquetar solo la cita, no el bloque completo: el
    detector puede dejarse llevar por la longitud de la cita inglesa.
    """
    for match in _QUOTE_RE.finditer(text):
        content_span = _quote_content_span(match)
        if content_span is None:
            continue
        start, end = content_span
        content = text[start:end]
        qguess = detect_language(
            content, base, options.candidates,
            min_chars=20, min_words=4,
        )
        if not (
            qguess
            and qguess.lang != base
            and qguess.confidence >= 0.85
            and qguess.margin >= 0.15
        ):
            continue
        outside = (text[:start] + " " + text[end:]).strip()
        if not _eligible(outside, min_chars=12, min_words=3):
            continue
        oguess = detect_language(
            outside, base, options.candidates,
            min_chars=12, min_words=3,
        )
        if oguess and oguess.lang == base:
            return True
    return False


def _foreign_segments(
    text: str,
    base: str,
    options: TagOptions,
    *,
    kind: str = "block",
) -> list[tuple[str, str | None]]:
    """Devuelve segmentos que cubren ``text`` con el idioma de los extranjeros.

    Estrategia conservadora:
    1. si todo el nodo es extranjero, se etiqueta entero;
    2. si hay comillas, se detecta el contenido de cada cita;
    3. el resto se divide en frases y se detectan por separado.
    """
    if not text:
        return []
    conf, margin, min_chars, min_words = _thresholds(kind)
    if not _has_quoted_foreign(text, base, options):
        guess = detect_language(
            text, base, options.candidates,
            min_chars=min_chars, min_words=min_words,
        )
        if guess and guess.lang != base and guess.confidence >= conf and guess.margin >= margin:
            return [(text, guess.lang)]

    pieces: list[tuple[str, str | None]] = []
    cursor = 0
    for match in _QUOTE_RE.finditer(text):
        content_span = _quote_content_span(match)
        if content_span is None:
            continue
        start, end = content_span
        if start > cursor:
            pieces.extend(_sentence_segments(text[cursor:start], base, options, kind=kind))
        content = text[start:end]
        qconf, qmargin, qchars, qwords = _thresholds("quote")
        qguess = detect_language(
            content, base, options.candidates,
            min_chars=qchars, min_words=qwords,
        )
        if qguess and qguess.lang != base and qguess.confidence >= qconf and qguess.margin >= qmargin:
            pieces.append((content, qguess.lang))
        else:
            pieces.append((content, None))
        cursor = end
    if cursor < len(text):
        pieces.extend(_sentence_segments(text[cursor:], base, options, kind=kind))

    if not any(lang for _segment, lang in pieces):
        return []
    return pieces


def _sentence_segments(
    text: str,
    base: str,
    options: TagOptions,
    *,
    kind: str = "block",
) -> list[tuple[str, str | None]]:
    if not text:
        return []
    conf, margin, min_chars, min_words = _thresholds(kind)
    pieces: list[tuple[str, str | None]] = []
    for chunk in _sentence_chunks(text):
        if not chunk:
            continue
        guess = detect_language(
            chunk, base, options.candidates,
            min_chars=min_chars, min_words=min_words,
        )
        if guess and guess.lang != base and guess.confidence >= conf and guess.margin >= margin:
            pieces.append((chunk, guess.lang))
        else:
            pieces.append((chunk, None))
    return pieces


def _span_for(owner):
    """Crea un <span> en el mismo namespace que el elemento contenedor."""
    try:
        namespace = etree.QName(owner).namespace
    except Exception:  # noqa: BLE001
        namespace = None
    if namespace:
        return etree.Element("{%s}span" % namespace)
    return etree.Element("span")


def _insert_segments(owner, attr: str, segments: list[tuple[str, str | None]]) -> None:
    """Sustituye ``owner.text`` o ``owner.tail`` por texto + spans con lang."""
    if not segments:
        return
    if attr == "tail":
        parent = owner.getparent()
        if parent is None:
            return
        insert_at = parent.index(owner) + 1
        setattr(owner, "tail", None)
        last_element = None
        for segment, lang in segments:
            if lang:
                span = _span_for(owner)
                span.set("lang", lang)
                span.text = segment
                parent.insert(insert_at, span)
                insert_at += 1
                last_element = span
            else:
                if last_element is None:
                    owner.tail = (owner.tail or "") + segment
                else:
                    last_element.tail = (last_element.tail or "") + segment
        return

    owner.text = None
    insert_at = 0
    last_element = None
    for segment, lang in segments:
        if lang:
            span = _span_for(owner)
            span.set("lang", lang)
            span.text = segment
            owner.insert(insert_at, span)
            insert_at += 1
            last_element = span
        else:
            if last_element is None:
                owner.text = (owner.text or "") + segment
            else:
                last_element.tail = (last_element.tail or "") + segment


def _tag_text_owner(owner, attr: str, base: str, options: TagOptions, report: TagReport) -> None:
    text = getattr(owner, attr, None) or ""
    if not text.strip():
        return
    if attr == "text":
        if _has_lang(owner) or _has_lang_ancestor(owner):
            return
    else:
        parent = owner.getparent()
        if parent is None or _has_lang(parent) or _has_lang_ancestor(parent):
            return
    if _is_bibliography(owner):
        report.skipped_bibliography += 1
        return
    segments = _foreign_segments(text, base, options)
    if not segments:
        return
    for segment, lang in segments:
        if not lang:
            continue
        guess = LanguageGuess(lang, 1.0, 1.0)
        report.tags.append(
            LanguageTag(
                lang=lang,
                text=_normalize(segment)[:160],
                confidence=1.0,
                margin=1.0,
                kind="inline",
                element=_localname(owner) or "text",
            )
        )
    _insert_segments(owner, attr, segments)


def _tag_inline_element(
    child,
    base: str,
    options: TagOptions,
    report: TagReport,
) -> None:
    name = _localname(child)
    if not name or name in _SKIP_TAGS:
        return
    if name in _BLOCK_TAGS:
        return
    if _has_lang(child) or _has_lang_ancestor(child):
        return
    if _classes(child) & _SKIP_CLASSES or _has_skip_class_ancestor(child):
        return
    if _is_bibliography(child):
        report.skipped_bibliography += 1
        return
    if name == "a":
        href = (child.get("href") or "").strip()
        classes = _classes(child)
        if "header-notes" in classes or href.startswith("#nota-") or href.endswith("-back"):
            return
    text = _normalize(_text_content(child))
    if not text:
        return
    kind = "title" if name in {"em", "i", "cite", "q", "strong", "a"} else "inline"
    conf, margin, min_chars, min_words = _thresholds(kind)
    guess = detect_language(
        text, base, options.candidates,
        min_chars=min_chars, min_words=min_words,
    )
    if guess and guess.lang != base and guess.confidence >= conf and guess.margin >= margin:
        _set_lang(child, guess, report, kind, text)
        return
    _process_inline_children(child, base, options, report)


def _process_inline_children(el, base: str, options: TagOptions, report: TagReport) -> None:
    _tag_text_owner(el, "text", base, options, report)
    for child in list(el):
        name = _localname(child)
        if not name:
            continue
        if _has_lang(child):
            _tag_text_owner(child, "tail", base, options, report)
            continue
        if name in _SKIP_TAGS or name in _BLOCK_TAGS:
            _tag_text_owner(child, "tail", base, options, report)
            continue
        if _is_bibliography(child):
            report.skipped_bibliography += 1
            _tag_text_owner(child, "tail", base, options, report)
            continue
        _tag_inline_element(child, base, options, report)
        _tag_text_owner(child, "tail", base, options, report)


def _known_heading_lang(text: str, base: str) -> str | None:
    normalized = _normalize(text).lower()
    normalized = re.sub(r"[^a-záéíóúüñçàèìòùâêîôûëï\s-]", "", normalized)
    matches = [lang for heading, lang in _KNOWN_HEADINGS if normalized == heading]
    if base in matches:
        return None
    for lang in matches:
        if lang != base:
            return lang
    return None


def _process_block(el, base: str, options: TagOptions, report: TagReport) -> None:
    name = _localname(el)
    if name not in _BLOCK_TAGS:
        return
    if _has_lang(el) or _has_lang_ancestor(el):
        return
    if _classes(el) & _SKIP_CLASSES or _has_skip_class_ancestor(el):
        return
    if _is_bibliography(el):
        report.skipped_bibliography += 1
        return

    # Si ya hay partes etiquetadas dentro, no se vuelve a decidir el bloque
    # completo: se conservan y solo se buscan nuevos fragmentos.
    if _has_lang_descendant(el):
        _process_inline_children(el, base, options, report)
        return

    text = _normalize(_visible_text(el))
    if not text:
        return

    if name in _HEADING_TAGS and _BIBLIO_HEADING_RE.match(text):
        report.skipped_bibliography += 1
        return

    if name in _HEADING_TAGS:
        known = _known_heading_lang(text, base)
        if known:
            _set_lang(el, LanguageGuess(known, 1.0, 1.0), report, "heading", text)
            return

    kind = _kind_for(el)
    conf, margin, min_chars, min_words = _thresholds(kind)
    guess = detect_language(
        text, base, options.candidates,
        min_chars=min_chars, min_words=min_words,
    )
    if (
        guess
        and guess.lang != base
        and guess.confidence >= conf
        and guess.margin >= margin
        and not _has_quoted_foreign(text, base, options)
    ):
        _set_lang(el, guess, report, kind, text)
        return

    # Bloque del idioma base: buscar partes extranjeras dentro.
    if _has_block_child(el):
        return
    _process_inline_children(el, base, options, report)


def _word_rules(options: TagOptions):
    from word_language import WordRules

    return WordRules(
        min_len=options.word_min_len,
        min_run=options.word_min_run,
        tag_capitalized=options.word_tag_capitalized,
        tag_all_caps=options.word_tag_all_caps,
        ignore_words=options.word_ignore,
        use_frequency=options.word_use_frequency,
        min_freq=options.word_min_freq,
        freq_margin=options.word_freq_margin,
        capitalized_freq_margin=options.word_capitalized_freq_margin,
        skip_tables=options.word_skip_tables,
        skip_italic_names=options.word_skip_italic_names,
    )


def _tag_words_owner(
    owner,
    attr: str,
    lexicon,
    rules,
    report: TagReport,
) -> None:
    """Etiqueta las palabras extranjeras de ``owner.text`` o ``owner.tail``."""
    text = getattr(owner, attr, None) or ""
    if not text.strip():
        return
    if attr == "text":
        if _has_lang(owner) or _has_lang_ancestor(owner):
            return
        if _classes(owner) & _SKIP_CLASSES or _has_skip_class_ancestor(owner):
            return
    else:
        parent = owner.getparent()
        if parent is None or _localname(parent) == "head":
            return
        if _has_lang(parent) or _has_lang_ancestor(parent):
            return
        if (
            _classes(parent) & _SKIP_CLASSES
            or _has_skip_class_ancestor(parent)
        ):
            return
    if _is_bibliography(owner):
        return
    if rules.skip_tables and _has_table_ancestor(
        owner, include_self=(attr == "text")
    ):
        # En celdas abundan nombres científicos, unidades y siglas: la pasada
        # léxica es demasiado ruidosa ahí. El etiquetado de frases sigue
        # funcionando para bloques completos.
        return
    if (
        rules.skip_italic_names
        and attr == "text"
        and _localname(owner) in {"em", "i"}
        and len(_WORD_RE.findall(text)) >= 2
        and _starts_with_capital(text)
    ):
        # «Coffe arabica», «The Great Gatsby»: nombres científicos y títulos
        # en cursiva; el etiquetado de frases ya se ocupa de los títulos.
        return

    from word_language import lexical_segments

    result = lexical_segments(text, lexicon, rules)
    report.words_checked += result.checked
    if not result.tagged:
        return
    report.words_tagged += result.tagged

    # Si todo el contenido de un inline es extranjero, se pone lang en el
    # propio elemento en vez de envolverlo en un span adicional.
    if (
        attr == "text"
        and _localname(owner) in _INLINE_TAGS
        and not len(owner)
        and len(result.segments) == 1
        and result.segments[0][1]
    ):
        _set_lang(
            owner,
            LanguageGuess(result.segments[0][1], 1.0, 1.0),
            report,
            "word",
            text,
        )
        return

    for segment, lang in result.segments:
        if not lang:
            continue
        report.tags.append(
            LanguageTag(
                lang=lang,
                text=_normalize(segment)[:160],
                confidence=1.0,
                margin=1.0,
                kind="word" if len(_WORD_RE.findall(segment)) <= 1 else "words",
                element=_localname(owner) or "text",
            )
        )
    _insert_segments(owner, attr, result.segments)


def _tag_words_tree(
    root,
    lexicon,
    rules,
    report: TagReport,
) -> None:
    for el in list(root.iter()):
        if not isinstance(el.tag, str):
            continue
        name = _localname(el)
        if name in {"head", "title", "meta", "link"}:
            continue
        if name in _SKIP_TAGS:
            _tag_words_owner(el, "tail", lexicon, rules, report)
            continue
        if name == "a":
            href = (el.get("href") or "").strip()
            classes = _classes(el)
            if (
                "header-notes" in classes
                or href.startswith("#nota-")
                or href.endswith("-back")
            ):
                _tag_words_owner(el, "tail", lexicon, rules, report)
                continue
        _tag_words_owner(el, "text", lexicon, rules, report)
        _tag_words_owner(el, "tail", lexicon, rules, report)


def tag_tree(
    root,
    base_lang: str = "es",
    *,
    options: TagOptions | None = None,
    report: TagReport | None = None,
    lexicon=None,
) -> TagReport:
    """Aplica ``lang`` a un árbol lxml ya parseado. Es idempotente."""
    options = options or TagOptions()
    report = report or TagReport()
    base = (base_lang or "es").split("-")[0].lower()

    if options.tag_phrases and _LINGUA_AVAILABLE:
        # Se materializa la lista: el recorrido puede insertar spans.
        for el in list(root.iter()):
            if not isinstance(el.tag, str):
                continue
            if _localname(el) not in _BLOCK_TAGS:
                continue
            _process_block(el, base, options, report)

    if options.tag_words:
        from dictionary_manager import Lexicon

        if lexicon is None:
            lexicon = Lexicon(base, options.candidates, options.word_dest)
        if getattr(lexicon, "available", False):
            _tag_words_tree(
                root,
                lexicon,
                _word_rules(options),
                report,
            )
    return report


def tag_html(
    html: str,
    base_lang: str = "es",
    *,
    options: TagOptions | None = None,
    lexicon=None,
) -> tuple[str, TagReport]:
    """Etiqueta un documento HTML completo y lo devuelve serializado.

    Si no se añade ninguna etiqueta, devuelve el HTML original sin reescribirlo.
    """
    options = options or TagOptions()
    report = TagReport()
    if not (html or "").strip():
        return html, report
    if not _LINGUA_AVAILABLE and not options.tag_words:
        return html, report
    try:
        root = lxml_html.document_fromstring(html)
    except Exception:  # noqa: BLE001
        return html, report
    tag_tree(root, base_lang, options=options, report=report, lexicon=lexicon)
    if not report.tags:
        return html, report
    body = etree.tostring(root, encoding="unicode", method="html")
    return "<!DOCTYPE html>\n" + body, report


def mirror_xml_lang(root) -> None:
    """Copia ``lang`` a ``xml:lang`` en todos los elementos que lo tengan."""
    for el in root.iter():
        if not isinstance(el.tag, str):
            continue
        lang = (el.get("lang") or "").strip()
        if not lang:
            continue
        # Evita duplicar el atributo cuando ya existe como cadena literal
        # ("xml:lang") además de la forma namespaced de lxml.
        if "xml:lang" in el.attrib:
            del el.attrib["xml:lang"]
        el.set(XML_LANG, lang)


def tag_folder_html(
    folder: Path | str,
    base_lang: str = "es",
    candidates: Iterable[str] = DEFAULT_CANDIDATES,
    *,
    options: TagOptions | None = None,
) -> tuple[int, int]:
    """Aplica el etiquetado a los HTML de una carpeta ya generada.

    Devuelve ``(archivos_modificados, etiquetas_añadidas)``. Solo escribe los
    archivos que cambian; no elimina etiquetas existentes. Con
    ``options.tag_words`` se crea un solo lexicon para toda la carpeta.
    """
    folder = Path(folder)
    files = sorted(
        p for p in (*folder.glob("*.html"), *folder.glob("*.htm")) if p.is_file()
    )
    changed = 0
    tags = 0
    options = options or TagOptions(candidates=tuple(candidates))
    lexicon = None
    if options.tag_words:
        from dictionary_manager import Lexicon

        lexicon = Lexicon(base_lang, options.candidates, options.word_dest)
    for path in files:
        original = path.read_text(encoding="utf-8", errors="replace")
        tagged, report = tag_html(
            original, base_lang, options=options, lexicon=lexicon
        )
        if tagged != original:
            path.write_text(tagged, encoding="utf-8", newline="")
            changed += 1
        tags += len(report.tags)
    return changed, tags
