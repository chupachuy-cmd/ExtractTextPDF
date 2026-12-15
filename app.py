import atexit
import io
import json
import re
import shutil
import zipfile
from pathlib import Path

import streamlit as st

import epub_service
import language_ui as lui
from accessibility_report import report_to_markdown
from pdf_service import process_files
from safe_zip import cleanup_temp_root, extract_zip_bytes
from epub_builder import analyze_folder
from epub_validate import find_epubcheck_jar
from rules import ORDER_FILENAME, TOC_FILENAME

st.set_page_config(page_title="PDF a HTML · HTML a EPUB", layout="wide")
st.markdown(
    "<style>[data-testid='stSidebar']{min-width:380px;max-width:380px;}</style>",
    unsafe_allow_html=True,
)

_TEMP_ROOTS: list[Path] = []


def _track_temp_root(path: Path | str | None) -> None:
    if path:
        _TEMP_ROOTS.append(Path(path))


def _cleanup_temp_roots() -> None:
    for path in list(_TEMP_ROOTS):
        cleanup_temp_root(path)
    _TEMP_ROOTS.clear()


atexit.register(_cleanup_temp_roots)


# --------------------------------------------------------------------------- #
# Modo HTML -> EPUB
# --------------------------------------------------------------------------- #


def _default_epub_source() -> str:
    for name in ("cc448",):
        if Path(name).is_dir():
            return name
    return ""


def _choose_folder_dialog() -> str:
    """Abre el selector nativo de carpetas del equipo donde corre la app."""
    import tkinter as tk
    from tkinter import filedialog

    root = tk.Tk()
    root.withdraw()
    try:
        root.attributes("-topmost", True)
    except tk.TclError:
        pass
    try:
        return filedialog.askdirectory(parent=root, title="Selecciona la carpeta HTML") or ""
    finally:
        root.destroy()


def _pick_folder_callback() -> None:
    """Callback del botón: fija la ruta antes de que se cree el text_input."""
    try:
        folder = _choose_folder_dialog()
    except Exception as exc:  # noqa: BLE001
        st.session_state["epub_pick_error"] = (
            "No se pudo abrir el selector de carpetas: %s" % exc
        )
        return
    if folder:
        st.session_state["epub_source_text"] = folder
        st.session_state.pop("epub_pick_error", None)


def _extract_zip(uploaded) -> tuple[Path, Path]:
    """Extrae un ZIP de trabajo con las comprobaciones de ``safe_zip``."""
    root, temp_root = extract_zip_bytes(uploaded.getvalue())
    _track_temp_root(temp_root)
    return root, temp_root


def _cover_text(book) -> str:
    if book.cover is not None:
        try:
            return book.cover.relative_to(book.source_dir).as_posix()
        except ValueError:
            return str(book.cover)
    return ""


def _set_epub_meta_state(book) -> None:
    for key in list(st.session_state):
        if key == "epub_authors" or (key.startswith("epub_author_") and key != "epub_author_slots"):
            del st.session_state[key]
    values = {
        "epub_title": book.title or "",
        "epub_subtitle": book.subtitle or "",
        "epub_author_slots": list(book.creators) or [""],
        "epub_role": book.role or "",
        "epub_publisher": book.publisher or "",
        "epub_date": book.date or "",
        "epub_language": book.language or "es",
        "epub_doi": book.doi or "",
        "epub_isbn": book.isbn or "",
        "epub_rights": book.rights or "",
        "epub_collection": book.collection or "",
        "epub_description": book.description or "",
        "epub_cover": _cover_text(book),
        "epub_uuid": book.identifier or "",
        "epub_include_toc": True,
        "epub_validate": True,
        "epub_save_disk": True,
        "epub_overwrite": True,
        "epub_conforms": False,
        "epub_detect_languages": bool(getattr(book, "detect_languages", True)),
        "epub_language_candidates": list(
            getattr(book, "language_candidates", ("en", "fr", "it"))
        ),
        "epub_tag_words": bool(
            st.session_state.get(
                "epub_tag_words", getattr(book, "tag_words", False)
            )
        ),
        "epub_word_mode": st.session_state.get("epub_word_mode", "Normal"),
        "epub_word_ignore": st.session_state.get("epub_word_ignore", ""),
    }
    for key, value in values.items():
        st.session_state[key] = value


def _issue_rows(issues) -> list[dict]:
    return [
        {
            "Nivel": i.level,
            "Mensaje": i.message,
            "Archivo": i.file or "—",
        }
        for i in issues
    ]


