"""Lectura de PDFs, delimitación de capítulos vía TOC/DOI y extracción del DOI."""

import json
import re
import unicodedata
from collections import Counter
from functools import wraps
from pathlib import Path

import pymupdf

from epub_semantics import semantic_attrs
from language_tagger import TagOptions, tag_html
from ui_labels import ui_label
from rules import (
    ALT_POLICY,
    BACKMATTER_KEYS,
    BIBLIOGRAPHY_PREFIXES,
    CHAPTER_NUM_RE,
    CHAPTER_WORD_RE,
    DISCLAIMER_DETECT_KEYS,
    DISCLAIMER_FILENAME,
    DISCLAIMER_PAGE,
    DISCLAIMER_TITLE,
    DOI_FALLBACK_RE,
    DOI_LABEL_RE,
    HLK_RE,
    LEGALES_DETECT_KEYS,
    LEGALES_FILENAME,
    LEGALES_PAGE,
    LEGALES_TITLE,
    ORDER_FILENAME,
    PART_RE,
    SECTION_CENTER_TOL,
    SECTION_LABEL_MAX_SIZE,
    SECTION_LABEL_MIN_SIZE,
    SECTION_MAX_LINES,
    SECTION_MAX_TEXT,
    SECTION_NOISE_RE,
    SECTION_TITLE_MIN_SIZE,
    SECTION_TOP_ZONE,
    TITLE2_FILENAME,
    TITLE2_LABEL,
    TITLE2_PAGE,
    TITLE_FILENAME,
    TITLE_LABEL,
    TITLE_MIN_SIZE,
    TITLE_PAGE,
    TOC_FILENAME,
    TOC_SKIP_FILES,
    doi_rest,
    filename_from_doi,
    is_backmatter_title,
    is_conclusion_title,
    is_endmatter_title,
    is_frontmatter_title,
    is_known_matter_title,
    parse_section_label,
    slugify,
)


def _quiet_mupdf(func):
    """Silencia los avisos de MuPDF de una función que lee texto del PDF."""

    @wraps(func)
    def wrapper(*args, **kwargs):
        from normalizer import mupdf_quiet

        with mupdf_quiet():
            return func(*args, **kwargs)

    return wrapper


def open_pdf(data, name=None):
    if isinstance(data, (bytes, bytearray)):
        return pymupdf.open(stream=bytes(data), filetype="pdf")
    return pymupdf.open(data)


def pdf_page_count(data):
    """Número de páginas de un PDF (datos en bytes o ruta)."""
    doc = open_pdf(data)
    try:
        return doc.page_count
    finally:
        doc.close()


def read_toc(doc):
    """Índice del PDF como lista [level, title, page] (página 1-basada)."""
    return doc.get_toc(simple=True)


# --------------------------------------------------------------------------- #
# Portadillas de sección
# --------------------------------------------------------------------------- #


def _section_page_lines(page):
    """Líneas de una página con su tamaño máximo y su caja, en orden de lectura.

    Une los spans de cada línea (algunos PDFs separan "Sección" y "I" en dos
    spans) y conserva el tamaño mayor, que distingue etiqueta de título.
    """
    lines = []
    for block in page.get_text("dict").get("blocks", []):
        if block.get("type", 0) != 0:
            continue
        for line in block.get("lines", []):
            spans = [s for s in line.get("spans", []) if s.get("text", "").strip()]
            if not spans:
                continue
            text = re.sub(r"\s+", " ", "".join(s["text"] for s in spans)).strip()
            if not text:
                continue
            bbox = line.get("bbox") or block.get("bbox")
            if not bbox or len(bbox) < 4:
                continue
            lines.append({
                "text": text,
                "size": max(float(s.get("size", 0)) for s in spans),
                "bbox": tuple(float(v) for v in bbox[:4]),
            })
    lines.sort(key=lambda item: (item["bbox"][1], item["bbox"][0]))
    return lines


def _line_is_centered(line, page):
    """True si la línea está centrada dentro de la tolerancia horizontal."""
    x0, _y0, x1, _y1 = line["bbox"]
    center = (x0 + x1) / 2
    return abs(center - page.rect.width / 2) <= page.rect.width * SECTION_CENTER_TOL


def _is_folio(text):
    return bool(re.fullmatch(r"\d{1,4}", (text or "").strip()))


def detect_section_dividers(doc):
    """Portadillas de sección de un PDF, ordenadas por página.

    Devuelve una lista de dicts con ``kind``, ``label``, ``number``,
    ``title``, ``page`` (0-basada) y ``page_number`` (1-basada).

    La detección es tipográfica y conservadora: solo acepta páginas casi
    vacías, sin folio ni ruido de contenido, con una etiqueta pequeña centrada
    y un título mayor centrado. El TOC no se usa: en cc432/cc429 no lista las
    secciones y en 383 apunta a la introducción.
    """
    dividers = []
    for page_index in range(doc.page_count):
        page = doc[page_index]
        text = page.get_text().strip()
        if not text or len(text) > SECTION_MAX_TEXT:
            continue

        lines = _section_page_lines(page)
        if not (2 <= len(lines) <= SECTION_MAX_LINES):
            continue
        if any(_is_folio(line["text"]) for line in lines):
            continue
        if any(SECTION_NOISE_RE.match(line["text"]) for line in lines):
            continue

        label_index = None
        parsed = None
        label_size = 0.0
        for index, line in enumerate(lines):
            if not (SECTION_LABEL_MIN_SIZE <= line["size"] <= SECTION_LABEL_MAX_SIZE):
                continue
            if line["bbox"][1] > page.rect.height * SECTION_TOP_ZONE:
                continue
            if not _line_is_centered(line, page):
                continue
            candidate = parse_section_label(line["text"])
            if candidate:
                label_index = index
                parsed = candidate
                label_size = line["size"]
                break

        if parsed is None:
            continue

        title_parts = []
        if parsed["rest"]:
            title_parts.append(parsed["rest"])
        title_size = label_size
        for line in lines[label_index + 1:]:
            # El título puede compartir tamaño con la etiqueta (variante
            # "Eje 1: TÍTULO"), pero nunca ser menor.
            if line["size"] < SECTION_TITLE_MIN_SIZE:
                continue
            if line["size"] + 0.5 < label_size:
                continue
            if not _line_is_centered(line, page):
                continue
            title_parts.append(line["text"])
            title_size = max(title_size, line["size"])

        title = re.sub(r"\s+", " ", " ".join(title_parts)).strip()
        if not title:
            continue

        dividers.append({
            "kind": parsed["kind"],
            "label": parsed["label"],
            "number": parsed["number"],
            "title": title,
            "page": page_index,
            "page_number": page_index + 1,
            "label_size": round(label_size, 1),
            "title_size": round(title_size, 1),
        })

    return dividers


def _book_prefix(doc, name=None, entries=None):
    """Prefijo estable para los archivos de portadilla.

    Prioriza el DOI del libro (``10.52501/cc.461`` -> ``cc.461``); si no
    existe, usa la base del primer DOI de capítulo (``cc.461.01`` ->
    ``cc.461``); como último recurso, el nombre del PDF.
    """
    for page_index in range(min(doc.page_count, 8)):
        doi = extract_doi(doc[page_index])
        if doi and is_book_doi(doi):
            return filename_from_doi(doi)[:-5]
    for entry in entries or []:
        doi = entry.get("doi")
        if doi and is_chapter_doi(doi):
            parts = doi_rest(doi).split(".")
            if len(parts) >= 2:
                return ".".join(parts[:2])
    return slugify(name or "libro")


