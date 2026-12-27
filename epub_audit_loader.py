"""Carga segura de un EPUB existente para auditoría, sin modificarlo.

Punto de entrada único para leer un ``.epub`` (bytes o ruta) o una carpeta
EPUB expandida. Extrae el contenido en un directorio temporal con las
comprobaciones de ``safe_zip``, localiza el package document (OPF) a partir de
``META-INF/container.xml`` y describe el contenedor (versión, cifrado, DRM).
"""

from __future__ import annotations

import hashlib
import os
import tempfile
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

from lxml import etree

from safe_zip import SafeZipError, cleanup_temp_root, extract_zip_bytes

CONTAINER_NS = "urn:oasis:names:tc:opendocument:xmlns:container"
CONTAINER_MEDIA_TYPE = "application/oebps-package+xml"
_FONT_OBFUSCATION_ALGORITHMS = {
    "http://www.idpf.org/2008/embedding",
    "http://ns.adobe.com/pdf/enc#RC",
}


class EpubLoadError(ValueError):
    """El EPUB no se puede abrir o no contiene un package document."""


@dataclass
class LoadedEpub:
    root: Path
    source_name: str
    source_kind: str
    size: int
    sha256: str
    opf_rel: str
    opf_path: Path
    package_dir: Path
    version: str
    encrypted: bool = False
    drm_detected: bool = False
    encryption_entries: list[dict] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    temp_root: Path | None = None
    temp_files: list[Path] = field(default_factory=list)
    epub_path: Path | None = None


def _parse_xml(path: Path):
    return etree.parse(
        str(path),
        etree.XMLParser(resolve_entities=False, no_network=True),
    ).getroot()


def _find_root(temp_root: Path) -> Path:
    """Localiza la carpeta raíz del EPUB (la que contiene META-INF o mimetype)."""
    candidates = [temp_root]
    candidates.extend(p.parent for p in temp_root.rglob("container.xml"))
    candidates.extend(p.parent for p in temp_root.rglob("*.opf"))
    for candidate in candidates:
        if (candidate / "META-INF" / "container.xml").is_file():
            return candidate
    for candidate in candidates:
        if (candidate / "mimetype").is_file():
            return candidate
    for candidate in candidates:
        if any(candidate.glob("*.opf")):
            return candidate
    return temp_root


def _locate_opf(root: Path, notes: list[str]) -> tuple[str, Path]:
    container_path = root / "META-INF" / "container.xml"
    if container_path.is_file():
        try:
            container = _parse_xml(container_path)
        except Exception as exc:  # noqa: BLE001
            notes.append("META-INF/container.xml no es XML válido: %s" % exc)
        else:
            rootfiles = container.xpath(
                "//*[local-name()='rootfile']/@full-path"
            )
            if rootfiles:
                opf_rel = str(rootfiles[0]).strip()
                candidate = (root / opf_rel).resolve()
                try:
                    candidate.relative_to(root.resolve())
                except ValueError:
                    notes.append("container.xml apunta fuera del contenedor: %s" % opf_rel)
                else:
                    if candidate.is_file():
                        return opf_rel, candidate
                    notes.append("No existe el OPF declarado: %s" % opf_rel)
            else:
                notes.append("container.xml no declara ningún rootfile.")
    else:
        notes.append("Falta META-INF/container.xml.")

    opfs = sorted(root.rglob("*.opf"))
    if opfs:
        candidate = opfs[0]
        notes.append("Se usa el OPF encontrado por búsqueda: %s" % candidate.name)
        try:
            rel = candidate.relative_to(root).as_posix()
        except ValueError:
            rel = candidate.name
        return rel, candidate
    raise EpubLoadError("No se encontró el package document (.opf) del EPUB.")


def _inspect_encryption(root: Path) -> tuple[bool, bool, list[dict]]:
    """Detecta cifrado/DRM en META-INF sin interpretar el contenido."""
    meta_inf = root / "META-INF"
    entries: list[dict] = []
    encrypted = False
    drm = False
    if (meta_inf / "rights.xml").is_file():
        encrypted = True
        drm = True
        entries.append({"file": "META-INF/rights.xml", "kind": "rights"})
    if (meta_inf / "signatures.xml").is_file():
        entries.append({"file": "META-INF/signatures.xml", "kind": "signature"})
    encryption_path = meta_inf / "encryption.xml"
    if encryption_path.is_file():
        encrypted = True
        try:
            tree = _parse_xml(encryption_path)
        except Exception as exc:  # noqa: BLE001
            drm = True
            entries.append(
                {
                    "file": "META-INF/encryption.xml",
                    "kind": "encryption",
                    "error": str(exc),
                }
            )
        else:
            encrypted_nodes = tree.xpath("//*[local-name()='EncryptedData']")
            for node in encrypted_nodes:
                methods = node.xpath(".//*[local-name()='EncryptionMethod']")
                algorithm = ""
                for method in methods:
                    value = (
                        method.get("Algorithm")
                        or method.get("algorithm")
                        or ""
                    ).strip()
                    if value:
                        algorithm = value
                        break
                references = [
                    (el.get("URI") or el.get("uri") or "").strip()
                    for el in node.xpath(".//*[local-name()='CipherReference']")
                ]
                is_font_obfuscation = (
                    algorithm in _FONT_OBFUSCATION_ALGORITHMS
                )
                if not is_font_obfuscation:
                    drm = True
                if not references:
                    entries.append(
                        {
                            "file": "META-INF/encryption.xml",
                            "kind": "encryption",
                            "uri": "",
                            "algorithm": algorithm,
                            "font_obfuscation": is_font_obfuscation,
                            "note": "EncryptedData sin CipherReference",
                        }
                    )
                    continue
                for uri in references:
                    entries.append(
                        {
                            "file": "META-INF/encryption.xml",
                            "kind": "encryption",
                            "uri": uri,
                            "algorithm": algorithm,
                            "font_obfuscation": is_font_obfuscation,
                        }
                    )
            if not encrypted_nodes:
                entries.append(
                    {
                        "file": "META-INF/encryption.xml",
                        "kind": "encryption",
                        "note": "encryption.xml sin EncryptedData",
                    }
                )
                drm = True
    return encrypted, drm, entries


