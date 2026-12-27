"""Matriz e informe de idiomas de un EPUB existente."""

from __future__ import annotations

import csv
import io
import re
from pathlib import Path
from urllib.parse import unquote
from typing import Any

from lxml import etree

XML_LANG = "{http://www.w3.org/XML/1998/namespace}lang"
_XHTML_MEDIA_TYPES = {"application/xhtml+xml", "text/html"}
_BCP47_RE = re.compile(r"^[A-Za-z]{2,3}(?:-[A-Za-z0-9]{1,8})*$")


def _norm(text: str | None) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def _valid(value: str) -> bool:
    return bool(_BCP47_RE.match(_norm(value)))


def _parse(path: Path):
    return etree.parse(
        str(path), etree.XMLParser(resolve_entities=False, no_network=True)
    )


def _local(el) -> str:
    if not isinstance(el.tag, str):
        return ""
    try:
        return etree.QName(el).localname.lower()
    except Exception:  # noqa: BLE001
        return el.tag.lower()


def build_language_matrix(
    loaded, inventory: dict[str, Any]
) -> dict[str, Any]:
    """Idioma declarado en OPF y en `<html>`/`<body>` de cada documento."""
    metadata = inventory.get("metadata") or {}
    package = inventory.get("package") or {}
    dc_language = _norm(metadata.get("language"))
    package_xml_lang = ""
    try:
        opf_root = _parse(loaded.opf_path).getroot()
        package_xml_lang = _norm(opf_root.get(XML_LANG))
    except Exception:  # noqa: BLE001
        opf_root = None
    package_ok = bool(package_xml_lang and _valid(package_xml_lang))
    package_matches = bool(
        package_ok
        and dc_language
        and _valid(dc_language)
        and package_xml_lang.lower() == dc_language.lower()
    )
    if not package_xml_lang:
        package_status = "ausente"
    elif not package_ok:
        package_status = "incoherente"
    elif dc_language and _valid(dc_language) and not package_matches:
        package_status = "incoherente"
    else:
        package_status = "coherente"

    # Orden de spine primero, luego resto de documentos del inventario.
    documents = list(inventory.get("documents") or [])
    by_href = {str(doc.get("href") or ""): doc for doc in documents}
    ordered_hrefs: list[str] = []
    for entry in inventory.get("spine") or []:
        href = str(entry.get("href") or "")
        if href and href in by_href and href not in ordered_hrefs:
            ordered_hrefs.append(href)
    for doc in documents:
        href = str(doc.get("href") or "")
        if href and href not in ordered_hrefs:
            ordered_hrefs.append(href)

    rows: list[dict[str, Any]] = []
    for href in ordered_hrefs:
        doc = by_href.get(href) or {}
        path = (loaded.package_dir / unquote(href)).resolve() if href else None
        html_lang = ""
        html_xml_lang = ""
        body_lang = ""
        body_xml_lang = ""
        status = "no_verificable"
        detail = ""
        if path is None or not path.is_file():
            detail = "No existe el documento."
        else:
            try:
                root = _parse(path).getroot()
            except Exception as exc:  # noqa: BLE001
                detail = "No se pudo analizar: %s" % exc
            else:
                html = root if _local(root) == "html" else None
                if html is None:
                    found = root.xpath("//*[local-name()='html']")
                    html = found[0] if found else None
                bodies = root.xpath("//*[local-name()='body']")
                body = bodies[0] if bodies else None
                if html is not None:
                    html_lang = _norm(html.get("lang"))
                    html_xml_lang = _norm(html.get(XML_LANG))
                if body is not None:
                    body_lang = _norm(body.get("lang"))
                    body_xml_lang = _norm(body.get(XML_LANG))
                body_values = [value for value in (body_lang, body_xml_lang) if value]
                body_valid = all(_valid(value) for value in body_values)
                html_values = [value for value in (html_lang, html_xml_lang) if value]
                html_valid_present = all(_valid(value) for value in html_values)
                if not html_values and not body_values:
                    status = "ausente"
                    detail = "Sin lang/xml:lang en <html> ni en <body>."
                elif not html_valid_present or not body_valid or (
                    html_lang and html_xml_lang and html_lang.lower() != html_xml_lang.lower()
                ):
                    status = "incoherente"
                    detail = "Hay valores BCP 47 inválidos o lang/xml:lang no coinciden."
                elif not html_lang or not html_xml_lang:
                    status = "parcial"
                    if not html_values and body_values:
                        detail = "Idioma solo en <body>; falta en <html>."
                    else:
                        detail = "Falta lang o xml:lang en <html>."
                elif body_values and any(
                    value.lower() != html_lang.lower() for value in body_values
                ):
                    status = "incoherente"
                    detail = "El idioma de <body> no coincide con el de <html>."
                else:
                    status = "coherente"
                    detail = "lang y xml:lang coherentes en <html>."
        rows.append(
            {
                "href": href,
                "document": Path(href).name or href,
                "in_spine": bool(doc.get("in_spine")),
                "html_lang": html_lang,
                "html_xml_lang": html_xml_lang,
                "body_lang": body_lang,
                "body_xml_lang": body_xml_lang,
                "status": status,
                "detail": detail,
            }
        )

    counts = {"coherente": 0, "parcial": 0, "ausente": 0, "incoherente": 0, "no_verificable": 0}
    for row in rows:
        counts[row["status"]] = counts.get(row["status"], 0) + 1
    return {
        "dc_language": dc_language,
        "dc_language_valid": _valid(dc_language) if dc_language else False,
        "package_xml_lang": package_xml_lang,
        "package_status": package_status,
        "package_matches_dc_language": package_matches,
        "epub_version": str(package.get("version") or ""),
        "documents": rows,
        "summary": {
            "total": len(rows),
            **counts,
        },
    }


def language_matrix_to_csv(language_matrix: dict[str, Any] | None) -> str:
    matrix = language_matrix or {}
    columns = [
        "Documento",
        "En spine",
        "html lang",
        "html xml:lang",
        "body lang",
        "body xml:lang",
        "Estado",
        "Detalle",
    ]
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=columns, lineterminator="\n")
    writer.writeheader()
    for row in matrix.get("documents") or []:
        writer.writerow(
            {
                "Documento": row.get("href") or row.get("document") or "",
                "En spine": "sí" if row.get("in_spine") else "no",
                "html lang": row.get("html_lang") or "",
                "html xml:lang": row.get("html_xml_lang") or "",
                "body lang": row.get("body_lang") or "",
                "body xml:lang": row.get("body_xml_lang") or "",
                "Estado": row.get("status") or "",
                "Detalle": row.get("detail") or "",
            }
        )
    return buffer.getvalue()
