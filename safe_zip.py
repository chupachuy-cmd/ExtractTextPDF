"""Extracción segura de ZIP para la aplicación.

Un ZIP subido por el usuario no debe poder escribir fuera del directorio
temporal, crear enlaces simbólicos ni consumir toda la memoria del equipo.
Este módulo concentra esas comprobaciones para que la UI no las repita.
"""

from __future__ import annotations

import io
import shutil
import stat
import tempfile
import zipfile
from pathlib import Path

MAX_FILES = 5000
MAX_TOTAL_BYTES = 2 * 1024**3
MAX_MEMBER_BYTES = 512 * 1024**2


class SafeZipError(ValueError):
    """El ZIP no cumple las restricciones de seguridad."""


def _is_symlink(info: zipfile.ZipInfo) -> bool:
    mode = (info.external_attr >> 16) & 0o170000
    return mode == stat.S_IFLNK


def extract_zip_bytes(
    data: bytes,
    *,
    prefix: str = "makerhtmlcaps_epub_",
) -> tuple[Path, Path]:
    """Extrae un ZIP y devuelve ``(raíz del libro, raíz temporal)``.

    La raíz del libro es la única carpeta de primer nivel si el ZIP contiene
    exactamente una; en caso contrario es la raíz temporal.
    """
    temp_root = Path(tempfile.mkdtemp(prefix=prefix))
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            infos = archive.infolist()
            if len(infos) > MAX_FILES:
                raise SafeZipError(
                    "El ZIP contiene demasiados archivos (%d; máximo %d)."
                    % (len(infos), MAX_FILES)
                )

            total = 0
            for info in infos:
                if info.is_dir():
                    continue
                name = info.filename
                if not name:
                    raise SafeZipError("El ZIP contiene una entrada sin nombre.")
                target = (temp_root / name).resolve()
                if target != temp_root and temp_root not in target.parents:
                    raise SafeZipError(
                        "El ZIP contiene una ruta no permitida: %s" % name
                    )
                if _is_symlink(info):
                    raise SafeZipError(
                        "El ZIP contiene un enlace simbólico: %s" % name
                    )
                if info.file_size > MAX_MEMBER_BYTES:
                    raise SafeZipError(
                        "El archivo %s supera el tamaño máximo permitido." % name
                    )
                total += info.file_size
                if total > MAX_TOTAL_BYTES:
                    raise SafeZipError(
                        "El contenido descomprimido del ZIP es demasiado grande."
                    )

            archive.extractall(temp_root)

        entries = [p for p in temp_root.iterdir() if p.is_file() or p.is_dir()]
        if len(entries) == 1 and entries[0].is_dir():
            return entries[0], temp_root
        return temp_root, temp_root
    except Exception:
        shutil.rmtree(temp_root, ignore_errors=True)
        raise


def cleanup_temp_root(path: Path | str | None) -> None:
    """Borra un archivo o directorio temporal sin propagar errores."""
    if not path:
        return
    candidate = Path(path)
    try:
        if candidate.is_file() or candidate.is_symlink():
            candidate.unlink(missing_ok=True)
        else:
            shutil.rmtree(candidate, ignore_errors=True)
    except OSError:
        pass
