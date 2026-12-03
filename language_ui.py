"""Utilidades de panel para el etiquetado de idioma.

Reúne lo que comparten los dos flujos (PDF → HTML y HTML → EPUB): detección
del idioma de la obra, estado de los diccionarios instalados, opciones de la
pasada léxica y previsualización de las etiquetas propuestas.
"""

from __future__ import annotations

import re
from collections import Counter
from pathlib import Path

import streamlit as st
from lxml import html as lxml_html

import dictionary_manager as dm
from language_tagger import TagOptions, detect_language, tag_folder_html, tag_html

DETECTION_LANGUAGES = ("en", "fr", "it", "pt", "de", "ca", "la")
CANDIDATE_OPTIONS = ["en", "fr", "it", "pt", "de", "la", "ca", "eu"]
MODE_LABELS = ["Conservador", "Normal", "Amplio"]
MODE_DESCRIPTIONS = {
    "Conservador": "Solo palabras muy claras y frecuentes; menos etiquetas.",
    "Normal": "Equilibrio entre cobertura y precisión.",
    "Amplio": "Acepta más préstamos y también etiqueta palabras en tablas o "
              "nombres científicos en cursiva.",
}

_MODE_OPTIONS = {
    "Conservador": {
        "word_min_freq": 3.2,
        "word_freq_margin": 1.25,
        "word_capitalized_freq_margin": 1.7,
    },
    "Normal": {},
    "Amplio": {
        "word_min_freq": 2.6,
        "word_freq_margin": 0.7,
        "word_capitalized_freq_margin": 1.0,
        "word_skip_tables": False,
        "word_skip_italic_names": False,
    },
}

_IGNORE_RE = re.compile(r"[\s,;]+")


def parse_ignore_words(text: str) -> frozenset[str]:
    """Convierte «paper, marketing\\nsoftware» en un conjunto normalizado."""
    return frozenset(
        word.strip().lower()
        for word in _IGNORE_RE.split(text or "")
        if word.strip()
    )


def mode_options(mode: str, ignore_text: str = "") -> dict:
    """Opciones de ``TagOptions`` para un modo del panel."""
    key = (mode or "Normal").strip().capitalize()
    options = dict(_MODE_OPTIONS.get(key, {}))
    options["word_ignore"] = parse_ignore_words(ignore_text)
    return options


def build_tag_options(
    base_lang: str,
    candidates: tuple[str, ...] | list[str],
    *,
    tag_words: bool,
    tag_phrases: bool = True,
    mode: str = "Normal",
    ignore_text: str = "",
) -> TagOptions:
    return TagOptions(
        candidates=tuple(candidates),
        tag_phrases=bool(tag_phrases),
        tag_words=bool(tag_words),
        **mode_options(mode, ignore_text),
    )


# --------------------------------------------------------------------------- #
# Detección del idioma general
# --------------------------------------------------------------------------- #


def _html_files(folder: Path) -> list[Path]:
    return sorted(
        p for p in (*folder.glob("*.html"), *folder.glob("*.htm")) if p.is_file()
    )


def _html_lang_of(path: Path) -> str:
    try:
        root = lxml_html.document_fromstring(
            path.read_text(encoding="utf-8", errors="replace")
        )
    except Exception:  # noqa: BLE001
        return ""
    return (
        root.get("lang")
        or root.get("{http://www.w3.org/XML/1998/namespace}lang")
        or ""
    ).strip()


def _visible_sample(path: Path, limit: int = 6000) -> str:
    try:
        root = lxml_html.document_fromstring(
            path.read_text(encoding="utf-8", errors="replace")
        )
    except Exception:  # noqa: BLE001
        return ""
    bodies = root.xpath("//body")
    node = bodies[0] if bodies else root
    for bad in list(node.xpath(".//script|.//style|.//math|.//code|.//pre")):
        bad.drop_tree()
    return re.sub(r"\s+", " ", node.text_content()).strip()[:limit]


def detect_folder_language(
    folder: Path | str,
    *,
    candidates: tuple[str, ...] = DETECTION_LANGUAGES,
) -> tuple[str, float | None, str]:
    """Devuelve ``(idioma, confianza, origen)`` para una carpeta HTML.

    Prioridad: mayoría de ``<html lang>``; si no hay, Lingua sobre una muestra
    de texto; si tampoco, ``es``.
    """
    folder = Path(folder)
    files = _html_files(folder)
    langs: Counter[str] = Counter()
    for path in files:
        language = _html_lang_of(path)
        if language:
            langs[language] += 1
    if langs:
        language, count = langs.most_common(1)[0]
        return language, count / max(1, len(files)), "html"
    samples = []
    for path in files[:3]:
        sample = _visible_sample(path)
        if sample:
            samples.append(sample)
    text = " ".join(samples)[:12000]
    guess = detect_language(
        text,
        "es",
        candidates,
        min_chars=80,
        min_words=12,
    )
    if guess is not None:
        return guess.lang, guess.confidence, "lingua"
    return "es", None, "predeterminado"


def detect_pdf_language(data: bytes) -> tuple[str, float | None]:
    """Detecta el idioma de las primeras páginas de un PDF cargado en memoria."""
    try:
        import pymupdf as fitz
    except Exception:  # noqa: BLE001
        try:
            import fitz
        except Exception:  # noqa: BLE001
            return "", None
    try:
        with fitz.open(stream=data, filetype="pdf") as doc:
            pages = min(3, doc.page_count)
            text = "\n".join(doc[index].get_text() for index in range(pages))
    except Exception:  # noqa: BLE001
        return "", None
    guess = detect_language(
        text,
        "es",
        DETECTION_LANGUAGES,
        min_chars=80,
        min_words=12,
    )
    if guess is None:
        return "", None
    return guess.lang, guess.confidence


