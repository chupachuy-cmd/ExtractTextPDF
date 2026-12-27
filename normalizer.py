"""Normalización de bloques/spans de PyMuPDF y generación de HTML limpio.

Las etiquetas resultantes son semánticas y limpias (sin tipos de letra ni
estilos): <h1>, <h2>, <p>, <strong>, <em>. Los autores van en
<p class="versalitas"> y las notas al pie en <aside class="notas">.

Los umbrales, fuentes y patrones se importan de `rules`.
"""



from normalizer_document import (
    _chapter_body_semantic as _chapter_body_semantic,
    _chapter_semantic as _chapter_semantic,
    chapter_html as chapter_html,
    render_page as render_page,
)
from normalizer_frontmatter import (
    _disclaimer_logos as _disclaimer_logos,
    _extract_comite as _extract_comite,
    _matching_title_lines as _matching_title_lines,
    _render_comite as _render_comite,
    _render_logos_image as _render_logos_image,
    _render_title_lines as _render_title_lines,
    _title_document as _title_document,
    _title_norm as _title_norm,
    _title_page_lines as _title_page_lines,
    _title_page_logos as _title_page_logos,
    _title_split as _title_split,
    disclaimer_html as disclaimer_html,
    find_title2_page as find_title2_page,
    legales_html as legales_html,
    section_html as section_html,
    title2_html as title2_html,
    title_html as title_html,
)
from normalizer_images import (
    _detect_figures as _detect_figures,
    _figure_number as _figure_number,
    _image_page_text_blocks as _image_page_text_blocks,
    _is_figure_caption as _is_figure_caption,
    _is_figure_source as _is_figure_source,
    _looks_like_running_header as _looks_like_running_header,
    _page_is_blank as _page_is_blank,
    _page_number_text as _page_number_text,
    _page_text_for_alt as _page_text_for_alt,
    _render_block_inner as _render_block_inner,
    _render_figure as _render_figure,
    _render_image_page as _render_image_page,
    _save_page_image as _save_page_image,
    cover_image as cover_image,
    detect_image_page as detect_image_page,
    image_page_html as image_page_html,
)
from normalizer_tables import (
    _caption_text as _caption_text,
    _external_table_header as _external_table_header,
    _find_caption as _find_caption,
    _find_source as _find_source,
    _rect_has_bold as _rect_has_bold,
    _render_ruled_table as _render_ruled_table,
    _render_table as _render_table,
    _table_caption_id as _table_caption_id,
    _table_rulings as _table_rulings,
    _text_in_rect as _text_in_rect,
    _text_in_rect_lines as _text_in_rect_lines,
)
from normalizer_citations import (
    _citation_author as _citation_author,
    _ends_reference as _ends_reference,
    _html_text_map as _html_text_map,
    _is_citation_block as _is_citation_block,
    _is_citation_text as _is_citation_text,
    _is_reference_block as _is_reference_block,
    _looks_like_reference_start as _looks_like_reference_start,
    _mark_citations as _mark_citations,
    _reference_split_positions as _reference_split_positions,
    _render_citation as _render_citation,
    _render_references as _render_references,
    _split_inline_citations as _split_inline_citations,
    _split_reference_html as _split_reference_html,
)
from normalizer_alt import (
    _ALT_NUMBER_RE as _ALT_NUMBER_RE,
    _alt_fallback as _alt_fallback,
    _alt_first_sentence as _alt_first_sentence,
    _alt_is_useful as _alt_is_useful,
    _alt_kind_label as _alt_kind_label,
    _alt_norm as _alt_norm,
    _alt_sentences as _alt_sentences,
    _alt_truncate as _alt_truncate,
    _alt_words as _alt_words,
    _build_alt_text as _build_alt_text,
    _build_aria_description as _build_aria_description,
    _clean_alt_text as _clean_alt_text,
    _context_around_match as _context_around_match,
    _find_alt_context as _find_alt_context,
)
from normalizer_math import (
    _attr_escape as _attr_escape,
    _semantic_html_attrs as _semantic_html_attrs,
    _semantic_html_data_attrs as _semantic_html_data_attrs,
    _apply_inline_math_fragments as _apply_inline_math_fragments,
    _approved_display_math_blocks as _approved_display_math_blocks,
    _bbox_overlap_ratio as _bbox_overlap_ratio,
    _block_mode_size as _block_mode_size,
    _block_text as _block_text,
    _line_mode_size as _line_mode_size,
    _seg_block as _seg_block,
    _detect_triple_bonds as _detect_triple_bonds,
    _escape as _escape,
    _wrap_siglo_romans as _wrap_siglo_romans,
    _wrap_subsup_unicode as _wrap_subsup_unicode,
    is_bold as is_bold,
    is_italic as is_italic,
    _inject_triple_bonds as _inject_triple_bonds,
    _is_formula_line as _is_formula_line,
    _is_formula_only_block as _is_formula_only_block,
    _line_text as _line_text,
    _math_formula_blocks as _math_formula_blocks,
    _native_math_formula_blocks as _native_math_formula_blocks,
)
from html_notes import (
    _author_line as _author_line,  # reexportado por compatibilidad
    _extract_authors as _extract_authors,  # reexportado por compatibilidad
    _page_footnotes as _page_footnotes,  # reexportado por compatibilidad
    _render_authors as _render_authors,  # reexportado por compatibilidad
    _render_notes as _render_notes,  # reexportado por compatibilidad
)
from pdf_page_utils import (
    clear_page_cache as clear_page_cache,
    is_sc as _is_sc,  # noqa: F401  (reexportado por compatibilidad)
    mupdf_quiet as mupdf_quiet,
    page_dict as _page_dict,  # noqa: F401  (reexportado por compatibilidad)
    page_text as _page_get_text,  # noqa: F401  (reexportado por compatibilidad)
)


