"""Flujo aparte para convertir un EPUB 2.x a EPUB 3 (base estructural).

No sustituye a la corrección de metadatos/contenido: genera un EPUB 3 válido
como punto de partida (package 3.0, ``dcterms:modified``, navegación
``nav.xhtml`` a partir del NCX/guide y portada como ``cover-image``). El
contenido XHTML se conserva tal cual; después puede auditarse y corregirse con
el flujo ``epub_fix``.

El original nunca se modifica.
"""

from __future__ import annotations

import hashlib
import posixpath
import re
import shutil
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote, unquote

from lxml import etree

from epub_audit_loader import (
    LoadedEpub,
    cleanup_loaded,
    load_epub_bytes,
    load_epub_folder,
    load_epub_path,
)
from epub_audit_service import audit_epub_bytes
from epub_fix_writer import pack_epub_folder, write_epub_file
from safe_zip import cleanup_temp_root

OPF_NS = "http://www.idpf.org/2007/opf"
DC_NS = "http://purl.org/dc/elements/1.1/"
XHTML_NS = "http://www.w3.org/1999/xhtml"
EPUB_NS = "http://www.idpf.org/2007/ops"
XML_LANG = "{http://www.w3.org/XML/1998/namespace}lang"
OPF = "{%s}" % OPF_NS
DC = "{%s}" % DC_NS
XHTML = "{%s}" % XHTML_NS
EPUB = "{%s}" % EPUB_NS

SCHEMA = "epub2_upgrade/1"

etree.register_namespace("dc", DC_NS)
etree.register_namespace("opf", OPF_NS)


class EpubUpgradeError(ValueError):
    """El EPUB no se puede convertir con este flujo."""


def _norm(text: str | None) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def _local(el) -> str:
    if not isinstance(el.tag, str):
        return ""
    try:
        return etree.QName(el).localname
    except Exception:  # noqa: BLE001
        return el.tag


def _text(el) -> str:
    return _norm("".join(el.itertext())) if el is not None else ""


def _parse_xml(path: Path):
    return etree.parse(
        str(path), etree.XMLParser(resolve_entities=False, no_network=True)
    )


def _parse_opf(path: Path):
    return _parse_xml(path).getroot()


def _metadata(opf_root):
    found = opf_root.xpath("/*[local-name()='package']/*[local-name()='metadata']")
    if found:
        return found[0]
    metadata = etree.Element(OPF + "metadata")
    opf_root.insert(0, metadata)
    return metadata


def _manifest(opf_root):
    found = opf_root.xpath("/*[local-name()='package']/*[local-name()='manifest']")
    if found:
        return found[0]
    manifest = etree.SubElement(opf_root, OPF + "manifest")
    return manifest


def _book_language(opf_root) -> str:
    values = opf_root.xpath(
        "/*[local-name()='package']/*[local-name()='metadata']/*[local-name()='language']"
    )
    for el in values:
        text = _text(el)
        if text:
            return text
    return "es"


def _book_title(opf_root) -> str:
    values = opf_root.xpath(
        "/*[local-name()='package']/*[local-name()='metadata']/*[local-name()='title']"
    )
    for el in values:
        text = _text(el)
        if text:
            return text
    return ""


def _lang_base(language: str) -> str:
    return _norm(language).split("-")[0].lower()


def _nav_titles(language: str) -> dict[str, str]:
    if _lang_base(language) == "en":
        return {
            "toc": "Table of contents",
            "landmarks": "Landmarks",
            "page-list": "Page list",
            "cover": "Cover",
            "toc_landmark": "Table of contents",
            "bodymatter": "Start of content",
            "bibliography": "Bibliography",
            "glossary": "Glossary",
            "index": "Index",
            "acknowledgments": "Acknowledgments",
            "copyright-page": "Copyright",
            "titlepage": "Title page",
            "dedication": "Dedication",
            "epigraph": "Epigraph",
            "foreword": "Foreword",
            "preface": "Preface",
            "loi": "List of illustrations",
            "lot": "List of tables",
        }
    return {
        "toc": "Índice",
        "landmarks": "Puntos de referencia",
        "page-list": "Lista de páginas",
        "cover": "Portada",
        "toc_landmark": "Índice",
        "bodymatter": "Inicio del contenido",
        "bibliography": "Bibliografía",
        "glossary": "Glosario",
        "index": "Índice analítico",
        "acknowledgments": "Agradecimientos",
        "copyright-page": "Copyright",
        "titlepage": "Portadilla",
        "dedication": "Dedicatoria",
        "epigraph": "Epígrafe",
        "foreword": "Prólogo",
        "preface": "Prefacio",
        "loi": "Índice de ilustraciones",
        "lot": "Índice de tablas",
    }


