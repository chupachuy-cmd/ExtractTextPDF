"""Comprobaciones específicas de EPUB 3.3 Core.

EPUBCheck sigue siendo el validador principal. Este módulo cubre invariantes
que el proyecto puede garantizar y que conviene detectar antes de publicar:
contenedor, metadatos, manifiesto, spine, navegación, XHTML, CSS y ZIP.
"""

from __future__ import annotations

import re
import zipfile
from pathlib import Path

from lxml import etree

from acronyms import abbr_validation_issues
from epub_builder import (
    CONTAINER_NS,
    DC_NS,
    EPUB_NS,
    MIMETYPE,
    OPF_NS,
    XHTML_NS,
    Issue,
    _BCP47_RE,
    _RESTRICTED_RESOURCE_CHARS,
)
from mathml_builder import MATHML_NS

NS = {
    "c": CONTAINER_NS,
    "opf": OPF_NS,
    "dc": DC_NS,
    "x": XHTML_NS,
    "epub": EPUB_NS,
}
XML_LANG = "{http://www.w3.org/XML/1998/namespace}lang"
_MODIFIED_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
from epub_semantics import allowed_terms, validate_semantic

_ALLOWED_EPUB_TYPES = set(allowed_terms())
_PROHIBITED_HTML = {"script", "form", "iframe", "base", "rp"}
_RESOURCE_ELEMENTS = {"img", "audio", "video", "source", "track", "object", "embed", "iframe", "link", "script"}
_CONTENT_MATHML_ELEMENTS = {
    "apply", "bvar", "ci", "cn", "condition", "csymbol", "declare",
    "domainofapplication", "fn", "interval", "lambda", "list", "matrix",
    "piece", "piecewise", "reln", "set", "vector",
}
_REMOTE_ATTRS = {"src", "href", "data", "poster"}


def _local(el) -> str:
    return etree.QName(el).localname if isinstance(el.tag, str) else ""


def _parse(path: Path):
    return etree.parse(
        str(path),
        etree.XMLParser(resolve_entities=False, no_network=True),
    ).getroot()


def _text(el) -> str:
    return re.sub(r"\s+", " ", "".join(el.itertext())).strip() if el is not None else ""


def _href_target(base: Path, href: str) -> Path | None:
    if not href or href.startswith("#") or re.match(r"^[A-Za-z][A-Za-z0-9+.-]*:", href):
        return None
    clean = href.split("#", 1)[0]
    if not clean:
        return None
    return (base / clean).resolve()


def _is_remote(value: str) -> bool:
    return bool(re.match(r"^\s*(?:https?:)?//", value or "", re.IGNORECASE))


def _name_issues(path: Path) -> list[str]:
    problems: list[str] = []
    name = path.name
    if _RESTRICTED_RESOURCE_CHARS.search(name):
        problems.append("caracteres prohibidos")
    if " " in name:
        problems.append("espacio")
    if name.endswith("."):
        problems.append("punto final")
    if len(name.encode("utf-8")) > 255:
        problems.append("más de 255 bytes")
    return problems


