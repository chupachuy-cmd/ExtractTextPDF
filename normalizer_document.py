"""Renderizado de páginas y capítulos extraído de ``normalizer``.

``normalizer`` reexporta estas funciones para mantener la compatibilidad.
"""

from __future__ import annotations

import re

import pymupdf

from code_blocks import render_code_html, split_code_blocks
from html_notes import (
    _collect_footnotes,
    _extract_authors,
    _render_authors,
    _render_notes,
)
from language_tagger import TagOptions, tag_html
from normalizer_citations import (
    _is_reference_block,
    _mark_citations,
    _split_inline_citations,
)
from normalizer_images import (
    _detect_figures,
    _page_text_for_alt,
    _render_figure,
    _render_image_page,
    detect_image_page,
)
from normalizer_math import (
    _apply_inline_math_fragments,
    _block_text,
    _detect_triple_bonds,
    _escape,
    _inject_triple_bonds,
    _math_formula_blocks,
)
from normalizer_tables import _find_caption, _find_source, _render_table
from pdf_page_utils import (
    mupdf_quiet,
    page_dict as _page_dict,
    page_text as _page_get_text,
)
from rules import (
    ALT_POLICY,
    FOOTER_MARGIN,
    HEADER_BAND,
    LEADING_NUM_RE,
    TABLE_SIZE_MAX,
    TABLE_SIZE_MIN,
    TRIPLE_BOND_CHAR,
    TRIPLE_BOND_ENTITY,
    external_links_new_tab,
    is_bibliography_heading_text,
    merge_adjacent_em,
)


def render_page(page, note_ids, pending_block=None, body_size=None, image_stem=None, images_list=None, fig_counter=None, chapter_id="seccion", counters=None, biblio=None, math_formulas=None, eq_ids=None, note_back_ids=None, table_counter=None, context=None, language="es", alt_policy=ALT_POLICY, chapter_start=False, page_number=None, pagination=None):
    """Devuelve (fragmentos HTML, bloque pendiente) en orden de lectura.

    El último bloque de párrafo/referencia NO se renderiza aquí: se devuelve
    como `bloque pendiente` para unirlo (o no) al primer bloque de la página
    siguiente, evitando duplicar texto por el salto de página.
    """
    from normalizer import _block_continues, _block_kind, _concat_blocks, _lists_continue, _merge_blocks, _merge_reference_blocks, _merge_transcription_continuations, _page_sc_bboxes, _pagebreak_span, _reflow_lists, _render_block, _split_bibliography_heading, _split_list_items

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
    from normalizer import _normalize_heading_text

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
    from normalizer import _normalize_heading_text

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
    from normalizer import _body_size, _chapter_opening_end, _group_transcription_paragraphs, _merge_keyword_paragraphs, _move_pagebreaks_before_headings, _note_back_id, _pagebreak_span, _render_block, _semantic_html_attrs, _wrap_bibliography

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


