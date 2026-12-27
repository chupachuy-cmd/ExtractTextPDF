"""Inventario, aprobación por libro y marcado ``<abbr>`` en EPUB existentes.

Reutiliza la base y las reglas de ``acronyms.py`` (solo entradas ``approved``,
contextos prohibidos, primera aparición opcional, nada de expansiones
inventadas). A diferencia de ``acronyms._tag_tree``, crea los ``<abbr>`` en el
namespace XHTML del documento para que el EPUB siga siendo XHTML válido.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from datetime import date
from pathlib import Path
from typing import Any
from urllib.parse import unquote

from lxml import etree

from acronyms import (
    _CANDIDATE_RE,
    _COMMON_UPPER,
    _forbidden,
    _overlaps_skip,
    _pattern,
    load_entry_records,
)

PROJECT_ROOT = Path(__file__).resolve().parent
ACRONYMS_DIR = PROJECT_ROOT / "acronyms"
GLOBAL_PATH = ACRONYMS_DIR / "global.json"
BOOKS_DIR = ACRONYMS_DIR / "books"
_ROMAN_RE = re.compile(r"^[IVXLCDM]+$")
_XHTML_MEDIA_TYPES = {"application/xhtml+xml", "text/html"}


def book_slug(source_name: str) -> str:
    """Identificador estable del libro (quita sufijos de salida .corregido/.epub3)."""
    raw = Path(str(source_name or "libro.epub").strip()).name
    lower = raw.lower()
    for suffix in (".corregido.epub", ".epub3.epub"):
        if lower.endswith(suffix):
            raw = raw[: -len(suffix)]
            break
    else:
        if lower.endswith(".epub"):
            raw = raw[:-5]
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", raw).strip("._-")
    return cleaned or "libro"


def book_file(slug: str, books_dir: Path | str | None = None) -> Path:
    base = Path(books_dir) if books_dir is not None else BOOKS_DIR
    return base / ("%s.json" % book_slug(slug))


def _read_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {}
    return data if isinstance(data, dict) else {}


def load_known_records(
    slug: str, *, books_dir: Path | str | None = None
) -> dict[str, dict]:
    """Entradas crudas global + libro (precedencia del libro)."""
    records: dict[str, dict] = {}
    global_data = _read_json(GLOBAL_PATH)
    for key, entry in (global_data.get("entries") or {}).items():
        if isinstance(entry, dict):
            records[str(key)] = dict(entry)
    book_data = _read_json(book_file(slug, books_dir))
    for key, entry in (book_data.get("entries") or {}).items():
        if isinstance(entry, dict):
            records[str(key)] = dict(entry)
    return records


def approved_entries(
    slug: str, *, books_dir: Path | str | None = None
) -> dict[str, str]:
    """Expansiones aprobadas (libro > global) listas para marcar ``<abbr>``."""
    path = book_file(slug, books_dir)
    records = load_entry_records(
        GLOBAL_PATH,
        path if path.is_file() else None,
        status="approved",
        domain_paths=[],
    )
    return {
        key: str(entry.get("expansion") or "").strip()
        for key, entry in records.items()
        if str(entry.get("expansion") or "").strip()
    }


def approved_records(
    slug: str, *, books_dir: Path | str | None = None
) -> dict[str, dict]:
    path = book_file(slug, books_dir)
    return load_entry_records(
        GLOBAL_PATH,
        path if path.is_file() else None,
        status="approved",
        domain_paths=[],
    )


def save_book_entries(
    slug: str,
    updates: dict[str, dict[str, Any]],
    *,
    books_dir: Path | str | None = None,
) -> Path:
    """Guarda/actualiza aprobaciones o ignores de siglas del libro."""
    target = book_file(slug, books_dir)
    data = _read_json(target)
    entries = data.get("entries")
    if not isinstance(entries, dict):
        entries = {}
    today = date.today().isoformat()
    for acronym, values in (updates or {}).items():
        key = str(acronym or "").strip()
        if not key or not isinstance(values, dict):
            continue
        status = str(values.get("status") or "approved").strip().lower()
        if status not in ("approved", "ignored"):
            status = "approved"
        expansion = str(values.get("expansion") or "").strip()
        if status == "approved" and not expansion:
            raise ValueError("La sigla %s necesita una expansión para aprobarse." % key)
        entry = {
            "expansion": expansion,
            "type": "sigla",
            "language": str(values.get("language") or "es").strip() or "es",
            "scope": book_slug(slug),
            "status": status,
            "source": "manual",
            "reviewed_by": "revisión manual",
            "reviewed_at": today,
            "glossary": bool(values.get("glossary", False)),
        }
        entries[key] = entry
    payload = {"book": book_slug(slug), "entries": dict(sorted(entries.items()))}
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="",
    )
    return target


def _collect_visible_text(root) -> str:
    chunks: list[str] = []

    def walk(node) -> None:
        if not isinstance(node.tag, str):
            return
        if _forbidden(node):
            return
        if node.text:
            chunks.append(node.text)
        for child in node:
            if isinstance(child.tag, str):
                if not _forbidden(child):
                    walk(child)
                if child.tail:
                    chunks.append(child.tail)
            elif child.tail:
                chunks.append(child.tail)

    walk(root)
    return re.sub(r"\s+", " ", " ".join(chunks)).strip()


def _ordered_documents(loaded, inventory: dict[str, Any]) -> list[dict[str, Any]]:
    documents = list(inventory.get("documents") or [])
    by_href = {str(doc.get("href") or ""): doc for doc in documents}
    ordered: list[dict[str, Any]] = []
    seen: set[str] = set()
    for entry in inventory.get("spine") or []:
        href = str(entry.get("href") or "")
        if href and href in by_href and href not in seen:
            ordered.append(by_href[href])
            seen.add(href)
    for doc in documents:
        href = str(doc.get("href") or "")
        if href and href not in seen:
            ordered.append(doc)
            seen.add(href)
    return ordered


def build_acronym_inventory(
    loaded,
    inventory: dict[str, Any],
    *,
    slug: str | None = None,
    books_dir: Path | str | None = None,
    limit: int = 120,
    min_count: int = 1,
) -> dict[str, Any]:
    """Escanea el EPUB y clasifica candidatos frente a la base de siglas."""
    slug = book_slug(slug or loaded.source_name)
    known = load_known_records(slug, books_dir=books_dir)
    approved = approved_entries(slug, books_dir=books_dir)
    counts: Counter[str] = Counter()
    docs_by_token: dict[str, list[str]] = {}
    context_by_token: dict[str, str] = {}
    total_candidates = 0
    for doc in _ordered_documents(loaded, inventory):
        href = str(doc.get("href") or "")
        path = (loaded.package_dir / unquote(href)).resolve() if href else None
        if path is None or not path.is_file():
            continue
        try:
            root = etree.parse(
                str(path),
                etree.XMLParser(resolve_entities=False, no_network=True),
            ).getroot()
        except Exception:  # noqa: BLE001
            continue
        text = _collect_visible_text(root)
        for match in _CANDIDATE_RE.finditer(text):
            token = match.group(1).strip("-")
            if (
                len(token) < 2
                or token in _COMMON_UPPER
                or _ROMAN_RE.match(token)
                or sum(ch.isalpha() for ch in token) < 2
                or _overlaps_skip(text, match.start(), match.end())
            ):
                continue
            total_candidates += 1
            counts[token] += 1
            docs = docs_by_token.setdefault(token, [])
            if href not in docs:
                docs.append(href)
            if token not in context_by_token:
                snippet = text[max(0, match.start() - 70): match.end() + 70]
                context_by_token[token] = snippet.strip()

    rows: list[dict[str, Any]] = []
    for token, count in counts.items():
        if count < min_count:
            continue
        record = known.get(token) or {}
        status = str(record.get("status") or "").strip().lower()
        expansion = str(record.get("expansion") or "").strip()
        if token in approved:
            effective_status = "approved"
            expansion = approved[token]
        elif status == "ignored":
            effective_status = "ignored"
        elif status in ("approved", "proposed", "candidate", "ambiguous"):
            effective_status = status if expansion or status != "approved" else "candidate"
        else:
            effective_status = "candidate"
        rows.append(
            {
                "acronym": token,
                "count": count,
                "documents": docs_by_token.get(token, []),
                "context": context_by_token.get(token, ""),
                "status": effective_status,
                "expansion": expansion,
                "glossary": bool(record.get("glossary", False)),
                "book_slug": slug,
            }
        )
    rows.sort(key=lambda row: (-row["count"], row["acronym"]))
    rows = rows[:limit]
    summary = Counter(row["status"] for row in rows)
    return {
        "book_slug": slug,
        "book_file": book_file(slug, books_dir).as_posix(),
        "candidates": rows,
        "summary": {
            "candidates": len(rows),
            "total_occurrences": total_candidates,
            "approved": summary.get("approved", 0),
            "proposed": summary.get("proposed", 0),
            "candidate": summary.get("candidate", 0),
            "ignored": summary.get("ignored", 0),
        },
    }


def acronym_inventory_to_csv(inventory: dict[str, Any] | None) -> str:
    import csv
    import io

    columns = [
        "Sigla",
        "Apariciones",
        "Documentos",
        "Estado",
        "Expansión",
        "Glosario",
        "Contexto",
    ]
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=columns, lineterminator="\n")
    writer.writeheader()
    for row in (inventory or {}).get("candidates") or []:
        writer.writerow(
            {
                "Sigla": row.get("acronym") or "",
                "Apariciones": row.get("count", 0),
                "Documentos": "; ".join(row.get("documents") or []),
                "Estado": row.get("status") or "",
                "Expansión": row.get("expansion") or "",
                "Glosario": "sí" if row.get("glossary") else "no",
                "Contexto": row.get("context") or "",
            }
        )
    return buffer.getvalue()


def _abbr_namespace(root) -> str:
    tag = root.tag
    if isinstance(tag, str) and tag.startswith("{"):
        return tag[1:].split("}", 1)[0]
    return ""


def _wrap_node_text(
    owner,
    attr: str,
    text: str,
    pattern,
    entries: dict[str, str],
    *,
    namespace: str,
    used: set[str] | None,
    applied: Counter,
) -> bool:
    if not text:
        return False
    matches = [
        match
        for match in pattern.finditer(text)
        if (used is None or match.group("acr") not in used)
        and not _overlaps_skip(text, match.start(), match.end())
    ]
    if not matches:
        return False
    selected = []
    local_used = set(used) if used is not None else None
    for match in matches:
        key = match.group("acr")
        if local_used is not None and key in local_used:
            continue
        selected.append(match)
        if local_used is not None:
            local_used.add(key)
    if not selected:
        return False
    tag_name = "{%s}abbr" % namespace if namespace else "abbr"
    first_text = text[: selected[0].start()]
    nodes = []
    for index, match in enumerate(selected):
        key = match.group("acr")
        abbr = etree.Element(tag_name)
        abbr.set("title", entries[key])
        abbr.set("data-acronym", key)
        abbr.text = key
        abbr.tail = (
            text[match.end(): selected[index + 1].start()]
            if index + 1 < len(selected)
            else text[match.end():]
        )
        nodes.append(abbr)
        if used is not None:
            used.add(key)
        applied[key] += 1
    if attr == "text":
        owner.text = first_text
        parent = owner
        index = 0
    else:
        owner.tail = first_text
        parent = owner.getparent()
        index = parent.index(owner) + 1
    for offset, abbr in enumerate(nodes):
        parent.insert(index + offset, abbr)
    return True


def apply_acronyms_to_document(
    root,
    entries: dict[str, str],
    *,
    first_occurrence: bool = True,
    used: set[str] | None = None,
) -> dict[str, Any]:
    """Marca ``<abbr>`` en un árbol XHTML/HTML respetando contextos prohibidos."""
    applied: Counter = Counter()
    if not entries:
        return {"applied": {}, "total": 0}
    pattern = _pattern(entries)
    if first_occurrence:
        if used is None:
            used = set()
        for existing in root.xpath("//*[local-name()='abbr']"):
            key = (existing.get("data-acronym") or "").strip() or (
                "".join(existing.itertext()).strip()
            )
            if key in entries:
                used.add(key)
        active_used: set[str] | None = used
    else:
        active_used = None
    namespace = _abbr_namespace(root)
    for el in list(root.iter()):
        if not isinstance(el.tag, str):
            continue
        if _forbidden(el):
            continue
        if el.text:
            _wrap_node_text(
                el,
                "text",
                el.text,
                pattern,
                entries,
                namespace=namespace,
                used=active_used,
                applied=applied,
            )
        for child in list(el):
            if child.tail and not _forbidden(el):
                _wrap_node_text(
                    child,
                    "tail",
                    child.tail,
                    pattern,
                    entries,
                    namespace=namespace,
                    used=active_used,
                    applied=applied,
                )
    return {"applied": dict(applied), "total": sum(applied.values())}


def build_glossary_xhtml(
    used_keys: list[str],
    entries: dict[str, str],
    *,
    language: str = "es",
    title: str | None = None,
) -> bytes:
    """Genera un glosario XHTML accesible para incluir en el EPUB."""
    keys = [
        key
        for key in sorted(set(used_keys), key=lambda item: item.casefold())
        if key in entries
    ]
    if not keys:
        return b""
    base = (language or "es").split("-")[0].lower()
    heading = title or ("Glossary" if base == "en" else "Glosario")
    nsmap = {None: "http://www.w3.org/1999/xhtml", "epub": "http://www.idpf.org/2007/ops"}
    root = etree.Element("{http://www.w3.org/1999/xhtml}html", nsmap=nsmap)
    root.set("lang", language or "es")
    root.set("{http://www.w3.org/XML/1998/namespace}lang", language or "es")
    head = etree.SubElement(root, "{http://www.w3.org/1999/xhtml}head")
    title_el = etree.SubElement(head, "{http://www.w3.org/1999/xhtml}title")
    title_el.text = heading
    body = etree.SubElement(root, "{http://www.w3.org/1999/xhtml}body")
    main = etree.SubElement(body, "{http://www.w3.org/1999/xhtml}main")
    section = etree.SubElement(main, "{http://www.w3.org/1999/xhtml}section")
    section.set("{http://www.idpf.org/2007/ops}type", "glossary")
    section.set("role", "doc-glossary")
    h1 = etree.SubElement(section, "{http://www.w3.org/1999/xhtml}h1")
    h1.text = heading
    dl = etree.SubElement(section, "{http://www.w3.org/1999/xhtml}dl")
    for key in keys:
        dt = etree.SubElement(dl, "{http://www.w3.org/1999/xhtml}dt")
        abbr = etree.SubElement(dt, "{http://www.w3.org/1999/xhtml}abbr")
        abbr.set("title", entries[key])
        abbr.set("data-acronym", key)
        abbr.text = key
        dd = etree.SubElement(dl, "{http://www.w3.org/1999/xhtml}dd")
        dd.text = entries[key]
    return (
        b'<?xml version="1.0" encoding="UTF-8"?>\n'
        b"<!DOCTYPE html>\n"
        + etree.tostring(root, encoding="UTF-8")
    )
