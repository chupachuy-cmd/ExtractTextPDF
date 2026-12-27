"""Servicio de auditoría de EPUB existentes, independiente de Streamlit."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from epub_audit_inventory import build_inventory
from epub_audit_loader import (
    LoadedEpub,
    cleanup_loaded,
    load_epub_bytes,
    load_epub_folder,
    load_epub_path,
)
from epub_audit_report import build_audit_report
from epub_audit_rules import run_rules


def resolve_audit_target(raw: str | Path, *, cwd: Path | None = None) -> Path:
    """Resuelve una ruta local de auditoría (archivo ``.epub`` o carpeta)."""
    text = str(raw).strip().strip('"').strip("'")
    if not text:
        raise ValueError("Indica una ruta local de EPUB o carpeta EPUB.")
    target = Path(text).expanduser()
    if not target.is_absolute():
        target = (cwd or Path.cwd()) / target
    target = target.resolve()
    if not (target.is_file() or target.is_dir()):
        raise FileNotFoundError("No existe la ruta indicada: %s" % text)
    return target


def _audit_loaded(
    loaded: LoadedEpub,
    *,
    run_epubcheck: bool = False,
    epubcheck_jar: str | None = None,
    run_ace: bool = False,
    ace_path: str | None = None,
    epubcheck_timeout: int | str | None = None,
    ace_timeout: int | str | None = None,
) -> dict[str, Any]:
    inventory = build_inventory(loaded)
    findings, epubcheck, ace, limitations = run_rules(
        loaded,
        inventory,
        run_epubcheck_check=run_epubcheck,
        epubcheck_jar=epubcheck_jar,
        run_ace_check=run_ace,
        ace_path=ace_path,
        epubcheck_timeout=epubcheck_timeout,
        ace_timeout=ace_timeout,
    )
    return build_audit_report(
        loaded,
        inventory,
        findings,
        epubcheck=epubcheck,
        ace=ace,
        limitations=limitations,
    )


def audit_epub_bytes(
    data: bytes,
    name: str = "libro.epub",
    *,
    run_epubcheck: bool = False,
    epubcheck_jar: str | None = None,
    run_ace: bool = False,
    ace_path: str | None = None,
    epubcheck_timeout: int | str | None = None,
    ace_timeout: int | str | None = None,
) -> dict[str, Any]:
    """Audita un EPUB recibido como bytes sin modificar el original."""
    loaded = load_epub_bytes(data, name)
    try:
        return _audit_loaded(
            loaded,
            run_epubcheck=run_epubcheck,
            epubcheck_jar=epubcheck_jar,
            run_ace=run_ace,
            ace_path=ace_path,
            epubcheck_timeout=epubcheck_timeout,
            ace_timeout=ace_timeout,
        )
    finally:
        cleanup_loaded(loaded)


def audit_epub_path(
    path: Path | str,
    *,
    run_epubcheck: bool = False,
    epubcheck_jar: str | None = None,
    run_ace: bool = False,
    ace_path: str | None = None,
    epubcheck_timeout: int | str | None = None,
    ace_timeout: int | str | None = None,
) -> dict[str, Any]:
    """Audita un archivo ``.epub`` del disco."""
    loaded = load_epub_path(path)
    try:
        return _audit_loaded(
            loaded,
            run_epubcheck=run_epubcheck,
            epubcheck_jar=epubcheck_jar,
            run_ace=run_ace,
            ace_path=ace_path,
            epubcheck_timeout=epubcheck_timeout,
            ace_timeout=ace_timeout,
        )
    finally:
        cleanup_loaded(loaded)


def audit_epub_folder(
    folder: Path | str,
    *,
    run_epubcheck: bool = False,
    epubcheck_jar: str | None = None,
    run_ace: bool = False,
    ace_path: str | None = None,
    epubcheck_timeout: int | str | None = None,
    ace_timeout: int | str | None = None,
) -> dict[str, Any]:
    """Audita una carpeta EPUB expandida."""
    loaded = load_epub_folder(folder)
    return _audit_loaded(
        loaded,
        run_epubcheck=run_epubcheck,
        epubcheck_jar=epubcheck_jar,
        run_ace=run_ace,
        ace_path=ace_path,
        epubcheck_timeout=epubcheck_timeout,
        ace_timeout=ace_timeout,
    )
