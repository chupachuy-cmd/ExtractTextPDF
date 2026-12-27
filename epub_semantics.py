"""Vocabulario de semántica estructural EPUB 3 usado por el proyecto.

La fuente de verdad es EPUB Structural Semantics Vocabulary 1.1
(https://www.w3.org/TR/epub-ssv-11/), limitada a los términos que el proyecto
genera o prevé generar.

Reglas de uso:

* en HTML se usa ``data-epub-type``; ``epub:type`` no es válido en HTML web;
* en XHTML/EPUB se usa ``epub:type``;
* los roles DPUB-ARIA solo se aplican cuando el elemento los admite;
* no se inventan roles para términos sin equivalente DPUB-ARIA.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class SemanticTerm:
    """Definición de un término de la SSV y su proyección HTML/XHTML."""

    term: str
    html_elements: frozenset[str]
    xhtml_elements: frozenset[str]
    role: str | None = None
    role_elements: frozenset[str] = frozenset()
    requires_name: bool = False
    note: str = ""
    deprecated: bool = False
    replacement: str = ""


def _s(*elements: str) -> frozenset[str]:
    return frozenset(elements)


# Términos ordenados por bloques de la SSV 1.1.
SEMANTICS: dict[str, SemanticTerm] = {
    # Particiones del documento
    "frontmatter": SemanticTerm(
        "frontmatter", _s("section", "body", "a"), _s("section", "body", "a"),
    ),
    "bodymatter": SemanticTerm(
        "bodymatter", _s("section", "body", "a"), _s("section", "body", "a"),
    ),
    "backmatter": SemanticTerm(
        "backmatter", _s("section", "body", "a"), _s("section", "body", "a"),
    ),
    "cover": SemanticTerm(
        "cover", _s("section", "body", "figure", "a"),
        _s("section", "body", "figure", "a"),
        role="doc-cover", role_elements=_s("img"),
        note="doc-cover solo se aplica a la imagen de portada.",
    ),
    # Divisiones
    "chapter": SemanticTerm(
        "chapter", _s("section", "article", "body"), _s("section", "article", "body"),
        role="doc-chapter", role_elements=_s("section", "article", "div"),
    ),
    "part": SemanticTerm(
        "part", _s("section", "body"), _s("section", "body"),
        role="doc-part", role_elements=_s("section", "article", "div"),
    ),
    "division": SemanticTerm("division", _s("section", "body"), _s("section", "body")),
    "volume": SemanticTerm("volume", _s("section", "body"), _s("section", "body")),
    # Secciones y componentes
    "abstract": SemanticTerm(
        "abstract", _s("section", "div"), _s("section", "div"),
        role="doc-abstract", role_elements=_s("section", "div"),
    ),
    "afterword": SemanticTerm(
        "afterword", _s("section", "div"), _s("section", "div"),
        role="doc-afterword", role_elements=_s("section", "div"),
    ),
    "conclusion": SemanticTerm(
        "conclusion", _s("section", "div"), _s("section", "div"),
        role="doc-conclusion", role_elements=_s("section", "div"),
    ),
    "epigraph": SemanticTerm(
        "epigraph", _s("section", "div"), _s("section", "div"),
        role="doc-epigraph", role_elements=_s("section", "div"),
    ),
    "epilogue": SemanticTerm(
        "epilogue", _s("section", "div"), _s("section", "div"),
        role="doc-epilogue", role_elements=_s("section", "div"),
    ),
    "foreword": SemanticTerm(
        "foreword", _s("section", "div"), _s("section", "div"),
        role="doc-foreword", role_elements=_s("section", "div"),
    ),
    "introduction": SemanticTerm(
        "introduction", _s("section", "div"), _s("section", "div"),
        role="doc-introduction", role_elements=_s("section", "div"),
    ),
    "preamble": SemanticTerm("preamble", _s("section", "div"), _s("section", "div")),
    "preface": SemanticTerm(
        "preface", _s("section", "div"), _s("section", "div"),
        role="doc-preface", role_elements=_s("section", "div"),
    ),
    "prologue": SemanticTerm(
        "prologue", _s("section", "div"), _s("section", "div"),
        role="doc-prologue", role_elements=_s("section", "div"),
    ),
    # Navegación
    "landmarks": SemanticTerm(
        "landmarks", _s("nav", "section", "a"), _s("nav", "section", "a"),
    ),
    "loa": SemanticTerm("loa", _s("nav", "section", "a"), _s("nav", "section", "a")),
    "loi": SemanticTerm("loi", _s("nav", "section", "a"), _s("nav", "section", "a")),
    "lot": SemanticTerm("lot", _s("nav", "section", "a"), _s("nav", "section", "a")),
    "lov": SemanticTerm("lov", _s("nav", "section", "a"), _s("nav", "section", "a")),
    "toc": SemanticTerm(
        "toc", _s("nav", "section", "a"), _s("nav", "section", "a"),
        role="doc-toc", role_elements=_s("nav"), requires_name=True,
    ),
    # Secciones de referencia
    "appendix": SemanticTerm(
        "appendix", _s("section"), _s("section"),
        role="doc-appendix", role_elements=_s("section", "div"),
    ),
    "colophon": SemanticTerm(
        "colophon", _s("section", "div"), _s("section", "div"),
        role="doc-colophon", role_elements=_s("section", "div"),
    ),
    "credits": SemanticTerm(
        "credits", _s("section", "div"), _s("section", "div"),
        role="doc-credits", role_elements=_s("section", "div"),
    ),
    "bibliography": SemanticTerm(
        "bibliography", _s("section", "div"), _s("section", "div"),
        role="doc-bibliography", role_elements=_s("section", "div"),
    ),
    "biblioentry": SemanticTerm(
        "biblioentry", _s("li", "div"), _s("li", "div"),
        note="doc-biblioentry está obsoleto en DPUB-ARIA 1.1; no se emite.",
    ),
    "biblioref": SemanticTerm(
        "biblioref", _s("a"), _s("a"),
        role="doc-biblioref", role_elements=_s("a"), requires_name=True,
    ),
    "glossary": SemanticTerm(
        "glossary", _s("section", "dl"), _s("section", "dl"),
        role="doc-glossary", role_elements=_s("section", "dl", "div"),
    ),
    "glossdef": SemanticTerm("glossdef", _s("dd"), _s("dd")),
    "glossterm": SemanticTerm("glossterm", _s("dt"), _s("dt")),
    "glossref": SemanticTerm(
        "glossref", _s("a"), _s("a"),
        role="doc-glossref", role_elements=_s("a"), requires_name=True,
    ),
    "index": SemanticTerm(
        "index", _s("section", "body"), _s("section", "body"),
        role="doc-index", role_elements=_s("section", "div"),
    ),
    # Preliminares
    "acknowledgments": SemanticTerm(
        "acknowledgments", _s("section", "div"), _s("section", "div"),
        role="doc-acknowledgments", role_elements=_s("section", "div"),
    ),
    "contributors": SemanticTerm("contributors", _s("section", "div"), _s("section", "div")),
    "copyright-page": SemanticTerm("copyright-page", _s("section", "div"), _s("section", "div")),
    "dedication": SemanticTerm(
        "dedication", _s("section", "div"), _s("section", "div"),
        role="doc-dedication", role_elements=_s("section", "div"),
    ),
    "errata": SemanticTerm(
        "errata", _s("section", "aside", "div"), _s("section", "aside", "div"),
        role="doc-errata", role_elements=_s("section", "aside", "div"),
    ),
    "halftitlepage": SemanticTerm("halftitlepage", _s("section", "div"), _s("section", "div")),
    "imprimatur": SemanticTerm("imprimatur", _s("section", "div"), _s("section", "div")),
    "imprint": SemanticTerm("imprint", _s("section", "div"), _s("section", "div")),
    "other-credits": SemanticTerm("other-credits", _s("section", "div"), _s("section", "div")),
    "revision-history": SemanticTerm("revision-history", _s("section", "div"), _s("section", "div")),
    "titlepage": SemanticTerm("titlepage", _s("section", "div"), _s("section", "div")),
    # Contenido complementario
    "notice": SemanticTerm(
        "notice", _s("section", "aside", "div"), _s("section", "aside", "div"),
        role="doc-notice", role_elements=_s("section", "aside", "div"),
    ),
    "pullquote": SemanticTerm(
        "pullquote", _s("aside", "blockquote", "div", "p"), _s("aside", "blockquote", "div", "p"),
        role="doc-pullquote", role_elements=_s("aside", "blockquote", "div", "p"),
    ),
    "tip": SemanticTerm(
        "tip", _s("aside", "div", "p"), _s("aside", "div", "p"),
        role="doc-tip", role_elements=_s("aside", "div", "p"),
    ),
    # Títulos
    "subtitle": SemanticTerm(
        "subtitle", _s("p", "div", "span", "h1", "h2", "h3", "h4", "h5", "h6"),
        _s("p", "div", "span", "h1", "h2", "h3", "h4", "h5", "h6"),
        role="doc-subtitle",
        role_elements=_s("p", "div", "span", "h1", "h2", "h3", "h4", "h5", "h6"),
    ),
    # Contenido educativo
    "assessment": SemanticTerm("assessment", _s("section"), _s("section")),
    "learning-objective": SemanticTerm("learning-objective", _s("div", "p", "span"), _s("div", "p", "span")),
    "learning-resource": SemanticTerm("learning-resource", _s("div", "p", "span"), _s("div", "p", "span")),
    "qna": SemanticTerm(
        "qna", _s("section", "ol", "ul"), _s("section", "ol", "ul"),
        role="doc-qna", role_elements=_s("section", "ol", "ul"),
    ),
    # Términos reservados a superposiciones multimedia: no permitidos en HTML/XHTML.
    "list": SemanticTerm(
        "list", frozenset(), frozenset(),
        note="Uso exclusivo en superposiciones multimedia; no permitido en HTML/XHTML.",
    ),
    "list-item": SemanticTerm(
        "list-item", frozenset(), frozenset(),
        note="Uso exclusivo en superposiciones multimedia; no permitido en HTML/XHTML.",
    ),
    "example": SemanticTerm(
        "example", _s("section", "div", "aside", "p"), _s("section", "div", "aside", "p"),
        role="doc-example", role_elements=_s("section", "div", "aside", "p"),
    ),
    # Notas
    "endnotes": SemanticTerm(
        "endnotes", _s("section", "div", "aside"), _s("section", "div", "aside"),
        role="doc-endnotes", role_elements=_s("section", "div", "aside"),
    ),
    "endnote": SemanticTerm(
        "endnote", _s("li", "div", "p"), _s("li", "div"),
        note="No aplicar doc-endnote dentro de doc-endnotes.",
        deprecated=True,
        replacement="endnotes",
    ),
    "rearnotes": SemanticTerm(
        "rearnotes", _s("section", "div"), _s("section", "div"),
        deprecated=True,
        replacement="endnotes",
    ),
    "footnote": SemanticTerm(
        "footnote", _s("aside", "div", "p", "li"), _s("aside", "div", "li"),
        role="doc-footnote", role_elements=_s("aside", "div", "li"),
    ),
    "noteref": SemanticTerm(
        "noteref", _s("a"), _s("a"),
        role="doc-noteref", role_elements=_s("a"), requires_name=True,
    ),
    "backlink": SemanticTerm(
        "backlink", _s("a"), _s("a"),
        role="doc-backlink", role_elements=_s("a"), requires_name=True,
    ),
    # Paginación
    "pagebreak": SemanticTerm(
        "pagebreak", _s("span", "div"), _s("span", "div"),
        role="doc-pagebreak", role_elements=_s("span", "hr"), requires_name=True,
    ),
    "page-list": SemanticTerm(
        "page-list", _s("nav"), _s("nav"),
        role="doc-pagelist", role_elements=_s("nav"), requires_name=True,
    ),
}


def get_semantic(term: str) -> SemanticTerm | None:
    return SEMANTICS.get(term)


def allowed_terms() -> frozenset[str]:
    return frozenset(SEMANTICS)


def elements_for(term: str, mode: str = "html") -> frozenset[str]:
    semantic = get_semantic(term)
    if semantic is None:
        return frozenset()
    return semantic.html_elements if mode == "html" else semantic.xhtml_elements


def role_for(term: str, element: str | None = None) -> str | None:
    semantic = get_semantic(term)
    if semantic is None or semantic.role is None:
        return None
    if element is not None and element not in semantic.role_elements:
        return None
    return semantic.role


def requires_name(term: str) -> bool:
    semantic = get_semantic(term)
    return bool(semantic and semantic.requires_name)


def is_deprecated(term: str) -> bool:
    semantic = get_semantic(term)
    return bool(semantic and semantic.deprecated)


def replacement_for(term: str) -> str:
    semantic = get_semantic(term)
    return semantic.replacement if semantic and semantic.deprecated else ""


def deprecated_terms() -> frozenset[str]:
    return frozenset(term for term, semantic in SEMANTICS.items() if semantic.deprecated)


def validate_semantic(term: str, element: str, mode: str = "html") -> list[str]:
    """Devuelve los problemas de aplicar `term` a `element` en `mode`."""
    semantic = get_semantic(term)
    if semantic is None:
        return ["Término EPUB desconocido: %s" % term]
    if mode not in ("html", "xhtml"):
        raise ValueError("modo inválido: %s" % mode)
    problems: list[str] = []
    if semantic.deprecated:
        replacement = semantic.replacement or "el término vigente"
        problems.append(
            "El término %s está deprecado en EPUB SSV 1.1; usar %s."
            % (term, replacement)
        )
    allowed = semantic.html_elements if mode == "html" else semantic.xhtml_elements
    if element not in allowed:
        problems.append(
            "El término %s no está previsto para <%s> en %s"
            % (term, element, mode)
        )
    return problems


def semantic_attrs(term: str, element: str, mode: str = "html") -> dict[str, str]:
    """Atributos recomendados para aplicar un término.

    En HTML devuelve ``data-epub-type`` y, si procede, ``role``.
    En XHTML devuelve ``epub:type`` y, si procede, ``role``.
    No devuelve ``aria-label``: el nombre accesible depende del contenido.
    """
    problems = validate_semantic(term, element, mode)
    if problems:
        raise ValueError("; ".join(problems))
    key = "data-epub-type" if mode == "html" else "epub:type"
    attrs = {key: term}
    role = role_for(term, element)
    if role:
        attrs["role"] = role
    return attrs
