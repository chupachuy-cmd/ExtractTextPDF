"""Lógica pura del flujo PDF → EPUB (sin Streamlit)."""

from __future__ import annotations

import io
import zipfile
from collections.abc import Iterable, Mapping
from typing import Any

_ONIX_TEXT_FIELDS = (
    ("direct_onix_summary", "summary"),
    ("direct_onix_assessment_date", "assessment_date"),
    ("direct_onix_certification_name", "certification_name"),
    ("direct_onix_certification_url", "certification_url"),
    ("direct_onix_certifier_name", "certifier_credentialled_by_name"),
    ("direct_onix_certifier_url", "certifier_credentialled_by_url"),
    ("direct_onix_compliance_url", "compliance_url"),
    ("direct_onix_publisher_url", "publisher_url"),
    ("direct_onix_compatibility_url", "compatibility_tested_url"),
    ("direct_onix_intermediary_url", "trusted_intermediary_url"),
    ("direct_onix_publisher_contact", "publisher_contact"),
    ("direct_onix_intermediary_contact", "trusted_intermediary_contact"),
    ("direct_onix_addendum", "accessibility_addendum"),
)
_ONIX_CHECKBOX_FIELDS = (
    ("direct_onix_reading_without_sight", "reading_without_sight"),
    ("direct_onix_full_alt", "full_alt_text"),
    ("direct_onix_color_not_sole", "color_not_sole"),
    ("direct_onix_high_contrast", "high_contrast"),
    ("direct_onix_print_pages", "print_equivalent_page_numbers"),
    ("direct_onix_no_reader_options_disabled", "no_reading_system_options_disabled"),
    ("direct_onix_ultra_contrast", "ultra_high_contrast"),
    ("direct_onix_dyslexia", "dyslexia_readability"),
)


def legal_source_label(source: str | None) -> str:
    return {
        "default_page_6": "página 6 por defecto",
        "default": "página por defecto",
        "auto_search": "detectada automáticamente",
        "manual": "indicada manualmente",
    }.get(source or "", "—")


def preflight_detail(item: Mapping[str, Any]) -> str:
    detail = "%s — %d páginas — estrategia: %s" % (
        item.get("name"),
        item.get("pages", 0),
        item.get("strategy") or "—",
    )
    if item.get("language"):
        detail += " — idioma detectado: %s" % item["language"]
    detail += " — siglas aprobadas encontradas: %d" % item.get(
        "approved_total", 0
    )
    return detail


def math_inventory_caption(math_info: Mapping[str, Any] | None) -> str:
    if not math_info:
        return ""
    if math_info.get("error"):
        return "MathML: no se pudo leer el inventario: %s" % math_info["error"]
    return "MathML: %d aprobadas, %d pendientes de %d · %s" % (
        math_info.get("approved", 0),
        math_info.get("pending", 0),
        math_info.get("total", 0),
        math_info.get("path", ""),
    )


def legal_preview_rows(meta: Mapping[str, Any]) -> list[dict[str, str]]:
    fields: list[tuple[str, Any]] = [
        ("Título", meta.get("title")),
        ("Subtítulo", meta.get("subtitle")),
        (
            "Autoría",
            ", ".join(meta.get("creators") or [])
            if isinstance(meta.get("creators"), list)
            else meta.get("creators"),
        ),
        ("Rol", meta.get("role")),
        ("Editorial", meta.get("publisher")),
        ("Fecha", meta.get("date")),
        ("DOI", meta.get("doi")),
        ("ISBN", meta.get("isbn")),
        ("Licencia", meta.get("rights")),
        ("Colección", meta.get("collection")),
    ]
    isbns = meta.get("isbns") or []
    if len(isbns) > 1:
        fields.append(("ISBN (todos)", " ; ".join(isbns)))
    return [
        {"Campo": field, "Valor": str(value)}
        for field, value in fields
        if value
    ]


