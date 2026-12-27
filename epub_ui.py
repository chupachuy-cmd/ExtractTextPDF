"""Componentes Streamlit para resultados y modo HTML -> EPUB."""

from __future__ import annotations

import atexit
import json
import shutil
from pathlib import Path

import streamlit as st

import epub_service
import language_ui as lui
from accessibility_report import report_to_markdown
from epub_builder import analyze_folder
from epub_validate import find_epubcheck_jar
from safe_zip import cleanup_temp_root, extract_zip_bytes


def issue_rows(issues) -> list[dict]:
    return [
        {
            "Nivel": i.level,
            "Mensaje": i.message,
            "Archivo": i.file or "—",
        }
        for i in issues
    ]


def render_epub_result(result: dict, key_prefix: str = "epub") -> None:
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
            st.dataframe(issue_rows(all_issues), width="stretch", hide_index=True)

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


def render_epub_mode() -> None:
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
        render_epub_result(result)
