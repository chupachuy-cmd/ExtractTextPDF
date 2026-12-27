"""Correcciones de contenido de bajo riesgo para EPUB 3 (fase 6).

Propone y aplica solo cambios mecánicos y revisables sobre documentos XHTML y
el manifiesto:

* ``lang``/``xml:lang`` coherentes en ``<html>``;
* ``<title>`` no vacío por documento;
* landmark ``<main>`` envolviendo el contenido de ``<body>``;
* nombre accesible (``aria-label``) en ``<nav>`` sin nombre;
* propiedad ``properties="mathml"`` en el manifiesto si hay MathML;
* normalización segura de términos ``epub:type`` deprecados;
* limpieza de ARIA inválida evidente (``aria-label`` vacío o roles
  desconocidos/abstractos);
* texto alternativo de imágenes sin ``alt``: **nunca se genera solo**, se
  propone como campo editable para que lo escriba una persona.

No reescribe encabezados, tablas ni estructura semántica profunda: esos
hallazgos quedan para revisión manual.
"""

from __future__ import annotations

import copy
import difflib
import posixpath
import re
from collections import Counter
from pathlib import Path
from typing import Any
from urllib.parse import unquote

from lxml import etree

from aria_validate import _ABSTRACT_ROLES, _ARIA_ROLES, _DPUB_ROLES
from epub_acronyms_fix import (
    apply_acronyms_to_document,
    build_glossary_xhtml,
)
from epub_semantics import (
    get_semantic,
    is_deprecated,
    replacement_for,
    role_for,
    validate_semantic,
)

XHTML_NS = "http://www.w3.org/1999/xhtml"
EPUB_NS = "http://www.idpf.org/2007/ops"
OPF_NS = "http://www.idpf.org/2007/opf"
OPF = "{%s}" % OPF_NS
XHTML = "{%s}" % XHTML_NS
EPUB_TYPE_ATTR = "{%s}type" % EPUB_NS
XML_LANG = "{http://www.w3.org/XML/1998/namespace}lang"
_XHTML_MEDIA_TYPES = {"application/xhtml+xml", "text/html"}
_BCP47_RE = re.compile(r"^[A-Za-z]{2,3}(?:-[A-Za-z0-9]{1,8})*$")


class ContentFixError(ValueError):
    """No se pudo analizar o aplicar una corrección de contenido."""


def _norm(text: str | None) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def _local(el) -> str:
    if not isinstance(el.tag, str):
        return ""
    try:
        return etree.QName(el).localname.lower()
    except Exception:  # noqa: BLE001
        return el.tag.lower()


def _text(el) -> str:
    return _norm("".join(el.itertext())) if el is not None else ""


def _valid_lang(value: str) -> bool:
    return bool(_BCP47_RE.match(_norm(value)))


def _parse_xhtml(path: Path):
    parser = etree.XMLParser(resolve_entities=False, no_network=True)
    return etree.parse(str(path), parser)


def _parse_opf_root(path: Path):
    parser = etree.XMLParser(resolve_entities=False, no_network=True)
    return etree.parse(str(path), parser).getroot()


def _opf_metadata_value(opf_root, local_name: str) -> str:
    for el in opf_root.xpath(
        "/*[local-name()='package']/*[local-name()='metadata']/*[local-name()=$name]",
        name=local_name,
    ):
        value = _text(el)
        if value:
            return value
    return ""


def _rel_file(loaded, path: Path, href: str) -> str:
    try:
        return path.resolve().relative_to(loaded.root.resolve()).as_posix()
    except Exception:  # noqa: BLE001
        return href


def _existing_glossary_href(loaded, opf_root) -> str:
    for item in opf_root.xpath(
        "/*[local-name()='package']/*[local-name()='manifest']/*[local-name()='item']"
    ):
        href = (item.get("href") or "").strip()
        media = (item.get("media-type") or "").strip().lower()
        if not href or media not in _XHTML_MEDIA_TYPES:
            continue
        path = loaded.package_dir / unquote(href)
        if not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            continue
        if 'type="glossary"' in text or "type='glossary'" in text:
            return href
    return ""


def _ordered_xhtml_items(loaded, opf_root) -> list[tuple[str, Path, str]]:
    """XHTML del manifiesto en orden de spine y después el resto."""
    items: list[dict[str, Any]] = []
    by_id: dict[str, dict[str, Any]] = {}
    for item in opf_root.xpath(
        "/*[local-name()='package']/*[local-name()='manifest']/*[local-name()='item']"
    ):
        media = (item.get("media-type") or "").strip().lower()
        href = (item.get("href") or "").strip()
        if not href or media not in _XHTML_MEDIA_TYPES:
            continue
        if re.match(r"^[A-Za-z][A-Za-z0-9+.-]*:", href):
            continue
        entry = {
            "id": (item.get("id") or "").strip(),
            "href": href,
            "path": (loaded.package_dir / unquote(href)).resolve(),
        }
        items.append(entry)
        if entry["id"]:
            by_id[entry["id"]] = entry
    ordered: list[dict[str, Any]] = []
    seen: set[str] = set()
    for ref in opf_root.xpath(
        "/*[local-name()='package']/*[local-name()='spine']/*[local-name()='itemref']"
    ):
        entry = by_id.get((ref.get("idref") or "").strip())
        if entry is not None and entry["href"] not in seen:
            ordered.append(entry)
            seen.add(entry["href"])
    for entry in items:
        if entry["href"] not in seen:
            ordered.append(entry)
            seen.add(entry["href"])
    result: list[tuple[str, Path, str]] = []
    for entry in ordered:
        path = entry["path"]
        if not path.is_file():
            continue
        try:
            path.relative_to(loaded.root.resolve())
        except ValueError:
            continue
        result.append(
            (entry["href"], path, _rel_file(loaded, path, entry["href"]))
        )
    return result


def _diff_serialized(before_bytes: bytes, after_bytes: bytes, *, max_chars: int = 1200) -> str:
    before = before_bytes.decode("utf-8", "replace").splitlines()
    after = after_bytes.decode("utf-8", "replace").splitlines()
    diff = "\n".join(
        difflib.unified_diff(
            before, after, fromfile="antes", tofile="después", lineterm=""
        )
    )
    if len(diff) > max_chars:
        diff = diff[:max_chars].rstrip() + "\n… (diff truncado)"
    return diff


def _acronym_summary(total_counts: Counter, doc_count: int) -> str:
    parts = [
        "%s (%d)" % (key, count)
        for key, count in total_counts.most_common(8)
    ]
    suffix = "…" if len(total_counts) > 8 else ""
    return "%d marca(s) de %d sigla(s) en %d documento(s): %s%s" % (
        sum(total_counts.values()),
        len(total_counts),
        doc_count,
        ", ".join(parts),
        suffix,
    )


def _manifest_items(loaded, opf_root) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for item in opf_root.xpath(
        "/*[local-name()='package']/*[local-name()='manifest']/*[local-name()='item']"
    ):
        media_type = (item.get("media-type") or "").strip().lower()
        href = (item.get("href") or "").strip()
        if not href or media_type not in _XHTML_MEDIA_TYPES:
            continue
        if re.match(r"^[A-Za-z][A-Za-z0-9+.-]*:", href):
            continue
        path = (loaded.package_dir / unquote(href)).resolve()
        try:
            path.relative_to(loaded.root.resolve())
        except ValueError:
            continue
        items.append(
            {
                "item": item,
                "id": (item.get("id") or "").strip(),
                "href": href,
                "path": path,
                "media_type": media_type,
                "properties": [
                    token
                    for token in (item.get("properties") or "").split()
                    if token
                ],
            }
        )
    return items


def _html_element(root):
    if _local(root) == "html":
        return root
    found = root.xpath("//*[local-name()='html']")
    return found[0] if found else None


def _lang_plan(root, book_language: str) -> dict[str, Any] | None:
    html = _html_element(root)
    if html is None:
        return {"manual": "El documento no tiene elemento <html>."}
    lang_raw = _norm(html.get("lang"))
    xml_raw = _norm(html.get(XML_LANG))
    lang_ok = _valid_lang(lang_raw)
    xml_ok = _valid_lang(xml_raw)
    bodies = root.xpath("//*[local-name()='body']")
    body = bodies[0] if bodies else None
    body_lang = _norm(body.get("lang")) if body is not None else ""
    body_xml = _norm(body.get(XML_LANG)) if body is not None else ""
    if lang_ok:
        target = lang_raw
    elif xml_ok:
        target = xml_raw
    elif _valid_lang(body_lang):
        target = body_lang
    elif _valid_lang(body_xml):
        target = body_xml
    elif _valid_lang(book_language):
        target = _norm(book_language)
    else:
        return {
            "manual": "No se pudo deducir el idioma del documento ni del libro."
        }
    html_ok = (
        lang_raw == target
        and xml_raw == target
    )
    body_values = [value for value in (body_lang, body_xml) if value]
    body_ok = all(
        _valid_lang(value) and value == target for value in body_values
    )
    if html_ok and body_ok:
        return None
    return {
        "target": target,
        "set_lang": lang_raw != target,
        "set_xml": xml_raw != target,
        "value": 'lang="%s" xml:lang="%s"' % (target, target),
    }


def _apply_lang(html, target: str, root=None) -> bool:
    if html is None or not _valid_lang(target):
        return False
    changed = False
    if _norm(html.get("lang")) != target:
        html.set("lang", target)
        changed = True
    if _norm(html.get(XML_LANG)) != target:
        html.set(XML_LANG, target)
        changed = True
    if root is not None:
        for body in root.xpath("//*[local-name()='body']"):
            has_language = bool(
                _norm(body.get("lang")) or _norm(body.get(XML_LANG))
            )
            if not has_language:
                continue
            if _norm(body.get("lang")) != target:
                body.set("lang", target)
                changed = True
            if _norm(body.get(XML_LANG)) != target:
                body.set(XML_LANG, target)
                changed = True
    return changed


def _title_plan(root, fallback_title: str, href: str) -> dict[str, Any] | None:
    head = None
    heads = root.xpath("//*[local-name()='head']")
    if heads:
        head = heads[0]
    if head is not None:
        titles = head.xpath("./*[local-name()='title']")
        if titles and _text(titles[0]):
            return None
    candidate = ""
    headings = root.xpath(
        "//*[local-name()='h1' or local-name()='h2' or local-name()='h3' "
        "or local-name()='h4' or local-name()='h5' or local-name()='h6']"
    )
    for heading in headings:
        text = _text(heading)
        if text:
            candidate = text
            break
    if not candidate:
        candidate = _norm(fallback_title)
    if not candidate:
        candidate = Path(href).stem.replace("_", " ").replace("-", " ").strip()
    if not candidate:
        candidate = "Documento"
    return {"title": candidate}


def _apply_title(root, title: str) -> bool:
    title = _norm(title)
    if not title:
        return False
    heads = root.xpath("//*[local-name()='head']")
    if heads:
        head = heads[0]
        titles = head.xpath("./*[local-name()='title']")
        if titles:
            target = titles[0]
            if _text(target) == title:
                return False
            for child in list(target):
                target.remove(child)
            target.text = title
            return True
    else:
        html = _html_element(root)
        if html is None:
            return False
        ns = XHTML_NS
        if isinstance(html.tag, str) and html.tag.startswith("{"):
            ns = html.tag[1:].split("}", 1)[0]
        head = etree.Element("{%s}head" % ns)
        html.insert(0, head)
    ns = XHTML_NS
    if isinstance(head.tag, str) and head.tag.startswith("{"):
        ns = head.tag[1:].split("}", 1)[0]
    title_el = etree.SubElement(head, "{%s}title" % ns)
    title_el.text = title
    return True


def _main_plan(root) -> dict[str, Any] | None:
    if root.xpath("//*[local-name()='main'] | //*[@role='main']"):
        return None
    body = root.xpath("//*[local-name()='body']")
    if not body:
        return {"manual": "El documento no tiene <body> donde insertar <main>."}
    return {"value": "Envolver el contenido de <body> en <main>"}


def _apply_main(root) -> bool:
    if root.xpath("//*[local-name()='main'] | //*[@role='main']"):
        return False
    bodies = root.xpath("//*[local-name()='body']")
    if not bodies:
        return False
    body = bodies[0]
    ns = XHTML_NS
    if isinstance(body.tag, str) and body.tag.startswith("{"):
        ns = body.tag[1:].split("}", 1)[0]
    main = etree.Element("{%s}main" % ns)
    main.text = body.text
    body.text = None
    for child in list(body):
        body.remove(child)
        main.append(child)
    body.append(main)
    return True


def _lang_base(language: str) -> str:
    return _norm(language).split("-")[0].lower() if language else ""


def _nav_label(tokens: list[str], language: str) -> str:
    base = _lang_base(language)
    if base == "en":
        labels = {
            "toc": "Table of contents",
            "landmarks": "Landmarks",
            "page-list": "Page list",
            "loi": "List of illustrations",
            "lot": "List of tables",
            "loa": "List of audio",
            "lov": "List of video",
        }
        return next((labels[t] for t in tokens if t in labels), "Navigation")
    labels = {
        "toc": "Índice",
        "landmarks": "Puntos de referencia",
        "page-list": "Lista de páginas",
        "loi": "Índice de ilustraciones",
        "lot": "Índice de tablas",
        "loa": "Índice de audio",
        "lov": "Índice de vídeo",
    }
    return next((labels[t] for t in tokens if t in labels), "Navegación")