def _finalize(
    *,
    root: Path,
    temp_root: Path | None,
    source_name: str,
    source_kind: str,
    size: int,
    sha256: str,
    temp_files: list[Path] | None = None,
    epub_path: Path | None = None,
) -> LoadedEpub:
    notes: list[str] = []
    if not (root / "META-INF" / "container.xml").is_file():
        notes.append("Falta META-INF/container.xml.")
    if not (root / "mimetype").is_file():
        notes.append("Falta el archivo mimetype.")
    opf_rel, opf_path = _locate_opf(root, notes)
    try:
        opf = _parse_xml(opf_path)
    except Exception as exc:  # noqa: BLE001
        raise EpubLoadError("El package document no es XML válido: %s" % exc) from exc
    version = (opf.get("version") or "").strip()
    encrypted, drm, entries = _inspect_encryption(root)
    if encrypted and drm:
        notes.append("El EPUB contiene cifrado/DRM; la auditoría de contenido puede ser limitada.")
    elif encrypted:
        notes.append("El EPUB contiene recursos cifrados (posible ofuscación de fuentes).")
    return LoadedEpub(
        root=root,
        source_name=source_name,
        source_kind=source_kind,
        size=size,
        sha256=sha256,
        opf_rel=opf_rel,
        opf_path=opf_path,
        package_dir=opf_path.parent,
        version=version,
        encrypted=encrypted,
        drm_detected=drm,
        encryption_entries=entries,
        notes=notes,
        temp_root=temp_root,
        temp_files=list(temp_files or []),
        epub_path=epub_path,
    )


def load_epub_bytes(data: bytes, name: str = "libro.epub") -> LoadedEpub:
    """Carga un EPUB a partir de sus bytes (subida de la UI)."""
    if not data:
        raise EpubLoadError("El archivo está vacío.")
    try:
        root, temp_root = extract_zip_bytes(data, prefix="epub_audit_")
    except SafeZipError as exc:
        raise EpubLoadError("ZIP no seguro: %s" % exc) from exc
    except zipfile.BadZipFile as exc:
        raise EpubLoadError("El archivo no es un ZIP/EPUB válido: %s" % exc) from exc
    except Exception as exc:  # noqa: BLE001
        raise EpubLoadError("No se pudo extraer el EPUB: %s" % exc) from exc

    temp_files: list[Path] = []
    try:
        fd, epub_tmp = tempfile.mkstemp(prefix="epub_audit_", suffix=".epub")
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        temp_files.append(Path(epub_tmp))
        root = _find_root(root)
        return _finalize(
            root=root,
            temp_root=temp_root,
            source_name=name,
            source_kind="bytes",
            size=len(data),
            sha256=hashlib.sha256(data).hexdigest(),
            temp_files=temp_files,
            epub_path=Path(epub_tmp),
        )
    except Exception:
        cleanup_temp_root(temp_root)
        for path in temp_files:
            cleanup_temp_root(path)
        raise


def load_epub_path(path: Path | str) -> LoadedEpub:
    """Carga un archivo ``.epub`` del disco."""
    path = Path(path).expanduser().resolve()
    if not path.is_file():
        raise EpubLoadError("No existe el archivo EPUB: %s" % path)
    data = path.read_bytes()
    loaded = load_epub_bytes(data, path.name)
    loaded.source_kind = "file"
    # El archivo temporal sirve para EPUBCheck; el original no se toca.
    return loaded


def load_epub_folder(folder: Path | str) -> LoadedEpub:
    """Carga una carpeta EPUB expandida."""
    root = Path(folder).expanduser().resolve()
    if not root.is_dir():
        raise EpubLoadError("No existe la carpeta EPUB: %s" % root)
    total = sum(p.stat().st_size for p in root.rglob("*") if p.is_file())
    return _finalize(
        root=root,
        temp_root=None,
        source_name=root.name,
        source_kind="folder",
        size=total,
        sha256="",
    )


def cleanup_loaded(loaded: LoadedEpub | None) -> None:
    """Borra los temporales asociados a una carga."""
    if loaded is None:
        return
    cleanup_temp_root(loaded.temp_root)
    for path in loaded.temp_files:
        cleanup_temp_root(path)