# --------------------------------------------------------------------------- #
# Diccionarios y controles
# --------------------------------------------------------------------------- #


def dictionary_rows() -> list[dict]:
    return [
        {
            "Idioma": row["code"],
            "Locale": row["locale"],
            "Nombre": row["name"],
            "Versión": row["version"],
            "Palabras": row["words"],
        }
        for row in dm.status()
    ]


def render_dictionary_status() -> None:
    rows = dictionary_rows()
    if not rows:
        st.warning(
            "No hay diccionarios instalados. Ejecuta "
            "`python scripts/install_dictionaries.py --lang es,en`."
        )
    else:
        st.dataframe(rows, hide_index=True, width="stretch")
    if not dm.spylls_available():
        st.error(
            "Falta `spylls`: la pasada por palabra no puede cargar los "
            "diccionarios. Ejecuta `python -m pip install -r requirements.txt`."
        )


def render_word_controls(
    prefix: str,
    *,
    candidates_key: str,
    default_mode: str = "Normal",
) -> dict:
    """Controles de etiquetado léxico compartidos por los dos flujos.

    Devuelve ``{"enabled", "candidates", "mode", "ignore", "options"}``.
    """
    st.checkbox(
        "Etiquetar palabras sueltas en otro idioma",
        key="%s_tag_words" % prefix,
        help="Además de bloques y citas, revisa palabras aisladas con los "
             "diccionarios Hunspell y la frecuencia de uso. Requiere "
             "revisar la previsualización.",
    )
    enabled = bool(st.session_state.get("%s_tag_words" % prefix, False))
    st.multiselect(
        "Idiomas a detectar",
        options=CANDIDATE_OPTIONS,
        key=candidates_key,
        help="Además del idioma principal de la obra.",
    )
    candidates = tuple(
        st.session_state.get(candidates_key, ("en", "fr", "it"))
    )
    mode = st.session_state.get("%s_word_mode" % prefix, default_mode)
    ignore_text = ""
    if enabled:
        st.selectbox(
            "Modo de etiquetado por palabra",
            options=MODE_LABELS,
            key="%s_word_mode" % prefix,
            help=MODE_DESCRIPTIONS.get(mode, ""),
        )
        mode = st.session_state.get("%s_word_mode" % prefix, default_mode)
        ignore_text = st.text_area(
            "Palabras que nunca se etiquetan",
            key="%s_word_ignore" % prefix,
            height=70,
            placeholder="paper, marketing, software",
            help="Separa por comas, espacios o saltos de línea. Se aplica a "
                 "todas las apariciones en esta obra.",
        )
        render_dictionary_status()
    return {
        "enabled": enabled,
        "candidates": candidates,
        "mode": mode,
        "ignore": ignore_text,
        "options": mode_options(mode, ignore_text),
    }


# --------------------------------------------------------------------------- #
# Previsualización y aplicación
# --------------------------------------------------------------------------- #


def preview_word_tags(
    folder: Path | str,
    base_lang: str,
    options: TagOptions,
    *,
    limit: int = 200,
) -> dict:
    """Recorre la carpeta sin escribir y resume las etiquetas léxicas."""
    folder = Path(folder)
    files = _html_files(folder)
    if not files:
        return {
            "available": False,
            "message": "No hay archivos .html en la carpeta.",
            "rows": [],
            "checked": 0,
            "tagged": 0,
            "files": 0,
        }
    lexicon = dm.Lexicon(
        base_lang, options.candidates, options.word_dest
    )
    if not lexicon.available:
        return {
            "available": False,
            "message": "No hay diccionarios utilizables para el idioma base "
                       "o para los idiomas candidatos.",
            "rows": [],
            "checked": 0,
            "tagged": 0,
            "files": len(files),
        }

    rows: dict[tuple[str, str], dict] = {}
    checked = tagged = 0
    for path in files:
        original = path.read_text(encoding="utf-8", errors="replace")
        _tagged_html, report = tag_html(
            original, base_lang, options=options, lexicon=lexicon
        )
        checked += report.words_checked
        tagged += report.words_tagged
        for tag in report.tags:
            if tag.kind not in ("word", "words"):
                continue
            key = (tag.lang, tag.text)
            row = rows.setdefault(
                key,
                {
                    "Texto": tag.text,
                    "Idioma": tag.lang.upper(),
                    "Veces": 0,
                    "Archivos": set(),
                },
            )
            row["Veces"] += 1
            row["Archivos"].add(path.name)

    table = []
    for row in sorted(
        rows.values(), key=lambda item: (-item["Veces"], item["Texto"].lower())
    )[:limit]:
        table.append(
            {
                "Texto": row["Texto"],
                "Idioma": row["Idioma"],
                "Veces": row["Veces"],
                "Archivos": ", ".join(sorted(row["Archivos"])[:2]),
            }
        )
    return {
        "available": True,
        "message": "",
        "rows": table,
        "checked": checked,
        "tagged": tagged,
        "files": len(files),
    }


def apply_word_tags(
    folder: Path | str,
    base_lang: str,
    options: TagOptions,
) -> tuple[int, int]:
    """Aplica frases + palabras y devuelve ``(archivos, etiquetas)``."""
    return tag_folder_html(folder, base_lang, options=options)