def _nav_has_name(nav) -> bool:
    if (
        _norm(nav.get("aria-label"))
        or _norm(nav.get("aria-labelledby"))
        or _norm(nav.get("title"))
    ):
        return True
    return bool(
        nav.xpath(
            ".//*[local-name()='h1' or local-name()='h2' or local-name()='h3' "
            "or local-name()='h4' or local-name()='h5' or local-name()='h6']"
        )
    )


def _epub_type_tokens(el) -> tuple[str, list[str]]:
    if EPUB_TYPE_ATTR in el.attrib:
        return EPUB_TYPE_ATTR, (el.get(EPUB_TYPE_ATTR) or "").split()
    if "epub:type" in el.attrib:
        return "epub:type", (el.get("epub:type") or "").split()
    return "", []


def _nav_plan(root, language: str) -> dict[str, Any] | None:
    labels: list[tuple[Any, str]] = []
    for nav in root.xpath("//*[local-name()='nav']"):
        if nav.get("hidden") is not None:
            continue
        if _nav_has_name(nav):
            continue
        _, tokens = _epub_type_tokens(nav)
        labels.append((nav, _nav_label(tokens, language)))
    if not labels:
        return None
    unique_labels = list(dict.fromkeys(label for _, label in labels))
    if len(unique_labels) == 1:
        value = 'title="%s"' % unique_labels[0]
    else:
        value = "; ".join('title="%s"' % label for label in unique_labels)
    return {"labels": unique_labels, "value": value}


def _apply_nav_labels(root, language: str) -> list[tuple[str, str]]:
    applied: list[tuple[str, str]] = []
    for nav in root.xpath("//*[local-name()='nav']"):
        if nav.get("hidden") is not None:
            continue
        if _nav_has_name(nav):
            continue
        _, tokens = _epub_type_tokens(nav)
        label = _nav_label(tokens, language)
        nav.set("title", label)
        applied.append(("nav", label))
    return applied


def _safe_epub_type_replacement(token: str, tag: str) -> str:
    if not is_deprecated(token):
        return ""
    replacement = replacement_for(token)
    if not replacement:
        return ""
    try:
        problems = validate_semantic(replacement, tag, "xhtml")
    except Exception:  # noqa: BLE001
        return ""
    return "" if problems else replacement


def _epub_type_plan(root) -> tuple[dict[str, Any] | None, list[str]]:
    pairs: list[tuple[str, str]] = []
    unsafe: list[str] = []
    seen_pairs: set[tuple[str, str]] = set()
    seen_unsafe: set[str] = set()
    for el in root.iter():
        if not isinstance(el.tag, str):
            continue
        attr_name, tokens = _epub_type_tokens(el)
        if not attr_name or not tokens:
            continue
        tag = _local(el)
        for token in tokens:
            if not is_deprecated(token):
                continue
            replacement = _safe_epub_type_replacement(token, tag)
            if replacement:
                pair = (token, replacement)
                if pair not in seen_pairs:
                    seen_pairs.add(pair)
                    pairs.append(pair)
            elif token not in seen_unsafe:
                seen_unsafe.add(token)
                unsafe.append(token)
    if not pairs:
        return None, unsafe
    description = ", ".join("%s → %s" % pair for pair in pairs)
    return {"pairs": pairs, "value": description}, unsafe


def _apply_epub_types(root) -> list[tuple[str, str]]:
    applied: list[tuple[str, str]] = []
    for el in root.iter():
        if not isinstance(el.tag, str):
            continue
        attr_name, tokens = _epub_type_tokens(el)
        if not attr_name or not tokens:
            continue
        tag = _local(el)
        new_tokens: list[str] = []
        changed = False
        for token in tokens:
            replacement = _safe_epub_type_replacement(token, tag)
            if replacement:
                if (token, replacement) not in applied:
                    applied.append((token, replacement))
                if not new_tokens or new_tokens[-1] != replacement:
                    new_tokens.append(replacement)
                changed = True
            else:
                new_tokens.append(token)
        if changed:
            # Elimina duplicados conservando el orden.
            deduped: list[str] = []
            for token in new_tokens:
                if token not in deduped:
                    deduped.append(token)
            el.set(attr_name, " ".join(deduped))
    return applied


def _apply_semantic_roles(root, language: str = "es") -> list[dict[str, str]]:
    """Añade el rol ARIA/DPUB-ARIA que corresponde a cada epub:type."""
    base = _lang_base(language)
    applied: list[dict[str, str]] = []
    for el in root.iter():
        if not isinstance(el.tag, str):
            continue
        attr_name, tokens = _epub_type_tokens(el)
        if not attr_name or not tokens:
            continue
        if (el.get("role") or "").strip():
            continue
        tag = _local(el)
        for token in tokens:
            role = role_for(token, tag)
            if not role:
                continue
            if role in ("doc-endnotes", "doc-bibliography") and not el.xpath(
                ".//*[local-name()='ol' or local-name()='ul']"
            ):
                continue
            if role == "doc-pagebreak":
                title = _norm(el.get("title"))
                has_name = bool(
                    _norm(el.get("aria-label"))
                    or _norm(el.get("aria-labelledby"))
                    or title
                    or _text(el)
                )
                if not has_name:
                    continue
                el.set("role", role)
                info = {
                    "term": token,
                    "role": role,
                    "element": tag,
                    "id": (el.get("id") or "").strip(),
                }
                if title and not re.match(r"^(p[aá]gina|page)\b", title, re.I):
                    new_title = ("Page %s" if base == "en" else "Página %s") % title
                    el.set("title", new_title)
                    info["title"] = new_title
                applied.append(info)
                break
            el.set("role", role)
            applied.append(
                {
                    "term": token,
                    "role": role,
                    "element": tag,
                    "id": (el.get("id") or "").strip(),
                }
            )
            break
    return applied


def _apply_semantic_type_cleanup(root) -> list[dict[str, Any]]:
    """Retira términos epub:type conocidos pero no permitidos en el elemento."""
    applied: list[dict[str, Any]] = []
    for el in root.iter():
        if not isinstance(el.tag, str):
            continue
        attr_name, tokens = _epub_type_tokens(el)
        if not attr_name or not tokens:
            continue
        tag = _local(el)
        kept: list[str] = []
        removed: list[str] = []
        for token in tokens:
            semantic = get_semantic(token)
            if semantic is None or is_deprecated(token):
                kept.append(token)
                continue
            problems = validate_semantic(token, tag, "xhtml")
            if problems:
                removed.append(token)
            else:
                kept.append(token)
        if not removed:
            continue
        if kept:
            el.set(attr_name, " ".join(dict.fromkeys(kept)))
        else:
            el.attrib.pop(attr_name, None)
        applied.append(
            {
                "element": tag,
                "terms": removed,
                "id": (el.get("id") or "").strip(),
            }
        )
    return applied


def _semantic_roles_summary(
    applied_by_doc: dict[str, list[dict[str, str]]]
) -> str:
    counts: Counter[str] = Counter()
    for actions in applied_by_doc.values():
        for action in actions:
            counts["%s→%s" % (action["term"], action["role"])] += 1
    parts = ["%s (%d)" % item for item in counts.most_common(8)]
    return "%d rol(es) añadido(s) en %d documento(s): %s" % (
        sum(counts.values()),
        len(applied_by_doc),
        ", ".join(parts),
    )


def _semantic_types_summary(
    applied_by_doc: dict[str, list[dict[str, Any]]]
) -> str:
    counts: Counter[str] = Counter()
    for actions in applied_by_doc.values():
        for action in actions:
            for term in action.get("terms") or []:
                counts[term] += 1
    parts = ["%s (%d)" % item for item in counts.most_common(8)]
    return "%d término(s) epub:type no permitido(s) retirado(s) en %d documento(s): %s" % (
        sum(counts.values()),
        len(applied_by_doc),
        ", ".join(parts),
    )


def _collect_pagebreaks(open_root) -> list[dict[str, str]]:
    items: list[dict[str, str]] = []
    seen: set[str] = set()
    for href, path, _file_name in open_root.items:
        try:
            root = open_root(href, path)
        except Exception:  # noqa: BLE001
            continue
        for el in root.iter():
            if not isinstance(el.tag, str):
                continue
            _attr, tokens = _epub_type_tokens(el)
            if "pagebreak" not in tokens:
                continue
            page_id = (el.get("id") or "").strip()
            if not page_id:
                continue
            target = "%s#%s" % (href, page_id)
            if target in seen:
                continue
            seen.add(target)
            label = (
                _norm(el.get("title"))
                or _norm(el.get("aria-label"))
                or _text(el)
                or page_id
            )
            label = re.sub(r"^(p[aá]gina|page)\s+", "", label, flags=re.I)
            items.append({"href": href, "id": page_id, "target": target, "label": label})
    return items


class _RootOpener:
    def __init__(self, items, opener):
        self.items = items
        self._opener = opener

    def __call__(self, href: str, path: Path):
        return self._opener(href, path)


def _nav_target(raw_href: str, nav_href: str) -> str:
    raw_href = (raw_href or "").strip()
    if not raw_href or re.match(r"^[A-Za-z][A-Za-z0-9+.-]*:", raw_href):
        return raw_href
    path_part, sep, fragment = raw_href.partition("#")
    nav_dir = posixpath.dirname(nav_href)
    decoded = unquote(path_part)
    if decoded:
        target_path = posixpath.normpath(posixpath.join(nav_dir, decoded))
    else:
        target_path = nav_href
    return target_path + ("#" + fragment if sep else "")


def _href_from_nav(target: str, nav_href: str) -> str:
    path_part, sep, fragment = target.partition("#")
    nav_dir = posixpath.dirname(nav_href)
    if nav_dir:
        rel = posixpath.relpath(path_part, nav_dir)
    else:
        rel = path_part
    from urllib.parse import quote

    rel = quote(rel, safe="/-._~")
    return rel + ("#" + fragment if sep else "")


def _find_page_list_nav(open_root) -> tuple[str, Any, Any] | None:
    for href, path, _file_name in open_root.items:
        try:
            root = open_root(href, path)
        except Exception:  # noqa: BLE001
            continue
        for nav in root.xpath("//*[local-name()='nav']"):
            _attr, tokens = _epub_type_tokens(nav)
            if "page-list" in tokens:
                return href, root, nav
    return None


def _repair_page_list_root(root, nav_href: str, pagebreaks, nav=None) -> dict[str, Any] | None:
    if not pagebreaks or nav is None:
        return None
    ols = nav.xpath("./*[local-name()='ol']")
    ol = ols[0] if ols else None
    existing: list[dict[str, str]] = []
    if ol is not None:
        for link in ol.xpath("./*[local-name()='li']/*[local-name()='a'][@href]"):
            raw_href = (link.get("href") or "").strip()
            existing.append(
                {
                    "target": _nav_target(raw_href, nav_href),
                    "raw_href": raw_href,
                    "text": _norm("".join(link.itertext())),
                }
            )
    valid_targets = {item["target"] for item in pagebreaks}
    labels: dict[str, str] = {}
    broken = 0
    for item in existing:
        if item["target"] in valid_targets:
            labels.setdefault(item["target"], item["text"] or "—")
        else:
            broken += 1
    order: list[dict[str, str]] = []
    seen: set[str] = set()
    for pb in pagebreaks:
        if pb["target"] in seen:
            continue
        seen.add(pb["target"])
        order.append(pb)
    missing = [pb for pb in order if pb["target"] not in labels]
    if not missing and not broken:
        return None
    if ol is None:
        ol = etree.SubElement(nav, XHTML + "ol")
    for child in list(ol):
        ol.remove(child)
    ol.text = None
    for pb in order:
        li = etree.SubElement(ol, XHTML + "li")
        a = etree.SubElement(li, XHTML + "a", href=_href_from_nav(pb["target"], nav_href))
        a.text = labels.get(pb["target"]) or pb["label"] or pb["id"]
    return {"added": len(missing), "removed": broken, "total": len(order)}


def _page_list_summary(result: dict[str, Any]) -> str:
    return (
        "page-list reparado: %d enlace(s) añadido(s), %d roto(s) retirado(s), "
        "%d salto(s) de página referenciado(s)"
        % (result.get("added", 0), result.get("removed", 0), result.get("total", 0))
    )


_SR_ONLY_STYLE = (
    "position:absolute;width:1px;height:1px;margin:-1px;padding:0;"
    "overflow:hidden;clip:rect(0 0 0 0);white-space:nowrap;border:0;"
)
_AMBIGUOUS_LINK_RE = re.compile(r"^[\d*†‡]+$")
_CHAPTER_LABEL_RE = re.compile(
    r"^(cap[ií]tulo|parte|anexo|ap[eé]ndice|secci[oó]n|libro)\b", re.I
)


def _tr(es: str, en: str, language: str) -> str:
    return en if _lang_base(language) == "en" else es


