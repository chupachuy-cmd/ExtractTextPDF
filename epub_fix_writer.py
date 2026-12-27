"""Empaquetado del EPUB corregido sin tocar el original.

Escribe un ZIP EPUB OCF determinista: ``mimetype`` como primera entrada, sin
comprimir y con el contenido exacto; el resto de archivos en orden estable.
Los metadatos de fecha del ZIP se fijan para que dos ejecuciones con la misma
entrada produzcan los mismos bytes.
"""

from __future__ import annotations

import io
import zipfile
from pathlib import Path

MIMETYPE = b"application/epub+zip"
_FIXED_DATE = (1980, 1, 1, 0, 0, 0)
_FIXED_ATTR = 0o600 << 16


class EpubWriterError(ValueError):
    """No se pudo escribir el EPUB corregido."""


def pack_epub_folder(root: Path | str) -> bytes:
    """Empaqueta una carpeta EPUB (con mimetype/container/OPF) en bytes."""
    root = Path(root)
    if not root.is_dir():
        raise EpubWriterError("No existe la carpeta a empaquetar: %s" % root)
    files = sorted(
        (path for path in root.rglob("*") if path.is_file()),
        key=lambda path: path.relative_to(root).as_posix(),
    )
    if not files:
        raise EpubWriterError("La carpeta EPUB está vacía.")
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        info = zipfile.ZipInfo("mimetype", date_time=_FIXED_DATE)
        info.compress_type = zipfile.ZIP_STORED
        info.external_attr = _FIXED_ATTR
        archive.writestr(info, MIMETYPE)
        for path in files:
            rel = path.relative_to(root).as_posix()
            if rel == "mimetype":
                continue
            entry = zipfile.ZipInfo(rel, date_time=_FIXED_DATE)
            entry.compress_type = zipfile.ZIP_DEFLATED
            entry.external_attr = _FIXED_ATTR
            archive.writestr(entry, path.read_bytes())
    return buffer.getvalue()


def unique_output_path(path: Path | str) -> Path:
    """Ruta libre para no sobrescribir: ``libro.epub`` → ``libro (2).epub``."""
    target = Path(path).expanduser()
    if not target.exists():
        return target
    stem = target.stem
    suffix = target.suffix or ".epub"
    index = 2
    while True:
        candidate = target.with_name("%s (%d)%s" % (stem, index, suffix))
        if not candidate.exists():
            return candidate
        index += 1


def write_epub_file(
    data: bytes,
    path: Path | str,
    *,
    overwrite: bool = False,
) -> Path:
    """Guarda los bytes del EPUB corregido; nunca sobrescribe salvo petición."""
    if not data:
        raise EpubWriterError("No hay contenido EPUB que guardar.")
    target = Path(path).expanduser()
    if target.suffix.lower() != ".epub":
        target = target.with_name(target.name + ".epub")
    if target.exists() and not overwrite:
        target = unique_output_path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    return target