def validate_epub_spec(folder: Path | str) -> list[Issue]:
    """Valida una carpeta EPUB expandida contra invariantes de EPUB 3.3."""
    folder = Path(folder)
    issues: list[Issue] = []

    def add(level: str, message: str, file: str = "") -> None:
        issues.append(Issue(level, message, file))

    if not folder.is_dir():
        return [Issue("error", "No existe la carpeta EPUB: %s" % folder)]

    mimetype = folder / "mimetype"
    if not mimetype.is_file():
        add("error", "Falta mimetype.", "mimetype")
    elif mimetype.read_bytes() != MIMETYPE.encode("ascii"):
        add("error", "mimetype no contiene application/epub+zip.", "mimetype")

    container_path = folder / "META-INF" / "container.xml"
    if not container_path.is_file():
        add("error", "Falta META-INF/container.xml.", "META-INF/container.xml")
        return issues
    try:
        container = _parse(container_path)
    except Exception as exc:  # noqa: BLE001
        add("error", "container.xml no es XML válido: %s" % exc, "META-INF/container.xml")
        return issues

    rootfiles = container.xpath("//c:rootfile", namespaces=NS)
    if len(rootfiles) != 1:
        add("error", "container.xml debe declarar exactamente un rootfile.", "META-INF/container.xml")
    if not rootfiles:
        return issues
    rootfile = rootfiles[0]
    opf_rel = rootfile.get("full-path") or ""
    if rootfile.get("media-type") != "application/oebps-package+xml":
        add("error", "rootfile con media-type incorrecto.", "META-INF/container.xml")
    if not opf_rel or opf_rel.startswith("/") or ".." in Path(opf_rel).parts:
        add("error", "rootfile full-path no es una ruta relativa válida.", "META-INF/container.xml")
        return issues
    opf_path = folder / opf_rel
    if not opf_path.is_file():
        add("error", "No existe el package document: %s" % opf_rel, opf_rel)
        return issues
    try:
        opf = _parse(opf_path)
    except Exception as exc:  # noqa: BLE001
        add("error", "El package document no es XML válido: %s" % exc, opf_rel)
        return issues

    if opf.get("version") != "3.0":
        add("error", "package version debe ser '3.0' para EPUB 3.3.", opf_rel)
    unique_id = opf.get("unique-identifier") or ""
    identifiers = opf.xpath("//dc:identifier", namespaces=NS)
    if not identifiers:
        add("error", "Falta dc:identifier.", opf_rel)
    elif not any(i.get("id") == unique_id and _text(i) for i in identifiers):
        add("error", "unique-identifier no resuelve a un dc:identifier con id.", opf_rel)

    titles = opf.xpath("//dc:title", namespaces=NS)
    if not titles or not _text(titles[0]):
        add("error", "Falta dc:title no vacío.", opf_rel)
    if len(titles) > 1:
        add("warning", "Hay más de un dc:title; EPUB 3.3 recomienda uno solo.", opf_rel)
    languages = opf.xpath("//dc:language", namespaces=NS)
    if not languages:
        add("error", "Falta dc:language.", opf_rel)
    for language in languages:
        if not _BCP47_RE.match(_text(language)):
            add("error", "dc:language no es una etiqueta BCP 47 válida: %s" % _text(language), opf_rel)

    modified = opf.xpath("//opf:meta[@property='dcterms:modified']", namespaces=NS)
    if len(modified) != 1:
        add("error", "Debe haber exactamente un dcterms:modified.", opf_rel)
    elif not _MODIFIED_RE.match(_text(modified[0])):
        add("error", "dcterms:modified no tiene formato UTC YYYY-MM-DDThh:mm:ssZ.", opf_rel)

    # EPUB Accessibility 1.1: metadatos de descubrimiento obligatorios.
    access_modes = opf.xpath("//opf:meta[@property='schema:accessMode']", namespaces=NS)
    features = opf.xpath("//opf:meta[@property='schema:accessibilityFeature']", namespaces=NS)
    hazards = opf.xpath("//opf:meta[@property='schema:accessibilityHazard']", namespaces=NS)
    if not access_modes:
        add("error", "Falta schema:accessMode (EPUB Accessibility 1.1).", opf_rel)
    if not features:
        add("error", "Falta schema:accessibilityFeature (EPUB Accessibility 1.1).", opf_rel)
    if len(hazards) != 1:
        add("error", "Debe haber exactamente un schema:accessibilityHazard.", opf_rel)
    summaries = opf.xpath("//opf:meta[@property='schema:accessibilitySummary']", namespaces=NS)
    if not summaries or not _text(summaries[0]):
        add("warning", "Falta schema:accessibilitySummary.", opf_rel)

    manifest_items = opf.xpath("//opf:manifest/opf:item", namespaces=NS)
    by_id = {}
    manifest_hrefs = {}
    for item in manifest_items:
        item_id = item.get("id") or ""
        href = item.get("href") or ""
        media_type = item.get("media-type") or ""
        if not item_id or not href or not media_type:
            add("error", "Item del manifiesto sin id, href o media-type.", opf_rel)
            continue
        if item_id in by_id:
            add("error", "id duplicado en el manifiesto: %s" % item_id, opf_rel)
        by_id[item_id] = item
        if href in manifest_hrefs:
            add("error", "href duplicado en el manifiesto: %s" % href, opf_rel)
        manifest_hrefs[href] = item
        if href.startswith("data:") or href.startswith("/"):
            add("error", "href de manifiesto no permitido: %s" % href, opf_rel)
        if href.startswith("META-INF/") or href == "mimetype":
            add("error", "mimetype y META-INF no pueden estar en el manifiesto: %s" % href, opf_rel)
        if href == opf_rel:
            add("error", "El package document no puede listarse a sí mismo en el manifiesto.", opf_rel)
        props = set((item.get("properties") or "").split())
        if "remote-resources" in props and not _is_remote(href):
            # Es válido marcar un recurso remoto, pero el href debe ser remoto.
            add("warning", "remote-resources en un href local: %s" % href, opf_rel)
        target = opf_path.parent / href
        if not target.is_file():
            add("error", "Falta el recurso del manifiesto: %s" % href, opf_rel)

    nav_items = [i for i in manifest_items if "nav" in (i.get("properties") or "").split()]
    if len(nav_items) != 1:
        add("error", "Debe haber exactamente un item con properties='nav'.", opf_rel)
    cover_items = [i for i in manifest_items if "cover-image" in (i.get("properties") or "").split()]
    if len(cover_items) > 1:
        add("error", "Hay más de un item con properties='cover-image'.", opf_rel)

    # Archivos no declarados dentro del paquete.
    package_dir = opf_path.parent
    declared = {str((package_dir / h).resolve()) for h in manifest_hrefs}
    for path in package_dir.rglob("*"):
        if not path.is_file() or path.resolve() == opf_path.resolve():
            continue
        if str(path.resolve()) not in declared:
            add("warning", "Archivo no declarado en el manifiesto: %s" % path.relative_to(package_dir).as_posix(), opf_rel)

    # Nombres de archivo de todo el contenedor.
    for path in folder.rglob("*"):
        if not path.is_file():
            continue
        rel = path.relative_to(folder).as_posix()
        problems = _name_issues(path)
        if problems:
            add("error", "Nombre de archivo problemático (%s): %s" % (", ".join(problems), rel), rel)

    spine_refs = opf.xpath("//opf:spine/opf:itemref", namespaces=NS)
    if not spine_refs:
        add("error", "El spine está vacío.", opf_rel)
    spine_ids = []
    linear_count = 0
    for ref in spine_refs:
        idref = ref.get("idref") or ""
        spine_ids.append(idref)
        if ref.get("linear") != "no":
            linear_count += 1
        if idref not in by_id:
            add("error", "itemref sin item en el manifiesto: %s" % idref, opf_rel)
    if len(spine_ids) != len(set(spine_ids)):
        add("error", "Hay itemref duplicados en el spine.", opf_rel)
    if linear_count < 1:
        add("error", "El spine debe tener al menos un itemref linear.", opf_rel)

    spine_hrefs = {
        by_id[idref].get("href")
        for idref in spine_ids
        if idref in by_id
    }

    # Documentos hiperenlazados desde el spine.
    for idref in spine_ids:
        item = by_id.get(idref)
        if item is None or item.get("media-type") != "application/xhtml+xml":
            continue
        source_path = opf_path.parent / (item.get("href") or "")
        if not source_path.is_file():
            continue
        try:
            doc = _parse(source_path)
        except Exception:  # noqa: BLE001
            continue
        for link in doc.xpath("//x:a[@href] | //x:area[@href]", namespaces=NS):
            href = (link.get("href") or "").strip()
            target = _href_target(source_path.parent, href)
            if target is None or target.suffix.lower() not in (".xhtml", ".html"):
                continue
            try:
                target_rel = target.relative_to(package_dir.resolve()).as_posix()
            except ValueError:
                continue
            if target_rel not in spine_hrefs:
                add(
                    "error",
                    "Documento enlazado fuera del spine: %s" % target_rel,
                    item.get("href") or "",
                )

    # Documento de navegación.
    if nav_items:
        nav_item = nav_items[0]
        nav_path = opf_path.parent / (nav_item.get("href") or "")
        if nav_path.is_file():
            try:
                nav_root = _parse(nav_path)
            except Exception as exc:  # noqa: BLE001
                add("error", "El documento de navegación no es XML válido: %s" % exc, nav_item.get("href") or "")
            else:
                navs = nav_root.xpath("//x:nav", namespaces=NS)
                toc_navs = [
                    n for n in navs
                    if (n.get("{%s}type" % EPUB_NS) or "") == "toc"
                ]
                if len(toc_navs) != 1:
                    add("error", "El nav debe contener exactamente un nav epub:type='toc'.", nav_item.get("href") or "")
                if toc_navs and toc_navs[0].get("hidden") is not None:
                    add("error", "El nav de tipo toc no puede estar oculto.", nav_item.get("href") or "")
                landmarks = [
                    n for n in navs
                    if (n.get("{%s}type" % EPUB_NS) or "") == "landmarks"
                ]
                if len(landmarks) > 1:
                    add("error", "Hay más de un nav landmarks.", nav_item.get("href") or "")
                for nav in landmarks:
                    for link in nav.xpath(".//x:a", namespaces=NS):
                        if not link.get("{%s}type" % EPUB_NS):
                            add("error", "Enlace de landmarks sin epub:type.", nav_item.get("href") or "")
                page_lists = [
                    n for n in navs
                    if (n.get("{%s}type" % EPUB_NS) or "") == "page-list"
                ]
                if len(page_lists) > 1:
                    add("error", "Hay más de un nav page-list.", nav_item.get("href") or "")
                if page_lists and not opf.xpath("//opf:meta[@property='pageBreakSource']", namespaces=NS):
                    add("error", "Hay page-list pero falta pageBreakSource en el OPF.", opf_rel)

    # XHTML: idioma, título, restricciones y recursos remotos.
    for item in manifest_items:
        if item.get("media-type") != "application/xhtml+xml":
            continue
        href = item.get("href") or ""
        path = opf_path.parent / href
        if not path.is_file():
            continue
        try:
            root = _parse(path)
        except Exception:  # noqa: BLE001
            continue
        if not (root.get("lang") or root.get(XML_LANG)):
            add("error", "XHTML sin lang/xml:lang: %s" % href, href)
        # Idioma de partes: BCP 47 y coherencia lang/xml:lang.
        for el in root.iter():
            if not isinstance(el.tag, str):
                continue
            value = (el.get("lang") or "").strip()
            xml_value = (el.get(XML_LANG) or "").strip()
            for current, attribute in ((value, "lang"), (xml_value, "xml:lang")):
                if current and not _BCP47_RE.match(current):
                    add(
                        "error",
                        "%s no es BCP 47 válido: %s (%s)" % (attribute, current, href),
                        href,
                    )
            if value and xml_value and value.lower() != xml_value.lower():
                add(
                    "error",
                    "lang y xml:lang no coinciden en %s: %s != %s" % (href, value, xml_value),
                    href,
                )
            if value and not xml_value:
                add("warning", "Elemento con lang sin xml:lang: %s (%s)" % (value, href), href)
        for level, message in abbr_validation_issues(root):
            add(level, "%s (%s)" % (message, href), href)
        if not root.xpath("//x:title", namespaces=NS):
            add("error", "XHTML sin title: %s" % href, href)
        if root.xpath("//x:head//*[@epub:type]", namespaces=NS):
            add("error", "epub:type no puede usarse en head/metadata: %s" % href, href)
        for el in root.iter():
            name = _local(el)
            if name in _PROHIBITED_HTML:
                add("error", "Elemento no permitido en XHTML: <%s> (%s)" % (name, href), href)
            etype = el.get("{%s}type" % EPUB_NS) if isinstance(el.tag, str) else None
            if etype:
                for token in etype.split():
                    if token not in _ALLOWED_EPUB_TYPES:
                        add("warning", "epub:type no reconocido: %s (%s)" % (token, href), href)
                    else:
                        for problem in validate_semantic(token, name, "xhtml"):
                            add("warning", problem + " (%s)" % href, href)
            if name in _RESOURCE_ELEMENTS:
                for attr in _REMOTE_ATTRS:
                    value = el.get(attr) or ""
                    if value and _is_remote(value):
                        if name == "img":
                            add("error", "Imagen remota no permitida en EPUB: %s" % value, href)
                        elif name == "link":
                            add("error", "Hoja de estilo remota no permitida en EPUB: %s" % value, href)
                        props = set((item.get("properties") or "").split())
                        if "remote-resources" not in props:
                            add("error", "Recurso remoto sin properties='remote-resources': %s" % value, href)
        for img in root.xpath("//x:img", namespaces=NS):
            if img.get("alt") is None:
                add("error", "Imagen sin alt: %s" % (img.get("src") or "?"), href)
        math_nodes = root.xpath("//*[local-name()='math']")
        if math_nodes:
            props = set((item.get("properties") or "").split())
            if "mathml" not in props:
                add("error", "XHTML con MathML sin properties='mathml': %s" % href, href)
            for math in math_nodes:
                if etree.QName(math).namespace != MATHML_NS:
                    add("error", "Elemento math fuera del namespace MathML: %s" % href, href)
                if math.get("display") not in ("inline", "block"):
                    add("warning", "math sin display inline/block: %s" % href, href)
                if math.xpath(".//*[local-name()='script' or local-name()='foreignObject']"):
                    add("error", "MathML con script/foreignObject: %s" % href, href)
                if math.xpath(".//*[local-name()='maligngroup' or local-name()='malignmark']"):
                    add("warning", "MathML con maligngroup/malignmark no portable: %s" % href, href)
                for el in math.iter():
                    if not isinstance(el.tag, str):
                        continue
                    if etree.QName(el).namespace != MATHML_NS:
                        continue
                    local = etree.QName(el).localname.lower()
                    if local in _CONTENT_MATHML_ELEMENTS:
                        ancestors = el.xpath("ancestor::*[local-name()='annotation-xml']")
                        if not ancestors:
                            add("error", "Content MathML fuera de annotation-xml: %s" % href, href)
                            break
        for link in root.xpath("//x:a[@href] | //x:area[@href]", namespaces=NS):
            href_value = (link.get("href") or "").strip().lower()
            if href_value.startswith("data:"):
                add("error", "data: URL prohibida en enlaces: %s" % href_value[:60], href)
        if root.xpath("//x:meta[translate(@name,'ABCDEFGHIJKLMNOPQRSTUVWXYZ','abcdefghijklmnopqrstuvwxyz')='viewport']", namespaces=NS):
            add("warning", "viewport meta en EPUB reflowable (reservado para fixed layout).", href)

    # CSS: codificación, propiedades prohibidas y recursos remotos.
    for item in manifest_items:
        if item.get("media-type") != "text/css":
            continue
        href = item.get("href") or ""
        path = opf_path.parent / href
        if not path.is_file():
            continue
        try:
            raw = path.read_bytes()
            try:
                css = raw.decode("utf-8")
            except UnicodeDecodeError:
                css = raw.decode("utf-16")
        except Exception as exc:  # noqa: BLE001
            add("error", "CSS no legible: %s" % exc, href)
            continue
        if re.search(r"(^|[;{])\s*(direction|unicode-bidi)\s*:", css, re.IGNORECASE):
            add("error", "CSS usa direction o unicode-bidi: %s" % href, href)
        if re.search(r"(?:@import\s+[^;]*?|url\(\s*['\"]?)\s*(?:https?:)?//", css, re.IGNORECASE):
            props = set((item.get("properties") or "").split())
            if "remote-resources" not in props:
                add("error", "CSS con recursos remotos sin properties='remote-resources': %s" % href, href)

    # ZIP físico, si existe junto a la carpeta.
    epub_path = folder.with_suffix(".epub")
    if epub_path.is_file():
        try:
            with zipfile.ZipFile(epub_path) as zf:
                infos = zf.infolist()
                if not infos:
                    add("error", "El .epub está vacío.", epub_path.name)
                else:
                    first = infos[0]
                    if first.filename != "mimetype":
                        add("error", "mimetype no es la primera entrada del .epub.", epub_path.name)
                    if first.compress_type != zipfile.ZIP_STORED:
                        add("error", "mimetype está comprimido.", epub_path.name)
                    if first.extra:
                        add("error", "mimetype tiene campo extra en el ZIP.", epub_path.name)
                    if zf.read("mimetype") != MIMETYPE.encode("ascii"):
                        add("error", "mimetype del .epub es incorrecto.", epub_path.name)
                    for info in infos:
                        if info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
                            add("error", "Compresión ZIP no permitida: %s" % info.filename, epub_path.name)
                        if info.extract_version not in (10, 20, 45):
                            add("warning", "Versión de extracción ZIP inusual: %s (%s)" % (info.extract_version, info.filename), epub_path.name)
        except zipfile.BadZipFile as exc:
            add("error", "El .epub no es un ZIP válido: %s" % exc, epub_path.name)

    return issues