def _render_epub_result(result: dict, key_prefix: str = "epub") -> None:
    st.subheader("Resultado")
    report = result.get("report") or {}
    acronyms = report.get("acronyms") or {}
    languages = report.get("languages") or {}
    c1, c2, c3, c4, c5 = st.columns(5)
    c1.metric("Documentos", result["documents"])
    c2.metric("Imágenes", result["images"])
    c3.metric(
        "Siglas marcadas",
        acronyms.get("total", 0) if report else "—",
    )
    c4.metric(
        "Glosario",
        acronyms.get("glossary_entries", 0) if acronyms.get("glossary_generated") else 0,
    )
    c5.metric(
        "Errores",
        sum(
            1
            for i in (list(result["issues"]) + list(result["validation"]))
            if i.level == "error"
        ),
    )
    if report:
        math_report = report.get("math") or {}
        math_caption = ""
        if math_report:
            math_caption = (
                " · MathML en HTML: %d fórmula(s)"
                % math_report.get("formulas_in_html", 0)
            )
        st.caption(
            "Idioma principal: %s · Fragmentos en otros idiomas etiquetados: %d · Peso EPUB: %.1f MB%s"
            % (
                languages.get("primary") or "—",
                languages.get("total_tagged_parts", 0),
                len(result["epub"]) / 1024 / 1024,
                math_caption,
            )
        )
    else:
        st.caption("Peso EPUB: %.1f MB" % (len(result["epub"]) / 1024 / 1024))

    d1, d2 = st.columns(2)
    with d1:
        st.download_button(
            "Descargar %s" % result["epub_name"],
            data=result["epub"],
            file_name=result["epub_name"],
            mime="application/epub+zip",
            key="%s_download" % key_prefix,
            type="primary",
        )
    with d2:
        st.download_button(
            "Descargar carpeta EPUB (.zip)",
            data=result["folder_zip"],
            file_name=result["folder_zip_name"],
            mime="application/zip",
            key="%s_folder_download" % key_prefix,
        )

    if report:
        stem = Path(result["epub_name"]).stem
        r1, r2 = st.columns(2)
        with r1:
            st.download_button(
                "Descargar informe de accesibilidad (JSON)",
                data=json.dumps(report, ensure_ascii=False, indent=2).encode("utf-8"),
                file_name="%s_informe_accesibilidad.json" % stem,
                mime="application/json",
                key="%s_report_json" % key_prefix,
            )
        with r2:
            st.download_button(
                "Descargar informe de accesibilidad (MD)",
                data=report_to_markdown(report).encode("utf-8"),
                file_name="%s_informe_accesibilidad.md" % stem,
                mime="text/markdown",
                key="%s_report_md" % key_prefix,
            )
        onix_report = report.get("onix") or {}
        onix_xml = result.get("onix_xml") or ""
        if onix_report:
            st.caption(
                "ONIX Issue 70: %d característica(s) con evidencia · %d omitida(s) "
                "hasta confirmación manual"
                % (
                    len(onix_report.get("features") or []),
                    len(onix_report.get("withheld") or []),
                )
            )
            for warning in onix_report.get("warnings") or []:
                st.caption("Aviso ONIX: %s" % warning)
            if onix_xml:
                o1, o2 = st.columns(2)
                with o1:
                    st.download_button(
                        "Descargar ONIX accesibilidad (XML)",
                        data=onix_xml.encode("utf-8"),
                        file_name="%s_onix_accesibilidad.xml" % stem,
                        mime="application/xml",
                        key="%s_onix_xml" % key_prefix,
                    )
                with o2:
                    st.download_button(
                        "Descargar auditoría ONIX (JSON)",
                        data=json.dumps(
                            onix_report, ensure_ascii=False, indent=2
                        ).encode("utf-8"),
                        file_name="%s_onix_accesibilidad.json" % stem,
                        mime="application/json",
                        key="%s_onix_json" % key_prefix,
                    )
        with st.expander("Informe de accesibilidad", expanded=False):
            st.markdown(report_to_markdown(report))

    if result.get("saved"):
        st.success("Guardado en disco: %s" % result["out_dir"])
        st.caption("Archivo EPUB: %s" % result["epub_path"])
    else:
        st.info("El resultado está disponible para descarga; no se guardó en disco.")

    all_issues = list(result["issues"]) + list(result["validation"])
    errors = [i for i in all_issues if i.level == "error"]
    warnings = [i for i in all_issues if i.level == "warning"]
    infos = [i for i in all_issues if i.level == "info"]
    if errors:
        st.error("Hay %d error(es) de validación." % len(errors))
    elif warnings:
        st.warning("Conversión completada con %d advertencia(s)." % len(warnings))
    elif infos:
        st.success("Conversión completada. Se aplicaron %d ajuste(s) automático(s)." % len(infos))
    else:
        st.success("Conversión completada sin errores ni advertencias.")

    if all_issues:
        with st.expander("Incidencias y validación (%d)" % len(all_issues), expanded=bool(errors)):
            st.dataframe(_issue_rows(all_issues), width="stretch", hide_index=True)

    check = result.get("epubcheck")
    if check is not None:
        if check.available:
            if check.ok:
                st.success("EPUBCheck: sin errores.")
            else:
                st.warning("EPUBCheck encontró problemas (código %s)." % check.returncode)
            with st.expander("Salida de EPUBCheck", expanded=not check.ok):
                st.code(check.output or "(sin salida)", language="text")
        else:
            st.info("EPUBCheck no disponible: %s" % check.output)

    with st.expander("Metadatos usados"):
        st.json(result["metadata"])


