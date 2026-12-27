"""Portada, páginas-lámina y figuras extraídas de ``normalizer``.

``normalizer`` reexporta estas funciones para mantener la compatibilidad.
Las funciones que necesitan utilidades de ``normalizer`` las importan de
forma perezosa para evitar ciclos.
"""

from __future__ import annotations

import io
import re

import pymupdf
from PIL import Image, ImageFilter

from language_tagger import TagOptions, tag_html
from normalizer_alt import (
    _ALT_NUMBER_RE,
    _build_alt_text,
    _build_aria_description,
    _find_alt_context,
)
from normalizer_math import _block_text, _escape, _seg_block
from pdf_page_utils import mupdf_quiet, page_dict as _page_dict
from rules import (
    ALT_POLICY,
    COVER_WIDTH,
    FIGURE_CAPTION_RE,
    FIGURE_CAPTION_SIZE,
    FIGURE_CAPTION_TOL,
    FIGURE_NUM_RE,
    FIGURE_SOURCE_SIZE,
    FIGURE_SOURCE_TOL,
    FOOTER_MARGIN,
    HEADER_BAND,
    IMAGE_DPI,
    IMAGE_PAGE_MAX_BLOCKS,
    IMAGE_PAGE_MAX_FONT_SIZE,
    IMAGE_PAGE_MAX_LINES,
    IMAGE_PAGE_MAX_TEXT,
    IMAGE_PAGE_MIN_COVERAGE,
    IMAGE_PAGE_MIN_HEIGHT,
    IMAGE_PAGE_MIN_IMAGE_AREA,
    IMAGE_PAGE_MIN_WIDTH,
    SHARPEN_PERCENT,
    SHARPEN_RADIUS,
    SHARPEN_THRESHOLD,
    SMALL_TEXT_SIZE,
    TABLE_CAPTION_RE,
    external_links_new_tab,
    merge_adjacent_em,
)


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
    from normalizer import _render_paragraph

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
    from normalizer import _merge_blocks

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
    from normalizer import _semantic_html_attrs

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