def _next_content_page(doc, start, end):
    """Primera página con texto (no solo folio) en el intervalo indicado."""
    for page_index in range(start, min(end, doc.page_count - 1) + 1):
        text = doc[page_index].get_text().strip()
        if text and not _is_folio(text):
            return page_index
    return start


def _section_display_title(label, title):
    label = (label or "").strip()
    title = (title or "").strip()
    if label and title:
        return "%s. %s" % (label, title)
    return label or title


def _unique_section_id(kind, number, used):
    base = "%s-%s" % (slugify(kind or "seccion"), number or "1")
    candidate = base
    index = 0
    while candidate in used:
        index += 1
        candidate = "%s-%s" % (base, chr(ord("a") + index))
    used.add(candidate)
    return candidate


def build_sections(dividers, entries, doc, back_matter_start=None):
    """Convierte las portadillas detectadas en secciones y ajusta los rangos.

    Modifica ``entries`` in situ:
    - elimina las entradas del TOC que son la propia portadilla (o que
      apuntan a su página);
    - recorta el ``end`` del capítulo que cruce una portadilla;
    - añade ``section_id`` a los capítulos que pertenecen a cada sección.

    Devuelve la lista de secciones con ``start``/``end`` de la portadilla y
    ``content_start``/``content_end`` para agrupar sus capítulos.
    """
    if not dividers:
        return []

    dividers = sorted(dividers, key=lambda d: d["page"])
    divider_pages = {d["page"] for d in dividers}

    # El detector es la fuente de verdad: las entradas del TOC que son
    # portadillas (o que apuntan a su página) no deben extraerse como capítulos.
    kept = []
    for entry in entries:
        if entry["start"] in divider_pages:
            continue
        if parse_section_label(entry.get("title", "")):
            continue
        kept.append(entry)
    entries[:] = kept

    # Un capítulo no puede incluir la portadilla ni la página en blanco que
    # suele seguirla. En libros como cc432 el TOC no lista las secciones y el
    # capítulo anterior absorbe esas páginas.
    for entry in entries:
        for page in sorted(divider_pages):
            if entry["start"] < page <= entry["end"]:
                entry["end"] = page - 1
                break

    sections = []
    used_ids = set()
    for index, divider in enumerate(dividers):
        next_page = (
            dividers[index + 1]["page"]
            if index + 1 < len(dividers)
            else (
                back_matter_start
                if back_matter_start is not None
                else doc.page_count
            )
        )
        content_end = max(divider["page"], next_page - 1)
        after = [
            entry for entry in entries
            if divider["page"] < entry["start"] <= content_end
        ]
        content_start = (
            min(entry["start"] for entry in after)
            if after
            else _next_content_page(doc, divider["page"] + 1, content_end)
        )
        section_id = _unique_section_id(
            divider["kind"], divider["number"], used_ids
        )
        section = {
            "kind": divider["kind"],
            "label": divider["label"],
            "number": divider["number"],
            "title": divider["title"],
            "display_title": _section_display_title(
                divider["label"], divider["title"]
            ),
            "start": divider["page"],
            "end": divider["page"],
            "content_start": content_start,
            "content_end": content_end,
            "section_id": section_id,
            "is_section": True,
            "headings": [],
        }
        sections.append(section)
        for entry in entries:
            if content_start <= entry["start"] <= content_end:
                entry["section_id"] = section_id

    return sections


def extract_doi(page):
    """Extrae el DOI del capítulo desde su primera página (o None).

    Acepta variantes: 'DOI: https://doi.org/…', 'DOI: 10.52501/…',
    'DOI 10.52501/…', o simplemente una URL con 10.XXXXX/.

    En algunos libros (p. ej. cc458) el DOI va en un código QR: no aparece en
    la capa de texto, sino como URI de un enlace anotado. Se busca ahí como
    último recurso.
    """
    text = page.get_text()
    m = DOI_LABEL_RE.search(text)
    if m:
        return m.group(1).rstrip(".")
    m = DOI_FALLBACK_RE.search(text)
    if m:
        return m.group(0).rstrip(".")
    for link in page.get_links():
        uri = link.get("uri") or ""
        m = DOI_FALLBACK_RE.search(uri)
        if m:
            return m.group(0).rstrip(".")
    return None


def _normalized(s):
    return re.sub(r"\s+", "", s).lower()


# --------------------------------------------------------------------------- #
# Capítulos: forma del DOI y título
# --------------------------------------------------------------------------- #


def is_chapter_doi(doi):
    """True si el DOI tiene forma de capítulo ('cc.401.01' / 'cc207.01')."""
    if not doi:
        return False
    parts = doi_rest(doi).split(".")
    if not parts[-1].isdigit():
        return False
    # El prefijo de la editorial lleva letras ("cc"/"cc207"); si la primera
    # parte es solo dígitos es un DOI externo (p. ej. "10.1080/136031" en las
    # referencias de cc433) y no un capítulo.
    if not re.match(r"^[A-Za-z]+\d*$", parts[0]):
        return False
    # capítulo: 'cc.401.01' (3 partes) o 'cc207.01' (2 partes).
    # materia frontal/final: 'cc.401.00.01' (4 partes) -> se excluye.
    # 'cc.458' (2 partes, prefijo sin dígitos) es el DOI del libro, no capítulo.
    if len(parts) == 2:
        return bool(re.match(r"^[A-Za-z]+\d+$", parts[0]))
    return len(parts) <= 3


def is_editorial_doi(doi):
    """True si el DOI pertenece a la editorial (prefijo 'cc'), no a una fuente
    externa citada en las referencias (p. ej. '10.3390/su16219513')."""
    return bool(doi) and bool(re.match(r"^cc\d*\.", doi_rest(doi) or ""))


def is_book_doi(doi):
    """True si es el DOI del libro ('cc.458'), no de un capítulo/sección."""
    parts = doi_rest(doi).split(".")
    return (
        len(parts) == 2
        and bool(re.match(r"^[A-Za-z]+$", parts[0]))
        and parts[1].isdigit()
    )


def chapter_number(title, doi):
    """Número de capítulo (por título 'N.'/'Capítulo N.' o por DOI), o None."""
    title = title or ""
    m = re.match(r"^(\d+)[.)\s]", title)
    if m:
        return int(m.group(1))
    m = CHAPTER_WORD_RE.match(title)
    if m:
        return int(m.group(1))
    if not doi:
        return None
    parts = doi_rest(doi).split(".")
    if parts and parts[-1].isdigit() and len(parts) <= 3:
        return int(parts[-1])
    return None


def chapter_id_prefix(title, doi):
    """Prefijo de id para los encabezados de un capítulo.

    '1. Título' -> 'cap1', 'Introducción' -> 'intro', 'Conclusiones' ->
    'conclusiones'. Otros sin número caen a un slug del título.
    """
    num = chapter_number(title, doi)
    if num is not None:
        return "cap%d" % num
    t = _normalized(title or "")
    if t.startswith("introduc"):
        return "intro"
    if t.startswith("conclusi"):
        return "conclusiones"
    return slugify(title) or "seccion"