_GUIDE_TYPES = {
    "cover": "cover",
    "toc": "toc",
    "text": "bodymatter",
    "bodymatter": "bodymatter",
    "bibliography": "bibliography",
    "glossary": "glossary",
    "index": "index",
    "acknowledgements": "acknowledgments",
    "acknowledgments": "acknowledgments",
    "copyright-page": "copyright-page",
    "title-page": "titlepage",
    "titlepage": "titlepage",
    "dedication": "dedication",
    "epigraph": "epigraph",
    "foreword": "foreword",
    "preface": "preface",
    "loi": "loi",
    "lot": "lot",
}


def _unique_id(manifest, base: str) -> str:
    used = {el.get("id") for el in manifest if el.get("id")}
    if base not in used:
        return base
    index = 2
    while "%s%d" % (base, index) in used:
        index += 1
    return "%s%d" % (base, index)


def _normalize_href(src: str, base_dir: Path, package_dir: Path) -> str:
    """Convierte un href relativo a base_dir en relativo a package_dir."""
    src = (src or "").strip()
    if not src:
        return ""
    if re.match(r"^[A-Za-z][A-Za-z0-9+.-]*:", src):
        return src
    path_part, sep, fragment = src.partition("#")
    try:
        base_rel = base_dir.resolve().relative_to(package_dir.resolve()).as_posix()
    except Exception:  # noqa: BLE001
        base_rel = ""
    if base_rel == ".":
        base_rel = ""
    decoded = unquote(path_part)
    if not decoded:
        rel = ""
    elif base_rel:
        rel = posixpath.normpath(posixpath.join(base_rel, decoded))
    else:
        rel = posixpath.normpath(decoded)
    rel = quote(rel, safe="/-._~")
    return rel + ("#" + fragment if sep else "")


def _nav_nodes_from_navpoints(parent, base_dir: Path, package_dir: Path) -> list[dict]:
    nodes: list[dict] = []
    for point in parent.xpath("./*[local-name()='navPoint']"):
        label_el = point.xpath("./*[local-name()='navLabel']/*[local-name()='text']")
        content_el = point.xpath("./*[local-name()='content']")
        label = _text(label_el[0]) if label_el else ""
        src = (content_el[0].get("src") or "").strip() if content_el else ""
        href = _normalize_href(src, base_dir, package_dir)
        children = _nav_nodes_from_navpoints(point, base_dir, package_dir)
        if not label and not href and not children:
            continue
        nodes.append({"label": label or href or "—", "href": href, "children": children})
    return nodes


def _page_list_nodes_from_ncx(
    ncx_root, base_dir: Path, package_dir: Path
) -> list[dict]:
    nodes: list[dict] = []
    for target in ncx_root.xpath(
        "//*[local-name()='pageList']/*[local-name()='pageTarget']"
    ):
        label_els = target.xpath(
            "./*[local-name()='navLabel']/*[local-name()='text']"
        )
        content_els = target.xpath("./*[local-name()='content']")
        src = (content_els[0].get("src") or "").strip() if content_els else ""
        href = _normalize_href(src, base_dir, package_dir)
        label = _text(label_els[0]) if label_els else ""
        if not label:
            label = _norm(target.get("value")) or _norm(target.get("id")) or href
        if label or href:
            nodes.append({"label": label or href, "href": href, "children": []})
    return nodes