def initial_legal_page(
    profile: Mapping[str, Any] | None,
    item: Mapping[str, Any],
    pages_count: int,
) -> int:
    pages_count = max(1, int(pages_count or 1))
    profile = profile or {}
    page = (
        profile.get("default_legal_page")
        or item.get("legal_page")
        or min(6, pages_count)
    )
    return int(min(max(1, int(page)), pages_count))


def build_direct_metadata(state: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "title": str(state.get("direct_title", "")).strip(),
        "subtitle": str(state.get("direct_subtitle", "")).strip(),
        "creators": [
            line.strip()
            for line in str(state.get("direct_authors", "")).splitlines()
            if line.strip()
        ],
        "role": str(state.get("direct_role", "")).strip(),
        "publisher": str(state.get("direct_publisher", "")).strip(),
        "date": str(state.get("direct_date", "")).strip(),
        "doi": str(state.get("direct_doi", "")).strip(),
        "isbn": str(state.get("direct_isbn", "")).strip(),
        "rights": str(state.get("direct_rights", "")).strip(),
        "collection": str(state.get("direct_collection", "")).strip(),
        "description": str(state.get("direct_description", "")).strip(),
    }


def build_onix_manual(state: Mapping[str, Any]) -> dict[str, Any] | None:
    manual: dict[str, Any] = {}
    for state_key, field in _ONIX_TEXT_FIELDS:
        value = str(state.get(state_key, "")).strip()
        if value:
            manual[field] = value
    for state_key, field in _ONIX_CHECKBOX_FIELDS:
        if state.get(state_key, False):
            manual[field] = True
    return manual or None


def build_batch_zip(results: Iterable[Mapping[str, Any]]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        for row in results:
            if row.get("ok"):
                result = row["result"]
                zf.writestr(result["epub_name"], result["epub"])
    return buffer.getvalue()


def build_pdf_to_epub_options(
    state: Mapping[str, Any],
    *,
    language: str,
    detect_languages: bool,
    language_candidates: Iterable[str],
    only_with_doi: bool,
    generate_sections: bool,
    alt_policy: str,
    css_href: str,
    single_profile: str | None,
    metadata: Mapping[str, Any] | None = None,
    word_options: Mapping[str, Any] | None = None,
):
    from pdf_epub_service import PdfToEpubOptions

    return PdfToEpubOptions(
        language=language,
        detect_languages=detect_languages,
        language_candidates=tuple(language_candidates),
        tag_words=bool(state.get("pdf_tag_words", False)),
        word_options=word_options,
        strategy="auto",
        only_with_doi=only_with_doi,
        generate_sections=generate_sections,
        alt_policy=alt_policy,
        css_href=css_href,
        publisher_profile=single_profile,
        math_inventory_path=(
            str(state.get("direct_math_inventory_path", "")).strip() or None
        ),
        use_approved_math=bool(state.get("direct_use_math", True)),
        require_math_complete=bool(
            state.get("direct_require_math_complete", False)
        ),
        export_onix=bool(state.get("direct_export_onix", True)),
        tag_acronyms=bool(state.get("direct_tag_acronyms", True)),
        acronym_first_occurrence=bool(
            state.get("direct_acronym_first_occurrence", True)
        ),
        acronym_glossary=bool(state.get("direct_acronym_glossary", True)),
        include_toc_in_spine=bool(state.get("direct_include_toc", True)),
        accessibility_conforms=bool(state.get("direct_conforms", False)),
        visual_essential=bool(state.get("direct_visual_essential", False)),
        onix_manual=build_onix_manual(state),
        metadata=dict(metadata) if metadata is not None else None,
        epubcheck=bool(state.get("direct_validate", True)),
        epubcheck_jar=(
            str(state.get("epubcheck_jar", "")).strip() or None
        ),
        save_disk=bool(state.get("direct_save_disk", False)),
        overwrite=bool(state.get("direct_overwrite", True)),
        keep_html_dir=bool(state.get("direct_keep_html", False)),
    )