def is_chapter(title, doi):
    """True si la entrada es un capítulo (numerado, 'Capítulo N.' o DOI)."""
    title = title or ""
    if CHAPTER_NUM_RE.match(title) or CHAPTER_WORD_RE.match(title):
        return True
    return is_chapter_doi(doi)


def is_content_section(title, doi):
    """True si la entrada es contenido extraíble (capítulo o sección en prosa).

    En la estrategia sin DOI por capítulo, además de los capítulos numerados se
    extraen las secciones de prosa del front/back matter (Resumen, Prólogo,
    Introducción, Referencias, Conclusiones…), excluyendo divisores "PARTE" y
    "Sobre los autores".
    """
    if is_chapter(title, doi):
        return True
    t = (title or "").strip()
    if PART_RE.match(t):
        return False
    if is_backmatter_title(t):
        return False
    return bool(t)


# --------------------------------------------------------------------------- #
# Índice (TOC)
# --------------------------------------------------------------------------- #


def _back_matter_start(doc, from_page):
    """Página (0-basada) donde empieza 'Sobre los autores' (o similar), o None."""
    for i in range(from_page, doc.page_count):
        top = _normalized(doc[i].get_text()[:400])
        if any(k in top for k in BACKMATTER_KEYS):
            return i
    return None


def get_entries(doc):
    """Entradas del TOC sin anclas de Word, ordenadas por página, con DOI y rango.

    Independiente del nivel de bookmark (los capítulos pueden estar en nivel 2).
    Devuelve [] si el PDF no tiene índice.
    """
    toc = [e for e in read_toc(doc) if not HLK_RE.match(e[1].strip())]
    if not toc:
        return []

    toc.sort(key=lambda e: e[2])
    entries = []
    for lvl, title, page in toc:
        doi = extract_doi(doc[page - 1])
        if not is_editorial_doi(doi) or is_book_doi(doi):
            doi = None
        entries.append({
            "title": title.strip(),
            "start": page - 1,
            "doi": doi,
            "level": lvl,
        })

    # Rango de cada entrada: termina donde empieza la siguiente *sección*.
    # Una sección nueva arranca cuando cambia el DOI o cuando una entrada de
    # nivel 1 sin DOI actúa de frontera (divisor "PARTE", materia front/final).
    # Las subsecciones de nivel 2 sin DOI pertenecen a su sección padre y no
    # recortan su rango (TOC detallado, p. ej. cc458).
    n = len(entries)
    for i, e in enumerate(entries):
        j = i + 1
        while j < n:
            nxt = entries[j]
            if (nxt["doi"] is not None and nxt["doi"] != e["doi"]) or (
                nxt["doi"] is None and nxt["level"] == 1
            ):
                break
            j += 1
        end = entries[j]["start"] - 1 if j < n else doc.page_count - 1
        e["end"] = max(e["start"], end)

    # Recortar materia final no listada en el TOC (p. ej. "Sobre los autores").
    if entries and not is_backmatter_title(entries[-1]["title"]):
        last = entries[-1]
        bm = _back_matter_start(doc, last["start"])
        if bm is not None and last["start"] < bm <= last["end"]:
            last["end"] = bm - 1

    return entries


# --------------------------------------------------------------------------- #
# Sin índice: delimitación por DOI
# --------------------------------------------------------------------------- #

# Forma de un DOI de capítulo de la editorial: "cc.375.01" (3 partes) o
# "cc.375.00.01" (4 partes, materia frontal). Excluye el DOI de libro ("cc.375")
# y los DOIs externos de las referencias.
_EDITORIAL_CHAPTER_REST_RE = re.compile(r"^[A-Za-z]+\d*\.\d+\.\d+(\.\d+)?$")


def _page_full_title(doc, page_index):
    """Título completo de una página: todos los bloques >= TITLE_MIN_SIZE en orden de lectura.

    Los bookmarks del TOC suelen estar truncados; el título real va en el cuerpo
    (primera página del capítulo) en 1 o más bloques del mismo tamaño grande.
    Devuelve (título, marcadores) donde `marcadores` son los superíndices de nota
    al pie presentes en el título (p. ej. "México¹" -> ["1"]), en orden de lectura.
    """
    blocks = []
    markers = []
    for b in doc[page_index].get_text("dict").get("blocks", []):
        if b.get("type", 0) != 0:
            continue
        spans = [s for line in b.get("lines", []) for s in line.get("spans", [])]
        if not spans:
            continue
        size = max(s.get("size", 0) for s in spans)
        if size < TITLE_MIN_SIZE:
            continue
        parts = []
        for s in spans:
            text = s.get("text", "").strip()
            if (s.get("flags", 0) & 1) and text.isdigit():
                markers.append(text)
                continue  # marcador de nota al pie superíndice
            if text:
                parts.append(text)
        text = re.sub(r"\s+", " ", " ".join(parts)).strip()
        if not text:
            continue
        blocks.append((b["bbox"][1], text))
    blocks.sort(key=lambda t: t[0])
    title = " ".join(text for _y, text in blocks).strip()
    return re.sub(r"\s+([:,;.!?])", r"\1", title), markers


def _apply_pdf_title(doc, chapter):
    """Toma el título visible del PDF, sin inventar numeración.

    El TOC puede traer «1. Título» aunque la página del capítulo muestre solo
    «Título» (o al revés). Manda el título impreso en la página de inicio.
    """
    full_title, title_footnotes = _page_full_title(doc, chapter["start"])
    if full_title:
        chapter["title"] = full_title
    chapter["title_footnotes"] = title_footnotes


def doi_kind(doi):
    """Clasifica un DOI de entrada: chapter, matter, book, external o none."""
    if not doi:
        return "none"
    if not is_editorial_doi(doi):
        return "external"
    if is_book_doi(doi):
        return "book"
    parts = doi_rest(doi).split(".")
    if len(parts) >= 4:
        # cc.NNN.00.XX -> materia frontal/final.
        # cc.NNN.CH.XX -> subsección de capítulo (p. ej. cc.401.08.01).
        return "matter" if parts[2] == "00" else "chapter"
    if is_chapter_doi(doi):
        return "chapter"
    return "other"


def _is_back_title(title):
    return (
        is_conclusion_title(title)
        or is_endmatter_title(title)
        or is_backmatter_title(title)
    )


def _entry_partition(entry, first_chapter, last_chapter_start):
    """Decide frontmatter / body / backmatter / section para una entrada.

    El DOI manda:
    * DOI de capítulo o título numerado -> body;
    * DOI de materia (4 partes) -> front/back según el título;
    * sin DOI -> nivel y posición en el TOC.
    """
    title = entry.get("title") or ""
    level = entry.get("level", 1)
    kind = entry.get("_doi_kind") or doi_kind(entry.get("doi"))
    numbered = bool(
        CHAPTER_NUM_RE.match(title) or CHAPTER_WORD_RE.match(title)
    )

    if level > 1 and not (kind == "chapter" and entry.get("doi")):
        return "section"
    if kind == "chapter" or numbered:
        return "body"
    if kind == "matter":
        return "back" if _is_back_title(title) else "front"
    if level > 1:
        return "section"

    start = entry.get("start", 0)
    if is_frontmatter_title(title) and (
        first_chapter is None or start < first_chapter
    ):
        return "front"
    if (
        (is_conclusion_title(title) or is_endmatter_title(title))
        and (last_chapter_start is None or start > last_chapter_start)
    ):
        return "back"
    return "body"