def _render_epub_mode() -> None:
    st.caption(
        "Convierte una carpeta con HTML (por ejemplo `cc448/`) a XHTML y genera "
        "una carpeta EPUB 3 expandida y un archivo `.epub`."
    )

    st.session_state.setdefault("epub_source_text", _default_epub_source())
    src_col, pick_col = st.columns([4, 1], vertical_alignment="bottom")
    with src_col:
        source_text = st.text_input(
            "Carpeta HTML de origen",
            key="epub_source_text",
            help="Ruta local relativa al proyecto o absoluta. Ejemplo: cc448",
        )
    with pick_col:
        st.button(
            "Seleccionar carpeta…",
            on_click=_pick_folder_callback,
            use_container_width=True,
            help="Abre el explorador de carpetas del equipo donde corre la app.",
        )

    pick_error = st.session_state.pop("epub_pick_error", None)
    if pick_error:
        st.error(pick_error)

    uploaded = st.file_uploader(
        "… o sube un ZIP de la carpeta HTML",
        type=["zip"],
        key="epub_zip",
        help="Útil si la app no tiene acceso directo a la carpeta.",
    )

    analyze = st.button("Analizar carpeta", type="primary")
    if analyze:
        try:
            old_temp = st.session_state.pop("epub_temp_root", None)
            if old_temp:
                shutil.rmtree(old_temp, ignore_errors=True)

            if uploaded is not None:
                source, temp_root = _extract_zip(uploaded)
                st.session_state["epub_temp_root"] = str(temp_root)
                st.session_state["epub_output_base"] = str(Path.cwd())
                st.session_state["epub_output_stem"] = Path(uploaded.name).stem
                source_label = "%s (ZIP)" % uploaded.name
            else:
                raw = source_text.strip().strip('"').strip("'")
                source = Path(raw).expanduser()
                if not source.is_absolute():
                    source = Path.cwd() / source
                source = source.resolve()
                # Si se pegó la ruta de un HTML, se usa su carpeta.
                if source.is_file() and source.suffix.lower() in (".html", ".htm", ".xhtml"):
                    source = source.parent
                st.session_state["epub_output_base"] = str(source.parent)
                st.session_state["epub_output_stem"] = source.name
                source_label = str(source)

            book = analyze_folder(source)
            st.session_state["epub_book"] = book
            st.session_state["epub_source_label"] = source_label
            st.session_state.pop("epub_result", None)
            st.session_state.pop("epub_word_preview", None)
            _set_epub_meta_state(book)
            try:
                detected, confidence, origin = lui.detect_folder_language(source)
            except Exception:  # noqa: BLE001
                detected, confidence, origin = "", None, ""
            st.session_state["epub_detected_language"] = detected
            st.session_state["epub_detected_confidence"] = confidence
            st.session_state["epub_detected_origin"] = origin
            if detected and (
                not st.session_state.get("epub_language")
                or st.session_state.get("epub_language") == "es"
            ):
                st.session_state["epub_language"] = detected
        except FileNotFoundError:
            st.error("No existe la carpeta indicada: %s" % source_text)
        except ValueError as exc:
            st.error(str(exc))
        except Exception as exc:  # noqa: BLE001
            st.error("No se pudo analizar la carpeta: %s" % exc)
            st.exception(exc)

    book = st.session_state.get("epub_book")
    if book is None:
        st.info("Indica una carpeta HTML y pulsa «Analizar carpeta».")
        return

    st.caption(
        "Origen: %s · %d documentos de contenido · %d imágenes · portada: %s"
        % (
            st.session_state.get("epub_source_label", book.source_dir),
            sum(1 for d in book.documents if d.kind == "body"),
            len(book.images),
            "sí" if book.cover is not None else "no",
        )
    )

    meta_col, cover_col = st.columns([3, 1])
    with cover_col:
        if book.cover is not None and book.cover.is_file():
            st.image(str(book.cover), caption="cover.jpg", width=160)
        else:
            st.caption("Sin portada detectada")

    with meta_col:
        st.markdown("#### Metadatos")
        a, b = st.columns(2)
        with a:
            st.text_input("Título", key="epub_title")
            st.text_input("Subtítulo", key="epub_subtitle")
            st.text_input("Editorial", key="epub_publisher")
            st.text_input("Fecha de publicación", key="epub_date", help="Ejemplo: 2026 o 2026-01-01")
        with b:
            st.text_input("Idioma", key="epub_language")
            detected_lang = st.session_state.get("epub_detected_language")
            if detected_lang:
                confidence = st.session_state.get("epub_detected_confidence")
                origin = st.session_state.get("epub_detected_origin") or ""
                detail = " · %.0f %%" % (confidence * 100) if confidence is not None else ""
                st.caption(
                    "Idioma detectado en la carpeta: %s%s (%s)"
                    % (detected_lang, detail, origin or "detección")
                )
            st.text_input("DOI", key="epub_doi")
            st.text_input("ISBN", key="epub_isbn")
            st.text_input("Derechos / licencia", key="epub_rights")

        st.markdown("**Autores**")
        slots = st.session_state.setdefault("epub_author_slots", [""])
        for i in range(len(slots)):
            slots[i] = st.text_input(
                "Autor %d" % (i + 1),
                value=slots[i],
                key="epub_author_%d" % i,
                placeholder="Nombre completo",
            )
        if st.button("Agregar autor", key="epub_add_author"):
            slots.append("")
            st.session_state["epub_author_slots"] = slots
            st.rerun()

        c, d = st.columns(2)
        with c:
            st.text_input("Rol", key="epub_role", help="Ejemplo: coordinadores, autores, editores")
            st.text_input("Colección", key="epub_collection")
        with d:
            st.text_input("Portada (JPG/PNG)", key="epub_cover", help="Ruta relativa a la carpeta HTML.")
        st.text_area("Descripción", key="epub_description", height=70)

        with st.expander("Opciones avanzadas"):
            st.text_input("UUID / identificador", key="epub_uuid")
            st.text_input(
                "EPUBCheck jar (opcional)",
                value=str(find_epubcheck_jar() or ""),
                key="epubcheck_jar",
            )
            st.checkbox(
                "Declarar conformidad EPUB Accessibility 1.1 · WCAG 2.2 AA",
                key="epub_conforms",
                help="Actívalo solo después de completar la revisión manual/ACE. "
                     "Añade dcterms:conformsTo al OPF.",
            )
            st.checkbox(
                "Detectar y etiquetar idioma de partes",
                key="epub_detect_languages",
                help="Añade lang a bloques, citas y títulos en otros idiomas; "
                     "en el EPUB se copia además a xml:lang. La bibliografía "
                     "nunca se etiqueta.",
            )
            word_config = lui.render_word_controls(
                "epub",
                candidates_key="epub_language_candidates",
            )
            st.caption(
                "La bibliografía nunca se etiqueta. Aplicar etiquetas modifica "
                "los HTML de la carpeta de origen; haz una copia si la necesitas."
            )
            base_lang = (
                st.session_state.get("epub_language", "es").strip() or "es"
            )
            tag_options = lui.build_tag_options(
                base_lang,
                word_config["candidates"],
                tag_words=word_config["enabled"],
                tag_phrases=bool(
                    st.session_state.get("epub_detect_languages", True)
                ),
                mode=word_config["mode"],
                ignore_text=word_config["ignore"],
            )

            p1, p2 = st.columns(2)
            with p1:
                preview_clicked = st.button(
                    "Previsualizar etiquetas",
                    key="epub_word_preview_btn",
                    disabled=not word_config["enabled"],
                    help="Calcula las etiquetas sin escribir nada en los HTML.",
                )
            with p2:
                apply_clicked = st.button(
                    "Aplicar a los HTML",
                    key="epub_retag",
                    help="Aplica el etiquetado de frases y, si está activado, "
                         "el de palabras.",
                )

            if preview_clicked:
                with st.spinner("Calculando etiquetas léxicas..."):
                    try:
                        st.session_state["epub_word_preview"] = (
                            lui.preview_word_tags(
                                book.source_dir, base_lang, tag_options
                            )
                        )
                    except Exception as exc:  # noqa: BLE001
                        st.error("No se pudo previsualizar: %s" % exc)

            if apply_clicked:
                try:
                    changed, tags = lui.apply_word_tags(
                        book.source_dir, base_lang, tag_options
                    )
                except Exception as exc:  # noqa: BLE001
                    st.error("No se pudieron etiquetar los HTML: %s" % exc)
                else:
                    st.success(
                        "Etiquetas aplicadas: %d en %d archivo(s)."
                        % (tags, changed)
                    )
                    st.session_state.pop("epub_word_preview", None)

            preview = st.session_state.get("epub_word_preview")
            if preview:
                if not preview["available"]:
                    st.warning(preview["message"])
                else:
                    st.caption(
                        "Revisadas %d palabras en %d archivo(s); se "
                        "etiquetarían %d."
                        % (
                            preview["checked"],
                            preview["files"],
                            preview["tagged"],
                        )
                    )
                    if preview["rows"]:
                        st.dataframe(
                            preview["rows"],
                            hide_index=True,
                            width="stretch",
                        )
                        st.caption(
                            "Vista previa informativa; «Aplicar» recalcula con "
                            "la configuración actual. Las palabras ambiguas, los "
                            "nombres y los términos técnicos pueden ajustarse en "
                            "«Palabras que nunca se etiquetan»."
                        )
                    else:
                        st.info("No se propone ninguna etiqueta léxica.")

        o1, o2 = st.columns(2)
        with o1:
            st.checkbox("Incluir índice visible en el libro", key="epub_include_toc")
            st.checkbox("Validar con EPUBCheck al terminar", key="epub_validate")
        with o2:
            st.checkbox("Guardar también en disco", key="epub_save_disk")
            st.checkbox("Sobrescribir salida existente", key="epub_overwrite")

        submitted = st.button("Convertir a EPUB", type="primary", key="epub_convert")

    if submitted:
        title = st.session_state.get("epub_title", "").strip()
        if not title:
            st.error("El título es obligatorio.")
            return

        book.title = title
        book.subtitle = st.session_state.get("epub_subtitle", "").strip()
        book.creators = [
            author.strip()
            for author in st.session_state.get("epub_author_slots", [])
            if author.strip()
        ]
        book.role = st.session_state.get("epub_role", "").strip()
        book.publisher = st.session_state.get("epub_publisher", "").strip()
        book.date = st.session_state.get("epub_date", "").strip()
        book.language = st.session_state.get("epub_language", "").strip() or "es"
        book.detect_languages = bool(st.session_state.get("epub_detect_languages", True))
        book.language_candidates = tuple(
            st.session_state.get("epub_language_candidates", ("en", "fr", "it"))
        ) or ("en", "fr", "it")
        book.tag_words = bool(st.session_state.get("epub_tag_words", False))
        book.word_options = lui.mode_options(
            st.session_state.get("epub_word_mode", "Normal"),
            st.session_state.get("epub_word_ignore", ""),
        )
        book.doi = st.session_state.get("epub_doi", "").strip()
        book.isbn = st.session_state.get("epub_isbn", "").strip()
        book.rights = st.session_state.get("epub_rights", "").strip()
        book.collection = st.session_state.get("epub_collection", "").strip()
        book.description = st.session_state.get("epub_description", "").strip()
        book.include_toc_in_spine = bool(st.session_state.get("epub_include_toc", True))
        book.accessibility_conforms = bool(st.session_state.get("epub_conforms", False))
        identifier = st.session_state.get("epub_uuid", "").strip()
        if identifier:
            book.identifier = identifier

        cover_text = st.session_state.get("epub_cover", "").strip()
        if cover_text:
            cover_path = Path(cover_text).expanduser()
            if not cover_path.is_absolute():
                cover_path = book.source_dir / cover_path
            cover_path = cover_path.resolve()
            if cover_path.is_file():
                book.cover = cover_path
                if cover_path not in book.images:
                    book.images.append(cover_path)
            else:
                st.warning("No se encontró la portada: %s. Se usará la portadilla." % cover_path)
                book.cover = None
        else:
            book.cover = None

        # La portada es un documento generado; mantenerlo sincronizado.
        has_cover_doc = any(d.kind == "cover" for d in book.documents)
        if book.cover is not None and not has_cover_doc:
            from epub_builder import DocInfo
            from ui_labels import ui_label

            book.documents.insert(
                0,
                DocInfo(
                    href="cover.xhtml",
                    kind="cover",
                    title=ui_label(book.language, "cover"),
                    order=0,
                ),
            )
        elif book.cover is None:
            book.documents = [d for d in book.documents if d.kind != "cover"]

        source = book.source_dir
        base = Path(st.session_state.get("epub_output_base", str(source.parent)))
        stem = st.session_state.get("epub_output_stem", source.name)
        out_dir = base / ("%s_epub" % stem)
        epub_path = base / ("%s.epub" % stem)
        overwrite = bool(st.session_state.get("epub_overwrite", True))
        save_disk = bool(st.session_state.get("epub_save_disk", True))

        options = epub_service.EpubBuildOptions(
            out_dir=out_dir,
            epub_path=epub_path,
            save_disk=save_disk,
            overwrite=overwrite,
            epubcheck=bool(st.session_state.get("epub_validate", True)),
            epubcheck_jar=(
                st.session_state.get("epubcheck_jar", "").strip() or None
            ),
        )
        try:
            with st.spinner("Convirtiendo HTML a XHTML y construyendo EPUB..."):
                result = epub_service.build_epub(book, options)
        except epub_service.EpubBuildError as exc:
            st.error(str(exc))
        except Exception as exc:  # noqa: BLE001
            st.error("No se pudo construir el EPUB.")
            st.exception(exc)
        else:
            st.session_state["epub_result"] = result.as_dict()
            st.success("EPUB generado.")

    result = st.session_state.get("epub_result")
    if result:
        _render_epub_result(result)