def _fallback_toc_nodes(opf_root, package_dir: Path) -> list[dict]:
    items = {
        (el.get("id") or "").strip(): el
        for el in opf_root.xpath(
            "/*[local-name()='package']/*[local-name()='manifest']/*[local-name()='item']"
        )
    }
    nodes: list[dict] = []
    for ref in opf_root.xpath(
        "/*[local-name()='package']/*[local-name()='spine']/*[local-name()='itemref']"
    ):
        item = items.get((ref.get("idref") or "").strip())
        if item is None:
            continue
        href = (item.get("href") or "").strip()
        if not href:
            continue
        path = package_dir / unquote(href)
        label = ""
        if path.is_file():
            try:
                root = _parse_xml(path).getroot()
                headings = root.xpath(
                    "//*[local-name()='h1' or local-name()='h2' or local-name()='h3']"
                )
                if headings:
                    label = _text(headings[0])
                if not label:
                    titles = root.xpath("//*[local-name()='head']/*[local-name()='title']")
                    if titles:
                        label = _text(titles[0])
            except Exception:  # noqa: BLE001
                label = ""
        nodes.append(
            {
                "label": label or Path(unquote(href)).stem.replace("_", " "),
                "href": href,
                "children": [],
            }
        )
    return nodes


def _build_ol(parent, nodes: list[dict]) -> None:
    ol = etree.SubElement(parent, XHTML + "ol")
    for node in nodes:
        li = etree.SubElement(ol, XHTML + "li")
        href = node.get("href") or ""
        if href:
            a = etree.SubElement(li, XHTML + "a", href=href)
            a.text = str(node.get("label") or href)
        else:
            span = etree.SubElement(li, XHTML + "span")
            span.text = str(node.get("label") or "—")
        children = node.get("children") or []
        if children:
            _build_ol(li, children)


def _build_nav_xhtml(
    toc_nodes: list[dict],
    landmarks: list[dict],
    *,
    language: str,
    page_list_nodes: list[dict] | None = None,
) -> bytes:
    titles = _nav_titles(language)
    root = etree.Element(XHTML + "html", nsmap={None: XHTML_NS, "epub": EPUB_NS})
    root.set("lang", language)
    root.set(XML_LANG, language)
    head = etree.SubElement(root, XHTML + "head")
    title = etree.SubElement(head, XHTML + "title")
    title.text = titles["toc"]
    body = etree.SubElement(root, XHTML + "body")
    main = etree.SubElement(body, XHTML + "main")
    nav = etree.SubElement(main, XHTML + "nav")
    nav.set(EPUB + "type", "toc")
    nav.set("role", "doc-toc")
    h1 = etree.SubElement(nav, XHTML + "h1")
    h1.text = titles["toc"]
    if toc_nodes:
        _build_ol(nav, toc_nodes)
    else:
        p = etree.SubElement(nav, XHTML + "p")
        p.text = titles["toc"]
    if landmarks:
        nav_lm = etree.SubElement(main, XHTML + "nav")
        nav_lm.set(EPUB + "type", "landmarks")
        h2 = etree.SubElement(nav_lm, XHTML + "h2")
        h2.text = titles["landmarks"]
        ol = etree.SubElement(nav_lm, XHTML + "ol")
        for landmark in landmarks:
            li = etree.SubElement(ol, XHTML + "li")
            a = etree.SubElement(li, XHTML + "a", href=landmark["href"])
            a.set(EPUB + "type", landmark["type"])
            a.text = landmark["label"]
    if page_list_nodes:
        nav_pl = etree.SubElement(main, XHTML + "nav")
        nav_pl.set(EPUB + "type", "page-list")
        nav_pl.set("role", "doc-pagelist")
        h2 = etree.SubElement(nav_pl, XHTML + "h2")
        h2.text = titles["page-list"]
        _build_ol(nav_pl, page_list_nodes)
    return (
        b'<?xml version="1.0" encoding="UTF-8"?>\n'
        b"<!DOCTYPE html>\n"
        + etree.tostring(root, encoding="UTF-8")
    )


def _landmarks_from_guide(opf_root, package_dir: Path, language: str) -> tuple[list[dict], bool]:
    titles = _nav_titles(language)
    landmarks: list[dict] = []
    references = opf_root.xpath(
        "/*[local-name()='package']/*[local-name()='guide']/*[local-name()='reference']"
    )
    for ref in references:
        raw_type = _norm(ref.get("type")).lower()
        mapped = _GUIDE_TYPES.get(raw_type)
        if not mapped:
            continue
        href = (ref.get("href") or "").strip()
        if not href:
            continue
        path_part = unquote(href.partition("#")[0])
        if path_part and not (package_dir / path_part).is_file():
            continue
        label = _norm(ref.get("title")) or titles.get(
            "toc_landmark" if mapped == "toc" else mapped, mapped
        )
        landmarks.append(
            {
                "type": mapped,
                "href": href,
                "label": label,
            }
        )
    return landmarks, bool(references)


