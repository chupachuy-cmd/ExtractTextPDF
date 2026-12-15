"""Detección de la página de legales y extracción de metadatos editoriales.

Se usa tanto en el preflight PDF → EPUB como en `epub_builder._detect_metadata`
para que la vista previa y el EPUB final compartan exactamente las mismas
reglas. Las páginas se manejan en numeración visible (1-based); la conversión
a índice 0-based queda encapsulada aquí.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Iterable

from rules import LEGALES_PAGE

DEFAULT_LEGAL_PAGE = LEGALES_PAGE + 1  # 6 visible (índice 5)
SEARCH_START_PAGE = 1
SEARCH_END_PAGE = 12
MIN_LEGAL_SCORE = 3

MARKERS: tuple[tuple[str, int], ...] = (
    ("titularidad de los derechos", 3),
    ("dictaminada", 3),
    ("isbn", 2),
    ("10.52501/", 2),
    ("doi 10.52501", 2),
    ("creative commons", 2),
    ("primera edicion", 1),
    ("ediciones comunicacion cientifica", 1),
    ("d. r.", 1),
    ("©", 1),
)

_ROLE_WORDS = r"coordinador(?:es|a|as)?|editor(?:es|a|as)?|autor(?:es|a|as)?|compilador(?:es|a|as)?"
_ISBN_CAND_RE = re.compile(
    r"(?<!\d)(97[89](?:[-\s]?\d){10}|\d(?:[-\s]?\d){8}[-\s]?[\dXx])(?!\d)"
)
_DOI_LABEL_RE = re.compile(r"DOI\s*:?\s*(10\.\d{4,9}/[^\s<]+)", re.IGNORECASE)
_DOI_FALLBACK_RE = re.compile(r"(10\.52501/cc\.\d+)", re.IGNORECASE)


def _fold(text: str) -> str:
    value = unicodedata.normalize("NFKD", text or "")
    value = "".join(ch for ch in value if not unicodedata.combining(ch))
    return re.sub(r"\s+", " ", value).strip().lower()


def normalize_legales_text(raw: str) -> str:
    """Une líneas partidas y guiones de partición de una página de legales."""
    text = raw or ""
    # Guion blando partido por salto de línea: "con\u00ad\nfiguración" -> "configuración".
    text = re.sub(r"\u00ad\s*\n\s*", "", text)
    text = text.replace("\u00ad", "").replace("\u2010", "-")
    # Une palabras cortadas al final de línea: "coor-\ndinadores" -> "coordinadores".
    text = re.sub(r"(?<=\w)-\s*\n\s*(?=\w)", "", text)
    text = re.sub(r"\s+", " ", text).strip()
    # Typo editorial conocido en los PDFs de la colección.
    text = re.sub(r"\b1052501/cc\.", "10.52501/cc.", text)
    return text


def score_legal_page_text(text: str) -> tuple[int, list[str]]:
    folded = _fold(text)
    score = 0
    found: list[str] = []
    for marker, weight in MARKERS:
        if marker in folded:
            score += weight
            found.append(marker)
    return score, found


def detect_legal_page(
    page_texts: list[str],
    *,
    manual_page: int | None = None,
    default_page: int = DEFAULT_LEGAL_PAGE,
    search_start: int = SEARCH_START_PAGE,
    search_end: int = SEARCH_END_PAGE,
    total_pages: int | None = None,
) -> dict:
    """Resuelve la página de legales (1-based) a partir del texto por página.

    - Si ``manual_page`` está presente, se respeta (con aviso si no puntúa).
    - Si no, se prefiere ``default_page`` (6) si tiene marcadores suficientes.
    - Si no, se busca en ``search_start..search_end`` la mejor puntuación.

    ``total_pages`` permite pasar solo el texto de las primeras páginas sin
    perder la validación del rango real del PDF.
    """
    total = int(total_pages) if total_pages is not None else len(page_texts or [])
    page_texts = list(page_texts or [])

    def page_text(page_number: int) -> str:
        index = page_number - 1
        return page_texts[index] if 0 <= index < len(page_texts) else ""

    warnings: list[str] = []
    if total == 0:
        return {
            "page_number": None,
            "page_index": None,
            "source": None,
            "score": 0,
            "markers": [],
            "warnings": ["El PDF no tiene páginas legibles."],
        }

    if manual_page is not None:
        try:
            page_number = int(manual_page)
        except (TypeError, ValueError):
            page_number = -1
        if page_number < 1 or page_number > total:
            return {
                "page_number": None,
                "page_index": None,
                "source": "manual",
                "score": 0,
                "markers": [],
                "warnings": [
                    "La página de legales indicada (%s) está fuera de rango; "
                    "el PDF tiene %d páginas." % (manual_page, total)
                ],
            }
        text = page_text(page_number)
        score, markers = score_legal_page_text(text)
        if score < MIN_LEGAL_SCORE:
            warnings.append(
                "La página %d no parece una página de legales "
                "(no se encontraron marcadores suficientes)." % page_number
            )
        return {
            "page_number": page_number,
            "page_index": page_number - 1,
            "source": "manual",
            "score": score,
            "markers": markers,
            "warnings": warnings,
        }

    if 1 <= default_page <= total:
        score, markers = score_legal_page_text(page_text(default_page))
        if score >= MIN_LEGAL_SCORE:
            return {
                "page_number": default_page,
                "page_index": default_page - 1,
                "source": "default_page_6" if default_page == DEFAULT_LEGAL_PAGE else "default",
                "score": score,
                "markers": markers,
                "warnings": warnings,
            }

    start = max(1, int(search_start))
    end = min(total, max(start, int(search_end)))
    candidates = []
    for page_number in range(start, end + 1):
        if page_number == default_page:
            continue
        score, markers = score_legal_page_text(page_text(page_number))
        if score >= MIN_LEGAL_SCORE:
            candidates.append((score, -abs(page_number - default_page), page_number, markers))
    if candidates:
        candidates.sort(reverse=True)
        score, _distance, page_number, markers = candidates[0]
        return {
            "page_number": page_number,
            "page_index": page_number - 1,
            "source": "auto_search",
            "score": score,
            "markers": markers,
            "warnings": warnings,
        }

    warnings.append(
        "No se detectó una página de legales con marcadores suficientes; "
        "se usarán los metadatos del PDF o el nombre del archivo."
    )
    return {
        "page_number": None,
        "page_index": None,
        "source": None,
        "score": 0,
        "markers": [],
        "warnings": warnings,
    }


def _clean_isbn(value: str) -> str:
    return re.sub(r"\s+", "", value or "").strip("-.,;:()")


def _extract_isbns(text: str) -> list[str]:
    """Devuelve todos los ISBN distintos con su contexto de etiqueta."""
    folded = text.lower()
    found: list[tuple[str, str]] = []
    for match in re.finditer(r"isbn", folded):
        window = text[match.start(): match.start() + 180]
        for candidate in _ISBN_CAND_RE.finditer(window):
            value = _clean_isbn(candidate.group(1))
            digits = re.sub(r"[^0-9Xx]", "", value)
            if len(digits) not in (10, 13):
                continue
            context = window[: candidate.start() + len(candidate.group(0))]
            if any(value == existing for existing, _ctx in found):
                continue
            found.append((value, context.lower()))
    # Si no hay etiqueta ISBN explícita, no se inventan números.
    return [value for value, _ctx in found]


def _extract_primary_isbn(text: str) -> tuple[str, list[str]]:
    isbns = _extract_isbns(text)
    if not isbns:
        return "", []
    # Para EPUB se prefiere la edición electrónica si está etiquetada así.
    folded = text.lower()
    for value in isbns:
        pos = folded.find(value.lower())
        # Solo la anotación inmediatamente posterior al propio ISBN
        # ("(electrónico)"), no la del siguiente ISBN de la misma línea.
        after = folded[pos + len(value): pos + len(value) + 24]
        if "electr" in after:
            return value, isbns
    return isbns[0], isbns


def _split_people(value: str) -> list[str]:
    text = re.sub(r"\s+", " ", value or "").strip(" .,;")
    if not text:
        return []
    text = re.sub(r"\s+y\s+", ", ", text, flags=re.IGNORECASE)
    parts = [part.strip(" .;()") for part in text.split(",") if part.strip(" .;()")]
    return parts


def _strip_leading_author_from_title(left: str, authors: list[str]) -> str:
    """Quita el encabezado tipo 'Apellido, Nombre, Título...' de la ficha."""
    if "," not in left:
        return left
    parts = [part.strip() for part in left.split(",")]
    if len(parts) < 3:
        return left
    author_tokens = {
        token for name in authors for token in re.findall(r"[^\W\d_]+", _fold(name))
        if len(token) > 2
    }
    first_tokens = re.findall(r"[^\W\d_]+", _fold(parts[0]))
    second_tokens = re.findall(r"[^\W\d_]+", _fold(parts[1]))
    first_matches = any(token in author_tokens for token in first_tokens)
    second_matches = any(token in author_tokens for token in second_tokens) if second_tokens else True
    if first_matches and second_matches:
        return ", ".join(parts[2:]).strip()
    return left


def _trim_ficha_left(left: str) -> str:
    """Quita texto previo (URLs/DOI de la página) pegado al inicio de la ficha."""
    value = left.strip()
    # En el texto plano normalizado, el párrafo anterior (DOI/URL) puede quedar
    # unido a la ficha; se recorta hasta el último URL/DOI si hay contenido tras él.
    last_end = 0
    for match in re.finditer(r"https?://\S+|10\.\d{4,9}/\S+", value):
        if match.end() < len(value):
            last_end = match.end()
    if last_end:
        value = value[last_end:].strip(" ,.;:—–-")
    # Si el corte anterior dejó solo la cola del DOI/URL ("cc.448 Título...").
    value = re.sub(r"^cc\.\d+\s*", "", value, flags=re.IGNORECASE)
    # Texto plano de la página/HTML: si antes de la ficha quedó una oración
    # completa ("Esta obra fue dictaminada… . Café de Nayarit…"), recortar
    # hasta el último cierre de oración seguido de mayúscula/coma inicial.
    sentences = list(
        re.finditer(r"[.!?]\s+(?=[A-ZÁÉÍÓÚÜÑ0-9\"“«(])", value)
    )
    if sentences:
        tail = value[sentences[-1].end():].strip()
        if len(tail) >= 3:
            value = tail
    return value.strip()


def _parse_ficha(text: str) -> dict:
    """Extrae la ficha catalográfica de un texto normalizado de legales."""
    result = {
        "title": "",
        "subtitle": "",
        "creators": [],
        "role": "",
        "publisher": "",
        "collection": "",
        "date": "",
        "rights": "",
        "doi": "",
        "isbn": "",
        "isbns": [],
        "ficha": "",
    }
    if not text:
        return result

    # Colección y datos de publicación (independientes de la ficha).
    mcol = re.search(r"\(Colecci[oó]n\s+([^)]+)\)", text, re.IGNORECASE)
    if mcol:
        result["collection"] = mcol.group(1).strip().rstrip(".")

    # Ficha catalográfica: ... Título : Subtítulo / rol Autores. — Ciudad : Ed.,
    # o variantes con (rol) después de los autores y sin rol explícito.
    ficha_match = None
    patterns = [
        re.compile(
            r"(?P<left>[^/]{5,380}?)\s+/\s+(?P<role>%s)\s+"
            r"(?P<authors>.{3,300}?)\.\s*[—–-]\s*(?P<rest>.{0,300})" % _ROLE_WORDS,
            re.IGNORECASE,
        ),
        re.compile(
            r"(?P<left>[^/]{5,380}?)\s+/\s+"
            r"(?P<authors>.{3,300}?)\s*\((?P<role>%s)\)\s*\.\s*[—–-]\s*(?P<rest>.{0,300})"
            % _ROLE_WORDS,
            re.IGNORECASE,
        ),
        re.compile(
            r"(?P<left>[^/]{5,380}?)\s+/\s+(?P<authors>.{3,160}?)\.\s*"
            r"[—–-]\s*(?P<rest>.{0,300})",
            re.IGNORECASE,
        ),
    ]
    for pattern in patterns:
        for match in pattern.finditer(text):
            left = match.group("left").strip()
            rest = match.group("rest") or ""
            # Evitar URLs o falsos positivos sin datos editoriales cercanos.
            if "http" in left.lower() or "doi.org" in left.lower():
                continue
            if not re.search(r"(?:19|20)\d{2}|\bComunicaci[oó]n\s+Cient[ií]fica\b|\bCiudad de M[eé]xico\b|\(", rest, re.I):
                continue
            ficha_match = match
            break
        if ficha_match is not None:
            break

    if ficha_match is not None:
        left = re.sub(r"\s+", " ", ficha_match.group("left")).strip()
        left = _trim_ficha_left(left)
        title_part = left
        role = (ficha_match.groupdict().get("role") or "").strip()
        authors_text = (ficha_match.group("authors") or "").strip()
        # Quitar el rol pegado al final del título si quedó dentro de left.
        m_role_in_left = re.search(r"\s+(%s)\s*$" % _ROLE_WORDS, title_part, re.I)
        if m_role_in_left:
            role = role or m_role_in_left.group(1)
            title_part = title_part[: m_role_in_left.start()].strip()
        authors = _split_people(authors_text)
        title_part = _strip_leading_author_from_title(title_part, authors)
        if " : " in title_part:
            result["title"], result["subtitle"] = [
                part.strip() for part in title_part.split(" : ", 1)
            ]
        else:
            result["title"] = title_part.strip()
        result["creators"] = authors
        result["role"] = role.strip()
        result["ficha"] = ficha_match.group(0).strip()
        rest = ficha_match.group("rest") or ""
        if re.search(r"Ediciones\s+Comunicaci[oó]n\s+Cient[ií]fica", text, re.I):
            result["publisher"] = "Ediciones Comunicación Científica"
        elif rest:
            m_pub = re.search(r":\s*([^,;()]+?)(?:;|,|\(|$)", rest)
            result["publisher"] = (
                m_pub.group(1).strip() if m_pub else rest.split(",", 1)[0].strip()
            )

    # DOI.
    md = _DOI_LABEL_RE.search(text)
    if not md:
        md = _DOI_FALLBACK_RE.search(text)
    if md:
        result["doi"] = md.group(1).rstrip(".,;)]")

    # ISBN (puede haber varios; se elige uno principal para el OPF).
    result["isbn"], result["isbns"] = _extract_primary_isbn(text)

    # Fecha de edición.
    my = re.search(
        r"(?:©|Primera edici[oó]n|Ediciones\s+Comunicaci[oó]n\s+Cient[ií]fica,)"
        r"[^0-9]{0,60}((?:19|20)\d{2})",
        text,
        re.IGNORECASE,
    )
    if not my:
        my = re.search(r"\b((?:19|20)\d{2})\b", text)
    if my:
        result["date"] = my.group(1)

    # Licencia Creative Commons.
    mr = re.search(
        r"Creative\s+Commons\s+([A-Za-z0-9.\- ]+?)\s+Internacional",
        text,
        re.IGNORECASE,
    )
    if not mr:
        mr = re.search(
            r"Creative\s+Commons\s+([A-Za-z0-9.\- ]+)",
            text,
            re.IGNORECASE,
        )
    if mr:
        result["rights"] = "CC " + mr.group(1).strip(" .")

    return result


def parse_legales_metadata(raw_text: str) -> dict:
    """Parsea una página de legales en texto plano (PDF o HTML ya extraído)."""
    return _parse_ficha(normalize_legales_text(raw_text))


def metadata_has_useful_values(meta: dict) -> bool:
    keys = ("title", "creators", "doi", "isbn", "rights", "date", "publisher")
    return any(meta.get(key) for key in keys)


def iter_markers() -> Iterable[tuple[str, int]]:
    return iter(MARKERS)
