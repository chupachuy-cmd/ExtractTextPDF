"""Contrato estructural de los HTML generados (Fase 1 del plan HTML).

Comprueba la estructura que debe existir antes de convertir a EPUB:

* documento HTML5 con lang, title y viewport;
* un único <main> y un único <h1>;
* jerarquía de encabezados sin saltos;
* contenido dentro de main (article/section/nav);
* listas semánticas;
* secciones y navegación con nombre accesible;
* IDs únicos.

No sustituye a `a11y_validate.py` ni a `aria_validate.py`: es la puerta
estructural previa a la conversión EPUB.
"""

from __future__ import annotations

import re
from pathlib import Path

from lxml import etree, html as lxml_html

from epub_builder import Issue


def _localname(el) -> str:
    if not isinstance(el.tag, str):
        return ""
    try:
        return etree.QName(el).localname.lower()
    except Exception:  # noqa: BLE001
        return el.tag.lower()


def _text(el) -> str:
    if el is None:
        return ""
    return re.sub(r"\s+", " ", "".join(el.itertext())).strip()


def _has_accessible_name(el) -> bool:
    if (el.get("aria-label") or "").strip():
        return True
    if (el.get("aria-labelledby") or "").strip():
        return True
    return bool(
        el.xpath(".//*[local-name()='h1' or local-name()='h2' or local-name()='h3'"
                 " or local-name()='h4' or local-name()='h5' or local-name()='h6']")
    )


def validate_html_document(path: Path | str) -> list[Issue]:
    """Valida el contrato estructural de un HTML completo."""
    path = Path(path)
    name = path.name
    issues: list[Issue] = []

    def add(level: str, message: str) -> None:
        issues.append(Issue(level, message, name))

    try:
        text = path.read_text(encoding="utf-8", errors="replace")
        root = lxml_html.fromstring(text)
    except Exception as exc:  # noqa: BLE001
        return [Issue("error", "No se pudo analizar el HTML: %s" % exc, name)]

    if _localname(root) != "html":
        add("error", "El documento no tiene raíz <html>.")
        return issues

    if not (root.get("lang") or "").strip():
        add("error", "Falta lang en <html>.")

    titles = root.xpath("//*[local-name()='title']")
    if not titles or not _text(titles[0]):
        add("error", "Falta <title> no vacío.")

    viewport = root.xpath(
        "//*[local-name()='meta' and translate(@name,'ABCDEFGHIJKLMNOPQRSTUVWXYZ','abcdefghijklmnopqrstuvwxyz')='viewport']"
    )
    if not viewport:
        add("warning", "Falta <meta name=\"viewport\"> (reflow en navegador).")

    mains = root.xpath("//*[local-name()='main']")
    if len(mains) != 1:
        add("error", "Debe haber exactamente un <main>; hay %d." % len(mains))
    main = mains[0] if mains else None

    headings = root.xpath(
        "//*[local-name()='h1' or local-name()='h2' or local-name()='h3'"
        " or local-name()='h4' or local-name()='h5' or local-name()='h6']"
    )
    h1s = [h for h in headings if _localname(h) == "h1"]
    if len(h1s) != 1:
        add("error", "Debe haber exactamente un <h1>; hay %d." % len(h1s))
    if headings:
        if _localname(headings[0]) != "h1":
            add("error", "El primer encabezado no es <h1>.")
        levels = [int(_localname(h)[1]) for h in headings]
        for prev, current in zip(levels, levels[1:]):
            if current > prev + 1:
                add("error", "Salto de nivel de encabezado: h%d -> h%d." % (prev, current))
                break

    if main is not None:
        containers = [
            c for c in main
            if _localname(c) in {"article", "section", "nav", "div"}
        ]
        if not containers and not _text(main):
            add("error", "<main> está vacío.")
        if not any(
            _localname(c) in {"article", "section", "nav"}
            for c in main.iterdescendants()
            if isinstance(c.tag, str)
        ):
            add("warning", "<main> no contiene article/section/nav.")

    for article in root.xpath("//*[local-name()='article']"):
        if not article.xpath(".//*[local-name()='h1']"):
            add("error", "<article> sin <h1> propio.")

    for li in root.xpath("//*[local-name()='li']"):
        parent = li.getparent()
        if parent is None or _localname(parent) not in {"ul", "ol", "menu"}:
            add("warning", "<li> fuera de una lista semántica (<ul>/<ol>/<menu>).")

    for section in root.xpath("//*[local-name()='section']"):
        if not _has_accessible_name(section):
            add("warning", "<section> sin aria-label/aria-labelledby ni encabezado.")

    for nav in root.xpath("//*[local-name()='nav']"):
        if not _has_accessible_name(nav):
            add("warning", "<nav> sin aria-label/aria-labelledby ni encabezado.")

    seen: set[str] = set()
    for el in root.xpath("//*[@id]"):
        value = (el.get("id") or "").strip()
        if not value:
            continue
        if value in seen:
            add("error", "ID duplicado: %s" % value)
        seen.add(value)

    return issues


def validate_html_folder(folder: Path | str) -> list[Issue]:
    """Valida todos los HTML de una carpeta de origen."""
    folder = Path(folder)
    if not folder.is_dir():
        return [Issue("error", "No existe la carpeta HTML: %s" % folder)]
    files = sorted(
        p for p in (*folder.glob("*.html"), *folder.glob("*.htm")) if p.is_file()
    )
    if not files:
        return [Issue("error", "La carpeta no contiene archivos HTML: %s" % folder)]
    issues: list[Issue] = []
    for path in files:
        issues.extend(validate_html_document(path))
    return issues
