"""Orquestación directa PDF → EPUB 3 accesible, sin depender de Streamlit.

Reutiliza la extracción de ``extractor.py``, el contrato HTML de
``html_contract`` / validadores, ``analyze_folder`` y ``epub_service``. La
carpeta HTML intermedia vive en un directorio temporal y se elimina siempre;
solo se conserva si se pide expresamente.
"""

from __future__ import annotations

import json
import re
import shutil
import tempfile
from collections import Counter
from dataclasses import dataclass, replace
from pathlib import Path

from accessibility_profile import build_accessibility_profile
from accessibility_report import build_report
from acronyms import (
    build_glossary_html,
    find_entries_in_text,
    find_unapproved_candidates,
    load_entry_records,
    tag_html_files,
)
from a11y_validate import validate_accessibility
from aria_validate import validate_aria_folder
from metadata_extract import (
    DEFAULT_LEGAL_PAGE,
    MIN_LEGAL_SCORE,
    detect_legal_page,
    metadata_has_useful_values,
    parse_legales_metadata,
    score_legal_page_text,
)
from publisher_profiles import get_profile as get_publisher_profile
from epub_builder import Issue, analyze_folder
from epub_service import EpubBuildOptions, build_epub
from epub_validate import EpubCheckResult
from html_contract import validate_html_folder
from onix_export import build_onix_accessibility_xml, build_onix_audit
from rules import LEGALES_FILENAME, ORDER_FILENAME, TOC_FILENAME, slugify
from ui_labels import ui_label

PROJECT_ROOT = Path(__file__).resolve().parent
GLOSSARY_FILENAME = "glosario.html"


class PdfEpubError(RuntimeError):
    """Error de entrada o de configuración del flujo PDF → EPUB."""


@dataclass(frozen=True)
class PdfToEpubOptions:
    language: str = "es"
    detect_languages: bool = True
    language_candidates: tuple[str, ...] = ("en", "fr", "it")
    tag_words: bool = False
    word_options: dict | None = None
    strategy: str = "auto"
    only_with_doi: bool = True
    generate_sections: bool = True
    alt_policy: str = "always"
    css_href: str = "styles.css"
    # Página de legales en numeración visible 1-based; None = detección automática.
    legal_page: int | None = None
    # Perfil editorial (legal_profiles.json): aporta la página por defecto.
    publisher_profile: str | None = None
    # Inventario MathML aprobado (formulas.json); None = buscar math/<libro>/.
    math_inventory_path: str | None = None
    use_approved_math: bool = True
    require_math_complete: bool = False

    tag_acronyms: bool = True
    acronym_first_occurrence: bool = True
    acronym_glossary: bool = True
    acronym_book_override: str | None = None

    include_toc_in_spine: bool = True
    accessibility_conforms: bool = False
    visual_essential: bool = False
    export_onix: bool = True
    onix_manual: dict | None = None
    metadata: dict | None = None

    epubcheck: bool = True
    epubcheck_jar: str | None = None
    save_disk: bool = False
    out_dir: Path | None = None
    epub_path: Path | None = None
    overwrite: bool = True
    keep_html_dir: bool = False


@dataclass
class PdfToEpubResult:
    epub: bytes
    folder_zip: bytes
    epub_name: str
    folder_zip_name: str
    documents: int
    images: int
    issues: list[Issue]
    validation: list[Issue]
    epubcheck: EpubCheckResult | None
    report: dict
    saved: bool
    out_dir: str
    epub_path: str
    metadata: dict
    onix_xml: str = ""
    onix_profile: dict | None = None

    def as_dict(self) -> dict:
        return {
            "epub": self.epub,
            "folder_zip": self.folder_zip,
            "epub_name": self.epub_name,
            "folder_zip_name": self.folder_zip_name,
            "documents": self.documents,
            "images": self.images,
            "issues": self.issues,
            "validation": self.validation,
            "epubcheck": self.epubcheck,
            "report": self.report,
            "saved": self.saved,
            "out_dir": self.out_dir,
            "epub_path": self.epub_path,
            "metadata": self.metadata,
            "onix_xml": self.onix_xml,
            "onix_profile": self.onix_profile,
        }


def _safe_slug(filename: str) -> str:
    stem = Path(filename or "libro").stem
    return slugify(stem) or "libro"