def _label_mapping() -> dict[str, tuple[str, str]]:
    return {
        "cover": ("Portada", "Cover"),
        "portada": ("Portada", "Cover"),
        "contra": ("Contraportada", "Back cover"),
        "contraportada": ("Contraportada", "Back cover"),
        "portadilla": ("Portadilla", "Half-title page"),
        "titlepage": ("Portada", "Title page"),
        "legal": ("Página legal", "Legal page"),
        "creditos": ("Créditos", "Credits"),
        "créditos": ("Créditos", "Credits"),
        "indice": ("Índice", "Contents"),
        "índice": ("Índice", "Contents"),
        "toc": ("Índice", "Contents"),
    }


def _suggest_page_label(root, href: str, language: str) -> str:
    mapping = _label_mapping()
    imgs = root.xpath("//*[local-name()='img']")
    src = (imgs[0].get("src") or "").strip() if imgs else ""
    stem = Path(unquote(src)).stem.lower() if src else ""
    if not stem or stem in ("cover", "image"):
        stem = Path(unquote(href)).stem.lower()
    if stem in mapping:
        return mapping[stem][1 if _lang_base(language) == "en" else 0]
    if stem.isdigit():
        return _tr("Página %s", "Page %s", language) % stem
    titles = root.xpath(
        "//*[local-name()='head']/*[local-name()='title']"
    )
    title = _text(titles[0]) if titles else ""
    if title and title.lower() not in ("cover", "portada", "title", "document"):
        return title
    return _tr("Documento", "Document", language)


def _caption_label_for_image(img, href: str, language: str) -> str:
    mapping = _label_mapping()
    src = (img.get("src") or "").strip()
    stem = Path(unquote(src)).stem.lower() if src else Path(unquote(href)).stem.lower()
    if stem in mapping:
        return mapping[stem][1 if _lang_base(language) == "en" else 0]
    if stem.isdigit():
        return _tr("Página %s", "Page %s", language) % stem
    alt = _norm(img.get("alt"))
    if alt and alt.lower() not in ("cover", "contra", "portadilla") and not alt.isdigit():
        return alt
    return _tr("Imagen", "Image", language)


def _apply_heading_fixes(root, href: str, language: str) -> list[dict[str, str]]:
    applied: list[dict[str, str]] = []
    headings = root.xpath(
        "//*[local-name()='h1' or local-name()='h2' or local-name()='h3' "
        "or local-name()='h4' or local-name()='h5' or local-name()='h6']"
    )
    h1s = [h for h in headings if _local(h) == "h1"]
    if not h1s:
        text = _suggest_page_label(root, href, language)
        containers = root.xpath("//*[local-name()='main']")
        if not containers:
            containers = root.xpath("//*[local-name()='body']")
        if not containers:
            return applied
        container = containers[0]
        ns = _abbr_namespace_fix(root)
        h1 = etree.Element("{%s}h1" % ns if ns else "h1")
        h1.set("style", _SR_ONLY_STYLE)
        h1.text = text
        container.insert(0, h1)
        applied.append(
            {"kind": "add_hidden_h1", "text": text, "element": "h1"}
        )
        return applied
    first_h1 = h1s[0]
    for heading in headings:
        if heading is first_h1:
            break
        local = _local(heading)
        text = _text(heading)
        if local == "h1":
            continue
        if not _CHAPTER_LABEL_RE.match(text):
            continue
        ns = _abbr_namespace_fix(root)
        new_tag = "{%s}p" % ns if ns else "p"
        replacement = etree.Element(new_tag)
        for key, value in heading.attrib.items():
            replacement.set(key, value)
        replacement.text = heading.text
        for child in list(heading):
            heading.remove(child)
            replacement.append(child)
        parent = heading.getparent()
        if parent is None:
            continue
        index = parent.index(heading)
        parent.remove(heading)
        parent.insert(index, replacement)
        applied.append(
            {
                "kind": "demote_heading",
                "from": local,
                "to": "p",
                "text": text,
            }
        )
    return applied


def _abbr_namespace_fix(root) -> str:
    tag = root.tag
    if isinstance(tag, str) and tag.startswith("{"):
        return tag[1:].split("}", 1)[0]
    return ""


def _apply_figure_fixes(root, href: str, language: str) -> list[dict[str, str]]:
    applied: list[dict[str, str]] = []
    for figure in root.xpath("//*[local-name()='figure']"):
        imgs = figure.xpath(".//*[local-name()='img']")
        if not imgs:
            continue
        img = imgs[0]
        if figure.xpath("./*[local-name()='figcaption']"):
            continue
        caption_text = _caption_label_for_image(img, href, language)
        ns = _abbr_namespace_fix(root)
        caption = etree.SubElement(
            figure, "{%s}figcaption" % ns if ns else "figcaption"
        )
        caption.text = caption_text
        action = {"caption": caption_text, "src": (img.get("src") or "")}
        alt = _norm(img.get("alt"))
        src_stem = Path(unquote(img.get("src") or "")).stem.lower()
        if alt and (
            alt.isdigit()
            or alt.lower() in ("cover", "contra", "portadilla", "portada")
            or alt.lower() == src_stem
        ):
            if alt.isdigit():
                new_alt = _tr("Página escaneada %s", "Scanned page %s", language) % alt
            elif alt.lower() == "cover" or alt.lower() == "portada":
                new_alt = _tr("Portada del libro", "Book cover", language)
            elif alt.lower() == "contra":
                new_alt = _tr("Contraportada del libro", "Back cover", language)
            elif alt.lower() == "portadilla":
                new_alt = _tr("Imagen de portadilla", "Half-title page image", language)
            else:
                new_alt = caption_text
            if new_alt.casefold() == caption_text.casefold():
                new_alt = _tr(
                    "Imagen de %s", "Image of %s", language
                ) % caption_text.lower()
            img.set("alt", new_alt)
            action["alt"] = new_alt
        applied.append(action)
    return applied


def _apply_section_unwrap(root) -> list[dict[str, Any]]:
    unwrapped: list[dict[str, Any]] = []
    for section in list(root.xpath("//*[local-name()='section']")):
        if (
            _norm(section.get("aria-label"))
            or _norm(section.get("aria-labelledby"))
            or _norm(section.get("title"))
            or section.xpath(
                ".//*[local-name()='h1' or local-name()='h2' or local-name()='h3' "
                "or local-name()='h4' or local-name()='h5' or local-name()='h6']"
            )
        ):
            continue
        children = [c for c in section if isinstance(c.tag, str)]
        if not children:
            continue
        if not all(
            _local(child) == "figure"
            or (
                _local(child) == "span"
                and "pagebreak" in _epub_type_tokens(child)[1]
            )
            for child in children
        ):
            continue
        parent = section.getparent()
        if parent is None:
            continue
        index = parent.index(section)
        moved = [_local(child) for child in children]
        for offset, child in enumerate(children):
            section.remove(child)
            parent.insert(index + offset, child)
        parent.remove(section)
        unwrapped.append({"removed": "section", "moved": moved})
    return unwrapped


def _apply_link_names(root, language: str) -> list[dict[str, str]]:
    applied: list[dict[str, str]] = []
    ns = _abbr_namespace_fix(root)
    tag_name = "{%s}span" % ns if ns else "span"
    for link in root.xpath("//*[local-name()='a'][@href]"):
        if len(link):
            continue
        text = _norm(link.text)
        if not text or not _AMBIGUOUS_LINK_RE.match(text):
            continue
        href = (link.get("href") or "").strip()
        classes = set((link.get("class") or "").lower().split())
        fragment = href.partition("#")[2].lower()
        link_id = (link.get("id") or "").lower()
        prefix = ""
        navs = link.xpath("ancestor::*[local-name()='nav'][1]")
        if navs and "page-list" in _epub_type_tokens(navs[0])[1]:
            prefix = _tr("Página ", "Page ", language)
        elif "footnote-anchor" in classes or fragment.endswith("-backlink"):
            prefix = _tr("Volver a la nota ", "Back to note ", language)
        elif (
            "footnote-link" in classes
            or link_id.endswith("-backlink")
            or (fragment.startswith("footnote-") and not fragment.endswith("-backlink"))
        ):
            prefix = _tr("Nota ", "Note ", language)
        else:
            continue
        link.text = None
        hidden = etree.SubElement(link, tag_name)
        hidden.set("style", _SR_ONLY_STYLE)
        hidden.text = prefix
        hidden.tail = text
        applied.append(
            {"href": href, "visible": text, "accessible_name": prefix + text}
        )
    return applied


def _apply_cover_image_fix(opf_root) -> dict[str, Any] | None:
    manifests = opf_root.xpath(
        "/*[local-name()='package']/*[local-name()='manifest']"
    )
    if not manifests:
        return None
    manifest = manifests[0]
    items = manifest.xpath("./*[local-name()='item']")
    if any("cover-image" in (item.get("properties") or "").split() for item in items):
        return None
    candidate = None
    legacy = opf_root.xpath(
        "/*[local-name()='package']/*[local-name()='metadata']/*[local-name()='meta'][@name='cover']/@content"
    )
    if legacy:
        legacy_id = str(legacy[0]).strip()
        candidate = next(
            (item for item in items if (item.get("id") or "").strip() == legacy_id),
            None,
        )
    if candidate is None:
        for item in items:
            media = (item.get("media-type") or "").strip().lower()
            href = (item.get("href") or "").strip().lower()
            item_id = (item.get("id") or "").strip().lower()
            if not media.startswith("image/"):
                continue
            if "cover" in href or "portada" in href or item_id in ("cover", "cover-image"):
                candidate = item
                break
    if candidate is None:
        return None
    before = " ".join(
        token for token in (candidate.get("properties") or "").split() if token
    )
    props = before.split()
    props.append("cover-image")
    candidate.set("properties", " ".join(props))
    return {
        "id": (candidate.get("id") or "").strip(),
        "href": (candidate.get("href") or "").strip(),
        "before": before,
        "after": " ".join(props),
    }


def _repair_broken_anchors(roots: dict[str, Any]) -> list[dict[str, str]]:
    """Asigna ids faltantes a encabezados que corresponden a enlaces rotos."""
    actions: list[dict[str, str]] = []
    ids_by_href: dict[str, set[str]] = {}
    headings_by_href: dict[str, list[Any]] = {}
    for href, root in roots.items():
        ids = {
            (el.get("id") or "").strip()
            for el in root.iter()
            if isinstance(el.tag, str) and (el.get("id") or "").strip()
        }
        ids_by_href[href] = ids
        headings_by_href[href] = root.xpath(
            "//*[local-name()='h1' or local-name()='h2' or local-name()='h3' "
            "or local-name()='h4' or local-name()='h5' or local-name()='h6']"
        )
    for source_href, root in roots.items():
        for link in root.xpath("//*[local-name()='a'][@href]"):
            raw_href = (link.get("href") or "").strip()
            if not raw_href or raw_href.startswith("#") or re.match(
                r"^[A-Za-z][A-Za-z0-9+.-]*:", raw_href
            ):
                continue
            path_part, sep, fragment = raw_href.partition("#")
            if not sep or not fragment:
                continue
            target_href = posixpath.normpath(
                posixpath.join(posixpath.dirname(source_href), unquote(path_part))
            )
            if target_href not in roots:
                continue
            if fragment in ids_by_href[target_href]:
                continue
            link_text = _norm("".join(link.itertext()))
            fragment_number = ""
            match = re.match(r"^x(\d+(?:\.\d+)*)$", fragment, re.I)
            if match:
                fragment_number = match.group(1)
            chosen = None
            for heading in headings_by_href[target_href]:
                if (heading.get("id") or "").strip():
                    continue
                heading_text = _text(heading)
                if not heading_text:
                    continue
                if link_text and (
                    heading_text.casefold() == link_text.casefold()
                    or link_text.casefold().startswith(heading_text.casefold())
                    or heading_text.casefold().startswith(link_text.casefold())
                ):
                    chosen = heading
                    break
                if fragment_number and re.match(
                    r"^%s(?:\.|\s|$)" % re.escape(fragment_number), heading_text
                ):
                    chosen = heading
                    break
            if chosen is None:
                continue
            if fragment in ids_by_href[target_href]:
                continue
            chosen.set("id", fragment)
            ids_by_href[target_href].add(fragment)
            actions.append(
                {
                    "target": "%s#%s" % (target_href, fragment),
                    "element": _local(chosen),
                    "heading": _text(chosen),
                }
            )
    return actions


def _broken_anchors_summary(actions: list[dict[str, str]]) -> str:
    parts = [
        "%s → id=%s en <%s>" % (a["target"], a["target"].split("#", 1)[1], a["element"])
        for a in actions[:6]
    ]
    return "%d ancla(s) reparada(s): %s" % (len(actions), "; ".join(parts))


def _is_html5_doctype(doctype: str) -> bool:
    return _norm(doctype).lower() == "<!doctype html>"


