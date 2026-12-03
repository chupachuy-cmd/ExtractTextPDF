"""Acceso a páginas de PyMuPDF con caché y mensajes de error claros."""

from __future__ import annotations

import contextlib
from collections import OrderedDict

import pymupdf

from rules import SC_TOKEN

MAX_PAGE_DICT_CACHE = 8
_PAGE_DICT_CACHE: OrderedDict[tuple[int, int], dict] = OrderedDict()


@contextlib.contextmanager
def mupdf_quiet():
    """Silencia los avisos de MuPDF al leer fuentes o texto dañados.

    Algunos PDFs traen fuentes incrustadas corruptas; MuPDF las sustituye y
    sigue trabajando, pero escribe el aviso en consola. No es un error fatal.
    """
    prev_errors = pymupdf.TOOLS.mupdf_display_errors()
    prev_warnings = pymupdf.TOOLS.mupdf_display_warnings()
    pymupdf.TOOLS.mupdf_display_errors(False)
    pymupdf.TOOLS.mupdf_display_warnings(False)
    try:
        yield
    finally:
        pymupdf.TOOLS.mupdf_display_errors(bool(prev_errors))
        pymupdf.TOOLS.mupdf_display_warnings(bool(prev_warnings))


def page_text(page, mode: str = "dict"):
    """Texto de una página con un mensaje claro si el PDF está dañado."""
    try:
        with mupdf_quiet():
            return page.get_text(mode)
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(
            "No se pudo extraer el texto de la página %d: el PDF tiene una "
            "fuente incrustada dañada (%s). Repara el PDF (por ejemplo, "
            "«gs -o reparado.pdf -sDEVICE=pdfwrite original.pdf») o expórtalo "
            "de nuevo desde el programa original." % (page.number + 1, exc)
        ) from exc


def page_dict(page) -> dict:
    """``page.get_text("dict")`` con una caché corta por página."""
    key = (id(page.parent), page.number)
    cached = _PAGE_DICT_CACHE.get(key)
    if cached is not None:
        _PAGE_DICT_CACHE.move_to_end(key)
        return cached
    data = page_text(page, "dict")
    _PAGE_DICT_CACHE[key] = data
    _PAGE_DICT_CACHE.move_to_end(key)
    while len(_PAGE_DICT_CACHE) > MAX_PAGE_DICT_CACHE:
        _PAGE_DICT_CACHE.popitem(last=False)
    return data


def clear_page_cache() -> None:
    _PAGE_DICT_CACHE.clear()


def is_sc(span) -> bool:
    """True si el span usa fuente versalita (p. ej. MyriadPro-Regular-SC700)."""
    return SC_TOKEN in (span.get("font") or "")
