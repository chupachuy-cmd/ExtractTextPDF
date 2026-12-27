"""Inventario de un EPUB existente para la auditoría.

Extrae, sin modificar nada, lo que el libro declara en el package document y
lo que realmente contienen sus documentos XHTML: metadatos, manifiesto, spine,
navegación, recursos, imágenes, tablas, MathML, enlaces, ARIA y semántica EPUB.
"""

from __future__ import annotations

import re
from collections import Counter
from pathlib import Path
from typing import Any

from lxml import etree, html as lxml_html

from epub_audit_loader import LoadedEpub
from epub_builder import EPUB_NS

EPUB_TYPE = "{%s}type" % EPUB_NS
XML_LANG = "{http://www.w3.org/XML/1998/namespace}lang"
_XHTML_MEDIA_TYPES = {"application/xhtml+xml", "text/html"}


def _epub_type(el) -> str:
    return (el.get(EPUB_TYPE) or el.get("epub:type") or "").strip()


def _normalize(text: str | None) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def _parse_opf(path: Path):
    return etree.parse(
        str(path),
        etree.XMLParser(resolve_entities=False, no_network=True),
    ).getroot()


def _parse_content(path: Path):
    """Parsea XHTML; si falla, intenta HTML tolerante."""
    try:
        return etree.parse(
            str(path),
            etree.XMLParser(resolve_entities=False, no_network=True),
        ).getroot()
    except Exception:  # noqa: BLE001
        try:
            return lxml_html.fromstring(
                path.read_text(encoding="utf-8", errors="replace")
            )
        except Exception:  # noqa: BLE001
            return None


def _meta_values(opf, properties: str) -> list[str]:
    values = []
    for el in opf.xpath(
        "//*[local-name()='metadata']/*[local-name()='meta'][@property=$prop]",
        prop=properties,
    ):
        text = _normalize(el.text)
        if text:
            values.append(text)
    return values


def _texts(opf, local_name: str) -> list[str]:
    result = []
    for el in opf.xpath(
        "//*[local-name()='metadata']/*[local-name()=$name]",
        name=local_name,
    ):
        text = _normalize(el.text)
        if text:
            result.append(text)
    return result


def _first(values: list[str]) -> str:
    return values[0] if values else ""


def _extract_metadata(opf, package_dir: Path) -> dict[str, Any]:
    unique_id = (opf.get("unique-identifier") or "").strip()
    identifiers = []
    unique_value = ""
    for el in opf.xpath(
        "//*[local-name()='metadata']/*[local-name()='identifier']"
    ):
        value = _normalize(el.text)
        if not value:
            continue
        identifiers.append(value)
        if unique_id and el.get("id") == unique_id:
            unique_value = value
    if not unique_value:
        unique_value = identifiers[0] if identifiers else ""

    subjects = _texts(opf, "subject")
    creators = _texts(opf, "creator")
    contributors = _texts(opf, "contributor")
    return {
        "title": _first(_texts(opf, "title")),
        "subtitle": "",
        "creators": creators,
        "contributors": contributors,
        "language": _first(_texts(opf, "language")),
        "languages": _texts(opf, "language"),
        "identifier": unique_value,
        "identifiers": identifiers,
        "publisher": _first(_texts(opf, "publisher")),
        "date": _first(_texts(opf, "date")),
        "rights": _first(_texts(opf, "rights")),
        "description": _first(_texts(opf, "description")),
        "subjects": subjects,
        "modified": _first(_meta_values(opf, "dcterms:modified")),
        "collection": _first(_meta_values(opf, "belongs-to-collection")),
        "isbn": next(
            (value for value in identifiers if "isbn" in value.lower()),
            "",
        ),
        "doi": next(
            (value for value in identifiers if "doi" in value.lower()),
            "",
        ),
        "metadata_file": package_dir.name,
    }


