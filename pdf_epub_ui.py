"""Interfaz Streamlit del flujo directo PDF -> EPUB accesible."""

from __future__ import annotations

from pathlib import Path

import streamlit as st

import language_ui as lui
from epub_ui import render_epub_result
from pdf_epub_view import (
    build_batch_zip,
    build_direct_metadata,
    build_pdf_to_epub_options,
    initial_legal_page,
    legal_preview_rows,
    legal_source_label,
    math_inventory_caption,
    preflight_detail,
)

def render_pdf_to_epub_mode(
    *,
    language: str,
    detect_languages: bool,
    language_candidates,
    only_with_doi: bool,
    generate_sections: bool,
    alt_policy: str,
    css_href: str,
) -> None:
    from pdf_epub_service import (
        PdfToEpubOptions,
        build_epub_from_pdfs,
        inspect_legal_page,
        preflight_pdf,
    )
    from publisher_profiles import (
        get_profile as get_publisher_profile,
        match_publisher,
        profile_keys,
        profile_label,
    )

    def _sync_legal_page_from_profile(index: int) -> None:
        """Callback: al cambiar el perfil editorial, propone su página típica."""
        key = st.session_state.get("direct_legal_profile_%d" % index)
        if not key or key == "custom":
            return
        page_key = "direct_legal_page_%d" % index
        pages_count = max(
            1, int(st.session_state.get("direct_legal_pages_count_%d" % index, 1))
        )
        if key == "auto":
            detected = st.session_state.get("direct_legal_detected_%d" % index)
            page = int(detected) if detected else 1
        else:
            profile = get_publisher_profile(key) or {}
            page = profile.get("default_legal_page")
            if not page:
                return
        st.session_state[page_key] = int(min(max(1, int(page)), pages_count))

    def _apply_direct_metadata(meta: dict) -> None:
        meta = meta or {}
        st.session_state["direct_title"] = str(meta.get("title") or "")
        st.session_state["direct_subtitle"] = str(meta.get("subtitle") or "")
        creators = meta.get("creators") or []
        if isinstance(creators, str):
            creators = [creators]
        st.session_state["direct_authors"] = "\n".join(
            str(item) for item in creators if str(item).strip()
        )
        for key, field in (
            ("direct_role", "role"),
            ("direct_publisher", "publisher"),
            ("direct_date", "date"),
            ("direct_doi", "doi"),
            ("direct_isbn", "isbn"),
            ("direct_rights", "rights"),
            ("direct_collection", "collection"),
            ("direct_description", "description"),
        ):
            st.session_state[key] = str(meta.get(field) or "")

    st.title("PDF a EPUB accesible")
    st.caption(
        "Sube uno o más PDFs y genera directamente un EPUB 3 accesible con "
        "estructura, idioma de partes, siglas aprobadas, glosario, notas, "
        "tablas, imágenes y MathML cuando exista. Un PDF produce un EPUB; "
        "si subes varios, se generan en lote."
    )

    files = st.file_uploader(
        "Sube uno o más PDFs",
        type=["pdf"],
        accept_multiple_files=True,
        key="direct_pdf_files",
    )
    names = tuple(f.name for f in files) if files else ()
    if st.session_state.get("direct_seen_names") != names:
        st.session_state["direct_seen_names"] = names
        st.session_state.pop("direct_preflight", None)
        st.session_state.pop("direct_preflight_key", None)
        st.session_state.pop("direct_results", None)
        st.session_state.pop("direct_legal_results", None)
        st.session_state.pop("direct_pending_metadata", None)
        for key in list(st.session_state.keys()):
            if str(key).startswith(
                (
                    "direct_legal_page_",
                    "direct_legal_profile_",
                    "direct_legal_pages_count_",
                    "direct_legal_detected_",
                )
            ):
                st.session_state.pop(key, None)
        st.session_state["direct_meta_source"] = None

    if not files:
        st.info("Sube un PDF y pulsa «Generar EPUB accesible».")
        return

    pre_key = (names, language)
    if st.session_state.get("direct_preflight_key") != pre_key:
        preflight = []
        with st.spinner("Analizando PDFs…"):
            for f in files:
                try:
                    preflight.append(
                        preflight_pdf(
                            f.getvalue(), f.name, PdfToEpubOptions(language=language)
                        )
                    )
                except Exception as exc:  # noqa: BLE001
                    preflight.append({"name": f.name, "error": str(exc)})
        st.session_state["direct_preflight"] = preflight
        st.session_state["direct_preflight_key"] = pre_key
        for index, item in enumerate(preflight):
            if not item.get("error"):
                pages_count = max(1, int(item.get("pages") or 1))
                st.session_state["direct_legal_pages_count_%d" % index] = pages_count
                detected = item.get("legal_page")
                st.session_state["direct_legal_detected_%d" % index] = (
                    int(detected) if detected else None
                )
                meta = item.get("legal_metadata") or item.get("metadata") or {}
                profile_key = match_publisher(meta.get("publisher") or "")
                profile_key_state = "direct_legal_profile_%d" % index
                if profile_key_state not in st.session_state:
                    st.session_state[profile_key_state] = profile_key
                key = "direct_legal_page_%d" % index
                if key not in st.session_state:
                    profile = get_publisher_profile(profile_key) or {}
                    st.session_state[key] = initial_legal_page(
                        profile, item, pages_count
                    )
    preflight = st.session_state.get("direct_preflight") or []

    legal_pages_selected: dict[str, int] = {}
    selected_profiles: dict[str, str] = {}
    preview_by_name: dict[str, dict] = {}
    with st.expander("Revisión previa", expanded=True):
        rows = []
        for index, (uploaded, item) in enumerate(zip(files, preflight)):
            if item.get("error"):
                st.error("%s: %s" % (item.get("name"), item["error"]))
                continue
            st.caption(preflight_detail(item))
            for warning in item.get("warnings") or []:
                st.caption("Aviso: %s" % warning)
            math_caption = math_inventory_caption(item.get("math_inventory"))
            if math_caption:
                st.caption(math_caption)

            pages_count = max(1, int(item.get("pages") or 1))
            page_number = int(
                st.session_state.get(
                    "direct_legal_page_%d" % index,
                    min(6, pages_count),
                )
            )
            keys_available = profile_keys()
            profile_state_key = "direct_legal_profile_%d" % index
            if st.session_state.get(profile_state_key) not in keys_available:
                st.session_state[profile_state_key] = (
                    "auto" if "auto" in keys_available else keys_available[0]
                )
            profile_label_text = "Editorial / perfil de legales"
            if len(files) > 1:
                profile_label_text += " — %s" % uploaded.name
            profile_col, page_col, button_col = st.columns(
                [2, 1, 1.5], vertical_alignment="bottom"
            )
            with profile_col:
                profile_key = st.selectbox(
                    profile_label_text,
                    options=keys_available,
                    format_func=profile_label,
                    key=profile_state_key,
                    on_change=_sync_legal_page_from_profile,
                    args=(index,),
                    help="La página de legales depende de la editorial y del PDF. "
                    "Elige el perfil editorial; la página se propone según el perfil "
                    "y puedes ajustarla por PDF. Los perfiles se configuran en "
                    "legal_profiles.json.",
                )
            selected_profiles[uploaded.name] = profile_key
            page_label = "Página de legales"
            if len(files) > 1:
                page_label += " — %s" % uploaded.name
            with page_col:
                page_number = int(
                    st.number_input(
                        page_label,
                        min_value=1,
                        max_value=pages_count,
                        step=1,
                        key="direct_legal_page_%d" % index,
                        help="Página visible (1 = primera página). En la colección "
                        "suele ser la 6; puedes cambiarla y releerla.",
                    )
                )
            with button_col:
                if st.button(
                    "Revisar página de legales",
                    key="direct_legal_check_%d" % index,
                ):
                    try:
                        legal_result = inspect_legal_page(
                            uploaded.getvalue(),
                            uploaded.name,
                            page_number,
                            language=language,
                        )
                    except Exception as exc:  # noqa: BLE001
                        st.error("No se pudo revisar la página: %s" % exc)
                    else:
                        st.session_state.setdefault("direct_legal_results", {})[
                            uploaded.name
                        ] = legal_result
                        st.rerun()
            legal_pages_selected[uploaded.name] = page_number

            overrides = st.session_state.get("direct_legal_results") or {}
            override = overrides.get(uploaded.name)
            effective = None
            effective_source = None
            if override and int(override.get("legal_page") or 0) == page_number:
                effective = override
                effective_source = "manual"
            elif int(item.get("legal_page") or 0) == page_number:
                effective = item
                effective_source = item.get("legal_page_source")

            if effective is None:
                if item.get("legal_page") is None:
                    st.caption(
                        "No se detectó una página de legales con los marcadores "
                        "habituales. Indica una página y pulsa «Revisar página de legales»."
                    )
                else:
                    st.caption(
                        "Pulsa «Revisar página de legales» para leer la página %d."
                        % page_number
                    )
            else:
                page_used = effective.get("legal_page")
                caption = (
                    "Página de legales: %s (%s)"
                    % (
                        page_used if page_used is not None else "no detectada",
                        legal_source_label(effective_source),
                    )
                )
                if effective.get("title_source"):
                    caption += " · título desde: %s" % effective["title_source"]
                st.caption(caption)
                for warning in effective.get("warnings") or []:
                    st.caption("Aviso: %s" % warning)
                meta_preview = effective.get("metadata") or effective.get("legal_metadata") or {}
                if meta_preview:
                    preview_by_name[uploaded.name] = meta_preview
                    preview_rows = legal_preview_rows(meta_preview)
                    if preview_rows:
                        st.dataframe(
                            preview_rows,
                            hide_index=True,
                            width="stretch",
                        )
                    else:
                        st.caption(
                            "No se encontraron metadatos editoriales reconocibles "
                            "en la página %s." % page_used
                        )
                    if len(files) == 1 and st.button(
                        "Usar estos metadatos",
                        key="direct_use_legal_btn",
                        help="Rellena el formulario de metadatos con los datos de "
                        "esta página de legales.",
                    ):
                        st.session_state["direct_pending_metadata"] = dict(meta_preview)
                        st.rerun()

            approved = item.get("approved_acronyms") or []
            if approved:
                rows.append(
                    {
                        "PDF": item.get("name"),
                        "Sigla": approved[0]["acronym"],
                        "Expansión aprobada": approved[0]["expansion"],
                        "Apariciones": approved[0]["count"],
                    }
                )
        if rows:
            st.dataframe(rows, hide_index=True, width="stretch")

    if len(files) == 1:
        pending_meta = st.session_state.pop("direct_pending_metadata", None)
        if pending_meta:
            _apply_direct_metadata(pending_meta)
        if st.session_state.get("direct_meta_source") != names:
            first_ok = next(
                (item for item in preflight if not item.get("error")), {}
            )
            _apply_direct_metadata(first_ok.get("metadata") or {})
            st.session_state["direct_meta_source"] = names
        for key in (
            "direct_title",
            "direct_subtitle",
            "direct_authors",
            "direct_role",
            "direct_publisher",
            "direct_date",
            "direct_doi",
            "direct_isbn",
            "direct_rights",
            "direct_collection",
            "direct_description",
        ):
            st.session_state.setdefault(key, "")

        with st.expander("Metadatos de la obra", expanded=False):
            st.text_input(
                "Título",
                key="direct_title",
                placeholder=Path(files[0].name).stem,
                help="Si lo dejas vacío se usa el título detectado en la página "
                "de legales o las páginas de título; el nombre del archivo es el "
                "último recurso.",
            )
            st.text_input("Subtítulo", key="direct_subtitle")
            st.text_area(
                "Autores (uno por línea)",
                key="direct_authors",
                height=80,
            )
            m1, m2 = st.columns(2)
            with m1:
                st.text_input("Rol", key="direct_role", help="Ejemplo: coordinadores, autores, editores")
                st.text_input("Editorial", key="direct_publisher")
                st.text_input("Fecha de publicación", key="direct_date")
                st.text_input("DOI", key="direct_doi")
                st.text_input("ISBN", key="direct_isbn")
            with m2:
                st.text_input("Derechos / licencia", key="direct_rights")
                st.text_input("Colección", key="direct_collection")
                st.text_area("Descripción", key="direct_description", height=68)
    else:
        st.info(
            "Se generará un EPUB independiente por PDF; cada uno usará los "
            "metadatos detectados en sus páginas de título y legales."
        )

    st.session_state.setdefault("direct_include_toc", True)
    st.session_state.setdefault("direct_validate", True)
    st.session_state.setdefault("direct_save_disk", False)
    st.session_state.setdefault("direct_overwrite", True)
    st.session_state.setdefault("direct_keep_html", False)
    st.session_state.setdefault("direct_conforms", False)
    st.session_state.setdefault("direct_use_math", True)
    st.session_state.setdefault("direct_math_inventory_path", "")
    st.session_state.setdefault("direct_require_math_complete", False)
    st.session_state.setdefault("direct_export_onix", True)
    with st.expander("Opciones del EPUB", expanded=False):
        st.checkbox("Incluir índice visible en el libro", key="direct_include_toc")
        st.checkbox("Validar con EPUBCheck al terminar", key="direct_validate")
        st.checkbox("Guardar también en disco", key="direct_save_disk")
        st.checkbox("Sobrescribir salida existente", key="direct_overwrite")
        st.checkbox(
            "Conservar carpeta HTML de trabajo",
            key="direct_keep_html",
            help="Copia la carpeta HTML intermedia junto al EPUB para depuración.",
        )
        st.checkbox(
            "Declarar conformidad EPUB Accessibility 1.1 · WCAG 2.2 AA",
            key="direct_conforms",
            help="Actívalo solo después de completar la revisión manual/ACE. "
            "Añade dcterms:conformsTo al OPF.",
        )
        st.markdown("**MathML**")
        st.checkbox(
            "Usar inventario MathML aprobado",
            key="direct_use_math",
            help="Si existe math/<libro>/formulas.json o se indica una ruta, "
            "inserta solo las fórmulas aprobadas.",
        )
        st.text_input(
            "Inventario MathML (ruta opcional)",
            key="direct_math_inventory_path",
            placeholder="math/<libro>/formulas.json",
            help="Déjalo vacío para buscar automáticamente math/<libro>/formulas.json.",
        )
        st.checkbox(
            "Exigir inventario MathML completo (sin pendientes)",
            key="direct_require_math_complete",
            help="Puerta de release: falla si queda alguna fórmula pending, ocr "
            "o needs_review.",
        )
        st.checkbox(
            "Exportar metadatos ONIX de accesibilidad (Issue 70)",
            key="direct_export_onix",
            help="Genera un fragmento ONIX con códigos de la List 196 basados "
            "solo en evidencia verificada. La conformidad solo se declara si "
            "marcas la opción de conformidad tras la revisión manual/ACE.",
        )
        st.session_state.setdefault("direct_visual_essential", False)
        st.checkbox(
            "Las imágenes son imprescindibles (modo visual esencial)",
            key="direct_visual_essential",
            help="Por defecto el texto y el texto alternativo bastan para leer "
            "con síntesis de voz o braille. Actívalo solo si mapas, gráficos o "
            "figuras son imprescindibles para comprender la obra.",
        )

    for key in (
        "direct_onix_summary",
        "direct_onix_assessment_date",
        "direct_onix_certification_name",
        "direct_onix_certification_url",
        "direct_onix_certifier_name",
        "direct_onix_certifier_url",
        "direct_onix_compliance_url",
        "direct_onix_publisher_url",
        "direct_onix_compatibility_url",
        "direct_onix_intermediary_url",
        "direct_onix_publisher_contact",
        "direct_onix_intermediary_contact",
        "direct_onix_addendum",
    ):
        st.session_state.setdefault(key, "")
    for key in (
        "direct_onix_reading_without_sight",
        "direct_onix_full_alt",
        "direct_onix_color_not_sole",
        "direct_onix_high_contrast",
        "direct_onix_print_pages",
        "direct_onix_no_reader_options_disabled",
        "direct_onix_ultra_contrast",
        "direct_onix_dyslexia",
    ):
        st.session_state.setdefault(key, False)

    with st.expander("Accesibilidad y ONIX (revisión manual)", expanded=False):
        st.caption(
            "Solo se publican los datos que confirmes aquí. Sin marcar "
            "conformidad/certificación, los códigos ONIX correspondientes "
            "quedan omitidos."
        )
        st.text_area("Resumen de accesibilidad (código ONIX 00)", key="direct_onix_summary", height=70)
        a1, a2 = st.columns(2)
        with a1:
            st.text_input(
                "Fecha de evaluación (YYYYMMDD, código 91)",
                key="direct_onix_assessment_date",
            )
            st.text_input("Certificación (nombre, código 90)", key="direct_onix_certification_name")
            st.text_input("Certificación (URL, código 93)", key="direct_onix_certification_url")
            st.text_input(
                "Certificador acreditado por (nombre, código 88)",
                key="direct_onix_certifier_name",
            )
            st.text_input(
                "Certificador acreditado por (URL, código 89)",
                key="direct_onix_certifier_url",
            )
            st.text_input("Web de cumplimiento (URL, código 94)", key="direct_onix_compliance_url")
        with a2:
            st.text_input(
                "Web del editor sobre accesibilidad (URL, código 96)",
                key="direct_onix_publisher_url",
            )
            st.text_input(
                "Web de pruebas de compatibilidad (URL, código 97)",
                key="direct_onix_compatibility_url",
            )
            st.text_input(
                "Web de intermediario (URL, código 95)",
                key="direct_onix_intermediary_url",
            )
            st.text_input("Contacto del editor (código 99)", key="direct_onix_publisher_contact")
            st.text_input(
                "Contacto de intermediario (código 98)",
                key="direct_onix_intermediary_contact",
            )
            st.text_area("Addendum de accesibilidad (código 92)", key="direct_onix_addendum", height=68)
        c1, c2 = st.columns(2)
        with c1:
            st.checkbox(
                "Lectura sin vista verificada con síntesis de voz/braille (código 52)",
                key="direct_onix_reading_without_sight",
            )
            st.checkbox(
                "Descripciones alternativas completas revisadas (código 15)",
                key="direct_onix_full_alt",
            )
            st.checkbox(
                "El color no es el único medio de información (código 25)",
                key="direct_onix_color_not_sole",
            )
            st.checkbox(
                "Contraste alto verificado (código 26)", key="direct_onix_high_contrast"
            )
        with c2:
            st.checkbox(
                "Paginación impresa equivalente verificada (código 19)",
                key="direct_onix_print_pages",
            )
            st.checkbox(
                "No se desactivan opciones de accesibilidad del lector (código 10)",
                key="direct_onix_no_reader_options_disabled",
            )
            st.checkbox(
                "Contraste ultra alto verificado (código 37)",
                key="direct_onix_ultra_contrast",
            )
            st.checkbox(
                "Legibilidad para dislexia verificada (código 24)",
                key="direct_onix_dyslexia",
            )

    if st.button("Generar EPUB accesible", type="primary", key="direct_generate"):
        word_options = lui.mode_options(
            st.session_state.get("pdf_word_mode", "Normal"),
            st.session_state.get("pdf_word_ignore", ""),
        )
        metadata = (
            build_direct_metadata(st.session_state)
            if len(files) == 1
            else None
        )
        single_profile = (
            selected_profiles.get(files[0].name) if len(files) == 1 else None
        )
        options = build_pdf_to_epub_options(
            st.session_state,
            language=language,
            detect_languages=detect_languages,
            language_candidates=language_candidates,
            only_with_doi=only_with_doi,
            generate_sections=generate_sections,
            alt_policy=alt_policy,
            css_href=css_href,
            single_profile=single_profile,
            metadata=metadata,
            word_options=word_options,
        )
        items = tuple((f.name, f.getvalue()) for f in files)
        with st.spinner("Generando EPUB accesible…"):
            try:
                results = build_epub_from_pdfs(
                    items,
                    options,
                    output_dir=Path.cwd(),
                    legal_pages=legal_pages_selected or None,
                )
            except Exception as exc:  # noqa: BLE001
                st.error("No se pudo generar el EPUB: %s" % exc)
                st.exception(exc)
            else:
                st.session_state["direct_results"] = results

    results = st.session_state.get("direct_results")
    if results:
        st.divider()
        st.subheader("Resultados")
        ok_results = [row for row in results if row.get("ok")]
        if len(ok_results) > 1:
            st.download_button(
                "Descargar todos los EPUB (.zip)",
                data=build_batch_zip(ok_results),
                file_name="epubs_accesibles.zip",
                mime="application/zip",
                key="direct_all_epubs_zip",
            )
        for index, row in enumerate(results):
            if not row.get("ok"):
                st.error("%s: %s" % (row.get("name"), row.get("error")))
                continue
            if len(ok_results) > 1:
                st.markdown("#### %s" % row.get("name"))
            render_epub_result(row["result"], key_prefix="direct_%d" % index)