def _annotate_partitions(entries):
    """Añade ``_doi_kind`` y ``_partition`` a cada entrada del TOC."""
    chapter_starts = [
        e["start"] for e in entries if is_chapter(e.get("title") or "", e.get("doi"))
    ]
    first_chapter = min(chapter_starts) if chapter_starts else None
    last_chapter_start = max(chapter_starts) if chapter_starts else None
    for entry in entries:
        entry["_doi_kind"] = doi_kind(entry.get("doi"))
        entry["_partition"] = _entry_partition(
            entry, first_chapter, last_chapter_start
        )
    return entries


def get_entries_from_dois(doc):
    """Sin TOC: detecta capítulos por su DOI (forma cc.NNN.NN) en las páginas."""
    base_counter = Counter()
    page_map = {}
    for i in range(doc.page_count):
        text = doc[i].get_text()
        for m in DOI_FALLBACK_RE.finditer(text):
            doi = m.group(0).rstrip(".")
            rest = doi_rest(doi)
            if not _EDITORIAL_CHAPTER_REST_RE.match(rest):
                continue
            base = ".".join(rest.split(".")[:2])  # "cc.375"
            base_counter[base] += 1
            page_map.setdefault(doi, i)

    if not base_counter:
        return []

    book_base = base_counter.most_common(1)[0][0]

    entries = []
    for doi, page in page_map.items():
        rest = doi_rest(doi)
        if not rest.startswith(book_base + "."):
            continue
        title = _page_full_title(doc, page)[0] or "Capítulo"
        entries.append({"title": title, "start": page, "doi": doi})

    entries.sort(key=lambda e: e["start"])
    n = len(entries)
    for i, e in enumerate(entries):
        end = entries[i + 1]["start"] - 1 if i + 1 < n else doc.page_count - 1
        e["end"] = max(e["start"], end)

    return entries


def _merge_titles(a, b):
    """Combina dos títulos distintos en 'etiqueta. título' (el más corto primero)."""
    a = (a or "").strip()
    b = (b or "").strip()
    if not a:
        return b
    if not b:
        return a
    if a.lower() == b.lower():
        return a
    shorter, longer = sorted([a, b], key=len)
    return "%s. %s" % (shorter, longer)


_CHAPTER_HEADING_RE = re.compile(r"^Cap[ií]tulo\s+\d+\.\s+.+", re.IGNORECASE)
_KNOWN_HEADINGS = {
    "resumen", "prefacio", "prólogo", "prologo", "introducción", "introduccion",
    "referencias", "problemas", "anexos", "conclusiones", "epílogo", "epilogo",
    "sobre los autores", "sobre las autoras", "presentación", "presentacion",
    "agradecimientos", "agradecimiento", "reconocimientos", "dedicatoria",
    "créditos", "creditos", "comité editorial", "comite editorial",
    "directorio", "colaboradores", "glosario", "anexo", "apéndice", "apendice",
}


def _heading_candidates(doc):
    """Títulos de sección por tamaño, color y familia tipográfica."""
    candidates = []
    for pno in range(doc.page_count):
        page = doc[pno]
        if _is_toc_page(page):
            continue
        for block in page.get_text("dict").get("blocks", []):
            if block.get("type", 0) != 0:
                continue
            for line in block.get("lines", []):
                spans = line.get("spans", [])
                text = re.sub(r"\s+", " ", "".join(s.get("text", "") for s in spans)).strip()
                if not text or text.lower() in ("índice", "indice"):
                    continue
                size = max((s.get("size", 0) for s in spans), default=0)
                fonts = {s.get("font") or "" for s in spans}
                colors = {s.get("color", 0) for s in spans}
                is_chapter = bool(_CHAPTER_HEADING_RE.match(text))
                is_known = (
                    text.lower() in _KNOWN_HEADINGS
                    or is_known_matter_title(text)
                )
                is_blue = bool(colors & {0x2E74B5, 0x0070C0, 0x0563C1})
                is_bold = any("Bold" in font or "Semibold" in font for font in fonts)
                if not (is_chapter or is_known):
                    continue
                if is_known:
                    # Algunas materias (Comité editorial, Créditos) no van en
                    # negrita; basta el título reconocible y un tamaño de
                    # sección.
                    if size < 12.0:
                        continue
                elif size < 13.0 or not is_bold:
                    continue
                if not (is_blue or is_chapter or is_known):
                    continue
                candidates.append({
                    "title": text,
                    "start": pno,
                    "level": 1,
                    "doi": None,
                })
                break  # solo el primer título válido de la página
    return candidates


def get_entries_from_headings(doc):
    """Capítulos detectados por encabezados cuando no hay TOC ni DOI.

    Sirve para libros como ``301`` (física de reactores), sin índice embebido
    y sin DOIs por capítulo. Solo acepta encabezados con tamaño y peso de
    título; no parte el cuerpo por líneas en negrita.
    """
    candidates = _heading_candidates(doc)
    if not candidates:
        return []
    entries = []
    for i, item in enumerate(candidates):
        end = candidates[i + 1]["start"] - 1 if i + 1 < len(candidates) else doc.page_count - 1
        entries.append({
            "title": item["title"],
            "start": item["start"],
            "end": max(item["start"], end),
            "doi": None,
            "level": 1,
        })
    return entries


@_quiet_mupdf
def inspect_pdf(data):
    """Diagnóstico: lista de entradas del TOC con su DOI y si se extraería."""
    doc = open_pdf(data)
    toc = [e for e in read_toc(doc) if not HLK_RE.match(e[1].strip())]
    out = []
    if not toc:
        out.append({"title": "(sin índice/TOC)", "doi": None, "page": None, "has_doi": False})
    else:
        toc.sort(key=lambda e: e[2])
        for _lvl, title, page in toc:
            doi = extract_doi(doc[page - 1])
            out.append({"title": title, "doi": doi, "page": page, "has_doi": bool(doi)})
    doc.close()
    return out


@_quiet_mupdf
def detect_strategy(doc):
    """Estrategia de captura detectada a partir del índice y los DOI.

    - "toc_doi":   índice con DOI de capítulo (p. ej. cc.NNN.NN).
    - "toc_title": índice sin DOI por capítulo (títulos "Capítulo N.").
    - "doi_scan":  sin índice; capítulos detectados por escaneo de DOI.
    """
    toc = [e for e in read_toc(doc) if not HLK_RE.match(e[1].strip())]
    if not toc:
        return "doi_scan"
    for _lvl, _title, page in toc:
        doi = extract_doi(doc[page - 1])
        if doi and is_chapter_doi(doi):
            return "toc_doi"
    return "toc_title"