def _extract_claims(opf) -> dict[str, Any]:
    def values(prop: str) -> list[str]:
        return _meta_values(opf, prop)

    summary = _first(values("schema:accessibilitySummary"))
    return {
        "access_modes": values("schema:accessMode"),
        "access_mode_sufficient": values("schema:accessModeSufficient"),
        "accessibility_features": values("schema:accessibilityFeature"),
        "hazards": values("schema:accessibilityHazard"),
        "summary": summary,
        "conforms_to": values("dcterms:conformsTo"),
        "page_break_source": _first(values("pageBreakSource")),
        "rendition_layout": _first(values("rendition:layout")),
    }


def _count_range_nodes(root) -> int:
    count = 0
    for node in root.xpath("//*[local-name()='navPoint']"):
        count += 1
    return count


def _extract_navigation(
    manifest_items: list[dict[str, Any]],
    package_dir: Path,
) -> dict[str, Any]:
    navigation: dict[str, Any] = {
        "nav_href": "",
        "toc": False,
        "toc_source": "",
        "toc_entries": 0,
        "landmarks": False,
        "page_list": False,
        "page_list_entries": 0,
        "loi": False,
        "lot": False,
        "ncx": "",
        "ncx_entries": 0,
    }
    nav_item = next(
        (item for item in manifest_items if "nav" in item["properties"]),
        None,
    )
    if nav_item is not None:
        navigation["nav_href"] = nav_item["href"]
        nav_path = package_dir / nav_item["href"]
        if nav_path.is_file():
            root = _parse_content(nav_path)
            if root is not None:
                for nav in root.xpath("//*[local-name()='nav']"):
                    tokens = set(_epub_type(nav).split())
                    role = (nav.get("role") or "").strip()
                    if "toc" in tokens or role == "doc-toc" or (
                        not tokens and not role and not navigation["toc"]
                    ):
                        navigation["toc"] = True
                        navigation["toc_source"] = "nav"
                        navigation["toc_entries"] = len(
                            nav.xpath(".//*[local-name()='a'][@href]")
                        )
                    if "landmarks" in tokens:
                        navigation["landmarks"] = True
                    if "page-list" in tokens or role == "doc-pagelist":
                        navigation["page_list"] = True
                        navigation["page_list_entries"] = len(
                            nav.xpath(".//*[local-name()='a'][@href]")
                        )
                    if "loi" in tokens:
                        navigation["loi"] = True
                    if "lot" in tokens:
                        navigation["lot"] = True
    ncx_item = next(
        (
            item
            for item in manifest_items
            if item["media_type"] == "application/x-dtbncx+xml"
        ),
        None,
    )
    if ncx_item is not None:
        navigation["ncx"] = ncx_item["href"]
        ncx_path = package_dir / ncx_item["href"]
        if ncx_path.is_file():
            root = _parse_content(ncx_path)
            if root is not None:
                navigation["ncx_entries"] = _count_range_nodes(root)
                if not navigation["toc"] and navigation["ncx_entries"]:
                    navigation["toc"] = True
                    navigation["toc_source"] = "ncx"
                    navigation["toc_entries"] = navigation["ncx_entries"]
    return navigation


