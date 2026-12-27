"""Validación ARIA/DPUB-ARIA para HTML y XHTML generados.

Cubre las reglas que el proyecto puede comprobar sin navegador:

* roles conocidos y no abstractos;
* roles permitidos en los elementos que usa el proyecto;
* nombre accesible en roles que lo requieren;
* IDREF de ARIA/HTML resolubles;
* `aria-hidden` que no oculte contenido enfocable;
* `tabindex` no positivo;
* `doc-endnotes` con lista y sin `doc-footnote` dentro;
* `doc-pagebreak` con nombre;
* `epub:type` fuera del HTML web.
"""

from __future__ import annotations

import re
from pathlib import Path

from lxml import etree, html as lxml_html

from epub_builder import Issue
from epub_semantics import get_semantic, role_for, validate_semantic

# Roles estándar de WAI-ARIA 1.2 y DPUB-ARIA 1.1 que pueden aparecer en
# contenido de publicación. No es una lista exhaustiva de widgets: el proyecto
# no genera menús, diálogos, pestañas ni grids.
_ARIA_ROLES = {
    "alert", "alertdialog", "application", "article", "banner", "blockquote",
    "button", "caption", "cell", "checkbox", "code", "columnheader",
    "combobox", "complementary", "contentinfo", "definition", "deletion",
    "dialog", "directory", "document", "emphasis", "feed", "figure", "form",
    "generic", "grid", "gridcell", "group", "heading", "img", "insertion",
    "link", "list", "listbox", "listitem", "log", "main", "mark", "marquee",
    "math", "menu", "menubar", "menuitem", "menuitemcheckbox",
    "menuitemradio", "meter", "navigation", "none", "note", "option",
    "paragraph", "presentation", "progressbar", "radio", "radiogroup",
    "region", "row", "rowgroup", "rowheader", "scrollbar", "search",
    "searchbox", "separator", "slider", "spinbutton", "status", "strong",
    "subscript", "superscript", "switch", "tab", "table", "tablist",
    "tabpanel", "term", "textbox", "time", "timer", "toolbar", "tooltip",
    "tree", "treegrid", "treeitem",
}
_DPUB_ROLES = {
    "doc-abstract", "doc-acknowledgments", "doc-afterword", "doc-appendix",
    "doc-backlink", "doc-bibliography", "doc-biblioentry", "doc-biblioref",
    "doc-chapter", "doc-colophon", "doc-conclusion", "doc-cover",
    "doc-credit", "doc-credits", "doc-dedication", "doc-endnote",
    "doc-endnotes", "doc-epigraph", "doc-epilogue", "doc-errata",
    "doc-example", "doc-footnote", "doc-foreword", "doc-glossary",
    "doc-glossref", "doc-index", "doc-introduction", "doc-noteref",
    "doc-notice", "doc-pagebreak", "doc-pagefooter", "doc-pageheader",
    "doc-pagelist", "doc-part", "doc-preface", "doc-prologue",
    "doc-pullquote", "doc-qna", "doc-subtitle", "doc-tip", "doc-toc",
}
_ABSTRACT_ROLES = {
    "command", "composite", "input", "landmark", "range", "roletype",
    "section", "sectionhead", "select", "structure", "widget", "window",
}
_ROLE_REQUIRES_NAME = {"region", "doc-noteref", "doc-backlink", "doc-pagebreak"}
_ROLE_ALLOWED_ON = {
    "doc-noteref": {"a"},
    "doc-backlink": {"a"},
    "doc-pagebreak": {"span", "hr"},
    "doc-toc": {"nav"},
    "doc-pagelist": {"nav"},
    "doc-cover": {"img"},
    "doc-endnotes": {"section", "div", "aside"},
    "doc-footnote": {"aside", "div", "li"},
}
_IDREF_LIST_ATTRS = {
    "aria-labelledby", "aria-describedby", "aria-controls", "aria-owns",
    "aria-flowto", "aria-activedescendant", "aria-details", "aria-errormessage",
    "headers",
}
_IDREF_SINGLE_ATTRS = {"list", "form"}
_FOCUSABLE = {"a", "button", "input", "select", "textarea", "summary", "audio", "video"}
_REDUNDANT = {
    "nav": "navigation", "main": "main", "h1": "heading", "h2": "heading",
    "h3": "heading", "h4": "heading", "h5": "heading", "h6": "heading",
    "ul": "list", "ol": "list", "li": "listitem", "table": "table",
    "a": "link", "img": "img", "blockquote": "blockquote",
}


