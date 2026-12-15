"""Orquestación de la construcción de EPUB, sin depender de Streamlit.

La UI solo reúne metadatos y opciones; este módulo crea la carpeta temporal,
construye el EPUB, valida, guarda en disco y devuelve un resultado serializable
para la capa de presentación.
"""

from __future__ import annotations

import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from epub_builder import (
    BookInfo,
    Issue,
    build_epub_bytes,
    build_epub_folder,
    build_folder_zip_bytes,
)
from aria_validate import validate_aria_folder
from epub_validate import (
    EpubCheckResult,
    run_epubcheck,
    validate_epub_file,
    validate_folder,
)


class EpubBuildError(RuntimeError):
    """Error de configuración antes de empezar a construir el EPUB."""


@dataclass(frozen=True)
class EpubBuildOptions:
    out_dir: Path
    epub_path: Path
    save_disk: bool = True
    overwrite: bool = True
    epubcheck: bool = True
    epubcheck_jar: str | None = None


@dataclass
class EpubBuildResult:
    epub: bytes
    folder_zip: bytes
    epub_name: str
    folder_zip_name: str
    issues: list[Issue]
    validation: list[Issue]
    epubcheck: EpubCheckResult | None
    documents: int
    images: int
    saved: bool
    out_dir: str
    epub_path: str
    metadata: dict[str, Any]

    def as_dict(self) -> dict[str, Any]:
        """Formato que consume la capa de presentación."""
        return {
            "epub": self.epub,
            "folder_zip": self.folder_zip,
            "epub_name": self.epub_name,
            "folder_zip_name": self.folder_zip_name,
            "issues": self.issues,
            "validation": self.validation,
            "epubcheck": self.epubcheck,
            "documents": self.documents,
            "images": self.images,
            "saved": self.saved,
            "out_dir": self.out_dir,
            "epub_path": self.epub_path,
            "metadata": self.metadata,
        }


def _metadata(book: BookInfo) -> dict[str, Any]:
    return {
        "title": book.title,
        "subtitle": book.subtitle,
        "creators": book.creators,
        "role": book.role,
        "publisher": book.publisher,
        "date": book.date,
        "language": book.language,
        "tag_words": book.tag_words,
        "word_options": {
            key: (
                sorted(value)
                if isinstance(value, (set, frozenset))
                else value
            )
            for key, value in (book.word_options or {}).items()
        },
        "doi": book.doi,
        "isbn": book.isbn,
        "rights": book.rights,
        "collection": book.collection,
        "cover": str(book.cover) if book.cover else None,
        "identifier": book.identifier,
    }


def build_epub(book: BookInfo, options: EpubBuildOptions) -> EpubBuildResult:
    """Construye, valida y opcionalmente guarda un EPUB.

    No usa ``st`` ni lee estado global: se puede probar con un ``BookInfo``
    temporal. Los directorios temporales se eliminan siempre al terminar.
    """
    if options.save_disk and options.out_dir.exists() and not options.overwrite:
        raise EpubBuildError(
            "Ya existe %s. Marca «Sobrescribir salida existente» o desmarca "
            "«Guardar también en disco»." % options.out_dir
        )

    tmp_root = Path(tempfile.mkdtemp(prefix="makerhtmlcaps_build_"))
    try:
        tmp_folder = tmp_root / ("%s_epub" % options.epub_path.stem)
        folder, build_issues = build_epub_folder(
            book, tmp_folder, overwrite=True
        )
        epub_bytes = build_epub_bytes(folder)
        folder_zip = build_folder_zip_bytes(folder)
        tmp_epub = tmp_root / options.epub_path.name
        tmp_epub.write_bytes(epub_bytes)

        validation = list(validate_folder(folder))
        validation.extend(validate_epub_file(tmp_epub))
        validation.extend(validate_aria_folder(folder))

        epubcheck_result = None
        if options.epubcheck:
            epubcheck_result = run_epubcheck(folder, options.epubcheck_jar)

        saved = False
        if options.save_disk:
            if options.out_dir.exists():
                shutil.rmtree(options.out_dir)
            shutil.copytree(folder, options.out_dir)
            options.epub_path.write_bytes(epub_bytes)
            saved = True

        return EpubBuildResult(
            epub=epub_bytes,
            folder_zip=folder_zip,
            epub_name=options.epub_path.name,
            folder_zip_name="%s_epub.zip" % options.epub_path.stem,
            issues=build_issues,
            validation=validation,
            epubcheck=epubcheck_result,
            documents=sum(1 for d in book.documents if d.kind == "body"),
            images=len(book.images),
            saved=saved,
            out_dir=str(options.out_dir),
            epub_path=str(options.epub_path),
            metadata=_metadata(book),
        )
    finally:
        shutil.rmtree(tmp_root, ignore_errors=True)