def _set_modified(opf_root, timestamp: str) -> tuple[str, str]:
    metadata = _metadata(opf_root)
    existing = metadata.xpath(
        "./*[local-name()='meta'][@property='dcterms:modified']"
    )
    before = _text(existing[0]) if existing else ""
    if existing:
        existing[0].text = timestamp
        for extra in existing[1:]:
            parent = extra.getparent()
            if parent is not None:
                parent.remove(extra)
    else:
        meta = etree.SubElement(metadata, OPF + "meta", property="dcterms:modified")
        meta.text = timestamp
    return before, timestamp


def _convert_legacy_dc_attributes(
    opf_root, metadata, changes: list[dict], opf_rel: str
) -> None:
    """Convierte/retira atributos ``opf:*`` de elementos DC (no válidos en EPUB 3)."""
    used_ids = {
        el.get("id")
        for el in opf_root.iter()
        if isinstance(el.tag, str) and el.get("id")
    }
    counter = 1

    def ensure_id(el, base: str) -> str:
        nonlocal counter
        current = (el.get("id") or "").strip()
        if current:
            return current
        while "%s%d" % (base, counter) in used_ids:
            counter += 1
        new_id = "%s%d" % (base, counter)
        counter += 1
        el.set("id", new_id)
        used_ids.add(new_id)
        return new_id

    converted: list[str] = []
    for el in list(metadata.iter()):
        if not isinstance(el.tag, str):
            continue
        try:
            if etree.QName(el).namespace != DC_NS:
                continue
        except Exception:  # noqa: BLE001
            continue
        local_name = etree.QName(el).localname
        attrs = [
            key
            for key in list(el.attrib)
            if key.startswith("{%s}" % OPF_NS) or key.startswith("opf:")
        ]
        for attr in attrs:
            if attr.startswith("{"):
                attr_local = attr.split("}", 1)[1]
            else:
                attr_local = attr.split(":", 1)[-1]
            value = _norm(el.get(attr))
            if attr_local == "role" and local_name in ("creator", "contributor") and value:
                target_id = ensure_id(el, local_name)
                meta = etree.SubElement(
                    metadata,
                    OPF + "meta",
                    refines="#" + target_id,
                    property="role",
                    scheme="marc:relators",
                )
                meta.text = value
                converted.append("opf:role")
            elif attr_local == "file-as" and local_name in ("creator", "contributor") and value:
                target_id = ensure_id(el, local_name)
                meta = etree.SubElement(
                    metadata,
                    OPF + "meta",
                    refines="#" + target_id,
                    property="file-as",
                )
                meta.text = value
                converted.append("opf:file-as")
            else:
                converted.append("opf:%s" % attr_local)
            del el.attrib[attr]
    if converted:
        changes.append(
            {
                "field": "legacy OPF2 attributes on dc:*",
                "file": opf_rel,
                "action": "replace",
                "before": ", ".join(sorted(set(converted))),
                "after": "metadatos EPUB 3 (role/file-as como meta refines; opf:* retirados)",
                "note": "Los atributos opf:* de metadata EPUB 2 no son válidos en EPUB 3.",
            }
        )


def _convert_cover(opf_root, manifest, changes: list[dict]) -> None:
    legacy = opf_root.xpath(
        "/*[local-name()='package']/*[local-name()='metadata']/*[local-name()='meta'][@name='cover']"
    )
    for meta in legacy:
        cover_id = (meta.get("content") or "").strip()
        item = next(
            (
                el
                for el in manifest
                if (el.get("id") or "").strip() == cover_id
            ),
            None,
        )
        if item is None:
            continue
        props = [token for token in (item.get("properties") or "").split() if token]
        before = " ".join(props)
        if "cover-image" not in props:
            props.append("cover-image")
            item.set("properties", " ".join(props))
            changes.append(
                {
                    "field": "manifest properties (cover)",
                    "file": "OPF",
                    "action": "replace" if before else "add",
                    "before": before,
                    "after": " ".join(props),
                    "note": "La meta legacy cover se convierte en properties=\"cover-image\".",
                }
            )
        parent = meta.getparent()
        if parent is not None:
            parent.remove(meta)


