import io
import re
import zipfile
from pathlib import Path

import streamlit as st

import language_ui as lui
from pdf_service import process_files
from rules import ORDER_FILENAME, TOC_FILENAME

st.set_page_config(page_title="PDF a HTML · HTML a EPUB", layout="wide")
st.markdown(
    "<style>[data-testid='stSidebar']{min-width:380px;max-width:380px;}</style>",
    unsafe_allow_html=True,
)

with st.sidebar:
    strategy = st.selectbox(
        "Estrategia de captura",
        options=["pdf_to_epub", "auto", "toc_doi", "toc_title", "doi_scan", "html_to_epub", "audit_epub", "batch_epub"],
        format_func=lambda s: {
            "pdf_to_epub": "PDF → EPUB accesible (directo)",
            "auto": "PDF → HTML · Auto (recomendado)",
            "toc_doi": "PDF → HTML · Índice con DOI",
            "toc_title": "PDF → HTML · Índice sin DOI (títulos)",
            "doi_scan": "PDF → HTML · Sin índice (escanear DOI)",
            "html_to_epub": "HTML → EPUB (carpeta)",
            "audit_epub": "Auditar EPUB existente",
            "batch_epub": "Lote de EPUB (auditar/corregir/convertir)",
        }[s],
        help="El modo directo convierte un PDF en EPUB 3 accesible en un solo paso. "
             "Las opciones siguientes mantienen los flujos PDF → HTML y HTML → EPUB "
             "para depuración o edición previa.",
    )
    if strategy not in ("html_to_epub", "audit_epub", "batch_epub"):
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

if strategy == "audit_epub":
    from audit_ui import render_audit_mode

    render_audit_mode()
    st.stop()

if strategy == "batch_epub":
    from batch_ui import render_batch_mode

    render_batch_mode()
    st.stop()

if strategy == "html_to_epub":
    st.title("Convertir carpeta HTML a EPUB")
    from epub_ui import render_epub_mode

    render_epub_mode()
    st.stop()

if strategy == "pdf_to_epub":
    from pdf_epub_ui import render_pdf_to_epub_mode

    render_pdf_to_epub_mode(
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
