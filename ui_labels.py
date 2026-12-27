"""Etiquetas fijas de la interfaz HTML/EPUB en varios idiomas.

No es una traducción del contenido: solo los rótulos que genera el pipeline
(portada, índice, inicio, página). El idioma base del libro decide la tabla;
si no hay traducción, se usa el español para no cambiar el comportamiento
histórico.
"""

from __future__ import annotations

LABELS: dict[str, dict[str, str]] = {
    "es": {
        "cover": "Portada",
        "cover_alt": "Portada de {0}",
        "toc": "Índice",
        "toc_nav": "Índice de capítulos",
        "start": "Inicio",
        "page": "Página {0}",
        "work": "Obra",
        "glossary": "Glosario",
        "glossary_title": "Siglas y abreviaturas",
        "glossary_source": "Fuente",
        "table": "Tabla",
    },
    "en": {
        "cover": "Cover",
        "cover_alt": "Cover of {0}",
        "toc": "Contents",
        "toc_nav": "Chapter contents",
        "start": "Start",
        "page": "Page {0}",
        "work": "Work",
        "glossary": "Glossary",
        "glossary_title": "Abbreviations",
        "glossary_source": "Source",
        "table": "Table",
    },
    "fr": {
        "cover": "Couverture",
        "cover_alt": "Couverture de {0}",
        "toc": "Table des matières",
        "toc_nav": "Table des chapitres",
        "start": "Début",
        "page": "Page {0}",
        "work": "Ouvrage",
        "glossary": "Glossaire",
        "glossary_title": "Sigles et abréviations",
        "glossary_source": "Source",
        "table": "Tableau",
    },
    "it": {
        "cover": "Copertina",
        "cover_alt": "Copertina di {0}",
        "toc": "Indice",
        "toc_nav": "Indice dei capitoli",
        "start": "Inizio",
        "page": "Pagina {0}",
        "work": "Opera",
        "glossary": "Glossario",
        "glossary_title": "Sigle e abbreviazioni",
        "glossary_source": "Fonte",
        "table": "Tabella",
    },
    "pt": {
        "cover": "Capa",
        "cover_alt": "Capa de {0}",
        "toc": "Sumário",
        "toc_nav": "Sumário de capítulos",
        "start": "Início",
        "page": "Página {0}",
        "work": "Obra",
        "glossary": "Glossário",
        "glossary_title": "Siglas e abreviaturas",
        "glossary_source": "Fonte",
        "table": "Tabela",
    },
    "de": {
        "cover": "Titelbild",
        "cover_alt": "Titelbild von {0}",
        "toc": "Inhalt",
        "toc_nav": "Kapitelübersicht",
        "start": "Anfang",
        "page": "Seite {0}",
        "work": "Werk",
        "glossary": "Glossar",
        "glossary_title": "Abkürzungen",
        "glossary_source": "Quelle",
        "table": "Tabelle",
    },
    "ca": {
        "cover": "Portada",
        "cover_alt": "Portada de {0}",
        "toc": "Índex",
        "toc_nav": "Índex de capítols",
        "start": "Inici",
        "page": "Pàgina {0}",
        "work": "Obra",
        "glossary": "Glossari",
        "glossary_title": "Sigles i abreviatures",
        "glossary_source": "Font",
        "table": "Taula",
    },
}

FALLBACK = "es"


def language_key(language: str | None) -> str:
    """Devuelve la base BCP 47: ``en-GB`` → ``en``."""
    base = (language or FALLBACK).replace("_", "-").split("-", 1)[0].strip().lower()
    return base or FALLBACK


def ui_label(language: str | None, key: str, *args) -> str:
    """Etiqueta de interfaz en el idioma del libro, con fallback a español."""
    base = language_key(language)
    table = LABELS.get(base, LABELS[FALLBACK])
    value = table.get(key) or LABELS[FALLBACK].get(key) or key
    if args:
        return value.format(*args)
    return value