def _upgrade_loaded(
    loaded: LoadedEpub,
    *,
    now: str | None = None,
    run_epubcheck: bool = False,
    epubcheck_jar: str | None = None,
    run_ace: bool = False,
    ace_path: str | None = None,
    epubcheck_timeout: int | str | None = None,
    ace_timeout: int | str | None = None,
) -> dict[str, Any]:
    if loaded.drm_detected:
        raise EpubUpgradeError(
            "El EPUB contiene DRM/cifrado no admitido; no se puede convertir."
        )
    version = str(loaded.version or "").strip()
    if version.startswith("3"):
        raise EpubUpgradeError(
            "El EPUB ya es EPUB 3 (versión 3.x); no necesita conversión."
        )
    if not version.startswith("2"):
        raise EpubUpgradeError(
            "Solo se convierte EPUB 2.x; este EPUB declara la versión %s."
            % (version or "desconocida")
        )

    timestamp = now or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    try:
        tree = _parse_xml(loaded.opf_path)
    except Exception as exc:  # noqa: BLE001
        raise EpubUpgradeError("El OPF no es XML válido: %s" % exc) from exc
    opf_root = tree.getroot()
    metadata = _metadata(opf_root)
    manifest = _manifest(opf_root)
    language = _book_language(opf_root) or "es"
    changes: list[dict[str, Any]] = []

    opf_root.set("version", "3.0")
    opf_root.set(XML_LANG, language)
    changes.append(
        {
            "field": "package version",
            "file": loaded.opf_rel,
            "action": "replace",
            "before": version,
            "after": "3.0",
            "note": "El package document pasa a EPUB 3.",
        }
    )
    before_modified, _after = _set_modified(opf_root, timestamp)
    changes.append(
        {
            "field": "dcterms:modified",
            "file": loaded.opf_rel,
            "action": "replace" if before_modified else "add",
            "before": before_modified,
            "after": timestamp,
            "note": "Fecha de modificación requerida en EPUB 3.",
        }
    )

    _convert_legacy_dc_attributes(
        opf_root, metadata, changes, loaded.opf_rel
    )
    _convert_cover(opf_root, manifest, changes)

    # Navegación: crear nav.xhtml desde NCX (o desde el spine como respaldo).
    nav_items = [
        el
        for el in manifest
        if "nav" in (el.get("properties") or "").split()
    ]
    nav_href = ""
    if not nav_items:
        ncx_item = next(
            (
                el
                for el in manifest
                if (el.get("media-type") or "").strip()
                == "application/x-dtbncx+xml"
            ),
            None,
        )
        ncx_href = (ncx_item.get("href") or "").strip() if ncx_item is not None else ""
        toc_nodes: list[dict] = []
        page_list_nodes: list[dict] = []
        ncx_used = ""
        if ncx_href:
            ncx_path = loaded.package_dir / unquote(ncx_href)
            if ncx_path.is_file():
                try:
                    ncx_root = _parse_xml(ncx_path).getroot()
                    nav_map = ncx_root.xpath("//*[local-name()='navMap']")
                    if nav_map:
                        toc_nodes = _nav_nodes_from_navpoints(
                            nav_map[0], ncx_path.parent, loaded.package_dir
                        )
                        if toc_nodes:
                            ncx_used = ncx_href
                    page_list_nodes = _page_list_nodes_from_ncx(
                        ncx_root, ncx_path.parent, loaded.package_dir
                    )
                except Exception:  # noqa: BLE001
                    toc_nodes = []
                    page_list_nodes = []
        if not toc_nodes:
            toc_nodes = _fallback_toc_nodes(opf_root, loaded.package_dir)
            ncx_used = "" if ncx_used else "spine"

        landmarks, had_guide = _landmarks_from_guide(
            opf_root, loaded.package_dir, language
        )
        nav_bytes = _build_nav_xhtml(
            toc_nodes,
            landmarks,
            language=language,
            page_list_nodes=page_list_nodes,
        )

        used_hrefs = {(el.get("href") or "").strip() for el in manifest}
        candidate = "nav.xhtml"
        index = 2
        while candidate in used_hrefs or (loaded.package_dir / candidate).exists():
            candidate = "nav-%d.xhtml" % index
            index += 1
        nav_href = candidate
        (loaded.package_dir / nav_href).write_bytes(nav_bytes)
        nav_id = _unique_id(manifest, "nav")
        etree.SubElement(
            manifest,
            OPF + "item",
            id=nav_id,
            href=nav_href,
            **{"media-type": "application/xhtml+xml", "properties": "nav"},
        )
        changes.append(
            {
                "field": "navigation document",
                "file": nav_href,
                "action": "add",
                "before": "",
                "after": "nav toc%s%s (%s)"
                % (
                    " + landmarks" if landmarks else "",
                    " + page-list" if page_list_nodes else "",
                    "NCX" if ncx_used and ncx_used != "spine" else "spine",
                ),
                "note": "Documento de navegación EPUB 3 generado.",
            }
        )
        if page_list_nodes:
            metadata = _metadata(opf_root)
            existing_source = metadata.xpath(
                "./*[local-name()='meta'][@property='pageBreakSource']"
            )
            if not existing_source:
                meta = etree.SubElement(
                    metadata, OPF + "meta", property="pageBreakSource"
                )
                meta.text = "none"
                changes.append(
                    {
                        "field": "pageBreakSource",
                        "file": loaded.opf_rel,
                        "action": "add",
                        "before": "",
                        "after": "none",
                        "note": "El NCX tenía pageList y se migró a nav page-list; se declara pageBreakSource.",
                    }
                )

        if had_guide:
            guides = opf_root.xpath(
                "/*[local-name()='package']/*[local-name()='guide']"
            )
            for guide in guides:
                parent = guide.getparent()
                if parent is not None:
                    parent.remove(guide)
            changes.append(
                {
                    "field": "guide",
                    "file": loaded.opf_rel,
                    "action": "replace",
                    "before": "guide EPUB 2",
                    "after": "landmarks en nav.xhtml",
                    "note": "El guide legacy se conserva como nav landmarks.",
                }
            )

    try:
        opf_bytes = etree.tostring(tree, xml_declaration=True, encoding="UTF-8")
        loaded.opf_path.write_bytes(opf_bytes)
        output_bytes = pack_epub_folder(loaded.root)
    except Exception as exc:  # noqa: BLE001
        raise EpubUpgradeError("No se pudo escribir el EPUB 3: %s" % exc) from exc

    output_name = _output_name(loaded.source_name)
    try:
        audit = audit_epub_bytes(
            output_bytes,
            output_name,
            run_epubcheck=run_epubcheck,
            epubcheck_jar=epubcheck_jar,
            run_ace=run_ace,
            ace_path=ace_path,
            epubcheck_timeout=epubcheck_timeout,
            ace_timeout=ace_timeout,
        )
    except Exception as exc:  # noqa: BLE001
        raise EpubUpgradeError(
            "No se pudo verificar el EPUB 3 convertido: %s" % exc
        ) from exc
    if not str(audit.get("container", {}).get("version") or "").startswith("3"):
        raise EpubUpgradeError("La verificación no reconoce el resultado como EPUB 3.")

    limitations = [
        "La conversión es estructural (package, navegación y portada); el contenido XHTML se conserva.",
        "Revisa la auditoría del EPUB convertido y aplica las correcciones de metadatos/contenido necesarias.",
    ]
    report = {
        "schema": SCHEMA,
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "status": "ok",
        "input": {
            "name": loaded.source_name,
            "kind": loaded.source_kind,
            "size_bytes": loaded.size,
            "sha256": loaded.sha256 or _content_digest(loaded.root),
            "epub_version": loaded.version,
        },
        "output": {
            "name": output_name,
            "size_bytes": len(output_bytes),
            "sha256": hashlib.sha256(output_bytes).hexdigest(),
        },
        "changes": changes,
        "verification": {
            "status": audit.get("status"),
            "summary": audit.get("summary") or {},
            "epub_version": audit.get("container", {}).get("version"),
        },
        "limitations": limitations,
    }
    return {
        "report": report,
        "epub_bytes": output_bytes,
        "epub_name": output_name,
        "changed": True,
        "audit_after": audit,
    }