def _extract_content(
    items: list[dict[str, Any]],
    package_dir: Path,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    stats: dict[str, Any] = {
        "documents": 0,
        "documents_parsed": 0,
        "headings": {f"h{i}": 0 for i in range(1, 7)},
        "documents_without_h1": [],
        "images": 0,
        "images_with_alt": 0,
        "images_empty_alt": 0,
        "images_missing_alt": 0,
        "svg": 0,
        "figures": 0,
        "figcaptions": 0,
        "tables": 0,
        "tables_with_caption": 0,
        "tables_with_th": 0,
        "math": 0,
        "links_internal": 0,
        "links_external": 0,
        "pagebreaks": 0,
        "abbr": 0,
        "scripts": 0,
        "audio": 0,
        "video": 0,
        "epub_types": {},
        "aria_roles": {},
        "lang_parts": {},
    }
    documents: list[dict[str, Any]] = []
    epub_types: Counter[str] = Counter()
    roles: Counter[str] = Counter()
    lang_parts: Counter[str] = Counter()

    for item in items:
        if item["media_type"] not in _XHTML_MEDIA_TYPES:
            continue
        stats["documents"] += 1
        path = package_dir / item["href"]
        doc_info = {
            "href": item["href"],
            "id": item["id"],
            "in_spine": item["in_spine"],
            "properties": sorted(item["properties"]),
            "title": "",
            "h1": "",
            "language": "",
            "headings": 0,
        }
        if not path.is_file():
            documents.append(doc_info)
            continue
        root = _parse_content(path)
        if root is None:
            documents.append(doc_info)
            continue
        stats["documents_parsed"] += 1
        doc_lang = _normalize(root.get("lang") or root.get(XML_LANG))
        doc_info["language"] = doc_lang
        titles = root.xpath("//*[local-name()='title']")
        if titles:
            doc_info["title"] = _normalize("".join(titles[0].itertext()))

        heading_els = root.xpath(
            "//*[local-name()='h1' or local-name()='h2' or local-name()='h3'"
            " or local-name()='h4' or local-name()='h5' or local-name()='h6']"
        )
        doc_info["headings"] = len(heading_els)
        for heading in heading_els:
            tag = etree.QName(heading).localname.lower()
            stats["headings"][tag] += 1
            if tag == "h1" and not doc_info["h1"]:
                doc_info["h1"] = _normalize("".join(heading.itertext()))
        if not doc_info["h1"]:
            stats["documents_without_h1"].append(item["href"])

        for img in root.xpath("//*[local-name()='img']"):
            stats["images"] += 1
            alt = img.get("alt")
            if alt is None:
                stats["images_missing_alt"] += 1
            elif not alt.strip():
                stats["images_empty_alt"] += 1
            else:
                stats["images_with_alt"] += 1
            src = (img.get("src") or "").lower()
            if src.endswith(".svg"):
                stats["svg"] += 1
        stats["svg"] += len(root.xpath("//*[local-name()='svg']"))
        stats["figures"] += len(root.xpath("//*[local-name()='figure']"))
        stats["figcaptions"] += len(root.xpath("//*[local-name()='figcaption']"))

        for table in root.xpath("//*[local-name()='table']"):
            stats["tables"] += 1
            if table.xpath("./*[local-name()='caption']"):
                stats["tables_with_caption"] += 1
            if table.xpath(".//*[local-name()='th']"):
                stats["tables_with_th"] += 1

        stats["math"] += len(root.xpath("//*[local-name()='math']"))

        for link in root.xpath("//*[local-name()='a'][@href]"):
            href = (link.get("href") or "").strip()
            if not href:
                continue
            if href.startswith("#") or not re.match(
                r"^[A-Za-z][A-Za-z0-9+.-]*:", href
            ):
                stats["links_internal"] += 1
            else:
                stats["links_external"] += 1

        stats["abbr"] += len(root.xpath("//*[local-name()='abbr']"))
        stats["scripts"] += len(root.xpath("//*[local-name()='script']"))
        stats["audio"] += len(root.xpath("//*[local-name()='audio']"))
        stats["video"] += len(root.xpath("//*[local-name()='video']"))

        for el in root.iter():
            if not isinstance(el.tag, str):
                continue
            tokens = _epub_type(el).split()
            for token in tokens:
                epub_types[token] += 1
            role_value = el.get("role") or ""
            for token in role_value.split():
                roles[token] += 1
            if "pagebreak" in tokens or "doc-pagebreak" in role_value.split():
                stats["pagebreaks"] += 1
            lang = _normalize(el.get("lang") or el.get(XML_LANG))
            if lang and lang.lower() != doc_lang.lower():
                lang_parts[lang] += 1
        documents.append(doc_info)

    stats["epub_types"] = dict(sorted(epub_types.items()))
    stats["aria_roles"] = dict(sorted(roles.items()))
    stats["lang_parts"] = dict(sorted(lang_parts.items()))
    return stats, documents


def build_inventory(loaded: LoadedEpub) -> dict[str, Any]:
    """Construye el inventario completo del EPUB cargado."""
    opf = _parse_opf(loaded.opf_path)
    metadata = _extract_metadata(opf, loaded.package_dir)
    claims = _extract_claims(opf)

    manifest_items: list[dict[str, Any]] = []
    by_id: dict[str, dict[str, Any]] = {}
    media_types: Counter[str] = Counter()
    missing_files: list[str] = []
    for item in opf.xpath("//*[local-name()='manifest']/*[local-name()='item']"):
        item_id = (item.get("id") or "").strip()
        href = (item.get("href") or "").strip()
        media_type = (item.get("media-type") or "").strip()
        props = set((item.get("properties") or "").split())
        entry = {
            "id": item_id,
            "href": href,
            "media_type": media_type,
            "properties": props,
            "in_spine": False,
            "linear": True,
        }
        manifest_items.append(entry)
        if item_id:
            by_id[item_id] = entry
        media_types[media_type or "(sin tipo)"] += 1
        if href and not (loaded.package_dir / href).is_file():
            missing_files.append(href)

    spine: list[dict[str, Any]] = []
    for ref in opf.xpath("//*[local-name()='spine']/*[local-name()='itemref']"):
        idref = (ref.get("idref") or "").strip()
        linear = ref.get("linear") != "no"
        item = by_id.get(idref)
        if item is not None:
            item["in_spine"] = True
            item["linear"] = linear
        spine.append(
            {
                "idref": idref,
                "href": item["href"] if item else "",
                "media_type": item["media_type"] if item else "",
                "linear": linear,
            }
        )

    declared_paths = {
        (loaded.package_dir / item["href"]).resolve()
        for item in manifest_items
        if item["href"]
    }
    unlisted_files: list[str] = []
    if loaded.package_dir.is_dir():
        for path in loaded.package_dir.rglob("*"):
            if not path.is_file() or path.resolve() == loaded.opf_path.resolve():
                continue
            if path.resolve() not in declared_paths:
                unlisted_files.append(path.relative_to(loaded.package_dir).as_posix())

    navigation = _extract_navigation(manifest_items, loaded.package_dir)
    content, documents = _extract_content(manifest_items, loaded.package_dir)
    content["links_total"] = content["links_internal"] + content["links_external"]

    layout = "fixed" if claims.get("rendition_layout") == "pre-paginated" else "reflowable"
    modern = loaded.version.startswith("3")
    return {
        "package": {
            "version": loaded.version or "desconocida",
            "is_epub3": modern,
            "layout": layout,
            "opf": loaded.opf_rel,
        },
        "metadata": metadata,
        "manifest": {
            "items": len(manifest_items),
            "by_media_type": dict(sorted(media_types.items())),
            "missing_files": missing_files,
            "unlisted_files": unlisted_files,
        },
        "spine": spine,
        "spine_count": len(spine),
        "linear_documents": sum(1 for item in spine if item["linear"]),
        "navigation": navigation,
        "content": content,
        "documents": documents,
        "claims": claims,
        "resources": {
            "css": sorted(
                item["href"]
                for item in manifest_items
                if item["media_type"] == "text/css"
            ),
            "images": sorted(
                item["href"]
                for item in manifest_items
                if item["media_type"].startswith("image/")
            ),
            "fonts": sorted(
                item["href"]
                for item in manifest_items
                if item["media_type"].startswith("font/")
                or item["media_type"] in ("application/vnd.ms-opentype", "application/font-sfnt")
            ),
            "audio": sorted(
                item["href"]
                for item in manifest_items
                if item["media_type"].startswith("audio/")
            ),
            "video": sorted(
                item["href"]
                for item in manifest_items
                if item["media_type"].startswith("video/")
            ),
        },
    }