def _select_entries(entries, only_with_doi, has_chapter_doi):
    """Elige qué entradas se extraen.

    - Sin filtro: todas.
    - Con DOI de capítulo: entradas con DOI (materia frontal/final con DOI
      incluida, igual que antes).
    - Sin DOI por capítulo (p. ej. títulos 'Capítulo N.'): capítulos por título.
    """
    if not only_with_doi:
        return entries

    
    if has_chapter_doi:
        def is_matter_entry(e):
            partition = e.get("_partition")
            if partition in ("front", "back"):
                return True
            if partition is not None:
                return False
            # Compatibilidad con entradas sin `_partition` (pruebas y
            # llamadas antiguas).
            return bool(
                e.get("_matter")
                or (
                    e.get("level") == 1
                    and (
                        is_frontmatter_title(e["title"])
                        or is_endmatter_title(e["title"])
                        or is_conclusion_title(e["title"])
                    )
                )
            )

        return [
            e for e in entries
            if e.get("_partition") != "section"
            and (e["doi"] or is_matter_entry(e))
        ]
    return [
        e for e in entries
        if e.get("_partition") != "section"
        and is_content_section(e["title"], e["doi"])
    ]


def _toc_tree(headings, i, level):
    """Construye un árbol (hid, text, children) a partir de la lista plana.

    `headings` es una lista de (level, hid, text) en orden de lectura.
    """
    nodes = []
    while i < len(headings):
        lvl, hid, text = headings[i]
        if lvl < level:
            break
        if lvl > level:
            i += 1
            continue
        i += 1
        children = []
        if i < len(headings) and headings[i][0] > level:
            children, i = _toc_tree(headings, i, headings[i][0])
        nodes.append((hid, text, children))
    return nodes, i


def _render_toc_html_tree(nodes, fname):
    from normalizer import _escape
    out = ['<ol class="toc-secciones">\n']
    for hid, text, children in nodes:
        out.append('<li><a href="%s#%s">%s</a>' % (_escape(fname), _escape(hid), _escape(text)))
        if children:
            out.append(_render_toc_html_tree(children, fname))
        out.append("</li>\n")
    out.append("</ol>\n")
    return "".join(out)


def _render_toc_chapter_item(result):
    """Elemento <li> de un capítulo, con sus apartados anidados."""
    from normalizer import _escape

    fname = result["filename"]
    out = ['<li><a href="%s">%s</a>' % (
        _escape(fname), _escape(result.get("title", ""))
    )]
    headings = result.get("headings") or []
    if headings:
        nodes, _ = _toc_tree(headings, 0, min(h[0] for h in headings))
        out.append(_render_toc_html_tree(nodes, fname))
    out.append("</li>\n")
    return "".join(out)


def _render_book_toc(results):
    """Lista ordenada de un libro, con las subsecciones enlazadas por ancla.

    Las portadillas de sección se emiten como un <li> de nivel superior y sus
    capítulos quedan anidados en un <ol> interior. Los capítulos sin sección
    (front/back matter) permanecen en el nivel superior.
    """
    from normalizer import _escape

    ordered = []
    for pos, r in enumerate(results):
        fname = r.get("filename")
        if not fname or fname in TOC_SKIP_FILES or r.get("start") is None:
            continue
        ordered.append((r["start"], pos, r))
    ordered.sort(key=lambda item: (item[0], item[1]))

    section_ids = {
        r.get("section_id")
        for _start, _pos, r in ordered
        if r.get("is_section") and r.get("section_id")
    }
    chapters_by_section = {}
    for _start, _pos, r in ordered:
        section_id = r.get("section_id")
        if section_id and not r.get("is_section"):
            chapters_by_section.setdefault(section_id, []).append(r)

    out = ['<ol class="toc-capitulos">\n']
    for _start, _pos, r in ordered:
        if r.get("is_section"):
            out.append('<li><a href="%s">%s</a>' % (
                _escape(r["filename"]), _escape(r.get("title", ""))
            ))
            chapter_items = chapters_by_section.get(r.get("section_id"), [])
            if chapter_items:
                out.append('<ol class="toc-capitulos">\n')
                for chapter in chapter_items:
                    out.append(_render_toc_chapter_item(chapter))
                out.append("</ol>\n")
            out.append("</li>\n")
        elif r.get("section_id") in section_ids:
            # Ya se renderizó dentro de su portadilla.
            continue
        else:
            out.append(_render_toc_chapter_item(r))
    out.append("</ol>\n")
    return "".join(out)


def build_toc_html(books, css_href=None, language="es", detect_languages=True,
                   language_candidates=("en", "fr", "it"),
                   tag_words=False, word_options=None):
    """Genera toc.html (HTML5) con enlaces a los capítulos y sus anclas.

    `books` es una lista de diccionarios con las claves "name" y "results";
    cada `results` es la lista que devuelve `process_pdf`.
    """
    from normalizer import _escape

    parts = [
        "<!DOCTYPE html>\n<html lang=\"%s\">\n<head>\n" % _escape(language or "es"),
        "<meta charset=\"utf-8\">\n",
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n',
        "<title>%s</title>\n" % _escape(ui_label(language, "toc")),
    ]
    if css_href:
        parts.append('<link rel="stylesheet" href="%s">\n' % _escape(css_href))
    parts.append(
        "</head>\n<body>\n<main class=\"toc\">\n<h1>%s</h1>\n"
        % _escape(ui_label(language, "toc"))
    )
    nav_attrs = semantic_attrs("toc", "nav", "html")
    nav_attr_string = " ".join(
        '%s="%s"' % (key, _escape(value)) for key, value in nav_attrs.items()
    )
    parts.append(
        '<nav %s aria-label="%s">\n'
        % (nav_attr_string, _escape(ui_label(language, "toc_nav")))
    )

    if len(books) == 1:
        parts.append(_render_book_toc(books[0]["results"]))
    else:
        for book in books:
            parts.append('<section class="toc-obra">\n')
            parts.append('<h2>%s</h2>\n' % _escape(book.get("name") or ui_label(language, "work")))
            parts.append(_render_book_toc(book["results"]))
            parts.append("</section>\n")

    parts.append("</nav>\n</main>\n</body>\n</html>\n")
    html = "".join(parts)
    if detect_languages or tag_words:
        options = TagOptions(
            candidates=tuple(language_candidates),
            tag_phrases=bool(detect_languages),
            tag_words=bool(tag_words),
            **dict(word_options or {}),
        )
        html, _report = tag_html(
            html,
            language or "es",
            options=options,
        )
    return html


def build_order_json(books):
    """Genera ``orden.json``: lista de HTML en orden de lectura.

    El conversor HTML -> EPUB lo usa para el <spine> de ``content.opf``. Incluye
    materia frontal, capítulos, secciones y láminas, y excluye el propio
    ``toc.html`` (el índice se inserta aparte como ``toc.xhtml``).
    """
    order = []
    seen = set()
    for book in books:
        for result in book.get("results", []):
            filename = (result.get("filename") or "").strip()
            if not filename or filename in (TOC_FILENAME, "indice.html", ORDER_FILENAME):
                continue
            if filename in seen:
                continue
            seen.add(filename)
            order.append(filename)
    payload = {"version": 1, "order": order}
    return json.dumps(payload, ensure_ascii=False, indent=2) + "\n"