def _localname(el) -> str:
    if not isinstance(el.tag, str):
        return ""
    try:
        return etree.QName(el).localname.lower()
    except Exception:  # noqa: BLE001
        return el.tag.lower()


def _text(el) -> str:
    return re.sub(r"\s+", " ", "".join(el.itertext())).strip()


def _has_accessible_name(el) -> bool:
    if (el.get("aria-label") or "").strip():
        return True
    if (el.get("aria-labelledby") or "").strip():
        return True
    if (el.get("title") or "").strip():
        return True
    return bool(
        el.xpath(".//*[local-name()='h1' or local-name()='h2' or local-name()='h3'"
                 " or local-name()='h4' or local-name()='h5' or local-name()='h6']")
    )


def _parse(path: Path):
    if path.suffix.lower() in (".xhtml", ".xml"):
        return etree.parse(
            str(path),
            etree.XMLParser(resolve_entities=False, no_network=True),
        ).getroot()
    return lxml_html.fromstring(path.read_text(encoding="utf-8", errors="replace"))


def validate_aria_document(path: Path | str) -> list[Issue]:
    path = Path(path)
    name = path.name
    issues: list[Issue] = []

    def add(level: str, message: str) -> None:
        issues.append(Issue(level, message, name))

    try:
        root = _parse(path)
    except Exception as exc:  # noqa: BLE001
        return [Issue("error", "No se pudo analizar para ARIA: %s" % exc, name)]

    ids = {
        (el.get("id") or "").strip()
        for el in root.xpath("//*[@id]")
        if (el.get("id") or "").strip()
    }

    for el in root.iter():
        if not isinstance(el.tag, str):
            continue
        tag = _localname(el)
        role = (el.get("role") or "").strip()
        tokens = role.split() if role else []

        for token in tokens:
            if token in _ABSTRACT_ROLES:
                add("error", "Rol abstracto no permitido: %s" % token)
            elif token not in _ARIA_ROLES and token not in _DPUB_ROLES:
                add("error", "Rol ARIA desconocido: %s" % token)
            allowed = _ROLE_ALLOWED_ON.get(token)
            if allowed is not None and tag not in allowed:
                add("error", "Rol %s no permitido en <%s>." % (token, tag))
            if token in _ROLE_REQUIRES_NAME and not _has_accessible_name(el):
                add("error", "Rol %s sin nombre accesible." % token)
            if token in ("none", "presentation"):
                if tag in _FOCUSABLE or el.get("tabindex") not in (None, "-1"):
                    add("error", "role=%s en elemento enfocable." % token)
            redundant = _REDUNDANT.get(tag)
            if redundant and token == redundant:
                add("warning", "Rol redundante %s en <%s>." % (token, tag))

        for token in tokens:
            if token == "doc-endnotes":
                if not el.xpath(".//*[local-name()='ol' or local-name()='ul']"):
                    add("error", "doc-endnotes no contiene una lista.")
                if el.xpath(".//*[@role='doc-footnote' or @role='doc-endnote']"):
                    add("error", "doc-footnote/doc-endnote dentro de doc-endnotes.")
            if token == "doc-pagebreak" and not _has_accessible_name(el):
                add("error", "doc-pagebreak sin nombre de página.")
            if token == "doc-bibliography":
                if tag in ("ol", "ul"):
                    add("error", "doc-bibliography no debe aplicarse a la lista misma.")
                if not el.xpath(".//*[local-name()='ol' or local-name()='ul']"):
                    add("error", "doc-bibliography no contiene una lista.")

        for attr in _IDREF_LIST_ATTRS:
            value = (el.get(attr) or "").strip()
            for token in value.split():
                if token not in ids:
                    add("error", "%s apunta a un ID inexistente: %s" % (attr, token))
        for attr in _IDREF_SINGLE_ATTRS:
            # MathML <mo form="prefix|postfix|infix"> no es el atributo HTML
            # form (IDREF); no debe validarse contra los IDs del documento.
            namespace = etree.QName(el).namespace if isinstance(el.tag, str) else ""
            if attr == "form" and namespace == "http://www.w3.org/1998/Math/MathML":
                continue
            value = (el.get(attr) or "").strip()
            if value and value not in ids:
                add("error", "%s apunta a un ID inexistente: %s" % (attr, value))

        describedby = (el.get("aria-describedby") or "").strip()
        details = (el.get("aria-details") or "").strip()
        if describedby and describedby == details:
            add("warning", "aria-describedby y aria-details apuntan al mismo destino.")
        for attr, value in (
            ("aria-describedby", describedby),
            ("aria-details", details),
        ):
            for token in value.split():
                if token not in ids:
                    continue
                target = next(
                    (
                        node for node in root.xpath("//*[@id]")
                        if (node.get("id") or "").strip() == token
                    ),
                    None,
                )
                if target is None:
                    continue
                if target is el:
                    add("warning", "%s se autorreferencia." % attr)
                if attr == "aria-details":
                    classes = (target.get("class") or "").split()
                    if "sr-only" in classes or target.get("hidden") is not None:
                        add(
                            "warning",
                            "aria-details apunta a contenido oculto; "
                            "debe ser un bloque visible.",
                        )
                elif not _text(target):
                    add(
                        "warning",
                        "aria-describedby apunta a un destino vacío: %s" % token,
                    )

        if (el.get("aria-label") or "").strip() == "" and "aria-label" in el.attrib:
            add("error", "aria-label vacío.")
        if el.get("tabindex"):
            try:
                if int(el.get("tabindex")) > 0:
                    add("error", "tabindex positivo no permitido: %s" % el.get("tabindex"))
            except ValueError:
                add("error", "tabindex no numérico: %s" % el.get("tabindex"))

        if (el.get("aria-hidden") or "").lower() == "true":
            focusable = [el] if tag in _FOCUSABLE else el.xpath(
                ".//*[local-name()='a' or local-name()='button' or local-name()='input'"
                " or local-name()='select' or local-name()='textarea' or local-name()='summary']"
            )
            if focusable:
                add("error", "aria-hidden=true oculta contenido enfocable.")

    if path.suffix.lower() in (".html", ".htm"):
        for el in root.iter():
            if not isinstance(el.tag, str):
                continue
            if el.get("epub:type"):
                add("warning", "epub:type en HTML web; usar data-epub-type o roles.")
            value = (el.get("data-epub-type") or "").strip()
            if not value:
                continue
            tag = _localname(el)
            for token in value.split():
                semantic = get_semantic(token)
                if semantic is None:
                    add("error", "data-epub-type desconocido: %s" % token)
                    continue
                for problem in validate_semantic(token, tag, "html"):
                    add("warning", problem)
                expected_role = role_for(token, tag)
                if token == "bibliography" and not el.xpath(
                    ".//*[local-name()='ol' or local-name()='ul']"
                ):
                    # El rol doc-bibliography exige una lista; mientras la
                    # bibliografía sea una secuencia de párrafos se omite.
                    expected_role = None
                current_role = (el.get("role") or "").strip()
                if expected_role and not current_role:
                    add(
                        "warning",
                        "data-epub-type=%s sin role esperado %s" % (token, expected_role),
                    )
                elif expected_role and current_role != expected_role:
                    add(
                        "warning",
                        "role=%s no coincide con data-epub-type=%s (se esperaba %s)"
                        % (current_role, token, expected_role),
                    )

    return issues


def validate_aria_folder(folder: Path | str) -> list[Issue]:
    folder = Path(folder)
    if not folder.is_dir():
        return [Issue("error", "No existe la carpeta para validar ARIA: %s" % folder)]
    files = sorted(folder.rglob("*.xhtml")) or sorted(folder.rglob("*.html"))
    if not files:
        return [Issue("warning", "No hay documentos HTML/XHTML para validar ARIA.", str(folder))]
    issues: list[Issue] = []
    for path in files:
        issues.extend(validate_aria_document(path))
    return issues
