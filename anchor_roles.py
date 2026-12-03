"""Migración de roles ARIA en anclas de notas de HTML heredado.

Los HTML generados antes de que el normalizador emitiera ``role`` conservan
``epub:type="noteref"`` / ``epub:type="backlink"`` pero carecen de
``role="doc-noteref"`` / ``role="doc-backlink"`` y de ``aria-label``. Esta
migración rellena solo esas anclas y deja intactos los enlaces normales.
"""

from __future__ import annotations

import re
from pathlib import Path

from lxml import etree, html as lxml_html

from epub_semantics import role_for

FORWARD_ROLE = role_for("noteref", "a") or "doc-noteref"
BACK_ROLE = role_for("backlink", "a") or "doc-backlink"

_AUTHOR_PARENT_CLASS = "versalitas"


def _local_epub_type(anchor) -> str:
    return (
        anchor.get("epub:type")
        or anchor.get("data-epub-type")
        or anchor.get("{%s}type" % "http://www.idpf.org/2007/ops")
        or ""
    ).strip()


def _classes(anchor) -> set[str]:
    return set((anchor.get("class") or "").split())


def _marker(anchor) -> str:
    return re.sub(r"\s+", " ", anchor.text_content()).strip()


def _note_id(href: str) -> str:
    if href.startswith("#"):
        return href[1:]
    return href


def _author_name_before(anchor) -> str:
    """Nombre del autor que precede al enlace dentro de un p.versalitas."""
    parent = anchor.getparent()
    if parent is None:
        return ""
    if _AUTHOR_PARENT_CLASS not in (parent.get("class") or "").split():
        return ""
    chunks = []
    if parent.text:
        chunks.append(parent.text)
    for child in parent:
        if child is anchor:
            break
        chunks.append("".join(child.itertext()))
        if child.tail:
            chunks.append(child.tail)
    return re.sub(r"\s+", " ", "".join(chunks)).strip()


def _is_backlink(anchor) -> bool:
    href = anchor.get("href") or ""
    return _local_epub_type(anchor).lower() == "backlink" or href.endswith("-back")


def _is_forward(anchor) -> bool:
    if _is_backlink(anchor):
        return False
    href = anchor.get("href") or ""
    return (
        _local_epub_type(anchor).lower() == "noteref"
        or "header-notes" in _classes(anchor)
        or href.startswith("#nota-")
    )


def _forward_label(anchor, author_name: str) -> str:
    if author_name:
        return "Ir a la nota del autor: %s" % author_name
    marker = _marker(anchor)
    if marker.isdigit():
        return "Ir a la nota %s" % marker
    return "Ir a la nota del autor"


def _back_label(anchor, author_name: str) -> str:
    if author_name:
        return "Volver a la referencia de la nota del autor: %s" % author_name
    marker = _marker(anchor)
    if marker.isdigit():
        return "Volver a la referencia de la nota %s" % marker
    return "Volver a la referencia de la nota del autor"


def migrate_html_text(html_text: str) -> tuple[str, int]:
    """Devuelve (HTML migrado, número de anclas modificadas)."""
    root = lxml_html.document_fromstring(html_text)
    anchors = [a for a in root.iter() if isinstance(a.tag, str) and a.tag.lower() == "a"]

    # Primera pasada: nota -> nombre de autor, tomado de la firma.
    author_by_note = {}
    for anchor in anchors:
        if not _is_forward(anchor):
            continue
        name = _author_name_before(anchor)
        if name:
            author_by_note[_note_id(anchor.get("href") or "")] = name

    changed = 0
    for anchor in anchors:
        if _is_backlink(anchor):
            role = BACK_ROLE
            note_id = _note_id(anchor.get("href") or "")
            if note_id.endswith("-back"):
                note_id = note_id[:-5]
            label = _back_label(anchor, author_by_note.get(note_id, ""))
        elif _is_forward(anchor):
            role = FORWARD_ROLE
            label = _forward_label(anchor, _author_name_before(anchor))
        else:
            continue

        before = dict(anchor.attrib)
        if not (anchor.get("role") or "").strip():
            anchor.set("role", role)
        if not (anchor.get("aria-label") or "").strip():
            anchor.set("aria-label", label)
        if dict(anchor.attrib) != before:
            changed += 1

    # En HTML web, epub:type no es un atributo estándar: se conserva como
    # data-epub-type (el conversor EPUB lo vuelve a convertir en epub:type).
    for el in root.iter():
        if not isinstance(el.tag, str):
            continue
        etype = (el.get("epub:type") or "").strip()
        if not etype:
            continue
        if not (el.get("data-epub-type") or "").strip():
            el.set("data-epub-type", etype)
        del el.attrib["epub:type"]

    migrated = etree.tostring(
        root,
        encoding="unicode",
        method="html",
        doctype="<!DOCTYPE html>",
    )
    return migrated + "\n", changed


def migrate_html_file(path: Path | str) -> int:
    """Migra un archivo HTML en disco y devuelve cuántas anclas cambió."""
    path = Path(path)
    text = path.read_text(encoding="utf-8")
    migrated, changed = migrate_html_text(text)
    if migrated != text:
        path.write_text(migrated, encoding="utf-8")
    return changed


def migrate_html_folder(folder: Path | str) -> list[tuple[Path, int]]:
    """Migra todos los .html de una carpeta. Devuelve (archivo, cambios)."""
    folder = Path(folder)
    results = []
    for path in sorted(folder.glob("*.html")):
        changed = migrate_html_file(path)
        if changed:
            results.append((path, changed))
    return results


if __name__ == "__main__":
    import sys

    if len(sys.argv) != 2:
        raise SystemExit("Uso: python anchor_roles.py <carpeta_html>")
    for path, changed in migrate_html_folder(sys.argv[1]):
        print("%s: %d anclas" % (path, changed))