def _render_pdf_to_epub_mode(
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

    def _legal_source_label(source: str | None) -> str:
        return {
            "default_page_6": "página 6 por defecto",
            "default": "página por defecto",
            "auto_search": "detectada automáticamente",
            "manual": "indicada manualmente",
        }.get(source or "", "—")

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
                    page = (
                        profile.get("default_legal_page")
                        or item.get("legal_page")
                        or min(6, pages_count)
                    )
                    st.session_state[key] = int(min(max(1, int(page)), pages_count))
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
            st.caption(detail)
            for warning in item.get("warnings") or []:
                st.caption("Aviso: %s" % warning)
            math_info = item.get("math_inventory")
            if math_info:
                if math_info.get("error"):
                    st.caption("MathML: no se pudo leer el inventario: %s" % math_info["error"])
                else:
                    st.caption(
                        "MathML: %d aprobadas, %d pendientes de %d · %s"
                        % (
                            math_info.get("approved", 0),
                            math_info.get("pending", 0),
                            math_info.get("total", 0),
                            math_info.get("path", ""),
                        )
                    )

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
                        _legal_source_label(effective_source),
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
                    fields = [
                        ("Título", meta_preview.get("title")),
                        ("Subtítulo", meta_preview.get("subtitle")),
                        (
                            "Autoría",
                            ", ".join(meta_preview.get("creators") or [])
                            if isinstance(meta_preview.get("creators"), list)
                            else meta_preview.get("creators"),
                        ),
                        ("Rol", meta_preview.get("role")),
                        ("Editorial", meta_preview.get("publisher")),
                        ("Fecha", meta_preview.get("date")),
                        ("DOI", meta_preview.get("doi")),
                        ("ISBN", meta_preview.get("isbn")),
                        ("Licencia", meta_preview.get("rights")),
                        ("Colección", meta_preview.get("collection")),
                    ]
                    isbns = meta_preview.get("isbns") or []
                    if len(isbns) > 1:
                        fields.append(("ISBN (todos)", " ; ".join(isbns)))
                    preview_rows = [
                        {"Campo": field, "Valor": str(value)}
                        for field, value in fields
                        if value
                    ]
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
        metadata = None
        if len(files) == 1:
            metadata = {
                "title": st.session_state.get("direct_title", "").strip(),
                "subtitle": st.session_state.get("direct_subtitle", "").strip(),
                "creators": [
                    line.strip()
                    for line in st.session_state.get("direct_authors", "").splitlines()
                    if line.strip()
                ],
                "role": st.session_state.get("direct_role", "").strip(),
                "publisher": st.session_state.get("direct_publisher", "").strip(),
                "date": st.session_state.get("direct_date", "").strip(),
                "doi": st.session_state.get("direct_doi", "").strip(),
                "isbn": st.session_state.get("direct_isbn", "").strip(),
                "rights": st.session_state.get("direct_rights", "").strip(),
                "collection": st.session_state.get("direct_collection", "").strip(),
                "description": st.session_state.get("direct_description", "").strip(),
            }
        single_profile = (
            selected_profiles.get(files[0].name) if len(files) == 1 else None
        )
        onix_manual = {}
        for state_key, field in (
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
        ):
            value = str(st.session_state.get(state_key, "")).strip()
            if value:
                onix_manual[field] = value
        for state_key, field in (
            ("direct_onix_reading_without_sight", "reading_without_sight"),
            ("direct_onix_full_alt", "full_alt_text"),
            ("direct_onix_color_not_sole", "color_not_sole"),
            ("direct_onix_high_contrast", "high_contrast"),
            ("direct_onix_print_pages", "print_equivalent_page_numbers"),
            ("direct_onix_no_reader_options_disabled", "no_reading_system_options_disabled"),
            ("direct_onix_ultra_contrast", "ultra_high_contrast"),
            ("direct_onix_dyslexia", "dyslexia_readability"),
        ):
            if st.session_state.get(state_key, False):
                onix_manual[field] = True
        options = PdfToEpubOptions(
            language=language,
            detect_languages=detect_languages,
            language_candidates=tuple(language_candidates),
            tag_words=bool(st.session_state.get("pdf_tag_words", False)),
            word_options=word_options,
            strategy="auto",
            only_with_doi=only_with_doi,
            generate_sections=generate_sections,
            alt_policy=alt_policy,
            css_href=css_href,
            publisher_profile=single_profile,
            math_inventory_path=(
                st.session_state.get("direct_math_inventory_path", "").strip()
                or None
            ),
            use_approved_math=bool(st.session_state.get("direct_use_math", True)),
            require_math_complete=bool(
                st.session_state.get("direct_require_math_complete", False)
            ),
            export_onix=bool(st.session_state.get("direct_export_onix", True)),
            tag_acronyms=bool(st.session_state.get("direct_tag_acronyms", True)),
            acronym_first_occurrence=bool(
                st.session_state.get("direct_acronym_first_occurrence", True)
            ),
            acronym_glossary=bool(
                st.session_state.get("direct_acronym_glossary", True)
            ),
            include_toc_in_spine=bool(
                st.session_state.get("direct_include_toc", True)
            ),
            accessibility_conforms=bool(
                st.session_state.get("direct_conforms", False)
            ),
            visual_essential=bool(
                st.session_state.get("direct_visual_essential", False)
            ),
            onix_manual=onix_manual or None,
            metadata=metadata,
            epubcheck=bool(st.session_state.get("direct_validate", True)),
            epubcheck_jar=(
                st.session_state.get("epubcheck_jar", "").strip() or None
            ),
            save_disk=bool(st.session_state.get("direct_save_disk", False)),
            overwrite=bool(st.session_state.get("direct_overwrite", True)),
            keep_html_dir=bool(st.session_state.get("direct_keep_html", False)),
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
            buffer = io.BytesIO()
            with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zf:
                for row in ok_results:
                    res = row["result"]
                    zf.writestr(res["epub_name"], res["epub"])
            st.download_button(
                "Descargar todos los EPUB (.zip)",
                data=buffer.getvalue(),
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
            _render_epub_result(row["result"], key_prefix="direct_%d" % index)


with st.sidebar:
    strategy = st.selectbox(
        "Estrategia de captura",
        options=["pdf_to_epub", "auto", "toc_doi", "toc_title", "doi_scan", "html_to_epub"],
        format_func=lambda s: {
            "pdf_to_epub": "PDF → EPUB accesible (directo)",
            "auto": "PDF → HTML · Auto (recomendado)",
            "toc_doi": "PDF → HTML · Índice con DOI",
            "toc_title": "PDF → HTML · Índice sin DOI (títulos)",
            "doi_scan": "PDF → HTML · Sin índice (escanear DOI)",
            "html_to_epub": "HTML → EPUB (carpeta)",
        }[s],
        help="El modo directo convierte un PDF en EPUB 3 accesible en un solo paso. "
             "Las opciones siguientes mantienen los flujos PDF → HTML y HTML → EPUB "
             "para depuración o edición previa.",
    )
    if strategy != "html_to_epub":
        only_with_doi = st.checkbox("Solo secciones extraíbles", value=True,
                                    help="Extrae toda sección del índice con DOI, o los capítulos por título "
                                         "('Capítulo N.') cuando no hay DOI por capítulo.")
        generate_sections = st.checkbox(
            "Generar portadillas de sección", value=True,
            help="Añade un HTML por cada portadilla de sección/parte detectada "
                 "(por ejemplo, «Primera Sección / ORÍGENES Y LEGADO»). "
                 "Se incluyen aunque no tengan DOI.",
        )
        alt_policy = st.selectbox(
            "Texto ALT de las imágenes",
            options=["always", "accessible"],
            format_func=lambda value: {
                "always": "Siempre (ALT no vacío)",
                "accessible": "Accesible (ALT vacío si el pie describe)",
            }[value],
            help="«Siempre» genera un ALT breve para todas las imágenes. "
                 "«Accesible» deja alt vacío cuando el figcaption ya describe "
                 "la imagen, según las recomendaciones WCAG.",
        )
        css_href = st.text_input("Archivo CSS (relativo)", value="styles.css",
                                 help="Se enlaza con <link rel=\"stylesheet\">. Déjalo vacío para no enlazar.").strip()
        with st.expander("Idioma de la obra y de sus partes", expanded=False):
            st.session_state.setdefault("pdf_language", "es")
            st.session_state.setdefault(
                "pdf_language_candidates", ["en", "fr", "it"]
            )
            st.session_state.setdefault("pdf_word_mode", "Normal")
            st.session_state.setdefault("pdf_word_ignore", "")
            language = st.text_input(
                "Idioma principal (BCP 47)",
                key="pdf_language",
                help="Idioma base de la obra. Ejemplos: es, en, fr, it.",
            ).strip() or "es"
            detected_lang = st.session_state.get("pdf_detected_language")
            if detected_lang:
                confidence = st.session_state.get("pdf_detected_confidence")
                detail = (
                    " · %.0f %%" % (confidence * 100)
                    if confidence is not None
                    else ""
                )
                st.caption("Idioma detectado: %s%s" % (detected_lang, detail))
            detect_languages = st.checkbox(
                "Detectar y etiquetar idioma de partes",
                value=True,
                help="Añade lang a citas, títulos y fragmentos en otros idiomas; "
                     "en el EPUB se copia a xml:lang. La bibliografía nunca se "
                     "etiqueta.",
            )
            word_config = lui.render_word_controls(
                "pdf",
                candidates_key="pdf_language_candidates",
            )
            language_candidates = word_config["candidates"]
        if strategy == "pdf_to_epub":
            st.session_state.setdefault("direct_tag_acronyms", True)
            st.session_state.setdefault("direct_acronym_first_occurrence", True)
            st.session_state.setdefault("direct_acronym_glossary", True)
            with st.expander("Siglas y glosario", expanded=True):
                tag_acronyms_ui = st.checkbox(
                    "Marcar siglas aprobadas",
                    key="direct_tag_acronyms",
                    help="Solo usa entradas approved de acronyms/global.json y "
                    "acronyms/books/<obra>.json. No inventa desarrollos.",
                )
                st.checkbox(
                    "Solo la primera aparición en el libro",
                    key="direct_acronym_first_occurrence",
                    disabled=not tag_acronyms_ui,
                    help="Si se desactiva, marca todas las apariciones.",
                )
                st.checkbox(
                    "Generar glosario de siglas usadas",
                    key="direct_acronym_glossary",
                    disabled=not tag_acronyms_ui,
                    help="Añade glosario.html al final del libro.",
                )
    else:
        only_with_doi = True
        generate_sections = True
        alt_policy = "always"
        css_href = ""
        language = "es"
        detect_languages = True
        language_candidates = ["en", "fr", "it"]

if strategy == "html_to_epub":
    st.title("Convertir carpeta HTML a EPUB")
    _render_epub_mode()
    st.stop()

if strategy == "pdf_to_epub":
    _render_pdf_to_epub_mode(
        language=language,
        detect_languages=detect_languages,
        language_candidates=language_candidates,
        only_with_doi=only_with_doi,
        generate_sections=generate_sections,
        alt_policy=alt_policy,
        css_href=css_href or "styles.css",
    )
    st.stop()

# A partir de aquí solo se usa el flujo PDF -> HTML. La importación se hace
# aquí para que el modo HTML -> EPUB no cargue PyMuPDF.
from extractor import (  # noqa: E402
    build_order_json,
    build_toc_html,
    detect_strategy,
    inspect_pdf,
    open_pdf,
    pdf_page_count,
)

st.title("PDF a HTML por capítulos")
st.caption("Extrae capítulos de PDFs (editorial Comunicación Científica) y genera HTML limpio: h1, h2, p, strong, em.")

files = st.file_uploader("Sube uno o más PDFs", type=["pdf"], accept_multiple_files=True)

current_names = tuple(f.name for f in files)
if st.session_state.get("pdf_seen_names") != current_names:
    st.session_state["pdf_seen_names"] = current_names
    st.session_state.pop("pdf_detected_language", None)
    st.session_state.pop("pdf_detected_confidence", None)
if st.session_state.get("processed_names") != current_names:
    st.session_state.pop("processed", None)
    st.session_state.pop("processed_names", None)

if files:
    for f in files:
        try:
            n_pages = pdf_page_count(f.getvalue())
            st.caption(f"{f.name} — {n_pages} páginas — {f.size / 1024 / 1024:.1f} MB")
        except Exception:  # noqa: BLE001
            st.caption(f"{f.name}")
    detect_col, _info_col = st.columns([1, 3], vertical_alignment="bottom")
    with detect_col:
        if st.button(
            "Detectar idioma de los PDF",
            key="pdf_detect_language_btn",
            help="Analiza las primeras páginas del primer PDF y rellena el "
                 "idioma principal.",
        ):
            code, confidence = lui.detect_pdf_language(files[0].getvalue())
            if code:
                st.session_state["pdf_language"] = code
                st.session_state["pdf_detected_language"] = code
                st.session_state["pdf_detected_confidence"] = confidence
                st.rerun()
            else:
                st.warning("No se pudo detectar el idioma de los PDF.")

process_clicked = st.button("Procesar", type="primary", disabled=not files)

if process_clicked and files:
    items = tuple((f.name, f.getvalue()) for f in files)
    word_options = lui.mode_options(
        st.session_state.get("pdf_word_mode", "Normal"),
        st.session_state.get("pdf_word_ignore", ""),
    )
    with st.spinner("Procesando..."):
        processed = process_files(
            items, only_with_doi, css_href, strategy,
            language=language,
            detect_languages=detect_languages,
            language_candidates=tuple(language_candidates),
            generate_sections=generate_sections,
            alt_policy=alt_policy,
            tag_words=bool(st.session_state.get("pdf_tag_words", False)),
            word_options=word_options,
        )
    st.session_state["processed"] = processed
    st.session_state["processed_names"] = current_names
    st.session_state["processed_language"] = language
    st.session_state["processed_detect_languages"] = detect_languages
    st.session_state["processed_language_candidates"] = tuple(language_candidates)
    st.session_state["processed_tag_words"] = bool(
        st.session_state.get("pdf_tag_words", False)
    )
    st.session_state["processed_word_options"] = word_options
    st.session_state["preview_idx"] = 0
    st.session_state["df_selected_rows"] = []

processed = st.session_state.get("processed")

if processed is not None:
    all_chapters = []
    all_images = []
    errors = []
    books = []
    for name, chapters, images, error in processed:
        if error is not None:
            errors.append((name, error))
            continue
        books.append({"name": name, "results": chapters})
        for ch in chapters:
            all_chapters.append((name, ch))
        for img_name, img_data in images:
            all_images.append((img_name, img_data))

    for name, error in errors:
        st.error(f"No se pudo procesar {name}")
        st.exception(error)

    if all_chapters:
        chapter_count = len(all_chapters)
        st.success(f"Procesados {chapter_count} documentos HTML.")

        lang_counts = {}
        for _name, _ch in all_chapters:
            for match in re.finditer(
                r'<(?!/?html\b)[^>]*\slang="([^"]+)"', _ch["html"], re.IGNORECASE
            ):
                code = match.group(1).lower()
                lang_counts[code] = lang_counts.get(code, 0) + 1
        if lang_counts:
            summary = ", ".join(
                "%s %d" % (code.upper(), count)
                for code, count in sorted(lang_counts.items())
            )
            st.caption(
                "Idioma de partes detectado: %s. La bibliografía no se etiqueta."
                % summary
            )
        else:
            st.caption(
                "Idioma de partes: no se detectaron fragmentos en otros idiomas. "
                "La bibliografía no se etiqueta."
            )

        word_checked = sum(
            ch.get("word_checked", 0) for _name, ch in all_chapters
        )
        word_tagged = sum(
            ch.get("word_tagged", 0) for _name, ch in all_chapters
        )
        if st.session_state.get("processed_tag_words", False):
            st.caption(
                "Revisión por palabra: %d palabras revisadas, %d etiquetadas. "
                "Las palabras dudosas se pueden excluir en el panel de idioma."
                % (word_checked, word_tagged)
            )

        css_content = None
        if css_href:
            css_path = Path(css_href)
            if css_path.is_file():
                css_content = css_path.read_text(encoding="utf-8")
            else:
                st.warning(f"No se encontró el CSS: {css_href}")

        toc_html = build_toc_html(
            books,
            css_href=css_href,
            language=st.session_state.get("processed_language", "es"),
            detect_languages=st.session_state.get("processed_detect_languages", True),
            language_candidates=tuple(
                st.session_state.get("processed_language_candidates", ("en", "fr", "it"))
            ),
            tag_words=bool(st.session_state.get("processed_tag_words", False)),
            word_options=st.session_state.get("processed_word_options"),
        )
        order_json = build_order_json(books)
        toc_entry = {
            "filename": TOC_FILENAME,
            "title": "Índice",
            "doi": None,
            "start": None,
            "end": None,
            "html": toc_html,
            "headings": [],
        }
        # Se agrega a los resultados y a la vista previa, pero build_toc_html
        # lo excluye para que el índice no se enlace a sí mismo.
        all_chapters.insert(0, ("—", toc_entry))

        st.subheader("Resultados")

        rows = [
            {
                "Archivo": ch["filename"],
                "Obra": "—" if ch["filename"] == TOC_FILENAME else name,
                "Tipo": (
                    "Índice" if ch["filename"] == TOC_FILENAME
                    else "Sección" if ch.get("is_section")
                    else "Lámina" if ch.get("is_image_page")
                    else "Capítulo"
                ),
                "Capítulo": ch["title"],
                "DOI": ch["doi"] or "—",
                "Páginas": (f"{ch['start'] + 1}–{ch['end'] + 1}"
                            if ch.get("start") is not None and ch.get("end") is not None else "—"),
            }
            for name, ch in all_chapters
        ]
        event = st.dataframe(
            rows, width="stretch", hide_index=True,
            on_select="rerun", selection_mode="single-row", key="results_table",
        )
        new_rows = list(event.selection.rows)
        if new_rows != st.session_state.get("df_selected_rows", []):
            if new_rows:
                st.session_state["preview_idx"] = new_rows[0]
            st.session_state["df_selected_rows"] = new_rows

        zip_buffer = io.BytesIO()
        with zipfile.ZipFile(zip_buffer, "w", zipfile.ZIP_DEFLATED) as zf:
            for name, ch in all_chapters:
                zf.writestr(ch["filename"], ch["html"])
            if css_content is not None:
                zf.writestr(css_href, css_content)
            for img_name, img_data in all_images:
                zf.writestr("image/" + img_name, img_data)
            zf.writestr(ORDER_FILENAME, order_json)
        st.download_button(
            "Descargar todos (.zip)",
            data=zip_buffer.getvalue(),
            file_name="capitulos_html.zip",
            mime="application/zip",
        )

        st.divider()
        labels = [
            ch["title"] if ch["filename"] == TOC_FILENAME else f'{name} — {ch["title"]}'
            for name, ch in all_chapters
        ]
        if st.session_state.get("preview_idx", 0) >= len(all_chapters):
            st.session_state["preview_idx"] = 0
        idx = st.selectbox("Vista previa de capítulo o índice", range(len(labels)),
                           key="preview_idx", format_func=lambda i: labels[i])
        _name, chapter = all_chapters[idx]

        col1, col2 = st.columns(2)
        with col1:
            download_label = ("Descargar índice (toc.html)"
                              if chapter["filename"] == TOC_FILENAME
                              else "Descargar este capítulo (.html)")
            st.download_button(
                download_label,
                data=chapter["html"].encode("utf-8"),
                file_name=chapter["filename"],
                mime="text/html",
                key="dl_one",
            )
        with col2:
            show_raw = st.toggle("Ver HTML crudo", value=False)

        if show_raw:
            st.code(chapter["html"], language="html")
        else:
            preview_html = chapter["html"]
            if css_content is not None:
                preview_html = re.sub(r'<link rel="stylesheet"[^>]*>\s*', '', preview_html)
                preview_html = preview_html.replace("</head>", "<style>%s</style>\n</head>" % css_content)
            st.html(preview_html)
    if not all_chapters and not errors:
        st.warning("No se identificaron secciones extraíbles en el PDF.")

    if only_with_doi and not errors and files:
        with st.expander("Diagnóstico: índice del PDF (títulos y DOI)", expanded=not all_chapters):
            for f in files:
                try:
                    entries = inspect_pdf(f.getvalue())
                    _doc = open_pdf(f.getvalue())
                    try:
                        strat = detect_strategy(_doc)
                    finally:
                        _doc.close()
                except Exception:  # noqa: BLE001
                    st.caption(f"{f.name}: no se pudo inspeccionar")
                    continue
                st.caption(f"{f.name} — estrategia: {strat}")
                st.dataframe(
                    [
                        {
                            "Título": e["title"],
                            "DOI": e["doi"] or "—",
                            "Página": e["page"] if e["page"] else "—",
                            "¿DOI?": "sí" if e["has_doi"] else "no",
                        }
                        for e in entries
                    ],
                    width="stretch",
                    hide_index=True,
                )
else:
    st.info("Sube uno o más PDFs y pulsa «Procesar».")
