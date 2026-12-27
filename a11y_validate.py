"""Validaciones de accesibilidad WCAG 2.2 AA para HTML/XHTML generados.

No sustituye a una auditoría manual ni a axe-core: comprueba las relaciones
estructurales que el conversor puede garantizar (idioma, título, landmarks,
encabezados, tablas, imágenes y nombres accesibles de enlaces).

Las comprobaciones visuales (contraste, reflow, tamaño de objetivo, foco) se
hacen en el navegador; ver `PLAN_ACCESIBILIDAD_HTML.md`.
"""

from __future__ import annotations

import re
from pathlib import Path

from lxml import etree, html as lxml_html

from acronyms import abbr_validation_issues
from epub_builder import Issue, XHTML_NS

NS = {"x": XHTML_NS}
XML_LANG = "{http://www.w3.org/XML/1998/namespace}lang"
_AMBIGUOUS_LINK_RE = re.compile(r"^[\d*†‡]+$")
_BCP47_RE = re.compile(r"^[A-Za-z]{2,3}(?:-[A-Za-z0-9]{1,8})*$")


def _localname(el) -> str:
    return etree.QName(el).localname if isinstance(el.tag, str) else ""


def _text(el) -> str:
    if el is None:
        return ""
    return re.sub(r"\s+", " ", "".join(el.itertext())).strip()


def _accessible_name(el, root) -> str:
    """Nombre accesible aproximado: aria-label, aria-labelledby, alt, texto, title."""
    label = (el.get("aria-label") or "").strip()
    if label:
        return label
    labelledby = (el.get("aria-labelledby") or "").strip()
    if labelledby:
        parts = []
        for ref in labelledby.split():
            nodes = root.xpath("//*[@id=$id]", id=ref)
            if nodes:
                parts.append(_text(nodes[0]))
        if any(parts):
            return " ".join(parts)
    if _localname(el) == "img":
        return (el.get("alt") or "").strip()
    text = _text(el)
    if text:
        return text
    alts = [img.get("alt") or "" for img in el.xpath(".//x:img", namespaces=NS)]
    if any(alts):
        return " ".join(a for a in alts if a)
    return (el.get("title") or "").strip()


def _parse_document(path: Path):
    if path.suffix.lower() in (".xhtml", ".xml"):
        return etree.parse(
            str(path),
            etree.XMLParser(resolve_entities=False, no_network=True),
        ).getroot()
    root = lxml_html.fromstring(path.read_text(encoding="utf-8", errors="replace"))
    # Los HTML se analizan con el mismo XPath que los XHTML: se les añade el
    # namespace de XHTML en memoria.
    for el in root.iter():
        if isinstance(el.tag, str) and not el.tag.startswith("{"):
            el.tag = "{%s}%s" % (XHTML_NS, el.tag)
    return root


def _has_heading_or_label(el, root) -> bool:
    if (
        (el.get("aria-label") or "").strip()
        or (el.get("aria-labelledby") or "").strip()
        or (el.get("title") or "").strip()
    ):
        return True
    return bool(el.xpath(".//x:h1 | .//x:h2 | .//x:h3 | .//x:h4 | .//x:h5 | .//x:h6", namespaces=NS))


