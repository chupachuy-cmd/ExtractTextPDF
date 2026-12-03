import atexit
import io
import re
import shutil
import zipfile
from pathlib import Path

import streamlit as st

import epub_service
import language_ui as lui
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


def _render_epub_result(result: dict) -> None:
    st.subheader("Resultado")
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Documentos", result["documents"])
    c2.metric("Imágenes", result["images"])
    c3.metric("Peso EPUB", "%.1f MB" % (len(result["epub"]) / 1024 / 1024))
    c4.metric(
        "Errores",
        sum(
            1
            for i in (list(result["issues"]) + list(result["validation"]))
            if i.level == "error"
        ),
    )

    d1, d2 = st.columns(2)
    with d1:
        st.download_button(
            "Descargar %s" % result["epub_name"],
            data=result["epub"],
            file_name=result["epub_name"],
            mime="application/epub+zip",
            key="epub_download",
            type="primary",
        )
    with d2:
        st.download_button(
            "Descargar carpeta EPUB (.zip)",
            data=result["folder_zip"],
            file_name=result["folder_zip_name"],
            mime="application/zip",
            key="epub_folder_download",
        )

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
                help="Añade lang/xml:lang a bloques, citas y títulos en otros "
                     "idiomas. La bibliografía nunca se etiqueta.",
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

            book.documents.insert(0, DocInfo(href="cover.xhtml", kind="cover", title="Portada", order=0))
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


with st.sidebar:
    strategy = st.selectbox(
        "Estrategia de captura",
        options=["auto", "toc_doi", "toc_title", "doi_scan", "html_to_epub"],
        format_func=lambda s: {
            "auto": "Auto (recomendado)",
            "toc_doi": "Índice con DOI",
            "toc_title": "Índice sin DOI (títulos)",
            "doi_scan": "Sin índice (escanear DOI)",
            "html_to_epub": "Convertir carpeta html a carpeta EPUB",
        }[s],
        help="Auto detecta la estrategia según el índice y los DOI del PDF. "
             "La última opción cambia al conversor de carpeta HTML a EPUB.",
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
                help="Añade lang a citas, títulos y fragmentos en otros idiomas. "
                     "La bibliografía nunca se etiqueta.",
            )
            word_config = lui.render_word_controls(
                "pdf",
                candidates_key="pdf_language_candidates",
            )
            language_candidates = word_config["candidates"]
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