def _manifest_name(name: str) -> str:
    """Nombre de archivo seguro dentro de la carpeta de trabajo."""
    value = str(name or "").replace("\\", "/").strip()
    parts = [p for p in value.split("/") if p not in ("", ".", "..")]
    return "/".join(parts)


def _pdf_text_and_info(data: bytes, filename: str) -> tuple[list[str], dict]:
    """Abre el PDF una sola vez para preflight y devuelve textos por página."""
    from extractor import detect_strategy, open_pdf

    try:
        doc = open_pdf(data, filename)
    except Exception as exc:  # noqa: BLE001
        raise PdfEpubError("No se pudo abrir el PDF %s: %s" % (filename, exc)) from exc
    try:
        if getattr(doc, "needs_pass", False):
            raise PdfEpubError("El PDF %s está protegido con contraseña." % filename)
        pages = int(doc.page_count)
        strategy = detect_strategy(doc) if pages else ""
        metadata = dict(doc.metadata or {})
        texts = [doc[i].get_text() for i in range(pages)]
        return texts, {
            "pages": pages,
            "strategy": strategy,
            "metadata": metadata,
        }
    except PdfEpubError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise PdfEpubError("No se pudo leer el PDF %s: %s" % (filename, exc)) from exc
    finally:
        doc.close()


def _detect_text_language(text: str, base_lang: str = "es") -> tuple[str, float | None]:
    from language_tagger import detect_language

    try:
        guess = detect_language(
            text,
            base_lang or "es",
            ("en", "fr", "it", "pt", "de", "ca", "la"),
            min_chars=80,
            min_words=12,
        )
    except Exception:  # noqa: BLE001
        return "", None
    if guess is None:
        return "", None
    return guess.lang, float(guess.confidence)


def _split_meta_authors(value: str) -> list[str]:
    text = (value or "").strip()
    if not text:
        return []
    if ";" in text:
        raw = text.split(";")
    elif re.search(r"\s+y\s+", text, re.IGNORECASE):
        raw = re.split(r"\s+y\s+", text, flags=re.IGNORECASE)
    elif " y " in text:
        raw = text.split(" y ")
    else:
        raw = [text]
    return [part.strip() for part in raw if part.strip()]


def _approved_entries() -> tuple[dict[str, str], dict[str, dict]]:
    db_path = PROJECT_ROOT / "acronyms" / "global.json"
    if not db_path.is_file():
        return {}, {}
    records = load_entry_records(db_path)
    return {key: entry["expansion"] for key, entry in records.items()}, records


def _resolve_math_inventory_path(
    filename: str, options: PdfToEpubOptions
) -> Path | None:
    if options.math_inventory_path:
        candidate = Path(options.math_inventory_path).expanduser()
        if not candidate.is_absolute():
            candidate = Path.cwd() / candidate
        if candidate.is_file():
            return candidate
        alt = PROJECT_ROOT / options.math_inventory_path
        return alt if alt.is_file() else None
    if not options.use_approved_math or not filename:
        return None
    candidate = PROJECT_ROOT / "math" / Path(filename).stem.lower() / "formulas.json"
    return candidate if candidate.is_file() else None


def _math_inventory_info(
    filename: str, options: PdfToEpubOptions
) -> dict | None:
    path = _resolve_math_inventory_path(filename, options)
    if path is None:
        return None
    try:
        from math_inventory import load_inventory

        payload = load_inventory(path)
    except Exception as exc:  # noqa: BLE001
        return {"path": str(path), "error": str(exc)}
    formulas = [
        item for item in (payload.get("formulas") or []) if isinstance(item, dict)
    ]
    status_counts: dict[str, int] = {}
    for item in formulas:
        status = str(item.get("status") or "pending")
        status_counts[status] = status_counts.get(status, 0) + 1
    return {
        "path": str(path),
        "book": payload.get("book") or Path(filename).stem.lower(),
        "total": len(formulas),
        "approved": status_counts.get("approved", 0),
        "rejected": status_counts.get("rejected", 0),
        "pending": len(formulas) - status_counts.get("approved", 0) - status_counts.get("rejected", 0),
        "status": dict(sorted(status_counts.items())),
    }


