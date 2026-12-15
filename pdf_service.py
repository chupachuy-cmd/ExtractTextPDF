"""Orquestación de la conversión PDF → HTML, separada de Streamlit."""

from __future__ import annotations


def process_files(
    items,
    only_with_doi,
    css_href,
    strategy,
    language="es",
    detect_languages=True,
    language_candidates=("en", "fr", "it"),
    generate_sections=True,
    alt_policy="always",
    tag_words=False,
    word_options=None,
    tag_acronyms=True,
):
    """Procesa ``[(nombre, bytes), ...]`` y devuelve resultados por archivo.

    La importación de ``extractor`` es perezosa para que el modo HTML → EPUB
    no cargue PyMuPDF ni sus fuentes.
    """
    # Importación perezosa: el modo HTML -> EPUB no debe cargar PyMuPDF.
    from extractor import process_pdf

    out = []
    for name, data in items:
        try:
            chapters, images = process_pdf(
                data,
                name,
                only_with_doi=only_with_doi,
                css_href=css_href,
                strategy=strategy,
                language=language,
                detect_languages=detect_languages,
                language_candidates=language_candidates,
                generate_sections=generate_sections,
                alt_policy=alt_policy,
                tag_words=tag_words,
                word_options=word_options,
                tag_acronyms=tag_acronyms,
            )
        except Exception as exc:  # noqa: BLE001
            out.append((name, None, None, exc))
        else:
            out.append((name, chapters, images, None))
    return out