def process_pdf(data, name=None, only_with_doi=True, css_href=None, strategy="auto",
                language="es", detect_languages=True,
                language_candidates=("en", "fr", "it"),
                generate_sections=True, alt_policy=ALT_POLICY,
                tag_words=False, word_options=None, tag_acronyms=True,
                legal_page=None, legal_page_profile_page=None,
                math_inventory_path=None):
    """Procesa un PDF y devuelve una lista de secciones con HTML y nombre de archivo.

    Estrategia automática:
    1. Con índice y DOI por capítulo -> secciones con DOI.
    2. Con índice sin DOI por capítulo -> capítulos por título ('Capítulo N.').
    3. Sin índice -> capítulos por escaneo de DOI a lo largo del documento.
    4. Sin índice y sin DOI por capítulo -> encabezados tipográficos
       (tamaño, peso y color de título), como en la obra 301.

    `strategy` fuerza una de las tres primeras (o "auto" para detectarla);
    la cuarta es siempre el respaldo de `doi_scan`.

    `generate_sections` añade una portadilla HTML por cada sección/parte
    detectada. Las portadillas se incluyen aunque `only_with_doi` sea True,
    porque no tienen DOI pero sí son estructura del libro.
    """
    # MuPDF avisa en consola de fuentes incrustadas dañadas aunque pueda
    # sustituirlas. Se silencia durante toda la extracción: los fallos reales
    # siguen llegando como excepciones.
    from normalizer import mupdf_quiet

    with mupdf_quiet():
        return _process_pdf(
            data,
            name,
            only_with_doi=only_with_doi,
            css_href=css_href,
            strategy=strategy,
            language=language,
            detect_languages=detect_languages,
            language_candidates=language_candidates,
            generate_sections=generate_sections,
            alt_policy=alt_policy,
            tag_words=tag_words,
            word_options=word_options,
            tag_acronyms=tag_acronyms,
            legal_page=legal_page,
            legal_page_profile_page=legal_page_profile_page,
            math_inventory_path=math_inventory_path,
        )


def _page_top_lines(page, limit=6):
    """Primeras líneas de una página, con tamaño y negrita."""
    lines = []
    data = page.get_text("dict")
    for block in data.get("blocks", []):
        if block.get("type", 0) != 0:
            continue
        for line in block.get("lines", []):
            spans = line.get("spans", [])
            text = re.sub(
                r"\s+", " ", "".join(s.get("text", "") for s in spans)
            ).strip()
            if not text:
                continue
            size = max((s.get("size", 0) for s in spans), default=0)
            bold = any(
                ("Bold" in (s.get("font") or "") or "Semibold" in (s.get("font") or ""))
                for s in spans
            )
            lines.append((line.get("bbox", (0, 0, 0, 0))[1], text, size, bold))
    lines.sort(key=lambda item: item[0])
    return lines[:limit]


def _clean_matter_line(text):
    text = re.sub(r"^\d{1,4}\s+", "", text or "").strip()
    return re.sub(r"\s+", " ", text)


def _is_toc_page(page):
    """True si la página parece el índice (evita crear secciones del TOC)."""
    text = page.get_text()
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if not lines:
        return False
    top = " ".join(lines[:5]).lower()
    top = unicodedata.normalize("NFKD", top)
    top = "".join(c for c in top if not unicodedata.combining(c))
    top = re.sub(r"[^a-z]+", "", top)
    if "indice" in top or "contenido" in top or "tabladecontenido" in top:
        return True
    dotted = sum(1 for line in lines if line.count(".") >= 3 or "…" in line)
    low = text.lower()
    return dotted >= 8 and ("índice" in low or "indice" in low or "contenido" in low)


def _page_matter_title(page, front=True):
    """Título de materia frontal/final al inicio de la página, o None."""
    for _y, raw, _size, _bold in _page_top_lines(page):
        text = _clean_matter_line(raw)
        if not text or text.count(".") >= 3:
            continue
        if front and is_frontmatter_title(text):
            return text
        if not front and is_endmatter_title(text):
            return text
    return None


def _page_has_section_heading(page):
    """True si la página abre con un título de sección o capítulo."""
    for _y, raw, size, bold in _page_top_lines(page, limit=4):
        text = _clean_matter_line(raw)
        if not text:
            continue
        if is_known_matter_title(text):
            return True
        if _CHAPTER_HEADING_RE.match(text):
            return True
        if re.match(r"^\d{1,2}\.\s+\S", text) and size >= 13 and bold:
            return True
        if size >= 15 and bold and len(text.split()) <= 15:
            return True
    return False


def _resolve_legal_page(doc, manual_page=None, profile_page=None):
    """Resuelve la página de legales (1-based) con regla automática u override."""
    from metadata_extract import (
        DEFAULT_LEGAL_PAGE,
        SEARCH_END_PAGE,
        detect_legal_page,
    )

    total = int(doc.page_count)
    manual_number = None
    if manual_page not in (None, ""):
        try:
            manual_number = int(manual_page)
        except (TypeError, ValueError):
            manual_number = -1
    default_page = int(profile_page) if profile_page else DEFAULT_LEGAL_PAGE
    max_page = max(SEARCH_END_PAGE, manual_number or 0, default_page)
    max_page = min(total, max_page)
    texts = [doc[index].get_text() for index in range(max_page)]
    return detect_legal_page(
        texts,
        manual_page=manual_number,
        default_page=default_page,
        total_pages=total,
    )


def _special_front_pages(doc, legal_page_index=None):
    """Páginas cubiertas por title/legales/disclaimer (no son capítulos)."""
    reserved = {TITLE_PAGE}
    if legal_page_index is None:
        try:
            legal_info = _resolve_legal_page(doc)
            legal_page_index = legal_info.get("page_index")
        except Exception:  # noqa: BLE001
            legal_page_index = LEGALES_PAGE
    if legal_page_index is not None:
        reserved.add(int(legal_page_index))
    for page_index, keys in (
        (LEGALES_PAGE, LEGALES_DETECT_KEYS),
        (DISCLAIMER_PAGE, DISCLAIMER_DETECT_KEYS),
    ):
        if page_index < doc.page_count:
            text = _normalized(doc[page_index].get_text())
            if any(_normalized(key) in text for key in keys):
                reserved.add(page_index)
    try:
        from normalizer import find_title2_page

        title2 = find_title2_page(doc)
        if title2 is not None:
            reserved.add(title2)
    except Exception:
        pass
    return reserved


def _front_matter_entries(doc, entries, legal_page_index=None):
    """Añade secciones de materia frontal que no están en el TOC.

    Cubre Agradecimientos, Prólogo, Presentación, Comité editorial, Créditos,
    Dedicatoria, etc. Solo actúa antes del primer capítulo y respeta las
    páginas especiales (título, legales, disclaimer).
    """
    if not entries:
        return entries
    first_start = min(e["start"] for e in entries)
    if first_start <= 0:
        return entries

    reserved = _special_front_pages(doc, legal_page_index)
    starts = {e["start"] for e in entries}
    found = []
    for page_index in range(first_start):
        if page_index in reserved or page_index in starts:
            continue
        if _is_toc_page(doc[page_index]):
            continue
        title = _page_matter_title(doc[page_index], front=True)
        if not title:
            continue
        found.append({
            "title": title,
            "start": page_index,
            "end": page_index,
            "doi": None,
            "level": 1,
            "_matter": True,
        })

    stops = reserved | starts | {e["start"] for e in found}
    for entry in found:
        if entry["title"].lower().startswith(("comité editorial", "comite editorial")):
            entry["end"] = entry["start"]
            continue
        end = entry["start"]
        for page_index in range(entry["start"] + 1, first_start):
            if page_index in stops or _page_has_section_heading(doc[page_index]):
                break
            end = page_index
            if end - entry["start"] >= 7:
                break
        entry["end"] = end
    return sorted(entries + found, key=lambda e: e["start"])