def _content_digest(root: Path) -> str:
    digest = hashlib.sha256()
    for path in sorted(
        (p for p in root.rglob("*") if p.is_file()),
        key=lambda p: p.relative_to(root).as_posix(),
    ):
        digest.update(path.relative_to(root).as_posix().encode("utf-8"))
        digest.update(b"\0")
        digest.update(path.read_bytes())
        digest.update(b"\0")
    return digest.hexdigest()


def _output_name(source_name: str) -> str:
    raw = str(source_name or "").strip() or "libro.epub"
    path = Path(raw)
    stem = path.stem if path.suffix.lower() == ".epub" else path.name
    return "%s.epub3.epub" % (stem or "libro")


def upgrade_epub2_bytes(
    data: bytes,
    name: str = "libro.epub",
    *,
    now: str | None = None,
    run_epubcheck: bool = False,
    epubcheck_jar: str | None = None,
    run_ace: bool = False,
    ace_path: str | None = None,
    epubcheck_timeout: int | str | None = None,
    ace_timeout: int | str | None = None,
) -> dict[str, Any]:
    """Convierte un EPUB 2.x en bytes a EPUB 3 sin tocar el original."""
    loaded = load_epub_bytes(data, name)
    try:
        return _upgrade_loaded(
            loaded,
            now=now,
            run_epubcheck=run_epubcheck,
            epubcheck_jar=epubcheck_jar,
            run_ace=run_ace,
            ace_path=ace_path,
            epubcheck_timeout=epubcheck_timeout,
            ace_timeout=ace_timeout,
        )
    finally:
        cleanup_loaded(loaded)