def _apply_table_fixes(root, language: str = "es") -> list[dict[str, Any]]:
    applied: list[dict[str, Any]] = []
    ns = _abbr_namespace_fix(root)
    xhtml = "{%s}" % ns if ns else ""
    tables = list(root.xpath("//*[local-name()='table']"))
    for table_index, table in enumerate(tables, start=1):
        rows = table.xpath(".//*[local-name()='tr']")
        cells = (
            rows[0].xpath("./*[local-name()='td' or local-name()='th']")
            if rows
            else []
        )
        # Tabla de maquetación de una sola celda: se sustituye por un div.
        if len(rows) == 1 and len(cells) == 1:
            cell = cells[0]
            parent = table.getparent()
            if parent is None:
                continue
            div = etree.Element(xhtml + "div")
            div.set("class", "table-layout")
            div.tail = table.tail
            for child in list(cell):
                cell.remove(child)
                div.append(child)
            if _norm(cell.text):
                p = etree.SubElement(div, xhtml + "p")
                p.text = _norm(cell.text)
            index = parent.index(table)
            parent.remove(table)
            parent.insert(index, div)
            applied.append(
                {"kind": "layout_unwrapped", "id": table.get("id") or ""}
            )
            continue
        if not table.xpath("./*[local-name()='caption']"):
            caption_text = ""
            caption_sibling = None
            for direction in ("next", "prev"):
                sibling = (
                    table.getnext() if direction == "next" else table.getprevious()
                )
                steps = 0
                while sibling is not None and steps < 2:
                    if isinstance(sibling.tag, str):
                        text = _norm("".join(sibling.itertext()))
                        if text:
                            if re.match(r"^(tabla|table)\b", text, re.I):
                                caption_text = text
                                caption_sibling = sibling
                            break
                    sibling = (
                        sibling.getnext()
                        if direction == "next"
                        else sibling.getprevious()
                    )
                    steps += 1
                if caption_text:
                    break
            if not caption_text:
                caption_text = "%s %d" % (
                    _tr("Tabla", "Table", language),
                    table_index,
                )
            caption = etree.Element(xhtml + "caption")
            caption.text = caption_text
            table.insert(0, caption)
            removed_sibling = False
            if caption_sibling is not None:
                sibling_parent = caption_sibling.getparent()
                if sibling_parent is not None:
                    sibling_parent.remove(caption_sibling)
                    removed_sibling = True
            applied.append(
                {
                    "kind": "caption_added",
                    "text": caption_text,
                    "moved_sibling": removed_sibling,
                }
            )
        ths = table.xpath(".//*[local-name()='th']")
        if not ths and rows:
            first_row = rows[0]
            converted = 0
            for cell in first_row.xpath("./*[local-name()='td']"):
                if not _text(cell) and not cell.xpath(
                    ".//*[local-name()='img' or local-name()='svg']"
                ):
                    continue
                new_cell = etree.Element(xhtml + "th")
                for key, value in cell.attrib.items():
                    new_cell.set(key, value)
                new_cell.set("scope", "col")
                new_cell.text = cell.text
                for child in list(cell):
                    cell.remove(child)
                    new_cell.append(child)
                parent = cell.getparent()
                if parent is None:
                    continue
                index = parent.index(cell)
                parent.remove(cell)
                parent.insert(index, new_cell)
                converted += 1
            if converted:
                applied.append({"kind": "th_added", "count": converted})
        elif ths:
            fixed_scope = 0
            for th in ths:
                if not _norm(th.get("scope")) and not _norm(th.get("headers")):
                    th.set("scope", "col")
                    fixed_scope += 1
            if fixed_scope:
                applied.append({"kind": "th_scope_added", "count": fixed_scope})
        parent = table.getparent()
        if parent is not None:
            parent_classes = set((parent.get("class") or "").split())
            is_wrapped = (
                _local(parent) == "div" and "table-scroll" in parent_classes
            )
            if not is_wrapped:
                wrapper = etree.Element(xhtml + "div")
                wrapper.set("class", "table-scroll")
                wrapper.tail = table.tail
                index = parent.index(table)
                parent.remove(table)
                table.tail = None
                wrapper.append(table)
                parent.insert(index, wrapper)
                applied.append({"kind": "scroll_wrapped"})
    return applied


def _table_summary(applied_by_doc: dict[str, list[dict[str, Any]]]) -> str:
    counts: Counter[str] = Counter()
    for actions in applied_by_doc.values():
        for action in actions:
            kind = action.get("kind")
            if kind == "th_added" or kind == "th_scope_added":
                counts["th"] += int(action.get("count") or 0)
            elif kind == "caption_added":
                counts["caption"] += 1
            elif kind == "scroll_wrapped":
                counts["wrapper"] += 1
            elif kind == "layout_unwrapped":
                counts["layout"] += 1
    return (
        "%d documento(s): %d caption, %d th, %d contenedor(es) .table-scroll, "
        "%d tabla(s) de maquetación convertida(s) a div"
        % (
            len(applied_by_doc),
            counts.get("caption", 0),
            counts.get("th", 0),
            counts.get("wrapper", 0),
            counts.get("layout", 0),
        )
    )


def _find_nav_by_type(open_root, nav_type: str):
    for href, path, _file_name in open_root.items:
        try:
            root = open_root(href, path)
        except Exception:  # noqa: BLE001
            continue
        for nav in root.xpath("//*[local-name()='nav']"):
            _attr, tokens = _epub_type_tokens(nav)
            if nav_type in tokens:
                return href, root, nav
    return None


def _plan_landmarks(loaded, opf_root, open_root, language: str) -> dict[str, Any] | None:
    items_by_id: dict[str, dict[str, str]] = {}
    for item in opf_root.xpath(
        "/*[local-name()='package']/*[local-name()='manifest']/*[local-name()='item']"
    ):
        item_id = (item.get("id") or "").strip()
        if item_id:
            items_by_id[item_id] = {
                "href": (item.get("href") or "").strip(),
                "media": (item.get("media-type") or "").strip().lower(),
            }
    nonzero: list[dict[str, str]] = []
    for ref in opf_root.xpath(
        "/*[local-name()='package']/*[local-name()='spine']/*[local-name()='itemref']"
    ):
        if (ref.get("linear") or "").strip().lower() != "no":
            continue
        item = items_by_id.get((ref.get("idref") or "").strip())
        if not item or not item["href"] or "html" not in item["media"]:
            continue
        nonzero.append({"idref": (ref.get("idref") or "").strip(), **item})
    if not nonzero:
        return None
    linked_targets: set[str] = set()
    roots: dict[str, Any] = {}
    for href, path, _file_name in open_root.items:
        try:
            root = open_root(href, path)
        except Exception:  # noqa: BLE001
            continue
        roots[href] = root
        for link in root.xpath("//*[local-name()='a'][@href]"):
            raw = (link.get("href") or "").strip()
            if raw and not re.match(r"^[A-Za-z][A-Za-z0-9+.-]*:", raw):
                linked_targets.add(_nav_target(raw, href))
    missing = [item for item in nonzero if item["href"] not in linked_targets]
    if not missing:
        return None
    nav_found = None
    for href, path, _file_name in open_root.items:
        try:
            root = open_root(href, path)
        except Exception:  # noqa: BLE001
            continue
        for nav in root.xpath("//*[local-name()='nav']"):
            _attr, tokens = _epub_type_tokens(nav)
            if "toc" in tokens:
                nav_found = (href, root, nav)
                break
        if nav_found:
            break
    if nav_found is None:
        return None
    nav_href, nav_root, toc_nav = nav_found
    landmarks_nav = None
    for nav in nav_root.xpath("//*[local-name()='nav']"):
        _attr, tokens = _epub_type_tokens(nav)
        if "landmarks" in tokens:
            landmarks_nav = nav
            break
    ns = _abbr_namespace_fix(nav_root)
    xhtml = "{%s}" % ns if ns else ""
    added_labels: list[str] = []
    if landmarks_nav is None:
        parent = toc_nav.getparent()
        if parent is None:
            return None
        landmarks_nav = etree.Element(xhtml + "nav")
        landmarks_nav.set(EPUB_TYPE_ATTR, "landmarks")
        landmarks_nav.set(
            "title", _tr("Puntos de referencia", "Landmarks", language)
        )
        heading = etree.SubElement(landmarks_nav, xhtml + "h2")
        heading.set("style", _SR_ONLY_STYLE)
        heading.text = _tr("Puntos de referencia", "Landmarks", language)
        ol = etree.SubElement(landmarks_nav, xhtml + "ol")
        index = parent.index(toc_nav) + 1
        parent.insert(index, landmarks_nav)
    else:
        ols = landmarks_nav.xpath("./*[local-name()='ol']")
        ol = ols[0] if ols else etree.SubElement(landmarks_nav, xhtml + "ol")
    for item in missing:
        target_root = roots.get(item["href"])
        label = (
            _suggest_page_label(target_root, item["href"], language)
            if target_root is not None
            else item["href"]
        )
        lower = (item["idref"] + " " + item["href"]).lower()
        if any(word in lower for word in ("cover", "portada", "titlepage", "contra", "portadilla")):
            landmark_type = "cover"
        else:
            landmark_type = "bodymatter"
        li = etree.SubElement(ol, xhtml + "li")
        href_rel = _href_from_nav(item["href"], nav_href)
        link = etree.SubElement(li, xhtml + "a", href=href_rel)
        link.set(EPUB_TYPE_ATTR, landmark_type)
        link.text = label
        added_labels.append(label)
    return {
        "nav_href": nav_href,
        "landmarks_added": len(added_labels),
        "labels": added_labels,
    }


def _aria_plan(root) -> dict[str, Any] | None:
    empty_labels = 0
    invalid_roles = 0
    for el in root.iter():
        if not isinstance(el.tag, str):
            continue
        if "aria-label" in el.attrib and not _norm(el.get("aria-label")):
            empty_labels += 1
        role = (el.get("role") or "").strip()
        if role:
            tokens = role.split()
            valid = [
                token
                for token in tokens
                if token not in _ABSTRACT_ROLES
                and (token in _ARIA_ROLES or token in _DPUB_ROLES)
            ]
            if len(valid) != len(tokens):
                invalid_roles += 1
    if not empty_labels and not invalid_roles:
        return None
    parts = []
    if empty_labels:
        parts.append("quitar aria-label vacío (%d)" % empty_labels)
    if invalid_roles:
        parts.append("quitar roles no válidos (%d)" % invalid_roles)
    label = "; ".join(parts)
    return {
        "empty_labels": empty_labels,
        "invalid_roles": invalid_roles,
        "value": label[0].upper() + label[1:],
    }


def _apply_aria(root) -> dict[str, int]:
    removed_labels = 0
    removed_roles = 0
    for el in root.iter():
        if not isinstance(el.tag, str):
            continue
        if "aria-label" in el.attrib and not _norm(el.get("aria-label")):
            del el.attrib["aria-label"]
            removed_labels += 1
        role = (el.get("role") or "").strip()
        if not role:
            continue
        tokens = role.split()
        valid: list[str] = []
        for token in tokens:
            if (
                token not in _ABSTRACT_ROLES
                and (token in _ARIA_ROLES or token in _DPUB_ROLES)
            ):
                if token not in valid:
                    valid.append(token)
            else:
                removed_roles += 1
        if valid != tokens:
            if valid:
                el.set("role", " ".join(valid))
            else:
                el.attrib.pop("role", None)
    return {"removed_labels": removed_labels, "removed_roles": removed_roles}


def _image_items(root) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for index, img in enumerate(root.xpath("//*[local-name()='img']"), start=1):
        src = (img.get("src") or "").strip() or "?"
        items.append({"index": index, "src": src, "alt": img.get("alt")})
    return items


def _xhtml_diff(root, mutate, *, max_chars: int = 1200) -> str:
    """Diff unificado aproximado del documento antes/después de un cambio."""
    try:
        before_bytes = etree.tostring(root, xml_declaration=True, encoding="UTF-8")
        clone = copy.deepcopy(root)
        mutate(clone)
        after_bytes = etree.tostring(clone, xml_declaration=True, encoding="UTF-8")
    except Exception:  # noqa: BLE001
        return ""
    before = before_bytes.decode("utf-8", "replace").splitlines()
    after = after_bytes.decode("utf-8", "replace").splitlines()
    diff = "\n".join(
        difflib.unified_diff(
            before,
            after,
            fromfile="antes",
            tofile="después",
            lineterm="",
        )
    )
    if len(diff) > max_chars:
        diff = diff[:max_chars].rstrip() + "\n… (diff truncado)"
    return diff


def _apply_language_parts(root, base_language: str):
    from language_tagger import TagOptions, TagReport, mirror_xml_lang, tag_tree

    report = TagReport()
    tag_tree(root, base_language, options=TagOptions(), report=report)
    if report.tags:
        mirror_xml_lang(root)
    return report


def _format_language_parts(report) -> str:
    counts: dict[str, int] = {}
    for tag in getattr(report, "tags", []) or []:
        counts[tag.lang] = counts.get(tag.lang, 0) + 1
    detail = ", ".join(
        "%s (%d)" % (lang, count)
        for lang, count in sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    )
    return "%d fragmento(s) en otro idioma: %s" % (
        len(getattr(report, "tags", []) or []),
        detail,
    )


def _language_parts_plan(root, base_language: str) -> dict[str, Any] | None:
    if not _valid_lang(base_language):
        return None
    try:
        probe = _apply_language_parts(copy.deepcopy(root), base_language)
    except Exception:  # noqa: BLE001
        return None
    if not getattr(probe, "tags", None):
        return None
    description = _format_language_parts(probe)
    diff = _xhtml_diff(
        root,
        lambda clone, lang=base_language: _apply_language_parts(clone, lang),
    )
    return {"value": description, "diff": diff, "count": len(probe.tags)}