def _resolve_preflight_metadata(
    legal_meta: dict | None,
    *,
    pdf_title: str = "",
    pdf_authors: list[str] | None = None,
    description: str = "",
) -> tuple[dict, str]:
    """Combina metadatos de legales y del PDF con la precedencia documentada."""
    legal_meta = legal_meta or {}
    title = legal_meta.get("title") or pdf_title or ""
    if legal_meta.get("title"):
        title_source = "legal_page"
    elif pdf_title:
        title_source = "pdf_metadata"
    else:
        title_source = "none"
    creators = legal_meta.get("creators") or list(pdf_authors or [])
    metadata = {
        "title": title,
        "subtitle": legal_meta.get("subtitle") or "",
        "creators": creators,
        "role": legal_meta.get("role") or "",
        "publisher": legal_meta.get("publisher") or "",
        "date": legal_meta.get("date") or "",
        "doi": legal_meta.get("doi") or "",
        "isbn": legal_meta.get("isbn") or "",
        "isbns": legal_meta.get("isbns") or [],
        "rights": legal_meta.get("rights") or "",
        "collection": legal_meta.get("collection") or "",
        "description": description or "",
    }
    return metadata, title_source


def preflight_pdf(data: bytes, filename: str, options: PdfToEpubOptions | None = None) -> dict:
    """Analiza un PDF sin generar HTML ni EPUB.

    Detecta la página de legales (página 6 por defecto o ``options.legal_page``)
    y extrae los metadatos editoriales con las mismas reglas que el EPUB.
    """
    options = options or PdfToEpubOptions()
    filename = Path(filename or "libro.pdf").name
    texts, info = _pdf_text_and_info(data, filename)
    pages = info["pages"]
    meta = info["metadata"]
    warnings: list[str] = []
    if pages <= 0:
        warnings.append("El PDF no tiene páginas legibles.")

    profile = get_publisher_profile(options.publisher_profile)
    profile_page = profile.get("default_legal_page") if profile else None
    legal_detection = detect_legal_page(
        texts,
        manual_page=options.legal_page,
        default_page=profile_page or DEFAULT_LEGAL_PAGE,
        total_pages=pages,
    )
    legal_warnings = list(legal_detection.get("warnings") or [])
    legal_meta: dict = {}
    legal_page = legal_detection.get("page_number")
    if legal_page is not None:
        index = int(legal_detection.get("page_index", legal_page - 1))
        legal_meta = parse_legales_metadata(texts[index] if index < len(texts) else "")
        if not metadata_has_useful_values(legal_meta):
            legal_warnings.append(
                "La página %d parece de legales, pero no se extrajeron "
                "metadatos editoriales reconocibles." % legal_page
            )

    pdf_title = str(meta.get("title") or "").strip()
    pdf_authors = _split_meta_authors(str(meta.get("author") or ""))
    description = str(meta.get("subject") or "").strip()
    resolved_meta, title_source = _resolve_preflight_metadata(
        legal_meta,
        pdf_title=pdf_title,
        pdf_authors=pdf_authors,
        description=description,
    )
    warnings.extend(legal_warnings)
    if not resolved_meta["title"]:
        warnings.append(
            "Sin título en metadatos del PDF ni en la página de legales; "
            "se usará el nombre del archivo."
        )

    sample = "\n".join(texts[:3])
    detected_lang, confidence = _detect_text_language(sample, options.language)
    full_text = "\n".join(texts)
    entries, _records = _approved_entries()
    counts = find_entries_in_text(full_text, entries)
    approved_found = [
        {"acronym": key, "expansion": entries[key], "count": count}
        for key, count in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:60]
    ]
    if not entries:
        warnings.append("No se encontró acronyms/global.json; el marcado de siglas quedará vacío.")
    if options.math_inventory_path and _resolve_math_inventory_path(filename, options) is None:
        warnings.append(
            "No se encontró el inventario MathML indicado: %s"
            % options.math_inventory_path
        )
    math_info = _math_inventory_info(filename, options)
    return {
        "name": filename,
        "pages": pages,
        "strategy": info["strategy"],
        "language": detected_lang,
        "language_confidence": confidence,
        "metadata": resolved_meta,
        "title_source": title_source,
        "legal_page": legal_page,
        "legal_page_index": legal_detection.get("page_index"),
        "legal_page_source": legal_detection.get("source"),
        "legal_page_score": legal_detection.get("score", 0),
        "legal_page_markers": legal_detection.get("markers", []),
        "publisher_profile": options.publisher_profile,
        "legal_metadata": legal_meta,
        "approved_acronyms": approved_found,
        "approved_total": sum(row["count"] for row in approved_found),
        "math_inventory": math_info,
        "warnings": warnings,
    }


