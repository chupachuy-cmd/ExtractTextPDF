"""Títulos, portadillas, legales y comité extraídos de ``normalizer``.

``normalizer`` reexporta estas funciones para mantener la compatibilidad.
"""

from __future__ import annotations

import re
import unicodedata

import pymupdf

from language_tagger import TagOptions, tag_html
from normalizer_math import _block_text, _escape, _line_text
from pdf_page_utils import mupdf_quiet, page_dict as _page_dict
from rules import (
    COMITE_HEADER_RE,
    CONTROL_RE,
    DISCLAIMER_LOGO_ZONE,
    DISCLAIMER_PAGE,
    DOI_ORG_RE,
    FOOTER_MARGIN,
    HEADER_BAND,
    IMAGE_DPI,
    LEGALES_DOI_TYPO_RE,
    LEGALES_PAGE,
    TITLE2_PAGE,
    TITLE2_SEARCH_LIMIT,
    TITLE_PAGE,
    TITLE_PAGE_LOGO_ZONE,
    TITLE_PAGE_MAIN_TOL,
    TITLE_PAGE_MIN_SIZE,
    TITLE_PAGE_ROLE_RE,
    TRIPLE_BOND_CHAR,
    TRIPLE_BOND_ENTITY,
    external_links_new_tab,
    merge_adjacent_em,
)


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
    from normalizer import _semantic_html_attrs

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
    from normalizer import _semantic_html_attrs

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
    from normalizer import _merge_blocks, _render_paragraph, _semantic_html_attrs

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
    from normalizer import _render_paragraph, _semantic_html_attrs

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