def _process_pdf(data, name=None, only_with_doi=True, css_href=None, strategy="auto",
                 language="es", detect_languages=True,
                 language_candidates=("en", "fr", "it"),
                 generate_sections=True, alt_policy=ALT_POLICY,
                 tag_words=False, word_options=None, tag_acronyms=True,
                 legal_page=None, legal_page_profile_page=None,
                 math_inventory_path=None):
    doc = open_pdf(data, name)

    from normalizer import clear_sc_cache
    from pdf_math_extract import extract_math_formulas

    clear_sc_cache()
    try:
        legal_info = _resolve_legal_page(
            doc, legal_page, profile_page=legal_page_profile_page
        )
    except Exception:  # noqa: BLE001
        legal_info = {"page_number": None, "page_index": None, "source": None}
    legal_page_index = legal_info.get("page_index")
    math_formulas = extract_math_formulas(doc)
    # Fórmulas MathML aprobadas de un inventario editorial (PDFs sin MathML nativo).
    inventory_path = None
    if math_inventory_path is False:
        inventory_path = None
    elif math_inventory_path:
        inventory_path = Path(math_inventory_path).expanduser()
        if not inventory_path.is_file():
            raise FileNotFoundError(
                "No existe el inventario MathML: %s" % inventory_path
            )
    elif name:
        candidate = (
            Path(__file__).resolve().parent
            / "math"
            / Path(name).stem.lower()
            / "formulas.json"
        )
        if candidate.is_file():
            inventory_path = candidate
    if inventory_path is not None:
        from math_inventory import approved_formulas

        math_formulas = list(math_formulas) + approved_formulas(inventory_path)

    if strategy == "auto":
        strategy = detect_strategy(doc)

    if strategy == "doi_scan":
        entries = get_entries_from_dois(doc)
        if not entries:
            # Libros sin TOC y sin DOI por capítulo (p. ej. 301): usar
            # encabezados con tamaño/peso de título como última alternativa.
            entries = get_entries_from_headings(doc)
    else:
        entries = get_entries(doc)

    # Materia frontal (Agradecimientos, Prólogo, Comité editorial…) que no
    # figura en el TOC y quedaría fuera de todo capítulo.
    if strategy != "headings" and entries:
        entries = _front_matter_entries(
            doc, entries, legal_page_index=legal_page_index
        )

    # Clasificar cada entrada por DOI y posición: capítulo, materia o sección.
    entries = _annotate_partitions(entries)

    dividers = detect_section_dividers(doc) if generate_sections else []
    sections = []
    if dividers:
        back_matter_start = _back_matter_start(doc, dividers[0]["page"])
        sections = build_sections(dividers, entries, doc, back_matter_start)

    has_chapter_doi = any(e["doi"] and is_chapter_doi(e["doi"]) for e in entries)
    selected = _select_entries(entries, only_with_doi, has_chapter_doi)
    # No duplicar title/legales/disclaimer con una entrada de materia que cae
    # en su misma página.
    special_pages = _special_front_pages(doc, legal_page_index)
    selected = [
        e for e in selected
        if not (
            e.get("_matter")
            or is_frontmatter_title(e["title"])
            or is_endmatter_title(e["title"])
        )
        or e["start"] not in special_pages
    ]

    if only_with_doi and has_chapter_doi:
        # Desduplicar DOI repetidos (p. ej. "Introducción" y "Los estudios…"
        # en la misma página): combinar títulos y unir rangos.
        seen = {}
        deduped = []
        for e in selected:
            if not e.get("doi"):
                # Materia frontal/final sin DOI: cada entrada es un documento.
                deduped.append(e)
                continue
            idx = seen.get(e["doi"])
            if idx is None:
                seen[e["doi"]] = len(deduped)
                deduped.append(e)
            else:
                prev = deduped[idx]
                prev["title"] = _merge_titles(prev["title"], e["title"])
                prev["start"] = min(prev["start"], e["start"])
                prev["end"] = max(prev["end"], e["end"])
        selected = deduped

    results = []
    images = []
    from normalizer import cover_image
    cover_image(doc, images)
    for ch in selected:
        _apply_pdf_title(doc, ch)

        fname = filename_from_doi(ch["doi"]) if ch["doi"] else slugify(ch["title"]) + ".html"
        image_stem = fname[:-5] if fname.endswith(".html") else fname
        ch["chapter_id"] = chapter_id_prefix(ch["title"], ch["doi"])
        from normalizer import chapter_html

        html, imgs, headings = chapter_html(
            doc,
            ch,
            css_href=css_href,
            image_stem=image_stem,
            math_formulas=math_formulas,
            language=language,
            detect_languages=detect_languages,
            language_candidates=language_candidates,
            alt_policy=alt_policy,
        )
        images.extend(imgs)

        results.append({
            "filename": fname,
            "title": ch["title"],
            "doi": ch["doi"],
            "start": ch["start"],
            "end": ch["end"],
            "chapter_id": ch["chapter_id"],
            "html": html,
            "headings": headings,
            "section_id": ch.get("section_id"),
        })

    # Portadillas de sección: un documento propio, siempre incluido aunque el
    # filtro only_with_doi haya descartado su entrada del TOC (no tienen DOI).
    if sections:
        from normalizer import section_html

        book_prefix = _book_prefix(doc, name, entries)
        for section in sections:
            fname = "%s.%s.html" % (book_prefix, section["section_id"])
            section["filename"] = fname
            html = section_html(
                section,
                css_href=css_href,
                language=language,
                detect_languages=detect_languages,
                language_candidates=language_candidates,
            )
            results.append({
                "filename": fname,
                "title": section["display_title"],
                "doi": None,
                "start": section["start"],
                "end": section["end"],
                "chapter_id": section["section_id"],
                "html": html,
                "headings": [],
                "is_section": True,
                "kind": section["kind"],
                "label": section["label"],
                "number": section["number"],
                "section_id": section["section_id"],
                "content_start": section["content_start"],
                "content_end": section["content_end"],
            })

    # Páginas-lámina fuera de los capítulos seleccionados: se genera un HTML
    # autónomo para no perder fotos/escaneos que están en materia frontal o
    # final descartada por el filtro de DOI. Dentro de un capítulo ya se
    # insertan como figura y no se duplican aquí.
    if selected:
        from normalizer import detect_image_page, image_page_html

        covered_pages = set()
        for entry in selected:
            covered_pages.update(range(entry["start"], entry["end"] + 1))
        book_prefix = _book_prefix(doc, name, entries)
        for page_index in range(
            min(8, doc.page_count), max(0, doc.page_count - 1)
        ):
            if page_index in covered_pages:
                continue
            page = doc[page_index]
            info = detect_image_page(page)
            if info is None:
                continue
            section_id = next(
                (
                    section["section_id"]
                    for section in sections
                    if section["content_start"] <= page_index <= section["content_end"]
                ),
                None,
            )
            page_number = page_index + 1
            heading = ""
            for entry in selected:
                if entry["start"] <= page_index:
                    heading = entry["title"]
            for section in sections:
                if section["content_start"] <= page_index <= section["content_end"]:
                    heading = section["display_title"]
            label = info["text"].strip()
            if label and len(label) <= 70:
                display_title = "Lámina: %s" % label
            else:
                display_title = "Lámina: página %d" % page_number
            fname = "%s.lamina-%d.html" % (book_prefix, page_number)
            html, _ = image_page_html(
                page,
                info,
                book_prefix,
                title=display_title,
                css_href=css_href,
                language=language,
                detect_languages=detect_languages,
                language_candidates=language_candidates,
                images_list=images,
                context={
                    "heading": heading,
                    "page_texts": [],
                    "first_page": page_index,
                    "language": language,
                },
                alt_policy=alt_policy,
            )
            results.append({
                "filename": fname,
                "title": display_title,
                "doi": None,
                "start": page_index,
                "end": page_index,
                "chapter_id": "lamina-%d" % page_number,
                "html": html,
                "headings": [],
                "is_image_page": True,
                "kind": "lamina",
                "section_id": section_id,
            })

    # Páginas de título: title.html (página 3 visible) y title-2.html
    # (página 5 visible; si no es título, se busca la siguiente).
    if doc.page_count > TITLE_PAGE:
        from normalizer import title_html

        html, imgs = title_html(
            doc, TITLE_LABEL, css_href=css_href, image_stem="title",
            language=language, detect_languages=detect_languages,
            language_candidates=language_candidates,
        )
        if html is not None:
            images.extend(imgs)
            results.append({
                "filename": TITLE_FILENAME,
                "title": TITLE_LABEL,
                "doi": None,
                "start": TITLE_PAGE,
                "end": TITLE_PAGE,
                "html": html,
                "headings": [],
            })

    from normalizer import title2_html

    html, imgs, title2_page = title2_html(
        doc, TITLE2_LABEL, css_href=css_href, image_stem="title-2",
        language=language, detect_languages=detect_languages,
        language_candidates=language_candidates,
    )
    if html is not None:
        images.extend(imgs)
        results.append({
            "filename": TITLE2_FILENAME,
            "title": TITLE2_LABEL,
            "doi": None,
            "start": title2_page,
            "end": title2_page,
            "html": html,
            "headings": [],
        })

    # Página de legales (créditos / ficha catalográfica, front matter).
    # La página puede ser la histórica 6, detectada automáticamente o indicada
    # por el usuario (1-based).
    if legal_page_index is not None and 0 <= int(legal_page_index) < doc.page_count:
        legales_page = doc[int(legal_page_index)]
        from normalizer import legales_html

        doi = extract_doi(legales_page)
        results.append({
            "filename": LEGALES_FILENAME,
            "title": LEGALES_TITLE,
            "doi": doi,
            "start": int(legal_page_index),
            "end": int(legal_page_index),
            "html": legales_html(
                doc, LEGALES_TITLE, css_href=css_href,
                language=language, detect_languages=detect_languages,
                language_candidates=language_candidates,
                page_number=legal_info.get("page_number"),
            ),
            "legal_page": legal_info.get("page_number"),
            "legal_page_source": legal_info.get("source"),
        })

    # Página de disclaimer (presentación editorial, front matter).
    if doc.page_count > DISCLAIMER_PAGE:
        disclaimer_page = doc[DISCLAIMER_PAGE]
        text = _normalized(disclaimer_page.get_text())
        if any(_normalized(k) in text for k in DISCLAIMER_DETECT_KEYS):
            from normalizer import disclaimer_html
            doi = extract_doi(disclaimer_page)
            results.append({
                "filename": DISCLAIMER_FILENAME,
                "title": DISCLAIMER_TITLE,
                "doi": doi,
                "start": DISCLAIMER_PAGE,
                "end": DISCLAIMER_PAGE,
                "html": disclaimer_html(
                    doc, DISCLAIMER_TITLE, css_href=css_href, images_list=images,
                    language=language, detect_languages=detect_languages,
                    language_candidates=language_candidates,
                ),
            })

    # Orden por página: las páginas iniciales quedan antes de los capítulos.
    results.sort(key=lambda r: (
        r["start"] is None,
        r["start"] if r["start"] is not None else 0,
    ))

    # Pasada léxica opcional sobre los HTML ya generados.
    if tag_words:
        apply_word_tags_to_results(
            results,
            language,
            language_candidates,
            word_options,
        )

    # Marcado de siglas aprobadas, después del idioma y antes del EPUB.
    if tag_acronyms:
        book_key = ""
        source_name = name or getattr(doc, "name", "")
        if source_name:
            book_key = Path(source_name).stem.lower()
        apply_acronym_tags_to_results(results, book_key=book_key)

    # El índice (toc.html) se genera una sola vez en app.py, después de
    # reunir los resultados de todos los PDFs.
    doc.close()
    return results, images