def validate_document(path: Path) -> list[Issue]:
    """Comprueba un documento HTML o XHTML. Devuelve incidencias con su archivo."""
    name = path.name
    issues: list[Issue] = []
    try:
        root = _parse_document(path)
    except Exception as exc:  # noqa: BLE001
        return [Issue("error", "No se pudo analizar para accesibilidad: %s" % exc, name)]

    def add(level: str, message: str) -> None:
        issues.append(Issue(level, message, name))

    # 3.1.1 Language of Page.
    lang = (root.get("lang") or root.get(XML_LANG) or "").strip()
    if not lang:
        add("error", "El documento no declara lang.")

    # 3.1.2 Language of Parts: valores BCP 47 y coherencia lang/xml:lang.
    for el in root.iter():
        if not isinstance(el.tag, str):
            continue
        value = (el.get("lang") or "").strip()
        xml_value = (el.get(XML_LANG) or "").strip()
        for current, attribute in ((value, "lang"), (xml_value, "xml:lang")):
            if current and not _BCP47_RE.match(current):
                add("error", "%s no es una etiqueta BCP 47 válida: %s" % (attribute, current))
        if value and xml_value and value.lower() != xml_value.lower():
            add(
                "error",
                "lang y xml:lang no coinciden: %s != %s" % (value, xml_value),
            )
        if path.suffix.lower() in (".xhtml", ".xml") and value and not xml_value:
            add("warning", "Elemento con lang sin xml:lang: %s" % value)

    # Siglas y acrónimos: <abbr> con expansión válida y fuera de contextos prohibidos.
    for level, message in abbr_validation_issues(root):
        add(level, message)

    # 2.4.2 Page Titled.
    titles = root.xpath("//x:title", namespaces=NS)
    if not titles or not _text(titles[0]):
        add("error", "El documento no tiene un <title> no vacío.")

    # 1.3.1 / 2.4.1: landmark principal.
    if not root.xpath("//x:main | //*[@role='main']", namespaces=NS):
        add("error", "Falta el landmark <main> (o role='main').")

    # 2.4.6 Headings and Labels.
    headings = [
        el for el in root.xpath("//x:h1 | //x:h2 | //x:h3 | //x:h4 | //x:h5 | //x:h6", namespaces=NS)
    ]
    is_cover = bool(root.xpath("//x:figure[contains(concat(' ', normalize-space(@class), ' '), ' cover ')]", namespaces=NS))
    h1s = [h for h in headings if _localname(h) == "h1"]
    if not h1s and not is_cover:
        add("error", "No hay ningún <h1>.")
    if len(h1s) > 1:
        add("error", "Hay más de un <h1> en el documento.")
    levels = [int(_localname(h)[1]) for h in headings]
    if levels:
        if levels[0] != 1:
            add("error", "El primer encabezado no es <h1>.")
        for prev, current in zip(levels, levels[1:]):
            if current > prev + 1:
                add("error", "Salto de nivel de encabezado: h%d -> h%d." % (prev, current))
                break

    # 1.1.1 Non-text Content.
    figures = root.xpath("//x:figure", namespaces=NS)
    for figure in figures:
        imgs = figure.xpath(".//x:img", namespaces=NS)
        if imgs and not figure.xpath("./x:figcaption", namespaces=NS):
            classes = (figure.get("class") or "").split()
            if "cover" not in classes:
                add("warning", "Figura con imagen sin <figcaption>.")

    for img in root.xpath("//x:img", namespaces=NS):
        if img.get("alt") is None:
            add("error", "Imagen sin atributo alt: %s" % (img.get("src") or "?"))
        figure = img.xpath("ancestor::x:figure[1]", namespaces=NS)
        if figure:
            cap = figure[0].xpath("./x:figcaption", namespaces=NS)
            if cap and (img.get("alt") or "").strip() == _text(cap[0]):
                add(
                    "warning",
                    "El alt duplica el figcaption: %s" % (img.get("src") or "?"),
                )

    # 1.3.1 Info and Relationships: tablas.
    for index, table in enumerate(root.xpath("//x:table", namespaces=NS), start=1):
        caption = table.xpath("./x:caption", namespaces=NS)
        if not caption or not _text(caption[0]):
            add("error", "Tabla %d sin <caption>." % index)
        has_complex_cells = bool(
            table.xpath(".//x:tbody//*[@rowspan] | .//x:tbody//*[@colspan]", namespaces=NS)
        )
        headers = table.xpath(".//x:th", namespaces=NS)
        if headers:
            missing = [
                th for th in headers
                if not (th.get("scope") or th.get("headers"))
            ]
            if missing:
                add(
                    "error",
                    "Tabla %d: %d <th> sin scope ni headers." % (index, len(missing)),
                )
        elif table.xpath(".//x:td", namespaces=NS):
            add("warning", "Tabla %d sin celdas de encabezado <th>." % index)
        if has_complex_cells and not table.xpath(
            ".//x:th[@headers] | .//x:td[@headers] | "
            ".//x:*[@scope='rowgroup' or @scope='row']",
            namespaces=NS,
        ):
            add(
                "warning",
                "Tabla %d con rowspan/colspan: revisar asociación de cabeceras." % index,
            )
        wrapper = table.xpath(
            "ancestor::x:div[contains(concat(' ', normalize-space(@class), ' '), ' table-scroll ')]",
            namespaces=NS,
        )
        if not wrapper:
            add(
                "warning",
                "Tabla %d sin contenedor .table-scroll (reflow/teclado)." % index,
            )

    # 2.4.4 Link Purpose: nombres accesibles no vacíos ni ambiguos.
    for link in root.xpath("//x:a[@href]", namespaces=NS):
        accessible = _accessible_name(link, root)
        if not accessible:
            add("error", "Enlace sin nombre accesible: %s" % (link.get("href") or "?"))
            continue
        if _AMBIGUOUS_LINK_RE.match(accessible):
            add(
                "error",
                "Enlace con nombre ambiguo (%s): %s" % (accessible, link.get("href") or "?"),
            )

    # Landmarks con nombre (no exigido en todos los casos, pero recomendable).
    for nav in root.xpath("//x:nav", namespaces=NS):
        if nav.get("hidden") is not None:
            continue
        if not _has_heading_or_label(nav, root):
            add(
                "warning",
                "nav sin aria-label/aria-labelledby/title ni encabezado.",
            )

    for section in root.xpath("//x:section | //x:aside", namespaces=NS):
        if not _has_heading_or_label(section, root):
            add(
                "warning",
                "%s sin nombre accesible ni encabezado." % _localname(section),
            )

    return issues


def validate_accessibility(folder: Path | str) -> list[Issue]:
    """Valida todos los HTML/XHTML de una carpeta EPUB o de origen."""
    folder = Path(folder)
    if not folder.is_dir():
        return [Issue("error", "No existe la carpeta para validar accesibilidad: %s" % folder)]

    files = sorted(folder.rglob("*.xhtml"))
    if not files:
        files = sorted(folder.rglob("*.html"))
    issues: list[Issue] = []
    for path in files:
        issues.extend(validate_document(path))
    return issues