def inspect_legal_page(
    data: bytes,
    filename: str,
    page_number: int,
    *,
    language: str = "es",
) -> dict:
    """Relee una página concreta (1-based) como página de legales para la UI."""
    from extractor import open_pdf

    filename = Path(filename or "libro.pdf").name
    try:
        page_number = int(page_number)
    except (TypeError, ValueError) as exc:
        raise PdfEpubError("Número de página de legales inválido: %s" % page_number) from exc
    try:
        doc = open_pdf(data, filename)
    except Exception as exc:  # noqa: BLE001
        raise PdfEpubError("No se pudo abrir el PDF %s: %s" % (filename, exc)) from exc
    try:
        if getattr(doc, "needs_pass", False):
            raise PdfEpubError("El PDF %s está protegido con contraseña." % filename)
        pages = int(doc.page_count)
        if page_number < 1 or page_number > pages:
            raise PdfEpubError(
                "La página de legales %d está fuera de rango; el PDF tiene %d páginas."
                % (page_number, pages)
            )
        text = doc[page_number - 1].get_text()
    finally:
        doc.close()

    score, markers = score_legal_page_text(text)
    warnings: list[str] = []
    if score < MIN_LEGAL_SCORE:
        warnings.append(
            "La página %d no parece una página de legales "
            "(no se encontraron marcadores suficientes)." % page_number
        )
    legal_meta = parse_legales_metadata(text)
    if not metadata_has_useful_values(legal_meta):
        warnings.append(
            "No se encontraron metadatos editoriales reconocibles en la página %d."
            % page_number
        )
    resolved, title_source = _resolve_preflight_metadata(legal_meta)
    return {
        "name": filename,
        "pages": pages,
        "language": language,
        "legal_page": page_number,
        "legal_page_index": page_number - 1,
        "legal_page_source": "manual",
        "legal_page_score": score,
        "legal_page_markers": markers,
        "legal_metadata": legal_meta,
        "metadata": resolved,
        "title_source": title_source,
        "warnings": warnings,
    }


def _copy_working_css(folder: Path, css_href: str) -> None:
    if not css_href:
        return
    css_rel = _manifest_name(css_href)
    if not css_rel:
        return
    target = folder / css_rel
    candidates = [
        Path(css_href),
        PROJECT_ROOT / css_href,
        PROJECT_ROOT / "styles.css" if Path(css_href).name == "styles.css" else None,
    ]
    source = next(
        (p for p in candidates if p is not None and p.is_file()),
        None,
    )
    if source is None:
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, target)


def write_working_folder(
    chapters: list[dict],
    images: list[tuple[str, bytes]],
    folder: Path | str,
    *,
    filename: str = "libro.pdf",
    options: PdfToEpubOptions | None = None,
) -> dict:
    """Materializa la carpeta HTML temporal que consume ``analyze_folder``."""
    from extractor import build_order_json, build_toc_html

    options = options or PdfToEpubOptions()
    folder = Path(folder)
    (folder / "image").mkdir(parents=True, exist_ok=True)

    written_chapters = []
    for chapter in chapters:
        name = _manifest_name(chapter.get("filename") or "")
        html = chapter.get("html")
        if not name or html is None:
            continue
        target = folder / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(str(html), encoding="utf-8", newline="")
        written_chapters.append(chapter)

    for image_name, image_bytes in images or []:
        rel = _manifest_name(image_name)
        if not rel:
            continue
        target = folder / "image" / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(image_bytes)

    _copy_working_css(folder, options.css_href or "")

    books = [{"name": filename, "results": written_chapters}]
    toc_html = build_toc_html(
        books,
        css_href=options.css_href or None,
        language=options.language,
        detect_languages=options.detect_languages,
        language_candidates=options.language_candidates,
        tag_words=options.tag_words,
        word_options=options.word_options,
    )
    (folder / TOC_FILENAME).write_text(toc_html, encoding="utf-8", newline="")
    (folder / ORDER_FILENAME).write_text(
        build_order_json(books), encoding="utf-8", newline=""
    )
    return {
        "folder": str(folder),
        "chapters": len(written_chapters),
        "images": len(images or []),
    }