def apply_acronym_tags_to_results(results, book_key=""):
    """Marca siglas aprobadas en los HTML ya generados.

    Lee ``acronyms/global.json`` y, si existe, el override
    ``acronyms/books/<book_key>.json``. No falla la extracción si el HTML de
    un documento no se puede analizar: lo deja sin marcar y registra el error
    en ``result["acronyms"]``.
    """
    root = Path(__file__).resolve().parent
    db_path = root / "acronyms" / "global.json"
    if not db_path.is_file():
        return {"total": 0, "files": 0, "applied": {}}
    book_path = None
    if book_key:
        candidate = root / "acronyms" / "books" / f"{book_key}.json"
        if candidate.is_file():
            book_path = candidate
    try:
        from acronyms import load_entries, tag_html
    except Exception:  # noqa: BLE001
        return {"total": 0, "files": 0, "applied": {}}
    entries = load_entries(db_path, book_path)
    if not entries:
        return {"total": 0, "files": 0, "applied": {}}
    total = 0
    files = 0
    applied: Counter = Counter()
    used: set[str] = set()
    for result in results:
        html = result.get("html")
        if not html:
            continue
        try:
            tagged, report = tag_html(html, entries, used=used)
        except Exception as exc:  # noqa: BLE001
            result["acronyms"] = {"error": str(exc)}
            continue
        if report["total"]:
            result["html"] = tagged
            result["acronyms"] = report
            total += report["total"]
            files += 1
            applied.update(report["applied"])
    return {"total": total, "files": files, "applied": dict(applied)}


def apply_word_tags_to_results(
    results,
    language="es",
    language_candidates=("en", "fr", "it"),
    word_options=None,
):
    """Añade etiquetas de palabras a los HTML ya generados por las plantillas.

    Se hace en una sola pasada y con un único ``Lexicon`` para no cargar los
    diccionarios en cada capítulo. Devuelve ``(palabras_revisadas, etiquetadas)``.
    """
    from dictionary_manager import Lexicon

    options = TagOptions(
        candidates=tuple(language_candidates),
        tag_phrases=False,  # las frases ya se etiquetaron en cada plantilla
        tag_words=True,
        **dict(word_options or {}),
    )
    base = language or "es"
    lexicon = Lexicon(base, options.candidates, options.word_dest)
    if not lexicon.available:
        return 0, 0
    checked = tagged = 0
    for result in results:
        tagged_html, report = tag_html(
            result["html"],
            base,
            options=options,
            lexicon=lexicon,
        )
        result["html"] = tagged_html
        result["word_checked"] = report.words_checked
        result["word_tagged"] = report.words_tagged
        checked += report.words_checked
        tagged += report.words_tagged
    return checked, tagged