def _manifest_mathml_diff(manifest_item: dict[str, Any]) -> str:
    try:
        item_el = manifest_item["item"]
        before = etree.tostring(item_el, encoding="unicode")
        clone = copy.deepcopy(item_el)
        props = [token for token in (clone.get("properties") or "").split() if token]
        props.append("mathml")
        clone.set("properties", " ".join(props))
        after = etree.tostring(clone, encoding="unicode")
    except Exception:  # noqa: BLE001
        return ""
    return "\n".join(
        difflib.unified_diff(
            [before], [after], fromfile="antes", tofile="después", lineterm=""
        )
    )


def build_content_proposals(
    loaded,
    inventory: dict[str, Any],
    opf_root,
    *,
    book_language: str = "",
    book_title: str = "",
    include_existing_alt: bool = False,
    include_language_parts: bool = False,
    include_acronyms: bool = False,
    include_glossary: bool = False,
    acronym_entries: dict[str, str] | None = None,
    acronym_slug: str = "",
    acronym_first_occurrence: bool = True,
) -> dict[str, Any]:
    """Analiza los documentos XHTML y devuelve propuestas y avisos manuales."""
    metadata = inventory.get("metadata") or {}
    language = _norm(book_language) or _opf_metadata_value(opf_root, "language")
    if not _valid_lang(language):
        language = _norm(metadata.get("language"))
    title = _norm(book_title) or _opf_metadata_value(opf_root, "title")
    if not title:
        title = _norm(metadata.get("title"))

    proposals: list[dict[str, Any]] = []
    pending: list[dict[str, Any]] = []

    def add_proposal(
        *,
        key: str,
        kind: str,
        href: str,
        file: str,
        label: str,
        value: str,
        description: str,
        finding_code: str,
        note: str,
        origin: str = "derived_content",
        requires_confirmation: bool = True,
        editable_value: bool = False,
        **extra: Any,
    ) -> None:
        entry = {
            "key": key,
            "field": key,
            "category": "content",
            "content_kind": kind,
            "href": href,
            "file": file,
            "label": label,
            "value": value,
            "description": description,
            "auto": False,
            "confirmed": False,
            "requires_confirmation": requires_confirmation,
            "editable_value": editable_value,
            "finding_code": finding_code,
            "origin": origin,
            "note": note,
        }
        entry.update(extra)
        proposals.append(entry)

    def add_manual(key: str, finding_code: str, message: str) -> None:
        pending.append(
            {
                "kind": "manual",
                "key": key,
                "field": key,
                "finding_code": finding_code,
                "value": "",
                "message": message,
                "options": ["manual"],
            }
        )

    for manifest_item in _manifest_items(loaded, opf_root):
        path = manifest_item["path"]
        href = manifest_item["href"]
        if not path.is_file():
            continue
        file_name = _rel_file(loaded, path, href)
        try:
            tree = _parse_xhtml(path)
        except Exception as exc:  # noqa: BLE001
            add_manual(
                "manual:parse:%s" % href,
                "XHTML_STRUCTURE",
                "No se pudo analizar %s para correcciones de contenido: %s"
                % (href, exc),
            )
            continue
        root = tree.getroot()

        lang_plan = _lang_plan(root, language)
        if lang_plan and lang_plan.get("manual"):
            add_manual(
                "manual:lang:%s" % href,
                "LANGUAGE_TAGGING",
                "%s (%s)." % (lang_plan["manual"], href),
            )
        elif lang_plan:
            lang_target = str(lang_plan["target"])
            add_proposal(
                key="content:lang:%s" % href,
                kind="html_lang",
                href=href,
                file=file_name,
                label="Idioma de <html> — %s" % href,
                value=lang_plan["value"],
                description='Añadir %s a <html>.' % lang_plan["value"],
                finding_code="LANGUAGE_TAGGING",
                note="Declara el idioma del documento en lang y xml:lang.",
                data={"target": lang_target},
                preview_diff=_xhtml_diff(
                    root,
                    lambda clone, target=lang_target: _apply_lang(
                        _html_element(clone), target, clone
                    ),
                ),
            )

        title_plan = _title_plan(root, title, href)
        if title_plan:
            title_value = str(title_plan["title"])
            add_proposal(
                key="content:title:%s" % href,
                kind="document_title",
                href=href,
                file=file_name,
                label="Título del documento — %s" % href,
                value=title_value,
                description="Añadir <title>%s</title>." % title_value,
                finding_code="DOCUMENT_TITLE",
                note="Título de documento tomado del primer encabezado o del título del libro.",
                preview_diff=_xhtml_diff(
                    root, lambda clone, value=title_value: _apply_title(clone, value)
                ),
            )

        if include_language_parts:
            parts_plan = _language_parts_plan(root, language)
            if parts_plan:
                add_proposal(
                    key="content:language_parts:%s" % href,
                    kind="language_parts",
                    href=href,
                    file=file_name,
                    label="Partes en otro idioma — %s" % href,
                    value=parts_plan["value"],
                    description="Añadir lang/xml:lang a %s." % parts_plan["value"],
                    finding_code="LANGUAGE_TAGGING",
                    note="Detección con language_tagger; revisa el diff propuesto antes de confirmar.",
                    data={"language": language},
                    preview_diff=parts_plan["diff"],
                )

        main_plan = _main_plan(root)
        if main_plan and main_plan.get("manual"):
            add_manual(
                "manual:main:%s" % href,
                "LANDMARK_MAIN",
                "%s (%s)." % (main_plan["manual"], href),
            )
        elif main_plan:
            add_proposal(
                key="content:main:%s" % href,
                kind="main_landmark",
                href=href,
                file=file_name,
                label="Landmark <main> — %s" % href,
                value=main_plan["value"],
                description=main_plan["value"] + ".",
                finding_code="LANDMARK_MAIN",
                note="Envuelve todo el contenido de <body> en <main>; revisa el resultado visual.",
                preview_diff=_xhtml_diff(root, _apply_main),
            )

        nav_plan = _nav_plan(root, language)
        if nav_plan:
            add_proposal(
                key="content:nav_name:%s" % href,
                kind="nav_name",
                href=href,
                file=file_name,
                label="Nombre de <nav> — %s" % href,
                value=nav_plan["value"],
                description="Añadir %s." % nav_plan["value"],
                finding_code="NAV_ACCESSIBLE_NAME",
                note="Nombre accesible deducido del tipo de navegación (toc, landmarks, page-list…); se usa title por compatibilidad con EPUBCheck.",
                data={"language": language},
                preview_diff=_xhtml_diff(
                    root, lambda clone, lang=language: _apply_nav_labels(clone, lang)
                ),
            )

        epub_type_plan, unsafe_terms = _epub_type_plan(root)
        if epub_type_plan:
            add_proposal(
                key="content:epub_type:%s" % href,
                kind="epub_type",
                href=href,
                file=file_name,
                label="Términos epub:type deprecados — %s" % href,
                value=epub_type_plan["value"],
                description="Sustituir %s." % epub_type_plan["value"],
                finding_code="EPUB_SEMANTICS",
                note="Solo se sustituyen términos deprecados cuando el reemplazo es válido para el mismo elemento.",
                data={"pairs": epub_type_plan["pairs"]},
                preview_diff=_xhtml_diff(root, _apply_epub_types),
            )
        for term in unsafe_terms:
            add_manual(
                "manual:epub_type:%s:%s" % (href, term),
                "EPUB_SEMANTICS",
                "El término epub:type '%s' en %s está deprecado y su reemplazo no es seguro para ese elemento; revísalo manualmente."
                % (term, href),
            )

        aria_plan = _aria_plan(root)
        if aria_plan:
            add_proposal(
                key="content:aria:%s" % href,
                kind="aria_cleanup",
                href=href,
                file=file_name,
                label="Normalizar ARIA — %s" % href,
                value=aria_plan["value"],
                description=aria_plan["value"] + ".",
                finding_code="ARIA_VALIDATION",
                note="Elimina aria-label vacíos y roles desconocidos o abstractos; no toca roles válidos.",
                preview_diff=_xhtml_diff(root, _apply_aria),
            )

        for img in _image_items(root):
            key = "content:img_alt:%s:%d" % (href, img["index"])
            if img["alt"] is None:
                add_proposal(
                    key=key,
                    kind="image_alt",
                    href=href,
                    file=file_name,
                    label='Texto alternativo de «%s» — %s' % (img["src"], href),
                    value="",
                    description='<img src="%s"> no tiene atributo alt.' % img["src"],
                    finding_code="IMG_ALT_MISSING",
                    note="Escribe una descripción breve o marca la imagen como decorativa; no se genera automáticamente.",
                    origin="manual",
                    requires_confirmation=False,
                    editable_value=True,
                    src=img["src"],
                    img_index=img["index"],
                )
            elif include_existing_alt:
                current_alt = str(img["alt"])
                add_proposal(
                    key=key,
                    kind="image_alt",
                    href=href,
                    file=file_name,
                    label='Editar texto alternativo de «%s» — %s'
                    % (img["src"], href),
                    value=current_alt,
                    description='alt actual: "%s"' % current_alt,
                    finding_code="IMG_ALT_EDIT",
                    note="Cambia el texto alternativo existente o marca la imagen como decorativa.",
                    origin="manual",
                    requires_confirmation=False,
                    editable_value=True,
                    src=img["src"],
                    img_index=img["index"],
                    current_value=current_alt,
                    is_existing=True,
                )

        if "mathml" not in {prop.lower() for prop in manifest_item["properties"]}:
            if root.xpath("//*[local-name()='math']"):
                add_proposal(
                    key="content:manifest_mathml:%s" % href,
                    kind="manifest_mathml",
                    href=href,
                    file=_rel_file(loaded, loaded.opf_path, loaded.opf_rel),
                    label="Propiedad mathml en manifiesto — %s" % href,
                    value='properties añade "mathml"',
                    description='Añadir properties="mathml" al ítem %s del manifiesto.'
                    % href,
                    finding_code="MATHML_STRUCTURE",
                    note="El documento contiene MathML y el manifiesto no declara properties=\"mathml\".",
                    data={"item_id": manifest_item["id"], "href": href},
                    preview_diff=_manifest_mathml_diff(manifest_item),
                )

    # Roles ARIA/DPUB-ARIA que faltan para epub:type y términos no permitidos.
    roles_by_doc: dict[str, list[dict[str, str]]] = {}
    roles_diff = ""
    types_by_doc: dict[str, list[dict[str, Any]]] = {}
    types_diff = ""
    for href, path, _file_name in _ordered_xhtml_items(loaded, opf_root):
        try:
            root = _parse_xhtml(path).getroot()
        except Exception:  # noqa: BLE001
            continue
        clone_roles = copy.deepcopy(root)
        role_actions = _apply_semantic_roles(clone_roles, language)
        if role_actions:
            roles_by_doc[href] = role_actions
            if not roles_diff:
                before_bytes = etree.tostring(
                    root, xml_declaration=True, encoding="UTF-8"
                )
                after_bytes = etree.tostring(
                    clone_roles, xml_declaration=True, encoding="UTF-8"
                )
                roles_diff = _diff_serialized(before_bytes, after_bytes)
        clone_types = copy.deepcopy(root)
        type_actions = _apply_semantic_type_cleanup(clone_types)
        if type_actions:
            types_by_doc[href] = type_actions
            if not types_diff:
                before_bytes = etree.tostring(
                    root, xml_declaration=True, encoding="UTF-8"
                )
                after_bytes = etree.tostring(
                    clone_types, xml_declaration=True, encoding="UTF-8"
                )
                types_diff = _diff_serialized(before_bytes, after_bytes)

    if roles_by_doc:
        roles_summary = _semantic_roles_summary(roles_by_doc)
        add_proposal(
            key="content:semantics_roles",
            kind="semantics_roles",
            href="",
            file="XHTML",
            label="Añadir roles ARIA/DPUB-ARIA equivalentes a epub:type",
            value=roles_summary,
            description=roles_summary + ".",
            finding_code="EPUB_SEMANTICS",
            note=(
                "Se añade el rol que corresponde al término SSV (pagebreak→doc-pagebreak, "
                "toc→doc-toc, page-list→doc-pagelist, glossary→doc-glossary…). Las marcas "
                "de página reciben título «Página N»."
            ),
            data={"language": language},
            preview_diff=roles_diff,
        )
    if types_by_doc:
        types_summary = _semantic_types_summary(types_by_doc)
        add_proposal(
            key="content:semantics_types",
            kind="semantics_types",
            href="",
            file="XHTML",
            label="Retirar términos epub:type no permitidos en el elemento",
            value=types_summary,
            description=types_summary + ".",
            finding_code="EPUB_SEMANTICS",
            note=(
                "Solo se retiran términos SSV conocidos que no están permitidos en ese "
                "elemento HTML/XHTML (p. ej. list, reservado a superposiciones multimedia)."
            ),
            data={},
            preview_diff=types_diff,
        )

    # Integridad semántica de navegación: page-list vs saltos de página reales.
    xhtml_items = _ordered_xhtml_items(loaded, opf_root)

    def _fresh_root(_href: str, path: Path):
        return _parse_xhtml(path).getroot()

    fresh_opener = _RootOpener(xhtml_items, _fresh_root)
    pagebreaks = _collect_pagebreaks(fresh_opener)
    page_list_found = _find_page_list_nav(fresh_opener) if pagebreaks else None
    if page_list_found is not None:
        nav_href, nav_root, nav_el = page_list_found
        nav_clone = copy.deepcopy(nav_root)
        cloned_navs = [
            nav
            for nav in nav_clone.xpath("//*[local-name()='nav']")
            if "page-list" in _epub_type_tokens(nav)[1]
        ]
        cloned_nav = cloned_navs[0] if cloned_navs else None
        plan = _repair_page_list_root(
            nav_clone, nav_href, pagebreaks, cloned_nav
        )
        if plan:
            diff = _diff_serialized(
                etree.tostring(nav_root, xml_declaration=True, encoding="UTF-8"),
                etree.tostring(nav_clone, xml_declaration=True, encoding="UTF-8"),
            )
            summary = _page_list_summary(plan)
            add_proposal(
                key="content:page_list",
                kind="page_list",
                href=nav_href,
                file=nav_href,
                label="Reparar nav page-list contra saltos de página reales",
                value=summary,
                description=summary + ".",
                finding_code="NAVIGATION_STRUCTURE",
                note=(
                    "Reconstruye el page-list con todos los <span epub:type=\"pagebreak\" id=…> "
                    "en orden de spine; retira enlaces rotos y añade los saltos que faltan."
                ),
                data={},
                preview_diff=diff,
            )

    sim_trees: dict[str, Any] = {}
    path_by_href = {href: path for href, path, _file_name in xhtml_items}

    def _sim_tree(href: str, path: Path):
        if href not in sim_trees:
            sim_trees[href] = _parse_xhtml(path)
        return sim_trees[href].getroot()

    sim_opener = _RootOpener(xhtml_items, _sim_tree)
    landmarks_plan = _plan_landmarks(loaded, opf_root, sim_opener, language)
    if landmarks_plan:
        nav_href = landmarks_plan["nav_href"]
        before_nav = _parse_xhtml(path_by_href[nav_href]).getroot()
        nav_after = sim_trees[nav_href].getroot()
        diff_landmarks = _diff_serialized(
            etree.tostring(before_nav, xml_declaration=True, encoding="UTF-8"),
            etree.tostring(nav_after, xml_declaration=True, encoding="UTF-8"),
        )
        summary = "landmarks: %d enlace(s) añadido(s): %s" % (
            landmarks_plan["landmarks_added"],
            ", ".join(landmarks_plan["labels"]),
        )
        add_proposal(
            key="content:landmarks",
            kind="landmarks",
            href=nav_href,
            file=nav_href,
            label="Añadir nav landmarks para documentos no lineales sin enlace",
            value=summary,
            description=summary + ".",
            finding_code="NAVIGATION_STRUCTURE",
            note=(
                "Añade un <nav epub:type=\"landmarks\"> con enlace "
                "a los documentos del spine no lineales que no tenían hipervínculo."
            ),
            data={"language": language},
            preview_diff=diff_landmarks,
        )

    headings_by_doc: dict[str, list[dict[str, str]]] = {}
    figures_by_doc: dict[str, list[dict[str, str]]] = {}
    sections_by_doc: dict[str, list[dict[str, Any]]] = {}
    links_by_doc: dict[str, list[dict[str, str]]] = {}
    tables_by_doc: dict[str, list[dict[str, Any]]] = {}
    doctype_by_doc: dict[str, str] = {}
    headings_diff = figures_diff = sections_diff = links_diff = ""
    tables_diff = doctype_diff = ""
    roots_for_anchors: dict[str, Any] = {}
    roots_before: dict[str, bytes] = {}
    for href, path, _file_name in xhtml_items:
        try:
            tree_probe = _parse_xhtml(path)
            root = tree_probe.getroot()
        except Exception:  # noqa: BLE001
            continue
        doctype_raw = _norm(tree_probe.docinfo.doctype)
        if doctype_raw and not _is_html5_doctype(doctype_raw):
            doctype_by_doc[href] = doctype_raw
            if not doctype_diff:
                doctype_diff = _diff_serialized(
                    path.read_bytes(), _rewrite_xhtml(tree_probe)
                )
        roots_for_anchors[href] = root
        roots_before[href] = etree.tostring(
            root, xml_declaration=True, encoding="UTF-8"
        )
        root_bytes = roots_before[href]

        clone = copy.deepcopy(root)
        actions = _apply_heading_fixes(clone, href, language)
        if actions:
            headings_by_doc[href] = actions
            if not headings_diff:
                headings_diff = _diff_serialized(
                    root_bytes,
                    etree.tostring(clone, xml_declaration=True, encoding="UTF-8"),
                )

        clone = copy.deepcopy(root)
        actions_fig = _apply_figure_fixes(clone, href, language)
        if actions_fig:
            figures_by_doc[href] = actions_fig
            if not figures_diff:
                figures_diff = _diff_serialized(
                    root_bytes,
                    etree.tostring(clone, xml_declaration=True, encoding="UTF-8"),
                )

        clone = copy.deepcopy(root)
        actions_sec = _apply_section_unwrap(clone)
        if actions_sec:
            sections_by_doc[href] = actions_sec
            if not sections_diff:
                sections_diff = _diff_serialized(
                    root_bytes,
                    etree.tostring(clone, xml_declaration=True, encoding="UTF-8"),
                )

        clone = copy.deepcopy(root)
        actions_links = _apply_link_names(clone, language)
        if actions_links:
            links_by_doc[href] = actions_links
            if not links_diff:
                links_diff = _diff_serialized(
                    root_bytes,
                    etree.tostring(clone, xml_declaration=True, encoding="UTF-8"),
                )

        clone = copy.deepcopy(root)
        actions_table = _apply_table_fixes(clone, language)
        if actions_table:
            tables_by_doc[href] = actions_table
            if not tables_diff:
                tables_diff = _diff_serialized(
                    root_bytes,
                    etree.tostring(clone, xml_declaration=True, encoding="UTF-8"),
                )

    if doctype_by_doc:
        summary = (
            "%d documento(s) con DOCTYPE XHTML antiguo → <!DOCTYPE html>"
            % len(doctype_by_doc)
        )
        add_proposal(
            key="content:doctype",
            kind="doctype",
            href="",
            file="XHTML",
            label="Normalizar DOCTYPE XHTML a HTML5",
            value=summary,
            description=summary + ".",
            finding_code="XHTML_STRUCTURE",
            note="Sustituye DOCTYPE XHTML 1.1/1.0 por <!DOCTYPE html> en documentos XHTML de EPUB 3.",
            data={},
            preview_diff=doctype_diff,
        )

    if tables_by_doc:
        summary = _table_summary(tables_by_doc)
        add_proposal(
            key="content:tables",
            kind="tables",
            href="",
            file="XHTML",
            label="Corregir accesibilidad de tablas (caption, th, contenedor)",
            value=summary,
            description=summary + ".",
            finding_code="TABLE_ACCESSIBILITY",
            note=(
                "Usa el párrafo contiguo «Tabla …» como <caption> si existe, convierte "
                "la primera fila en <th scope=\"col\">, envuelve en .table-scroll y "
                "convierte tablas de una sola celda (maquetación) en div."
            ),
            data={"language": language},
            preview_diff=tables_diff,
        )

    if headings_by_doc:
        added_h1 = sum(
            1
            for actions in headings_by_doc.values()
            for action in actions
            if action["kind"] == "add_hidden_h1"
        )
        demoted = sum(
            1
            for actions in headings_by_doc.values()
            for action in actions
            if action["kind"] == "demote_heading"
        )
        summary = (
            "%d ajuste(s) en %d documento(s): %d <h1> oculto(s) añadido(s), "
            "%d rótulo(s) de capítulo convertido(s) a <p>"
            % (added_h1 + demoted, len(headings_by_doc), added_h1, demoted)
        )
        add_proposal(
            key="content:headings",
            kind="headings",
            href="",
            file="XHTML",
            label="Corregir jerarquía de encabezados",
            value=summary,
            description=summary + ".",
            finding_code="HEADING_STRUCTURE",
            note=(
                "Añade un <h1> visualmente oculto en documentos sin título visible y "
                "convierte rótulos «Capítulo N» previos al <h1> en <p>."
            ),
            data={"language": language},
            preview_diff=headings_diff,
        )
    if figures_by_doc:
        captions = sum(len(v) for v in figures_by_doc.values())
        alt_fixed = sum(
            1 for v in figures_by_doc.values() for item in v if item.get("alt")
        )
        summary = "%d figura(s): %d <figcaption> añadido(s), %d alt mejorado(s)" % (
            captions,
            captions,
            alt_fixed,
        )
        add_proposal(
            key="content:figures",
            kind="figures",
            href="",
            file="XHTML",
            label="Añadir <figcaption> y mejorar alt de figuras sin pie",
            value=summary,
            description=summary + ".",
            finding_code="FIG_CAPTION_MISSING",
            note=(
                "El pie usa la página/figura (Portada, Contraportada, Página N); "
                "revisa el texto alternativo final si la imagen contiene texto."
            ),
            data={"language": language},
            preview_diff=figures_diff,
        )
    if sections_by_doc:
        count = sum(len(v) for v in sections_by_doc.values())
        summary = "%d <section> sin nombre retirada(s) (figura movida a <main>)" % count
        add_proposal(
            key="content:sections",
            kind="sections",
            href="",
            file="XHTML",
            label="Retirar <section> sin nombre ni encabezado",
            value=summary,
            description=summary + ".",
            finding_code="NAV_ACCESSIBLE_NAME",
            note="Solo se retiran secciones que envuelven figuras/marcas de página y no aportan nombre.",
            data={},
            preview_diff=sections_diff,
        )
    if roots_for_anchors:
        actions_anchors = _repair_broken_anchors(roots_for_anchors)
        if actions_anchors:
            summary = _broken_anchors_summary(actions_anchors)
            target_file = actions_anchors[0]["target"].split("#", 1)[0]
            target_root = roots_for_anchors.get(target_file)
            diff_anchors = ""
            if target_root is not None and target_file in roots_before:
                diff_anchors = _diff_serialized(
                    roots_before[target_file],
                    etree.tostring(
                        target_root, xml_declaration=True, encoding="UTF-8"
                    ),
                )
            add_proposal(
                key="content:broken_anchors",
                kind="broken_anchors",
                href=target_file,
                file=target_file,
                label="Reparar anclas internas rotas",
                value=summary,
                description=summary + ".",
                finding_code="XHTML_STRUCTURE",
                note=(
                    "Asigna al encabezado correspondiente el id que falta para que el "
                    "enlace interno existente resuelva; no inventa destinos."
                ),
                data={},
                preview_diff=diff_anchors,
            )
    if links_by_doc:
        page_links = sum(
            1
            for actions in links_by_doc.values()
            for action in actions
            if action["accessible_name"].lower().startswith(("página", "page"))
        )
        total_links = sum(len(v) for v in links_by_doc.values())
        summary = (
            "%d enlace(s) con nombre accesible contextual (%d de page-list, "
            "%d de notas al pie)"
            % (total_links, page_links, total_links - page_links)
        )
        add_proposal(
            key="content:link_names",
            kind="link_names",
            href="",
            file="XHTML",
            label="Dar contexto accesible a enlaces numéricos (page-list y notas)",
            value=summary,
            description=summary + ".",
            finding_code="LINK_PURPOSE",
            note=(
                "Añade un <span> oculto visualmente con «Página N», «Nota N» o "
                "«Volver a la nota N» manteniendo visible el número original."
            ),
            data={"language": language},
            preview_diff=links_diff,
        )
    cover_probe = copy.deepcopy(opf_root)
    cover_action = _apply_cover_image_fix(cover_probe)
    if cover_action:
        summary = 'properties="cover-image" añadido al ítem %s (%s)' % (
            cover_action["id"],
            cover_action["href"],
        )
        add_proposal(
            key="content:cover_image",
            kind="cover_image",
            href="",
            file=loaded.opf_rel,
            label="Marcar la portada con properties=\"cover-image\"",
            value=summary,
            description=summary + ".",
            finding_code="EPUB_GENERAL",
            note="La portada se identifica como imagen de cubierta en el manifiesto EPUB 3.",
            data={},
        )

    approved_acronyms = {
        str(key): str(value).strip()
        for key, value in (acronym_entries or {}).items()
        if str(key).strip() and str(value).strip()
    }
    used_acronym_keys: set[str] = set()
    if approved_acronyms and (include_acronyms or include_glossary):
        total_counts: Counter[str] = Counter()
        applied_by_doc: dict[str, dict[str, int]] = {}
        first_diff = ""
        if include_acronyms:
            shared_used: set[str] = set()
            for href, path, _file_name in _ordered_xhtml_items(loaded, opf_root):
                try:
                    root = _parse_xhtml(path).getroot()
                except Exception:  # noqa: BLE001
                    continue
                clone = copy.deepcopy(root)
                result = apply_acronyms_to_document(
                    clone,
                    approved_acronyms,
                    first_occurrence=acronym_first_occurrence,
                    used=shared_used,
                )
                if result["total"]:
                    applied_by_doc[href] = dict(result["applied"])
                    total_counts.update(result["applied"])
                    if not first_diff:
                        before_bytes = etree.tostring(
                            root, xml_declaration=True, encoding="UTF-8"
                        )
                        after_bytes = etree.tostring(
                            clone, xml_declaration=True, encoding="UTF-8"
                        )
                        first_diff = _diff_serialized(before_bytes, after_bytes)
            used_acronym_keys = set(shared_used)
        else:
            # Solo glosario: usar las siglas ya marcadas en <abbr>.
            from epub_acronyms_fix import apply_acronyms_to_document as _probe

            probe_used: set[str] = set()
            for _href, path, _file_name in _ordered_xhtml_items(loaded, opf_root):
                try:
                    root = _parse_xhtml(path).getroot()
                except Exception:  # noqa: BLE001
                    continue
                _probe(root, approved_acronyms, first_occurrence=True, used=probe_used)
            used_acronym_keys = set(probe_used)
        if include_acronyms and applied_by_doc:
            summary = _acronym_summary(total_counts, len(applied_by_doc))
            add_proposal(
                key="content:acronyms",
                kind="acronyms",
                href="",
                file="XHTML",
                label="Marcar siglas aprobadas con <abbr>",
                value=summary,
                description=summary + ".",
                finding_code="ABBREVIATION",
                note=(
                    "Solo se usan expansiones aprobadas en la base del libro/global. "
                    "No entra en enlaces, código, MathML, nav ni bibliografía."
                ),
                data={
                    "entries": approved_acronyms,
                    "first_occurrence": bool(acronym_first_occurrence),
                    "slug": acronym_slug,
                    "applied_by_doc": applied_by_doc,
                },
                preview_diff=first_diff,
            )
        if (
            include_glossary
            and used_acronym_keys
            and not _existing_glossary_href(loaded, opf_root)
        ):
            glossary_keys = sorted(
                key for key in used_acronym_keys if key in approved_acronyms
            )
            if glossary_keys:
                add_proposal(
                    key="content:acronyms_glossary",
                    kind="acronyms_glossary",
                    href="",
                    file="OPF",
                    label="Generar glosario EPUB de siglas aprobadas",
                    value="Glosario con %d sigla(s): %s"
                    % (len(glossary_keys), ", ".join(glossary_keys)),
                    description=(
                        "Crear glosario.xhtml, añadirlo al manifiesto/spine y "
                        "enlazarlo en el índice con %d sigla(s) aprobadas usadas."
                        % len(glossary_keys)
                    ),
                    finding_code="ABBREVIATION",
                    note="Solo incluye siglas aprobadas que aparecen en el libro.",
                    data={
                        "entries": approved_acronyms,
                        "used_keys": glossary_keys,
                        "language": language,
                        "slug": acronym_slug,
                    },
                )

    return {"proposals": proposals, "pending": pending}


