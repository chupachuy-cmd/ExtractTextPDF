"""Construcción y limpieza de texto alternativo extraída de ``normalizer``.

``normalizer`` reexporta estas funciones para mantener la compatibilidad.
"""

from __future__ import annotations

import re
import unicodedata

from rules import (
    ALT_DETAILS_MAX_CHARS,
    ALT_MAX_CHARS,
    ALT_MIN_WORDS,
    ALT_POLICY,
    EMAIL_RE,
    URL_RE,
)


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