from normalizer_sc import (
    _cff_dict as _cff_dict,
    _cff_sc_gids as _cff_sc_gids,
    _font_sc_gids as _font_sc_gids,
    _page_sc_bboxes as _page_sc_bboxes,
    _read_index as _read_index,
    clear_sc_cache as clear_sc_cache,
)
from normalizer_render import (
    _clean_span_text as _clean_span_text,
    _clean_note_text as _clean_note_text,
    _clean_url_text as _clean_url_text,
    _looks_like_url_continuation as _looks_like_url_continuation,
    _join_broken_url_fragments as _join_broken_url_fragments,
    _wrap_urls as _wrap_urls,
    _repair_split_url_links as _repair_split_url_links,
    _wrap_emails as _wrap_emails,
    _plain_subsup_unicode as _plain_subsup_unicode,
    _strip_trailing_hyphen as _strip_trailing_hyphen,
    _remove_hyphenation_breaks as _remove_hyphenation_breaks,
    _render_inline_chars as _render_inline_chars,
    _detect_subsup as _detect_subsup,
    _note_back_id as _note_back_id,
    _render_inline as _render_inline,
    _merge_url_spans as _merge_url_spans,
    _render_paragraph as _render_paragraph,
    _heading_level as _heading_level,
    _render_heading as _render_heading,
    _normalize_heading_text as _normalize_heading_text,
    _is_bibliography_text as _is_bibliography_text,
    _is_bibliography_heading as _is_bibliography_heading,
    _wrap_bibliography as _wrap_bibliography,
    _pagebreak_span as _pagebreak_span,
    _group_transcription_paragraphs as _group_transcription_paragraphs,
    _block_last_line as _block_last_line,
    _block_first_line as _block_first_line,
    _body_size as _body_size,
    _is_transcription as _is_transcription,
    _html_plain as _html_plain,
    _is_keywords_html as _is_keywords_html,
    _keywords_continues as _keywords_continues,
    _merge_keyword_paragraphs as _merge_keyword_paragraphs,
    _move_pagebreaks_before_headings as _move_pagebreaks_before_headings,
    _chapter_opening_end as _chapter_opening_end,
    _block_x0 as _block_x0,
    _quote_continuation_after as _quote_continuation_after,
    _merge_transcription_continuations as _merge_transcription_continuations,
    _block_continues as _block_continues,
    _merge_blocks as _merge_blocks,
    _concat_blocks as _concat_blocks,
    _split_bibliography_heading as _split_bibliography_heading,
    _block_kind as _block_kind,
    _is_heading_block as _is_heading_block,
    _is_keywords_block as _is_keywords_block,
    _render_block as _render_block,
    _roman_to_int as _roman_to_int,
    _text_marker as _text_marker,
    _line_norm as _line_norm,
    _line_marker as _line_marker,
    _split_list_items as _split_list_items,
    _strip_marker as _strip_marker,
    _render_list as _render_list,
    _lists_continue as _lists_continue,
    _group_lines_into_units as _group_lines_into_units,
    _reflow_lists as _reflow_lists,
    _merge_reference_blocks as _merge_reference_blocks,
)


try:
    import pymupdf.layout  # noqa: F401  (activa detección de tablas sin líneas)
except ImportError:
    pass