def upgrade_epub2_path(
    path: Path | str,
    *,
    now: str | None = None,
    run_epubcheck: bool = False,
    epubcheck_jar: str | None = None,
    run_ace: bool = False,
    ace_path: str | None = None,
    epubcheck_timeout: int | str | None = None,
    ace_timeout: int | str | None = None,
) -> dict[str, Any]:
    """Convierte un archivo EPUB 2.x del disco sin modificarlo."""
    loaded = load_epub_path(path)
    try:
        return _upgrade_loaded(
            loaded,
            now=now,
            run_epubcheck=run_epubcheck,
            epubcheck_jar=epubcheck_jar,
            run_ace=run_ace,
            ace_path=ace_path,
            epubcheck_timeout=epubcheck_timeout,
            ace_timeout=ace_timeout,
        )
    finally:
        cleanup_loaded(loaded)


def upgrade_epub2_folder(
    folder: Path | str,
    *,
    now: str | None = None,
    run_epubcheck: bool = False,
    epubcheck_jar: str | None = None,
    run_ace: bool = False,
    ace_path: str | None = None,
    epubcheck_timeout: int | str | None = None,
    ace_timeout: int | str | None = None,
) -> dict[str, Any]:
    """Convierte una carpeta EPUB 2.x expandida sobre una copia temporal."""
    source = Path(folder).expanduser().resolve()
    if not source.is_dir():
        raise EpubUpgradeError("No existe la carpeta EPUB: %s" % folder)
    copy_root = Path(tempfile.mkdtemp(prefix="epub2_upgrade_"))
    try:
        book_copy = copy_root / source.name
        shutil.copytree(source, book_copy)
        loaded = load_epub_folder(book_copy)
        return _upgrade_loaded(
            loaded,
            now=now,
            run_epubcheck=run_epubcheck,
            epubcheck_jar=epubcheck_jar,
            run_ace=run_ace,
            ace_path=ace_path,
            epubcheck_timeout=epubcheck_timeout,
            ace_timeout=ace_timeout,
        )
    finally:
        cleanup_temp_root(copy_root)


def save_upgraded_epub(
    result: dict[str, Any], path: Path | str, *, overwrite: bool = False
) -> Path:
    """Guarda el EPUB 3 convertido sin sobrescribir por defecto."""
    data = result.get("epub_bytes") if isinstance(result, dict) else None
    if not data:
        raise EpubUpgradeError("No hay EPUB 3 convertido que guardar.")
    return write_epub_file(data, path, overwrite=overwrite)


__all__ = [
    "EpubUpgradeError",
    "SCHEMA",
    "save_upgraded_epub",
    "upgrade_epub2_bytes",
    "upgrade_epub2_folder",
    "upgrade_epub2_path",
]