def _rewrite_xhtml(tree) -> bytes:
    root = tree.getroot() if hasattr(tree, "getroot") else tree
    return (
        b'<?xml version="1.0" encoding="UTF-8"?>\n'
        b"<!DOCTYPE html>\n"
        + etree.tostring(root, encoding="UTF-8", method="xml")
    )


def apply_content_proposals(
    loaded,
    opf_root,
    proposals: list[dict[str, Any]],
    *,
    overrides: dict[str, Any] | None = None,
    confirmed: list[str] | tuple[str, ...] | set[str] | None = None,
) -> dict[str, Any]:
    """Aplica las propuestas de contenido confirmadas o con valor indicado."""
    overrides = dict(overrides or {})
    confirmed_set = {str(item) for item in (confirmed or [])}
    changes: list[dict[str, Any]] = []
    unapplied: list[dict[str, Any]] = []
    pending: list[dict[str, Any]] = []
    dirty: dict[str, tuple[Path, Any]] = {}

    def open_tree(href: str, path: Path):
        if href not in dirty:
            tree = _parse_xhtml(path)
            dirty[href] = (path, tree)
        return dirty[href][1].getroot()

    def record(
        proposal: dict[str, Any],
        *,
        action: str,
        before: Any,
        after: Any,
        origin: str,
        note: str,
        field: str | None = None,
        file: str | None = None,
    ) -> None:
        changes.append(
            {
                "field": field or proposal["key"],
                "action": action,
                "before": before,
                "after": after,
                "finding_code": proposal.get("finding_code") or "",
                "origin": origin,
                "confirmed": True,
                "note": note,
                "file": file if file is not None else (proposal.get("file") or ""),
            }
        )

    for proposal in proposals:
        key = str(proposal.get("key") or "")
        if not key:
            continue
        kind = str(proposal.get("content_kind") or "")
        if kind == "image_alt":
            if key not in overrides:
                pending.append(
                    {
                        "kind": "manual",
                        "key": key,
                        "field": key,
                        "finding_code": proposal.get("finding_code") or "IMG_ALT_MISSING",
                        "value": "",
                        "message": proposal.get("note")
                        or "Imagen sin alt: escribe el texto alternativo o marca la imagen como decorativa.",
                        "options": ["user_value"],
                    }
                )
                continue
            value = str(overrides.get(key) or "")
            path = loaded.package_dir / unquote(str(proposal.get("href") or ""))
            try:
                root = open_tree(str(proposal.get("href")), path)
            except Exception as exc:  # noqa: BLE001
                raise ContentFixError(
                    "No se pudo reabrir %s: %s" % (proposal.get("href"), exc)
                ) from exc
            imgs = root.xpath("//*[local-name()='img']")
            index = int(proposal.get("img_index") or 0)
            if index < 1 or index > len(imgs):
                continue
            img = imgs[index - 1]
            current_alt = img.get("alt")
            if current_alt is not None and current_alt == value:
                continue
            before = current_alt if current_alt is not None else ""
            img.set("alt", value)
            after = value if value else 'alt="" (decorativa)'
            record(
                proposal,
                action="replace" if before else "add",
                before=before,
                after=after,
                origin="user_input",
                note="Texto alternativo indicado por la persona."
                if value
                else "Imagen marcada como decorativa por la persona.",
                field="img alt (%s)" % proposal.get("href"),
            )
            continue

        if key not in confirmed_set and key not in overrides:
            unapplied.append(
                {
                    "kind": "confirmation_required",
                    "key": key,
                    "field": proposal.get("label") or key,
                    "content_kind": kind,
                    "finding_code": proposal.get("finding_code") or "",
                    "value": proposal.get("value") or "",
                    "message": proposal.get("note") or "",
                    "options": ["confirm", "skip"],
                }
            )
            continue

        if kind == "manifest_mathml":
            data = proposal.get("data") or {}
            target = None
            for item in opf_root.xpath(
                "/*[local-name()='package']/*[local-name()='manifest']/*[local-name()='item']"
            ):
                if data.get("item_id") and (item.get("id") or "").strip() == data["item_id"]:
                    target = item
                    break
                candidate_href = (item.get("href") or "").strip()
                if candidate_href == str(proposal.get("href") or ""):
                    target = item
                    break
            if target is None:
                continue
            props = [token for token in (target.get("properties") or "").split() if token]
            if "mathml" in {token.lower() for token in props}:
                continue
            before = " ".join(props)
            props.append("mathml")
            target.set("properties", " ".join(props))
            record(
                proposal,
                action="replace" if before else "add",
                before=before,
                after=" ".join(props),
                origin="derived_content",
                note="Propiedad mathml añadida al ítem del manifiesto que contiene MathML.",
                field='manifest properties (%s)' % proposal.get("href"),
            )
            continue

        if kind == "page_list":
            items = _ordered_xhtml_items(loaded, opf_root)
            opener = _RootOpener(items, open_tree)
            pagebreaks = _collect_pagebreaks(opener)
            found = _find_page_list_nav(opener) if pagebreaks else None
            if found is None:
                continue
            nav_href, nav_root, nav_el = found
            plan = _repair_page_list_root(
                nav_root, nav_href, pagebreaks, nav_el
            )
            if plan:
                record(
                    proposal,
                    action="replace",
                    before="",
                    after=_page_list_summary(plan),
                    origin="derived_content",
                    note="page-list reconstruido desde los saltos de página reales del spine.",
                    field="page-list",
                    file=nav_href,
                )
                changes[-1]["details"] = {"page_list": plan}
            continue

        if kind == "landmarks":
            language = str((proposal.get("data") or {}).get("language") or "es")
            items = _ordered_xhtml_items(loaded, opf_root)
            cached_roots: dict[str, Any] = {}

            def _cached_root(href: str, path: Path):
                if href not in cached_roots:
                    cached_roots[href] = open_tree(href, path)
                return cached_roots[href]

            opener = _RootOpener(items, _cached_root)
            plan = _plan_landmarks(loaded, opf_root, opener, language)
            if plan:
                record(
                    proposal,
                    action="add",
                    before="",
                    after="landmarks: %s" % ", ".join(plan["labels"]),
                    origin="derived_content",
                    note="Landmarks añadidos para enlazar documentos no lineales sin hipervínculo.",
                    field="landmarks",
                    file=plan["nav_href"],
                )
                changes[-1]["details"] = {"landmarks": plan}
            continue

        if kind == "doctype":
            normalized_docs: dict[str, str] = {}
            for doc_href, doc_path, _doc_file in _ordered_xhtml_items(
                loaded, opf_root
            ):
                try:
                    probe_tree = _parse_xhtml(doc_path)
                except Exception:  # noqa: BLE001
                    continue
                dt = _norm(probe_tree.docinfo.doctype)
                if dt and not _is_html5_doctype(dt):
                    open_tree(doc_href, doc_path)
                    normalized_docs[doc_href] = dt
            if normalized_docs:
                record(
                    proposal,
                    action="replace",
                    before="; ".join(sorted(set(normalized_docs.values()))),
                    after="<!DOCTYPE html>",
                    origin="derived_content",
                    note="DOCTYPE XHTML antiguo normalizado a HTML5 en los documentos XHTML.",
                    field="doctype",
                    file="XHTML",
                )
                changes[-1]["details"] = {"documents": normalized_docs}
            continue

        if kind == "tables":
            language = str((proposal.get("data") or {}).get("language") or "es")
            tables_applied: dict[str, list[dict[str, Any]]] = {}
            for doc_href, doc_path, _doc_file in _ordered_xhtml_items(
                loaded, opf_root
            ):
                try:
                    doc_root = open_tree(doc_href, doc_path)
                except Exception:  # noqa: BLE001
                    continue
                actions = _apply_table_fixes(doc_root, language)
                if actions:
                    tables_applied[doc_href] = actions
            if tables_applied:
                record(
                    proposal,
                    action="replace",
                    before="",
                    after=_table_summary(tables_applied),
                    origin="derived_content",
                    note="Tablas corregidas: caption, celdas th con scope, contenedor .table-scroll.",
                    field="tables",
                    file="XHTML",
                )
                changes[-1]["details"] = {"documents": tables_applied}
            continue

        if kind == "headings":
            language = str((proposal.get("data") or {}).get("language") or "es")
            applied_docs: dict[str, list[dict[str, str]]] = {}
            for doc_href, doc_path, _doc_file in _ordered_xhtml_items(
                loaded, opf_root
            ):
                try:
                    doc_root = open_tree(doc_href, doc_path)
                except Exception:  # noqa: BLE001
                    continue
                actions = _apply_heading_fixes(doc_root, doc_href, language)
                if actions:
                    applied_docs[doc_href] = actions
            if applied_docs:
                summary = "%d documento(s) ajustado(s) en su jerarquía de encabezados" % len(applied_docs)
                record(
                    proposal,
                    action="replace",
                    before="",
                    after=summary,
                    origin="derived_content",
                    note="Encabezados corregidos: <h1> oculto donde faltaba y rótulos de capítulo convertidos a <p>.",
                    field="headings",
                    file="XHTML",
                )
                changes[-1]["details"] = {"documents": applied_docs}
            continue

        if kind == "figures":
            language = str((proposal.get("data") or {}).get("language") or "es")
            applied_docs = {}
            for doc_href, doc_path, _doc_file in _ordered_xhtml_items(
                loaded, opf_root
            ):
                try:
                    doc_root = open_tree(doc_href, doc_path)
                except Exception:  # noqa: BLE001
                    continue
                actions = _apply_figure_fixes(doc_root, doc_href, language)
                if actions:
                    applied_docs[doc_href] = actions
            if applied_docs:
                total = sum(len(v) for v in applied_docs.values())
                record(
                    proposal,
                    action="replace",
                    before="",
                    after="%d figura(s) con <figcaption> (y alt revisado)" % total,
                    origin="derived_content",
                    note="Pie de figura añadido; alt deficientemente genérico sustituido por etiqueta descriptiva básica.",
                    field="figures",
                    file="XHTML",
                )
                changes[-1]["details"] = {"documents": applied_docs}
            continue

        if kind == "sections":
            applied_docs = {}
            for doc_href, doc_path, _doc_file in _ordered_xhtml_items(
                loaded, opf_root
            ):
                try:
                    doc_root = open_tree(doc_href, doc_path)
                except Exception:  # noqa: BLE001
                    continue
                actions = _apply_section_unwrap(doc_root)
                if actions:
                    applied_docs[doc_href] = actions
            if applied_docs:
                total = sum(len(v) for v in applied_docs.values())
                record(
                    proposal,
                    action="replace",
                    before="",
                    after="%d <section> sin nombre retirada(s)" % total,
                    origin="derived_content",
                    note="Secciones sin nombre que solo envolvían figuras movidas a su contenedor.",
                    field="sections",
                    file="XHTML",
                )
                changes[-1]["details"] = {"documents": applied_docs}
            continue

        if kind == "broken_anchors":
            roots_apply: dict[str, Any] = {}
            for doc_href, doc_path, _doc_file in _ordered_xhtml_items(
                loaded, opf_root
            ):
                try:
                    roots_apply[doc_href] = open_tree(doc_href, doc_path)
                except Exception:  # noqa: BLE001
                    continue
            actions_anchors = _repair_broken_anchors(roots_apply)
            if actions_anchors:
                record(
                    proposal,
                    action="replace",
                    before="",
                    after=_broken_anchors_summary(actions_anchors),
                    origin="derived_content",
                    note="Ids asignados a encabezados para resolver enlaces internos existentes.",
                    field="broken anchors",
                    file=", ".join(
                        sorted({a["target"].split("#", 1)[0] for a in actions_anchors})
                    ),
                )
                changes[-1]["details"] = {"anchors": actions_anchors}
            continue

        if kind == "link_names":
            language = str((proposal.get("data") or {}).get("language") or "es")
            applied_docs = {}
            for doc_href, doc_path, _doc_file in _ordered_xhtml_items(
                loaded, opf_root
            ):
                try:
                    doc_root = open_tree(doc_href, doc_path)
                except Exception:  # noqa: BLE001
                    continue
                actions = _apply_link_names(doc_root, language)
                if actions:
                    applied_docs[doc_href] = actions
            if applied_docs:
                total = sum(len(v) for v in applied_docs.values())
                record(
                    proposal,
                    action="replace",
                    before="",
                    after="%d enlace(s) con contexto accesible añadido" % total,
                    origin="derived_content",
                    note="Texto oculto visualmente añadido a enlaces numéricos de page-list y notas.",
                    field="link names",
                    file="XHTML",
                )
                changes[-1]["details"] = {"documents": applied_docs}
            continue

        if kind == "cover_image":
            cover_action = _apply_cover_image_fix(opf_root)
            if cover_action:
                record(
                    proposal,
                    action="replace" if cover_action["before"] else "add",
                    before=cover_action["before"],
                    after=cover_action["after"],
                    origin="derived_content",
                    note="Portada marcada con properties=\"cover-image\" en el manifiesto.",
                    field="manifest properties (cover-image)",
                )
            continue

        if kind == "semantics_roles":
            language = str((proposal.get("data") or {}).get("language") or "es")
            roles_by_doc: dict[str, list[dict[str, str]]] = {}
            for doc_href, doc_path, _doc_file in _ordered_xhtml_items(
                loaded, opf_root
            ):
                try:
                    doc_root = open_tree(doc_href, doc_path)
                except Exception as exc:  # noqa: BLE001
                    raise ContentFixError(
                        "No se pudo reabrir %s: %s" % (doc_href, exc)
                    ) from exc
                actions = _apply_semantic_roles(doc_root, language)
                if actions:
                    roles_by_doc[doc_href] = actions
            if roles_by_doc:
                record(
                    proposal,
                    action="replace",
                    before="",
                    after=_semantic_roles_summary(roles_by_doc),
                    origin="derived_content",
                    note="Roles ARIA/DPUB-ARIA añadidos según epub:type; pagebreak con título «Página N».",
                    field="semantic roles",
                    file="XHTML",
                )
                changes[-1]["details"] = {"documents": roles_by_doc}
            continue

        if kind == "semantics_types":
            types_by_doc: dict[str, list[dict[str, Any]]] = {}
            for doc_href, doc_path, _doc_file in _ordered_xhtml_items(
                loaded, opf_root
            ):
                try:
                    doc_root = open_tree(doc_href, doc_path)
                except Exception as exc:  # noqa: BLE001
                    raise ContentFixError(
                        "No se pudo reabrir %s: %s" % (doc_href, exc)
                    ) from exc
                actions = _apply_semantic_type_cleanup(doc_root)
                if actions:
                    types_by_doc[doc_href] = actions
            if types_by_doc:
                record(
                    proposal,
                    action="replace",
                    before="",
                    after=_semantic_types_summary(types_by_doc),
                    origin="derived_content",
                    note="Términos epub:type conocidos pero no permitidos retirados del elemento.",
                    field="epub:type cleanup",
                    file="XHTML",
                )
                changes[-1]["details"] = {"documents": types_by_doc}
            continue

        if kind == "acronyms":
            data = proposal.get("data") or {}
            entries = {
                str(key): str(value)
                for key, value in (data.get("entries") or {}).items()
                if str(key) and str(value).strip()
            }
            if not entries:
                continue
            first_occurrence = bool(data.get("first_occurrence", True))
            shared_used: set[str] = set()
            applied_by_doc: dict[str, dict[str, int]] = {}
            total_counts: Counter[str] = Counter()
            for doc_href, doc_path, _doc_file in _ordered_xhtml_items(
                loaded, opf_root
            ):
                try:
                    doc_root = open_tree(doc_href, doc_path)
                except Exception as exc:  # noqa: BLE001
                    raise ContentFixError(
                        "No se pudo reabrir %s: %s" % (doc_href, exc)
                    ) from exc
                result = apply_acronyms_to_document(
                    doc_root,
                    entries,
                    first_occurrence=first_occurrence,
                    used=shared_used,
                )
                if result["total"]:
                    applied_by_doc[doc_href] = dict(result["applied"])
                    total_counts.update(result["applied"])
            if applied_by_doc:
                record(
                    proposal,
                    action="replace",
                    before="",
                    after=_acronym_summary(total_counts, len(applied_by_doc)),
                    origin="derived_content",
                    note="Siglas aprobadas marcadas con <abbr title=...>; no se tocaron contextos prohibidos.",
                    field="acronyms",
                )
                changes[-1]["details"] = {
                    "documents": applied_by_doc,
                    "siglas": dict(total_counts),
                }
            continue

        if kind == "acronyms_glossary":
            data = proposal.get("data") or {}
            entries = {
                str(key): str(value)
                for key, value in (data.get("entries") or {}).items()
                if str(key) and str(value).strip()
            }
            used_keys = [
                str(key)
                for key in data.get("used_keys") or []
                if str(key) in entries
            ]
            if not entries or not used_keys:
                continue
            language = str(data.get("language") or "es")
            glossary_bytes = build_glossary_xhtml(
                used_keys, entries, language=language
            )
            if not glossary_bytes:
                continue
            manifests = opf_root.xpath(
                "/*[local-name()='package']/*[local-name()='manifest']"
            )
            if not manifests:
                continue
            manifest = manifests[0]
            used_hrefs = {
                (el.get("href") or "").strip()
                for el in manifest.xpath("./*[local-name()='item']")
            }
            used_ids = {
                (el.get("id") or "").strip()
                for el in manifest.xpath("./*[local-name()='item']")
                if el.get("id")
            }
            filename = "glosario.xhtml"
            index = 2
            while filename in used_hrefs or (loaded.package_dir / filename).exists():
                filename = "glosario-%d.xhtml" % index
                index += 1
            (loaded.package_dir / filename).write_bytes(glossary_bytes)
            item_id = "glossary"
            index = 2
            while item_id in used_ids:
                item_id = "glossary%d" % index
                index += 1
            etree.SubElement(
                manifest,
                OPF + "item",
                id=item_id,
                href=filename,
                **{"media-type": "application/xhtml+xml"},
            )
            spines = opf_root.xpath(
                "/*[local-name()='package']/*[local-name()='spine']"
            )
            if spines:
                etree.SubElement(spines[0], OPF + "itemref", idref=item_id)
            nav_items = [
                el
                for el in manifest.xpath("./*[local-name()='item']")
                if "nav" in (el.get("properties") or "").split()
            ]
            glossary_title = (
                "Glossary"
                if _lang_base(language) == "en"
                else "Glosario"
            )
            if nav_items:
                nav_href = (nav_items[0].get("href") or "").strip()
                nav_path = (loaded.package_dir / unquote(nav_href)).resolve()
                if nav_path.is_file():
                    try:
                        nav_root = open_tree(nav_href, nav_path)
                    except Exception:  # noqa: BLE001
                        nav_root = None
                    if nav_root is not None:
                        for nav in nav_root.xpath("//*[local-name()='nav']"):
                            tokens = (
                                nav.get(EPUB_TYPE_ATTR)
                                or nav.get("epub:type")
                                or ""
                            ).split()
                            if "toc" not in tokens:
                                continue
                            ols = nav.xpath("./*[local-name()='ol']")
                            if ols:
                                li = etree.SubElement(ols[0], XHTML + "li")
                                link = etree.SubElement(
                                    li, XHTML + "a", href=filename
                                )
                                link.text = glossary_title
                            break
            record(
                proposal,
                action="add",
                before="",
                after=filename,
                origin="derived_content",
                note="Glosario generado solo con siglas aprobadas usadas en el libro; añadido a manifiesto, spine y nav.",
                field="acronym glossary",
                file=filename,
            )
            continue

        href = str(proposal.get("href") or "")
        path = loaded.package_dir / unquote(href)
        try:
            root = open_tree(href, path)
        except Exception as exc:  # noqa: BLE001
            raise ContentFixError(
                "No se pudo reabrir %s: %s" % (href, exc)
            ) from exc

        if kind == "html_lang":
            target = str((proposal.get("data") or {}).get("target") or "")
            html = _html_element(root)
            before = ""
            had_language = False
            if html is not None:
                before = 'lang="%s" xml:lang="%s"' % (
                    _norm(html.get("lang")) or "",
                    _norm(html.get(XML_LANG)) or "",
                )
                had_language = bool(
                    _norm(html.get("lang")) or _norm(html.get(XML_LANG))
                )
            if _apply_lang(html, target, root):
                record(
                    proposal,
                    action="replace" if had_language else "add",
                    before=before,
                    after='lang="%s" xml:lang="%s"' % (target, target),
                    origin="derived_content",
                    note="Idioma tomado del propio documento o del dc:language del libro.",
                    field="html lang (%s)" % href,
                )
        elif kind == "document_title":
            before = ""
            titles = root.xpath("//*[local-name()='title']")
            if titles:
                before = _text(titles[0])
            if _apply_title(root, str(proposal.get("value") or "")):
                record(
                    proposal,
                    action="replace" if before else "add",
                    before=before,
                    after=str(proposal.get("value") or ""),
                    origin="derived_content",
                    note="Título de documento tomado del primer encabezado o del título del libro.",
                    field="document title (%s)" % href,
                )
        elif kind == "language_parts":
            base_language = str((proposal.get("data") or {}).get("language") or "")
            try:
                tagged_report = _apply_language_parts(root, base_language)
            except Exception as exc:  # noqa: BLE001
                raise ContentFixError(
                    "No se pudo etiquetar idioma de partes en %s: %s"
                    % (href, exc)
                ) from exc
            if tagged_report.tags:
                record(
                    proposal,
                    action="add",
                    before="",
                    after=_format_language_parts(tagged_report),
                    origin="derived_content",
                    note="Partes en otro idioma etiquetadas con lang y xml:lang.",
                    field="language parts (%s)" % href,
                )
        elif kind == "main_landmark":
            if _apply_main(root):
                record(
                    proposal,
                    action="add",
                    before="",
                    after="<main> alrededor del contenido de <body>",
                    origin="derived_content",
                    note="Landmark principal añadido; revisar el resultado visual.",
                    field="landmark main (%s)" % href,
                )
        elif kind == "nav_name":
            language = str((proposal.get("data") or {}).get("language") or "")
            applied = _apply_nav_labels(root, language)
            if applied:
                record(
                    proposal,
                    action="add",
                    before="",
                    after=", ".join('title="%s"' % label for _, label in applied),
                    origin="derived_content",
                    note="Nombre accesible deducido del tipo de navegación.",
                    field="nav title (%s)" % href,
                )
        elif kind == "epub_type":
            applied = _apply_epub_types(root)
            if applied:
                record(
                    proposal,
                    action="replace",
                    before=", ".join(dict.fromkeys(src for src, _ in applied)),
                    after=", ".join(dict.fromkeys(dst for _, dst in applied)),
                    origin="derived_content",
                    note="Sustitución de términos epub:type deprecados por su equivalente vigente.",
                    field="epub:type (%s)" % href,
                )
        elif kind == "aria_cleanup":
            result = _apply_aria(root)
            if result["removed_labels"] or result["removed_roles"]:
                record(
                    proposal,
                    action="replace",
                    before="aria-label vacío (%d), roles no válidos (%d)"
                    % (result["removed_labels"], result["removed_roles"]),
                    after="normalizado",
                    origin="derived_content",
                    note="Se eliminaron atributos ARIA vacíos o roles desconocidos/abstractos.",
                    field="aria cleanup (%s)" % href,
                )

    for href, (path, tree) in dirty.items():
        try:
            payload = _rewrite_xhtml(tree)
            path.write_bytes(payload)
        except Exception as exc:  # noqa: BLE001
            raise ContentFixError(
                "No se pudo guardar %s: %s" % (href, exc)
            ) from exc

    return {"changes": changes, "unapplied": unapplied, "pending": pending}