def _book_override_path(filename: str, options: PdfToEpubOptions) -> Path | None:
    if options.acronym_book_override:
        candidate = Path(options.acronym_book_override).expanduser()
        if not candidate.is_absolute():
            candidate = PROJECT_ROOT / candidate
        return candidate if candidate.is_file() else None
    books_dir = PROJECT_ROOT / "acronyms" / "books"
    if not books_dir.is_dir():
        return None
    stem = Path(filename).stem.lower()
    slug = _safe_slug(filename)
    for name in (f"{stem}.json", f"{slug}.json"):
        candidate = books_dir / name
        if candidate.is_file():
            return candidate
    return None


def _read_order(folder: Path) -> list[str]:
    path = folder / ORDER_FILENAME
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        values = payload.get("order", []) if isinstance(payload, dict) else []
        return [str(value) for value in values if isinstance(value, str)]
    except Exception:  # noqa: BLE001
        return []


def _write_order(folder: Path, order: list[str]) -> None:
    (folder / ORDER_FILENAME).write_text(
        json.dumps({"version": 1, "order": order}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="",
    )


def _html_texts(folder: Path, order: list[str]) -> list[str]:
    from lxml import html as lxml_html

    texts: list[str] = []
    for name in order:
        path = folder / name
        if not path.is_file() or path.suffix.lower() not in (".html", ".htm"):
            continue
        try:
            texts.append(lxml_html.fromstring(path.read_text(encoding="utf-8")).text_content())
        except Exception:  # noqa: BLE001
            continue
    return texts


def _add_glossary_to_toc(folder: Path, language: str) -> None:
    """Añade el glosario al toc.html de trabajo para que aparezca en el nav EPUB."""
    from lxml import etree, html as lxml_html

    toc_path = folder / TOC_FILENAME
    if not toc_path.is_file():
        return
    try:
        root = lxml_html.fromstring(toc_path.read_text(encoding="utf-8"))
        if root.xpath("//a[@href=$href]", href=GLOSSARY_FILENAME):
            return
        ols = root.xpath("//nav//ol")
        if not ols:
            return
        li = etree.Element("li")
        a = etree.SubElement(li, "a")
        a.set("href", GLOSSARY_FILENAME)
        a.text = ui_label(language, "glossary_title")
        ols[0].append(li)
        serialized = etree.tostring(root, encoding="unicode", method="html")
        if not serialized.lstrip().lower().startswith("<!doctype"):
            serialized = "<!DOCTYPE html>\n" + serialized
        toc_path.write_text(serialized, encoding="utf-8", newline="")
    except Exception:  # noqa: BLE001
        return


def _apply_book_acronyms(
    folder: Path,
    order: list[str],
    options: PdfToEpubOptions,
    filename: str,
) -> tuple[dict, list[str]]:
    """Marca siglas aprobadas en orden de libro y añade el glosario si aplica."""
    info: dict = {
        "enabled": bool(options.tag_acronyms),
        "total": 0,
        "files": 0,
        "changed": 0,
        "applied": {},
        "first_occurrence": bool(options.acronym_first_occurrence),
        "glossary_generated": False,
        "glossary_file": None,
        "glossary_entries": 0,
        "approved_available": 0,
        "book_override": None,
        "unapproved_candidates": [],
    }
    if not options.tag_acronyms:
        return info, []

    db_path = PROJECT_ROOT / "acronyms" / "global.json"
    if not db_path.is_file():
        info["warning"] = "No se encontró acronyms/global.json."
        return info, []
    book_path = _book_override_path(filename, options)
    if book_path is not None:
        info["book_override"] = str(book_path)
    records = load_entry_records(db_path, book_path)
    entries = {key: entry["expansion"] for key, entry in records.items()}
    info["approved_available"] = len(entries)
    if not entries:
        return info, []

    files = [folder / name for name in order if (folder / name).is_file()]
    html_files = [p for p in files if p.suffix.lower() in (".html", ".htm")]
    used: set[str] = set()
    report = tag_html_files(
        html_files,
        entries,
        first_occurrence=options.acronym_first_occurrence,
        used=used if options.acronym_first_occurrence else None,
    )
    info.update(
        {
            "total": report["total"],
            "files": report["files"],
            "changed": report["changed"],
            "applied": report["applied"],
            "per_file": report.get("per_file", {}),
        }
    )

    used_keys = report["used"] if options.acronym_first_occurrence else sorted(
        report["applied"].keys()
    )
    if options.acronym_glossary and used_keys:
        glossary = build_glossary_html(
            entries,
            used_keys,
            language=options.language,
            records=records,
            css_href=options.css_href or None,
        )
        if glossary:
            target = folder / GLOSSARY_FILENAME
            target.write_text(glossary, encoding="utf-8", newline="")
            if GLOSSARY_FILENAME not in order:
                order.append(GLOSSARY_FILENAME)
            _add_glossary_to_toc(folder, options.language)
            info["glossary_generated"] = True
            info["glossary_file"] = GLOSSARY_FILENAME
            info["glossary_entries"] = sum(
                1
                for key in used_keys
                if key in entries
                and (records.get(key) or {}).get("glossary") is not False
            )

    # Candidatas heurísticas solo para el informe: no se publican ni se modifican.
    info["unapproved_candidates"] = find_unapproved_candidates(
        _html_texts(folder, order), set(records.keys()), limit=30, min_count=2
    )
    return info, used_keys


def _language_summary(folder: Path, order: list[str], primary: str) -> dict:
    counts: Counter = Counter()
    for name in order:
        path = folder / name
        if not path.is_file() or path.suffix.lower() not in (".html", ".htm"):
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            continue
        for match in re.finditer(
            r'<(?!/?html\b)[^>]*\slang="([^"]+)"', text, re.IGNORECASE
        ):
            counts[match.group(1).lower()] += 1
    return {
        "primary": primary or "es",
        "tagged_parts": dict(sorted(counts.items())),
        "total_tagged_parts": sum(counts.values()),
    }


def _validate_working_html(folder: Path) -> list[Issue]:
    issues: list[Issue] = []
    issues.extend(validate_html_folder(folder))
    issues.extend(validate_accessibility(folder))
    issues.extend(validate_aria_folder(folder))
    return issues


def _apply_metadata(
    book,
    metadata: dict | None,
    folder: Path,
    filename: str,
    options: PdfToEpubOptions,
) -> None:
    meta = dict(metadata or {})
    book.title = (
        str(meta.get("title") or "").strip()
        or (book.title or "").strip()
        or Path(filename).stem
    )
    for attr in (
        "subtitle",
        "role",
        "publisher",
        "date",
        "doi",
        "isbn",
        "rights",
        "collection",
        "description",
        "identifier",
    ):
        value = str(meta.get(attr) or "").strip()
        if value:
            setattr(book, attr, value)
    if "creators" in meta and meta["creators"]:
        creators = meta["creators"]
        if isinstance(creators, str):
            creators = [line.strip() for line in creators.splitlines() if line.strip()]
        else:
            creators = [str(item).strip() for item in creators if str(item).strip()]
        if creators:
            book.creators = creators
    language = str(meta.get("language") or "").strip()
    if language:
        book.language = language
    cover_text = str(meta.get("cover") or "").strip()
    if cover_text:
        cover = Path(cover_text).expanduser()
        if not cover.is_absolute():
            cover = folder / cover
        if cover.is_file():
            book.cover = cover
            if cover not in book.images:
                book.images.append(cover)

    book.language = options.language or book.language or "es"
    book.detect_languages = bool(options.detect_languages)
    book.language_candidates = tuple(options.language_candidates) or ("en", "fr", "it")
    book.tag_words = bool(options.tag_words)
    book.word_options = dict(options.word_options or {})
    book.include_toc_in_spine = bool(options.include_toc_in_spine)
    book.accessibility_conforms = bool(options.accessibility_conforms)
    book.visual_essential = bool(options.visual_essential)


def _copy_kept_html(folder: Path, dest: Path, overwrite: bool) -> Path:
    if dest.exists():
        if not overwrite:
            raise PdfEpubError("Ya existe la carpeta HTML de salida: %s" % dest)
        shutil.rmtree(dest)
    shutil.copytree(folder, dest)
    return dest


def build_epub_from_pdf(
    data: bytes,
    filename: str = "libro.pdf",
    options: PdfToEpubOptions | None = None,
) -> PdfToEpubResult:
    """Convierte un PDF en EPUB 3 accesible y devuelve el resultado serializable."""
    from extractor import process_pdf

    options = options or PdfToEpubOptions()
    filename = Path(filename or "libro.pdf").name
    slug = _safe_slug(filename)
    tmp_root = Path(tempfile.mkdtemp(prefix="makerhtmlcaps_pdf_epub_"))
    try:
        folder = tmp_root / f"{slug}_html"
        folder.mkdir(parents=True, exist_ok=True)

        profile = get_publisher_profile(options.publisher_profile)
        profile_page = profile.get("default_legal_page") if profile else None
        math_inventory = _math_inventory_info(filename, options)
        if options.require_math_complete:
            resolved_math = _resolve_math_inventory_path(filename, options)
            if options.math_inventory_path and resolved_math is None:
                raise PdfEpubError(
                    "No existe el inventario MathML: %s" % options.math_inventory_path
                )
            if resolved_math is not None:
                from math_inventory import validate_inventory

                issues = validate_inventory(resolved_math, require_resolved=True)
                if issues:
                    raise PdfEpubError(
                        "Inventario MathML incompleto (%d incidencias): %s"
                        % (len(issues), "; ".join(issues[:5]))
                    )
        if options.math_inventory_path:
            math_inventory_arg = options.math_inventory_path
        elif options.use_approved_math:
            math_inventory_arg = None
        else:
            math_inventory_arg = False
        chapters, images = process_pdf(
            data,
            filename,
            only_with_doi=options.only_with_doi,
            css_href=options.css_href,
            strategy=options.strategy,
            language=options.language,
            detect_languages=options.detect_languages,
            language_candidates=tuple(options.language_candidates),
            generate_sections=options.generate_sections,
            alt_policy=options.alt_policy,
            tag_words=options.tag_words,
            word_options=options.word_options,
            tag_acronyms=False,
            legal_page=options.legal_page,
            legal_page_profile_page=profile_page,
            math_inventory_path=math_inventory_arg,
        )
        if not chapters:
            raise PdfEpubError(
                "No se identificaron secciones extraíbles en %s." % filename
            )
        write_working_folder(
            chapters, images, folder, filename=filename, options=options
        )

        order = _read_order(folder)
        acronyms_info, _used_keys = _apply_book_acronyms(
            folder, order, options, filename
        )
        _write_order(folder, order)
        languages_info = _language_summary(folder, order, options.language)
        html_issues = _validate_working_html(folder)

        book = analyze_folder(folder)
        _apply_metadata(book, options.metadata, folder, filename, options)

        if options.save_disk:
            out_dir = (
                Path(options.out_dir).expanduser().resolve()
                if options.out_dir
                else Path.cwd() / ("%s_epub" % slug)
            )
            epub_path = (
                Path(options.epub_path).expanduser().resolve()
                if options.epub_path
                else Path.cwd() / ("%s.epub" % slug)
            )
        else:
            out_dir = (
                Path(options.out_dir).expanduser().resolve()
                if options.out_dir
                else tmp_root / ("%s_epub" % slug)
            )
            epub_path = (
                Path(options.epub_path).expanduser().resolve()
                if options.epub_path
                else tmp_root / ("%s.epub" % slug)
            )

        build_options = EpubBuildOptions(
            out_dir=out_dir,
            epub_path=epub_path,
            save_disk=bool(options.save_disk),
            overwrite=bool(options.overwrite),
            epubcheck=bool(options.epubcheck),
            epubcheck_jar=options.epubcheck_jar,
        )
        built = build_epub(book, build_options)

        html_dir_saved = ""
        if options.keep_html_dir:
            base = out_dir.parent if options.save_disk else Path.cwd()
            kept = _copy_kept_html(
                folder, base / ("%s_html" % slug), bool(options.overwrite)
            )
            html_dir_saved = str(kept)

        metadata_out = dict(built.metadata)
        metadata_out["conformance"] = (
            "EPUB Accessibility 1.1 - WCAG 2.2 Level AA"
            if options.accessibility_conforms
            else None
        )
        report = build_report(
            title=book.title,
            source_filename=filename,
            language=book.language,
            epub_name=built.epub_name,
            documents=built.documents,
            images=built.images,
            issues=built.issues,
            validation=built.validation,
            epubcheck=built.epubcheck,
            acronyms=acronyms_info,
            languages=languages_info,
            html_validation=html_issues,
            metadata=metadata_out,
        )
        legal_chapter = next(
            (ch for ch in chapters if ch.get("filename") == LEGALES_FILENAME),
            None,
        )
        report["legal_page"] = {
            "number": legal_chapter.get("legal_page") if legal_chapter else options.legal_page,
            "source": legal_chapter.get("legal_page_source") if legal_chapter else (
                "manual" if options.legal_page else None
            ),
            "profile": options.publisher_profile,
        }
        math_in_html = sum(
            str(chapter.get("html") or "").count("<math")
            for chapter in chapters
        )
        math_files = sum(
            1
            for chapter in chapters
            if "<math" in str(chapter.get("html") or "")
        )
        report["math"] = {
            "inventory": math_inventory,
            "formulas_in_html": math_in_html,
            "files_with_math": math_files,
        }
        report["structure"] = {
            "pagebreaks": sum(
                str(chapter.get("html") or "").count('data-epub-type="pagebreak"')
                for chapter in chapters
            ),
            "tables": sum(
                str(chapter.get("html") or "").count("<table")
                for chapter in chapters
            ),
            "images": built.images,
            "toc": True,
            "reflowable": True,
        }
        manual = dict(options.onix_manual or {})
        if options.accessibility_conforms:
            manual.setdefault("epub_accessibility", "1.1")
            manual.setdefault("wcag_version", "2.2")
            manual.setdefault("wcag_level", "AA")
        onix_profile = build_accessibility_profile(
            report, manual=manual, metadata=metadata_out
        )
        onix_xml = ""
        if options.export_onix:
            onix_xml = build_onix_accessibility_xml(onix_profile)
        onix_audit = build_onix_audit(onix_profile)
        onix_audit["exported"] = bool(onix_xml)
        onix_audit["feature_codes"] = [
            item["code"] for item in onix_profile.get("features") or []
        ]
        if options.save_disk and options.export_onix and onix_xml:
            from onix_export import export_onix_files

            saved_onix = export_onix_files(
                onix_profile,
                epub_path.parent,
                Path(built.epub_name).stem,
            )
            onix_audit["xml_path"] = saved_onix["xml_path"]
            onix_audit["json_path"] = saved_onix["json_path"]
        report["onix"] = onix_audit
        report["html_dir"] = html_dir_saved or None
        return PdfToEpubResult(
            epub=built.epub,
            folder_zip=built.folder_zip,
            epub_name=built.epub_name,
            folder_zip_name=built.folder_zip_name,
            documents=built.documents,
            images=built.images,
            issues=list(built.issues),
            validation=list(built.validation),
            epubcheck=built.epubcheck,
            report=report,
            saved=built.saved,
            out_dir=built.out_dir,
            epub_path=built.epub_path,
            metadata=metadata_out,
            onix_xml=onix_xml,
            onix_profile=onix_profile,
        )
    finally:
        shutil.rmtree(tmp_root, ignore_errors=True)


def build_epub_from_pdfs(
    items,
    options: PdfToEpubOptions | None = None,
    *,
    output_dir: Path | str | None = None,
    legal_pages: dict[str, int | None] | None = None,
) -> list[dict]:
    """Procesa varios PDFs en lote; cada uno produce un EPUB independiente.

    ``legal_pages`` permite indicar la página de legales (1-based) por nombre
    de archivo; si falta, se usa ``options.legal_page`` o la detección automática.
    """
    options = options or PdfToEpubOptions()
    items = list(items)
    base = (
        Path(output_dir).expanduser().resolve()
        if output_dir is not None
        else Path.cwd()
    )
    results: list[dict] = []
    seen: Counter = Counter()
    single = len(items) == 1
    for name, data in items:
        slug = _safe_slug(name)
        seen[slug] += 1
        if seen[slug] > 1:
            slug = "%s-%d" % (slug, seen[slug])
        per_options = options if single else replace(
            options, metadata=None, out_dir=None, epub_path=None
        )
        if options.save_disk:
            out_dir = (
                Path(options.out_dir).expanduser()
                if single and options.out_dir
                else base / ("%s_epub" % slug)
            )
            epub_path = (
                Path(options.epub_path).expanduser()
                if single and options.epub_path
                else base / ("%s.epub" % slug)
            )
            per_options = replace(
                per_options, out_dir=out_dir, epub_path=epub_path
            )
        if legal_pages is not None and name in legal_pages and legal_pages[name] is not None:
            per_options = replace(per_options, legal_page=int(legal_pages[name]))
        try:
            result = build_epub_from_pdf(data, name, per_options)
        except Exception as exc:  # noqa: BLE001
            results.append({"ok": False, "name": name, "error": str(exc)})
        else:
            results.append({"ok": True, "name": name, "result": result.as_dict()})
    return results
