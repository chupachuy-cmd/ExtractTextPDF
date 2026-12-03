"""Conversión de una carpeta de HTML a una carpeta EPUB 3 y a un archivo .epub.

El flujo es deliberadamente independiente del extractor de PDF:

    source/                  ->  source_epub/              +  source.epub
      *.html                     OEBPS/*.xhtml
      styles.css                 OEBPS/css/styles.css
      image/*                    OEBPS/image/*
      toc.html                   OEBPS/toc.xhtml (nav)

La conversión HTML -> XHTML se hace sobre el DOM con lxml, no con expresiones
regulares sobre el documento completo.
"""

from __future__ import annotations

import io
import json
import re
import shutil
import unicodedata
import uuid as uuid_module
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

from lxml import etree, html as lxml_html

from language_tagger import TagOptions, mirror_xml_lang, tag_tree
from epub_semantics import role_for, validate_semantic
from rules import ORDER_FILENAME, external_links_new_tab, merge_adjacent_em

XHTML_NS = "http://www.w3.org/1999/xhtml"
EPUB_NS = "http://www.idpf.org/2007/ops"
OPF_NS = "http://www.idpf.org/2007/opf"
DC_NS = "http://purl.org/dc/elements/1.1/"
XML_NS = "http://www.w3.org/XML/1998/namespace"
CONTAINER_NS = "urn:oasis:names:tc:opendocument:xmlns:container"

MIMETYPE = "application/epub+zip"
XHTML = "{%s}" % XHTML_NS
EPUB = "{%s}" % EPUB_NS
OPF = "{%s}" % OPF_NS
DC = "{%s}" % DC_NS
XML = "{%s}" % XML_NS

FRONT_MATTER_ORDER = {
    "cover": 0,
    "title": 10,
    "title2": 20,
    "legales": 30,
    "disclaimer": 40,
}

_HTML_LINK_RE = re.compile(r"\.html(?=($|[#?]))", re.IGNORECASE)
_SAFE_ID_RE = re.compile(r"[^A-Za-z0-9_.-]+")
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp"}
_RESTRICTED_RESOURCE_CHARS = re.compile(r'[/\\":*?<>|\x00-\x1f\x7f-\x9f]')
_BCP47_RE = re.compile(r"^[A-Za-z]{2,3}(?:-[A-Za-z0-9]{1,8})*$")
_REMOTE_URL_RE = re.compile(r"^\s*(?:https?:)?//", re.IGNORECASE)
_CSS_REMOTE_RE = re.compile(r"(?:@import\s+[^;]*?|url\(\s*['\"]?)\s*(?:https?:)?//", re.IGNORECASE)


# --------------------------------------------------------------------------- #
# Modelo
# --------------------------------------------------------------------------- #


@dataclass
class Issue:
    """Advertencia o error de conversión."""

    level: str  # "error" | "warning" | "info"
    message: str
    file: str = ""


@dataclass
class DocInfo:
    """Documento que formará parte del EPUB."""

    href: str
    kind: str  # cover | title | title2 | legales | disclaimer | body
    title: str
    source: Path | None = None
    html: str | None = None
    order: int = 0
    properties: set[str] = field(default_factory=set)


@dataclass
class BookInfo:
    """Metadatos y documentos de un libro."""

    source_dir: Path
    title: str
    subtitle: str = ""
    creators: list[str] = field(default_factory=list)
    role: str = ""
    publisher: str = ""
    date: str = ""
    language: str = "es"
    doi: str = ""
    isbn: str = ""
    rights: str = ""
    collection: str = ""
    description: str = ""
    cover: Path | None = None
    css: Path | None = None
    identifier: str = ""
    documents: list[DocInfo] = field(default_factory=list)
    images: list[Path] = field(default_factory=list)
    image_dir: Path | None = None
    image_hrefs: dict[Path, str] = field(default_factory=dict)
    image_src_map: dict[str, str] = field(default_factory=dict)
    source_toc: Path | None = None
    source_order: Path | None = None
    include_toc_in_spine: bool = True
    accessibility_conforms: bool = False
    detect_languages: bool = True
    language_candidates: tuple[str, ...] = ("en", "fr", "it")
    tag_words: bool = False
    word_options: dict = field(default_factory=dict)
    warnings: list[Issue] = field(default_factory=list)

    @property
    def toc_href(self) -> str:
        return "toc.xhtml"


# --------------------------------------------------------------------------- #
# Utilidades de archivos
# --------------------------------------------------------------------------- #


def _read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace")


def _natural_key(path: Path) -> list:
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", path.name)]


def _text_of(path: Path | None) -> str:
    if path is None or not path.is_file():
        return ""
    try:
        doc = lxml_html.fromstring(_read_text(path))
    except Exception:
        return ""
    return re.sub(r"\s+", " ", doc.text_content()).strip()


def _html_title(path: Path) -> str:
    if not path.is_file():
        return ""
    try:
        doc = lxml_html.fromstring(_read_text(path))
    except Exception:
        return ""
    for xpath in ("//title", "//h1"):
        nodes = doc.xpath(xpath)
        if nodes:
            text = re.sub(r"\s+", " ", nodes[0].text_content()).strip()
            if text:
                return text
    return ""


def _html_lang(path: Path) -> str:
    if not path.is_file():
        return ""
    try:
        doc = lxml_html.fromstring(_read_text(path))
    except Exception:
        return ""
    return (doc.get("lang") or doc.get(XML + "lang") or "").strip()


def _split_authors(text: str) -> list[str]:
    """Separa 'A, B y C' en ['A', 'B', 'C'] sin romper apellidos compuestos."""
    text = re.sub(r"\s+", " ", text or "").strip()
    if not text:
        return []
    text = re.sub(r"\s+y\s+", ", ", text, flags=re.IGNORECASE)
    return [p.strip(" .;") for p in text.split(",") if p.strip(" .;")]


def parse_authors(text: str) -> list[str]:
    """Autores escritos uno por línea en el formulario."""
    return [line.strip() for line in (text or "").splitlines() if line.strip()]


def _truncate_resource_name(name: str, limit: int = 240) -> str:
    if len(name.encode("utf-8")) <= limit:
        return name
    suffix = Path(name).suffix
    stem = name[: -len(suffix)] if suffix else name
    while stem and len((stem + suffix).encode("utf-8")) > limit:
        stem = stem[:-1]
    return (stem or "recurso") + suffix


def _safe_resource_name(value: str, fallback: str = "recurso") -> str:
    """Nombre de recurso válido para OCF y para el manifiesto."""
    name = unicodedata.normalize("NFC", value or "")
    name = _RESTRICTED_RESOURCE_CHARS.sub("-", name)
    name = re.sub(r"\s+", "-", name)
    name = name.strip(" .-")
    if not name:
        name = fallback
    return _truncate_resource_name(name)


def _safe_relative_href(value: str) -> str:
    parts = [
        part for part in (value or "").replace("\\", "/").split("/")
        if part and part not in (".", "..")
    ]
    return "/".join(_safe_resource_name(part) for part in parts) or "recurso"


def _unique_href(href: str, used: set[str]) -> str:
    if href.casefold() not in used:
        return href
    parent, _, name = href.rpartition("/")
    stem = Path(name).stem
    suffix = Path(name).suffix
    n = 2
    while True:
        candidate = "%s-%d%s" % (stem, n, suffix)
        candidate_href = (parent + "/" if parent else "") + candidate
        if candidate_href.casefold() not in used:
            return candidate_href
        n += 1


def _assign_image_hrefs(book: BookInfo) -> None:
    """Calcula rutas seguras y únicas para las imágenes del EPUB."""
    used: set[str] = set()
    hrefs: dict[Path, str] = {}
    src_map: dict[str, str] = {}
    for image in book.images:
        if image in hrefs:
            continue
        if book.image_dir is not None:
            try:
                rel = image.relative_to(book.image_dir).as_posix()
            except ValueError:
                rel = image.name
        else:
            rel = image.name
        href = _unique_href("image/" + _safe_relative_href(rel), used)
        used.add(href.casefold())
        hrefs[image] = href
        src_map["image/" + rel] = href
        src_map["./image/" + rel] = href
    book.image_hrefs = hrefs
    book.image_src_map = src_map


def _image_href(book: BookInfo, image: Path) -> str:
    href = book.image_hrefs.get(image)
    if href:
        return href
    if book.image_dir is not None:
        try:
            rel = image.relative_to(book.image_dir).as_posix()
        except ValueError:
            rel = image.name
    else:
        rel = image.name
    return "image/" + _safe_relative_href(rel)


def _safe_id(value: str, fallback: str = "doc") -> str:
    value = _SAFE_ID_RE.sub("-", value or "").strip("-")
    if not value:
        value = fallback
    if not re.match(r"^[A-Za-z_]", value):
        value = fallback + "-" + value
    return value


def _rewrite_href(href: str) -> str:
    if not href:
        return href
    if href.startswith("#") or re.match(r"^[A-Za-z][A-Za-z0-9+.-]*:", href):
        return href
    return _HTML_LINK_RE.sub(".xhtml", href)


# --------------------------------------------------------------------------- #
# Metadatos
# --------------------------------------------------------------------------- #


def _detect_metadata(source: Path, html_files: dict[str, Path], language: str) -> dict:
    """Autodetecta metadatos desde legales.html y las páginas de título.

    Es una ayuda, no una verdad absoluta: la UI permite corregir todos los
    campos antes de construir el EPUB.
    """
    meta = {
        "title": "",
        "subtitle": "",
        "creators": [],
        "role": "",
        "publisher": "",
        "date": "",
        "doi": "",
        "isbn": "",
        "rights": "",
        "collection": "",
        "description": "",
    }

    legales = html_files.get("legales.html")
    legales_text = _text_of(legales)
    ficha = ""
    if legales is not None and legales.is_file():
        try:
            doc = lxml_html.fromstring(_read_text(legales))
            for p in doc.xpath("//p"):
                text = re.sub(r"\s+", " ", p.text_content()).strip()
                if " / " in text and re.search(r"\.\s*[—–-]\s*", text):
                    ficha = text
                    break
        except Exception:
            pass

    if ficha:
        m = re.match(
            r"^(.*?)\s*/\s*(coordinadores?|editores?|autores?|compiladores?)\s+"
            r"(.+?)\.\s*[—–-]\s*(.*)$",
            ficha,
            re.IGNORECASE,
        )
        if m:
            title_part = m.group(1).strip()
            meta["role"] = m.group(2).strip()
            meta["creators"] = _split_authors(m.group(3))
            rest = m.group(4).strip()
            if " : " in title_part:
                meta["title"], meta["subtitle"] = title_part.split(" : ", 1)
            else:
                meta["title"] = title_part
            # Editorial: el dato explícito suele estar en la propia ficha.
            if re.search(r"Ediciones\s+Comunicaci[oó]n\s+Cient[ií]fica", legales_text, re.I):
                meta["publisher"] = "Ediciones Comunicación Científica"
            elif rest:
                meta["publisher"] = rest.split(",", 1)[0].strip()

    # Colección: "(Colección Ciencia e Investigación)".
    mcol = re.search(r"\(Colecci[oó]n\s+([^)]+)\)", legales_text, re.I)
    if mcol:
        meta["collection"] = mcol.group(1).strip().rstrip(".")

    # Título/subtítulo/autores de las páginas de título, si existen.
    title_doc = html_files.get("title.html")
    if title_doc is not None:
        try:
            doc = lxml_html.fromstring(_read_text(title_doc))
            h1 = doc.xpath("//h1")
            sub = doc.xpath("//*[contains(@class,'subtitulo')]")
            if sub:
                meta["subtitle"] = re.sub(r"\s+", " ", sub[0].text_content()).strip()
            if h1:
                title_text = re.sub(r"\s+", " ", h1[0].text_content()).strip()
                subtitle = meta.get("subtitle") or ""
                if subtitle and title_text.endswith(subtitle):
                    # La página de título puede repetir el título completo:
                    # "Título: subtítulo". Se separa para no duplicarlo.
                    base = title_text[:-len(subtitle)].rstrip(" :—-").strip()
                    meta["title"] = base or title_text
                elif not subtitle and " : " in title_text:
                    meta["title"], meta["subtitle"] = [
                        part.strip() for part in title_text.split(" : ", 1)
                    ]
                else:
                    meta["title"] = title_text
        except Exception:
            pass

    title2 = html_files.get("title-2.html")
    if title2 is not None:
        try:
            doc = lxml_html.fromstring(_read_text(title2))
            authors = [
                re.sub(r"\s+", " ", p.text_content()).strip()
                for p in doc.xpath("//*[contains(@class,'autor')]")
            ]
            authors = [a for a in authors if a]
            if authors:
                meta["creators"] = authors
            role = doc.xpath("//*[contains(@class,'rol')]")
            if role:
                meta["role"] = (
                    re.sub(r"\s+", " ", role[0].text_content()).strip().strip("()").strip()
                )
        except Exception:
            pass

    if not meta["title"]:
        meta["title"] = next(
            (_html_title(p) for p in html_files.values() if _html_title(p)),
            source.name,
        )

    # DOI, ISBN, fecha y derechos.
    md = re.search(r"DOI\s*:?\s*(10\.\d{4,9}/[^\s<]+)", legales_text, re.I)
    if md:
        meta["doi"] = md.group(1).rstrip(".")
    mi = re.search(r"ISBN\s*:?\s*([0-9][0-9\-\s]{8,}[0-9Xx])", legales_text, re.I)
    if mi:
        meta["isbn"] = re.sub(r"\s+", "", mi.group(1).split()[0])
    my = re.search(r"(?:©|Primera edici[oó]n|Ediciones\s+Comunicaci[oó]n\s+Cient[ií]fica,)[^0-9]{0,60}((?:19|20)\d{2})", legales_text, re.I)
    if not my:
        my = re.search(r"\b((?:19|20)\d{2})\b", legales_text)
    if my:
        meta["date"] = my.group(1)
    mr = re.search(r"Creative\s+Commons\s+([A-Z0-9.\- ]+?)\s+Internacional", legales_text, re.I)
    if not mr:
        mr = re.search(r"Creative\s+Commons\s+([A-Z0-9.\- ]+)", legales_text, re.I)
    if mr:
        meta["rights"] = "CC " + mr.group(1).strip(" .")

    return meta


def _new_identifier(source: Path, title: str) -> str:
    seed = "makerhtmlcaps:%s:%s" % (source.name, title or source.name)
    return "urn:uuid:%s" % uuid_module.uuid5(uuid_module.NAMESPACE_URL, seed)


# --------------------------------------------------------------------------- #
# Análisis de la carpeta
# --------------------------------------------------------------------------- #


def _classify(name: str) -> str:
    lower = name.lower()
    if lower in ("toc.html", "indice.html", "índice.html"):
        return "toc"
    if lower in ("title.html", "portada.html"):
        return "title"
    if lower in ("title-2.html", "title2.html"):
        return "title2"
    if lower == "legales.html":
        return "legales"
    if lower == "disclaimer.html":
        return "disclaimer"
    if lower == "cover.html":
        return "cover"
    return "body"


def _toc_order(toc_path: Path | None, html_files: dict[str, Path]) -> list[str]:
    """Nombres de archivo en el orden en que aparecen en toc.html."""
    if toc_path is None or not toc_path.is_file():
        return []
    try:
        doc = lxml_html.fromstring(_read_text(toc_path))
    except Exception:
        return []
    order: list[str] = []
    seen: set[str] = set()
    for a in doc.xpath("//a[@href]"):
        href = (a.get("href") or "").split("#", 1)[0].strip()
        if not href or re.match(r"^[A-Za-z][A-Za-z0-9+.-]*:", href):
            continue
        name = Path(href).name
        if name in html_files and name not in seen:
            seen.add(name)
            order.append(name)
    return order


def _order_file_names(order_path: Path | None,
                      html_files: dict[str, Path]) -> list[str]:
    """Nombres de archivo en el orden explícito de ``orden.json``."""
    if order_path is None or not order_path.is_file():
        return []
    try:
        payload = json.loads(_read_text(order_path))
    except Exception:  # noqa: BLE001
        return []
    values = payload.get("order", []) if isinstance(payload, dict) else payload
    if not isinstance(values, list):
        return []
    order: list[str] = []
    seen: set[str] = set()
    for value in values:
        if isinstance(value, dict):
            value = value.get("file") or value.get("filename") or ""
        name = Path(str(value or "")).name
        if name in html_files and name not in seen:
            seen.add(name)
            order.append(name)
    return order


def _apply_order_file(documents: list[DocInfo],
                      order_names: list[str]) -> list[DocInfo]:
    """Reordena los documentos según ``orden.json``; la portada va primero."""
    if not order_names:
        return documents
    cover = [doc for doc in documents if doc.kind == "cover"]
    by_source = {
        doc.source.name: doc for doc in documents
        if doc.source is not None
    }
    ordered: list[DocInfo] = []
    used: set[int] = set()
    for name in order_names:
        doc = by_source.get(name)
        if doc is not None and id(doc) not in used:
            ordered.append(doc)
            used.add(id(doc))
    remaining = [
        doc for doc in documents
        if id(doc) not in used and doc.kind != "cover"
    ]
    front_kinds = {"title", "title2", "legales", "disclaimer"}
    remaining_front = [doc for doc in remaining if doc.kind in front_kinds]
    remaining_body = [doc for doc in remaining if doc.kind not in front_kinds]
    return cover + remaining_front + ordered + remaining_body


def analyze_folder(source: Path | str) -> BookInfo:
    """Inspecciona una carpeta HTML y devuelve metadatos + documentos.

    No escribe nada en disco. Es la base para el formulario de metadatos.
    """
    source = Path(source).expanduser().resolve()
    if not source.is_dir():
        raise FileNotFoundError("No existe la carpeta: %s" % source)

    html_files = {
        p.name: p
        for p in sorted(list(source.glob("*.html")) + list(source.glob("*.htm")), key=_natural_key)
        if p.is_file()
    }
    if not html_files:
        raise ValueError("La carpeta no contiene archivos .html: %s" % source)

    language = next((_html_lang(p) for p in html_files.values() if _html_lang(p)), "es")
    meta = _detect_metadata(source, html_files, language)

    image_dir = None
    for candidate in ("image", "images", "Imagenes", "Imágenes"):
        path = source / candidate
        if path.is_dir():
            image_dir = path
            break
    images: list[Path] = []
    skipped_images: list[Path] = []
    if image_dir is not None:
        files = sorted((p for p in image_dir.rglob("*") if p.is_file()), key=_natural_key)
        images = [p for p in files if p.suffix.lower() in IMAGE_SUFFIXES]
        # No se copian fuentes, PDFs ni archivos temporales al EPUB: solo
        # recursos de imagen que el manifiesto puede declarar.
        skipped_images = [p for p in files if p.suffix.lower() not in IMAGE_SUFFIXES]

    cover = None
    if image_dir is not None:
        for name in ("cover.jpg", "cover.jpeg", "cover.png", "cover.webp"):
            candidate = image_dir / name
            if candidate.is_file():
                cover = candidate
                break

    css = None
    for candidate in ("styles.css", "style.css", "epub.css"):
        if (source / candidate).is_file():
            css = source / candidate
            break
    if css is None:
        csses = sorted(source.glob("*.css"), key=_natural_key)
        if csses:
            css = csses[0]

    toc_path = html_files.get("toc.html") or html_files.get("indice.html")
    order_path = source / ORDER_FILENAME

    documents: list[DocInfo] = []
    used: set[str] = set()

    if cover is not None:
        documents.append(DocInfo(href="cover.xhtml", kind="cover", title="Portada", order=FRONT_MATTER_ORDER["cover"]))
        used.add("cover")

    # Portadilla: se usa title.html si existe; si no, se genera al construir.
    title_src = html_files.get("title.html")
    documents.append(
        DocInfo(
            href="titlepage.xhtml",
            kind="title",
            title=meta.get("title") or "Título",
            source=title_src,
            order=FRONT_MATTER_ORDER["title"],
        )
    )
    if title_src is not None:
        used.add(title_src.name)

    title2_src = html_files.get("title-2.html")
    if title2_src is not None:
        documents.append(
            DocInfo(
                href="titlepage2.xhtml",
                kind="title2",
                title=_html_title(title2_src) or "Título 2",
                source=title2_src,
                order=FRONT_MATTER_ORDER["title2"],
            )
        )
        used.add(title2_src.name)

    for kind, name, href in (
        ("legales", "legales.html", "legales.xhtml"),
        ("disclaimer", "disclaimer.html", "disclaimer.xhtml"),
    ):
        path = html_files.get(name)
        if path is not None:
            documents.append(
                DocInfo(
                    href=href,
                    kind=kind,
                    title=_html_title(path) or kind.title(),
                    source=path,
                    order=FRONT_MATTER_ORDER[kind],
                )
            )
            used.add(name)

    if toc_path is not None:
        used.add(toc_path.name)

    order_names = _order_file_names(order_path, html_files)
    body_order = [n for n in order_names if n not in used]
    if not body_order:
        body_order = [n for n in _toc_order(toc_path, html_files) if n not in used]
    remaining = [n for n in html_files if n not in used and n not in body_order]
    remaining.sort(key=lambda n: _natural_key(html_files[n]))
    for name in body_order + remaining:
        path = html_files[name]
        documents.append(
            DocInfo(
                href=path.stem + ".xhtml",
                kind="body",
                title=_html_title(path) or path.stem,
                source=path,
                order=100 + len(documents),
            )
        )

    if order_names:
        documents = _apply_order_file(documents, order_names)

    for i, doc in enumerate(documents):
        doc.order = doc.order if doc.order else i

    book = BookInfo(
        source_dir=source,
        title=meta.get("title") or source.name,
        subtitle=meta.get("subtitle") or "",
        creators=meta.get("creators") or [],
        role=meta.get("role") or "",
        publisher=meta.get("publisher") or "",
        date=meta.get("date") or "",
        language=language or "es",
        doi=meta.get("doi") or "",
        isbn=meta.get("isbn") or "",
        rights=meta.get("rights") or "",
        collection=meta.get("collection") or "",
        description=meta.get("description") or "",
        cover=cover,
        css=css,
        identifier=_new_identifier(source, meta.get("title") or source.name),
        documents=documents,
        images=images,
        image_dir=image_dir,
        source_toc=toc_path,
        source_order=order_path if order_path.is_file() else None,
    )
    if order_path.is_file() and not order_names:
        book.warnings.append(Issue(
            "warning",
            "orden.json no contiene archivos HTML válidos; se usó toc.html.",
            ORDER_FILENAME,
        ))
    _assign_image_hrefs(book)

    if cover is None:
        book.warnings.append(Issue("warning", "No se encontró image/cover.jpg; se usará la portadilla como portada.", "cover"))
    if not book.creators:
        book.warnings.append(Issue("warning", "No se detectaron autores; se pueden escribir en el formulario.", "metadata"))
    if not book.doi:
        book.warnings.append(Issue("info", "No se detectó DOI.", "metadata"))
    if not book.isbn:
        book.warnings.append(Issue("info", "No se detectó ISBN.", "metadata"))
    if not body_order:
        book.warnings.append(Issue("warning", "No se pudo leer el orden desde toc.html; se usará el orden de archivos.", "toc"))
    if skipped_images:
        book.warnings.append(
            Issue(
                "info",
                "Se omitieron %d archivo(s) que no son imágenes: %s"
                % (len(skipped_images), ", ".join(p.name for p in skipped_images[:8])),
                "image",
            )
        )

    return book


# --------------------------------------------------------------------------- #
# HTML -> XHTML
# --------------------------------------------------------------------------- #


def _is_local(href: str) -> bool:
    return bool(href) and not href.startswith("#") and not re.match(r"^[A-Za-z][A-Za-z0-9+.-]*:", href)


def _clean_id(value: str) -> str:
    value = _SAFE_ID_RE.sub("-", (value or "").strip())
    value = value.strip("-")
    if not value:
        return "id"
    if not re.match(r"^[A-Za-z_]", value):
        value = "id-" + value
    return value


_IDREF_LIST_ATTRS = {
    "aria-labelledby",
    "aria-describedby",
    "aria-controls",
    "aria-owns",
    "aria-flowto",
    "aria-activedescendant",
    "aria-details",
    "aria-errormessage",
    "headers",
}
_IDREF_SINGLE_ATTRS = {"list", "form"}


def _epub_type_of(el) -> str:
    value = (
        el.get("epub:type")
        or el.get("{%s}type" % EPUB_NS)
        or el.get("data-epub-type")
        or ""
    )
    return value.strip()


def _apply_data_epub_type(root, issues=None) -> None:
    """Convierte data-epub-type (HTML válido) a epub:type en XHTML."""
    for el in root.iter():
        if not isinstance(el.tag, str):
            continue
        value = (el.get("data-epub-type") or "").strip()
        if not value:
            continue
        tag = etree.QName(el).localname.lower()
        for token in value.split():
            problems = validate_semantic(token, tag, "html")
            if problems and issues is not None:
                for problem in problems:
                    issues.append(Issue("warning", problem))
        if not el.get("epub:type") and not el.get("{%s}type" % EPUB_NS):
            el.set("epub:type", value)
        del el.attrib["data-epub-type"]


def _rewrite_idrefs(root, rename_map: dict[str, str]) -> None:
    """Actualiza IDREF de ARIA/HTML y enlaces internos tras renombrar IDs."""
    if not rename_map:
        return
    for node in root.iter():
        if not isinstance(node.tag, str):
            continue
        for attr in _IDREF_LIST_ATTRS:
            value = (node.get(attr) or "").strip()
            if not value:
                continue
            tokens = value.split()
            changed = [rename_map.get(token, token) for token in tokens]
            if changed != tokens:
                node.set(attr, " ".join(changed))
        for attr in _IDREF_SINGLE_ATTRS:
            value = (node.get(attr) or "").strip()
            if value and value in rename_map:
                node.set(attr, rename_map[value])
        for attr in ("href", "xlink:href"):
            href = (node.get(attr) or "").strip()
            if href.startswith("#") and href[1:] in rename_map:
                node.set(attr, "#" + rename_map[href[1:]])


def _apply_epub_roles(root) -> None:
    """Añade roles DPUB-ARIA equivalentes a epub:type (si faltan)."""
    def _inside_endnotes(el) -> bool:
        parent = el.getparent()
        while parent is not None:
            etype = _epub_type_of(parent)
            role = parent.get("role") or ""
            if "endnotes" in etype.split() or role == "doc-endnotes":
                return True
            parent = parent.getparent()
        return False

    for el in root.iter():
        if not isinstance(el.tag, str):
            continue
        etype = _epub_type_of(el)
        if not etype:
            continue
        tag = etree.QName(el).localname.lower()
        for token in etype.split():
            role = role_for(token, tag)
            if not role:
                continue
            if token == "footnote" and _inside_endnotes(el):
                # DPUB-ARIA 1.1: doc-footnote no puede declararse dentro de
                # doc-endnotes; el rol es implícito.
                if el.get("role") == "doc-footnote":
                    del el.attrib["role"]
                continue
            if token == "bibliography" and not el.xpath(
                ".//*[local-name()='ol' or local-name()='ul']"
            ):
                # doc-bibliography exige una lista; se omite hasta que la
                # bibliografía se estructure como <ol>/<ul>.
                continue
            if not el.get("role"):
                el.set("role", role)
            break


def _author_name_before(a) -> str:
    """Nombre del autor que precede a un enlace de nota de autor.

    En el HTML generado la firma va en ``<p class="versalitas">Nombre<a…>``;
    se toma el texto anterior al enlace dentro de ese párrafo.
    """
    parent = a.getparent()
    if parent is None:
        return ""
    if "versalitas" not in (parent.get("class") or "").split():
        return ""
    chunks = []
    if parent.text:
        chunks.append(parent.text)
    for child in parent:
        if child is a:
            break
        chunks.append("".join(child.itertext()))
        if child.tail:
            chunks.append(child.tail)
    return re.sub(r"\s+", " ", "".join(chunks)).strip()


def _author_note_label(name: str = "", back: bool = False) -> str:
    action = ("Volver a la referencia de la nota del autor" if back
              else "Ir a la nota del autor")
    name = (name or "").strip()
    return "%s: %s" % (action, name) if name else action


def _tag_options(
    language_candidates: tuple[str, ...],
    tag_words: bool,
    word_options: dict | None,
    *,
    tag_phrases: bool = True,
) -> TagOptions:
    extra = dict(word_options or {})
    extra.pop("candidates", None)
    extra.pop("tag_phrases", None)
    extra.pop("tag_words", None)
    return TagOptions(
        candidates=tuple(language_candidates),
        tag_phrases=bool(tag_phrases),
        tag_words=bool(tag_words),
        **extra,
    )


def convert_html_to_xhtml(
    html_text: str,
    *,
    css_href: str = "css/styles.css",
    lang: str = "es",
    image_dir_name: str = "image",
    image_src_map: dict[str, str] | None = None,
    tag_languages: bool = True,
    language_candidates: tuple[str, ...] = ("en", "fr", "it"),
    tag_words: bool = False,
    word_options: dict | None = None,
    lexicon=None,
) -> tuple[str, list[Issue]]:
    """Convierte un documento HTML completo a XHTML5 bien formado.

    Devuelve (xhtml, incidencias). No modifica enlaces externos. Los enlaces
    internos .html se convierten a .xhtml.
    """
    issues: list[Issue] = []
    html_text = merge_adjacent_em(html_text)
    html_text = external_links_new_tab(html_text)
    try:
        root = lxml_html.document_fromstring(html_text)
    except Exception as exc:  # noqa: BLE001
        raise ValueError("HTML no analizable: %s" % exc) from exc

    # Metadatos de codificación: en XHTML/XML no hacen falta y <meta> debe
    # cerrarse; se eliminan para evitar duplicidades.
    for node in root.xpath("//meta[@charset] | //meta[translate(@http-equiv,'ABCDEFGHIJKLMNOPQRSTUVWXYZ','abcdefghijklmnopqrstuvwxyz')='content-type']"):
        parent = node.getparent()
        if parent is not None:
            parent.remove(node)
    # El viewport meta es para el HTML web; no se usa en EPUB reflowable.
    for node in root.xpath("//meta[translate(@name,'ABCDEFGHIJKLMNOPQRSTUVWXYZ','abcdefghijklmnopqrstuvwxyz')='viewport']"):
        parent = node.getparent()
        if parent is not None:
            parent.remove(node)

    head = root.find("head")
    if head is None:
        head = etree.Element("head")
        root.insert(0, head)

    # Una sola hoja de estilo, apuntando a OEBPS/css/styles.css.
    links = root.xpath("//link[contains(translate(@rel,'ABCDEFGHIJKLMNOPQRSTUVWXYZ','abcdefghijklmnopqrstuvwxyz'),'stylesheet')]")
    if css_href:
        if links:
            links[0].set("href", css_href)
            links[0].set("type", "text/css")
            for extra in links[1:]:
                parent = extra.getparent()
                if parent is not None:
                    parent.remove(extra)
        else:
            link = etree.SubElement(head, "link")
            link.set("rel", "stylesheet")
            link.set("type", "text/css")
            link.set("href", css_href)
    else:
        for link in links:
            parent = link.getparent()
            if parent is not None:
                parent.remove(link)

    # Namespaces y idioma.
    root.set("xmlns", XHTML_NS)
    root.set("xmlns:epub", EPUB_NS)
    root.set("lang", lang or "es")
    root.set("xml:lang", lang or "es")

    # Eliminar contenido ejecutable y atributos de evento.
    for tag in ("script", "iframe", "object", "embed", "form"):
        for node in root.xpath("//" + tag):
            parent = node.getparent()
            if parent is not None:
                parent.remove(node)
    for node in root.iter():
        for attr in list(node.attrib):
            if attr.lower().startswith("on"):
                del node.attrib[attr]
        href = node.get("href")
        if href and href.strip().lower().startswith("javascript:"):
            node.attrib.pop("href", None)

    # Enlaces internos .html -> .xhtml.
    for node in root.xpath("//a[@href] | //area[@href]"):
        href = node.get("href") or ""
        if _is_local(href):
            new_href = _rewrite_href(href)
            if new_href != href:
                node.set("href", new_href)

    # Imágenes: normalizar el nombre de la carpeta a "image".
    if image_dir_name and image_dir_name != "image":
        prefix = image_dir_name.rstrip("/\\") + "/"
        for node in root.xpath("//img[@src]"):
            src = node.get("src") or ""
            if src.startswith(prefix):
                node.set("src", "image/" + src[len(prefix):])

    # Nombres seguros de imágenes (espacios, caracteres prohibidos, etc.).
    if image_src_map:
        for node in root.xpath("//img[@src]"):
            src = node.get("src") or ""
            if src in image_src_map:
                node.set("src", image_src_map[src])

    # XHTML solo permite un <figcaption> por <figure>, y debe ser el primero
    # o el último hijo. El generador actual a veces emite dos (título y
    # fuente); el segundo se convierte en <p class="fuente">.
    for figure in root.xpath("//figure"):
        children = [c for c in figure if isinstance(c.tag, str)]
        captions = [c for c in children if c.tag.lower() == "figcaption"]
        if not captions:
            continue
        for extra in captions[1:]:
            extra.tag = "p"
            extra.set("class", "fuente")
            issues.append(Issue("info", "figcaption extra convertido a p.fuente"))
        kept = captions[0]
        if children and kept not in (children[0], children[-1]):
            figure.remove(kept)
            figure.append(kept)
            issues.append(Issue("info", "figcaption reubicado al final de figure"))

    # IDs: válidos para XML y únicos dentro del documento.
    seen_ids: set[str] = set()
    seen_old: set[str] = set()
    rename_map: dict[str, str] = {}
    for node in root.xpath("//*[@id]"):
        old = (node.get("id") or "").strip()
        if not old:
            node.attrib.pop("id", None)
            continue
        new = _clean_id(old)
        first_old = old not in seen_old
        if new != old and first_old:
            rename_map.setdefault(old, new)
            node.set("id", new)
            issues.append(Issue("info", "id normalizado: %s -> %s" % (old, new)))
        elif new != old:
            node.set("id", new)
        if new in seen_ids:
            n = 2
            while "%s-%d" % (new, n) in seen_ids:
                n += 1
            unique = "%s-%d" % (new, n)
            node.set("id", unique)
            seen_ids.add(unique)
            if first_old:
                rename_map.setdefault(old, unique)
            issues.append(Issue("info", "id duplicado renombrado: %s -> %s" % (old, unique)))
        else:
            seen_ids.add(new)
        seen_old.add(old)

    _rewrite_idrefs(root, rename_map)

    # ------------------------------------------------------------------ #
    # Accesibilidad de HTML heredado (carpetas generadas antes de este
    # cambio). Los documentos nuevos ya traen estas marcas; aquí solo se
    # rellenan las que falten para que el EPUB también sea accesible.
    # ------------------------------------------------------------------ #

    # Encabezados de tabla.
    for th in root.xpath("//table//th[not(@scope) and not(@headers)]"):
        th.set("scope", "col")

    # Contenedor desplazable con nombre accesible para cada tabla.
    for table in root.xpath("//table"):
        parent = table.getparent()
        if parent is None:
            continue
        if parent.get("class") and "table-scroll" in parent.get("class").split():
            continue
        caption = table.find("caption")
        label = "Tabla"
        if caption is not None:
            label = re.sub(r"\s+", " ", caption.text_content()).strip() or label
        wrapper = etree.Element("div")
        wrapper.set("class", "table-scroll")
        wrapper.set("role", "region")
        wrapper.set("tabindex", "0")
        wrapper.set("aria-label", label)
        idx = parent.index(table)
        parent.remove(table)
        wrapper.append(table)
        parent.insert(idx, wrapper)

    # Nombres accesibles de las notas al pie (texto visible "1", "2", "*").
    generic_author_labels = {
        "Ir a la nota del autor",
        "Volver a la referencia de la nota del autor",
    }
    # Mapa nota -> autor, tomado de la referencia en la firma. Permite
    # completar también los enlaces de vuelta, que están en la lista de notas
    # y no junto al nombre.
    author_note_names = {}
    for a in root.xpath("//a[@href]"):
        href = a.get("href") or ""
        if not href.startswith("#nota-"):
            continue
        text = re.sub(r"\s+", " ", a.text_content()).strip()
        if text.strip("*†‡") != "":
            continue
        name = _author_name_before(a)
        if name:
            author_note_names[href.lstrip("#")] = name

    for a in root.xpath("//a[@href]"):
        existing = (a.get("aria-label") or "").strip()
        # Se conservan las etiquetas ya específicas; solo se completan las
        # ausentes o las genéricas de nota de autor (para añadir el nombre).
        if existing and existing not in generic_author_labels:
            continue
        href = a.get("href") or ""
        text = re.sub(r"\s+", " ", a.text_content()).strip()
        is_note = (
            "header-notes" in (a.get("class") or "").split()
            or href.startswith("#nota-")
            or href.endswith("-back")
        )
        if not is_note or not text:
            continue
        if href.endswith("-back"):
            if text.strip("*†‡") == "":
                note_id = href.lstrip("#")[:-5]
                name = _author_name_before(a) or author_note_names.get(note_id, "")
                label = _author_note_label(name, back=True)
            else:
                label = "Volver a la referencia de la nota %s" % text
        else:
            if text.strip("*†‡") == "":
                label = _author_note_label(_author_name_before(a))
            else:
                label = "Ir a la nota %s" % text
        a.set("aria-label", label)

    for aside in root.xpath("//aside"):
        classes = (aside.get("class") or "").split()
        if "notas" not in classes:
            continue
        if not aside.get("aria-label"):
            aside.set("aria-label", "Notas")
        # HTML antiguo: las notas eran <p> sueltos. Se agrupan en una lista
        # para que la relación nota -> lista sea programática.
        if aside.xpath("./ol"):
            continue
        notes = [
            p for p in aside.xpath("./p")
            if (p.get("id") or "").startswith("nota-")
        ]
        if not notes:
            continue
        listing = lxml_html.Element("ol")
        listing.set("class", "notas-lista")
        for paragraph in notes:
            item = lxml_html.Element("li")
            body = lxml_html.Element("div")
            for key, value in paragraph.attrib.items():
                body.set(key, value)
            if _epub_type_of(body) == "footnote":
                body.set("role", "doc-footnote")
            body.text = paragraph.text
            for child in list(paragraph):
                paragraph.remove(child)
                body.append(child)
            item.append(body)
            listing.append(item)
            aside.remove(paragraph)
        aside.append(listing)

    # Front matter sin h1 (legales.html y disclaimer.html antiguos).
    for section in root.xpath("//section"):
        classes = (section.get("class") or "").split()
        if not ({"legales", "disclaimer"} & set(classes)) or section.xpath(".//h1"):
            continue
        heading = (
            "Créditos y datos de la obra"
            if "legales" in classes
            else "Presentación editorial"
        )
        h1 = etree.Element("h1")
        h1_id = "legales-title" if "legales" in classes else "disclaimer-title"
        h1.set("id", h1_id)
        h1.text = heading
        section.insert(0, h1)
        section.set("aria-labelledby", h1_id)

    # Landmark principal.
    bodies = root.xpath("//body")
    body = bodies[0] if bodies else None
    if body is not None and not body.xpath("./main"):
        main = etree.Element("main")
        main.set("id", "contenido")
        for child in list(body):
            main.append(child)
        body.append(main)

    _apply_data_epub_type(root, issues)
    _apply_epub_roles(root)

    if tag_languages or tag_words:
        tag_tree(
            root,
            lang or "es",
            options=_tag_options(
                language_candidates,
                tag_words,
                word_options,
                tag_phrases=tag_languages,
            ),
            lexicon=lexicon,
        )
    mirror_xml_lang(root)

    # Serializar como XML.
    try:
        body = etree.tostring(root, encoding="unicode", method="xml")
        result = (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            "<!DOCTYPE html>\n" + body + "\n"
        )
        etree.fromstring(result.encode("utf-8"))
    except Exception as exc:  # noqa: BLE001
        issues.append(Issue("error", "El XHTML generado no es XML válido: %s" % exc))
        raise
    return result, issues


# --------------------------------------------------------------------------- #
# Documentos generados
# --------------------------------------------------------------------------- #


def _serialize_xhtml(root) -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        "<!DOCTYPE html>\n" + etree.tostring(root, encoding="unicode", method="xml") + "\n"
    )


def _xhtml_document(title: str, body_children: Iterable, *, css_href: str = "css/styles.css", lang: str = "es",
                    detect_languages: bool = True,
                    language_candidates: tuple[str, ...] = ("en", "fr", "it"),
                    tag_words: bool = False,
                    word_options: dict | None = None) -> str:
    root = etree.Element(XHTML + "html", nsmap={None: XHTML_NS, "epub": EPUB_NS})
    root.set("lang", lang or "es")
    root.set(XML + "lang", lang or "es")
    head = etree.SubElement(root, XHTML + "head")
    title_el = etree.SubElement(head, XHTML + "title")
    title_el.text = title
    if css_href:
        etree.SubElement(
            head,
            XHTML + "link",
            rel="stylesheet",
            type="text/css",
            href=css_href,
        )
    body = etree.SubElement(root, XHTML + "body")
    main = etree.SubElement(body, XHTML + "main", {"id": "contenido"})
    for child in body_children:
        main.append(child)
    if detect_languages or tag_words:
        tag_tree(
            root,
            lang or "es",
            options=_tag_options(
                language_candidates,
                tag_words,
                word_options,
                tag_phrases=detect_languages,
            ),
        )
    mirror_xml_lang(root)
    return _serialize_xhtml(root)


def build_cover_xhtml(book: BookInfo) -> str:
    if book.cover is None:
        raise ValueError("No hay imagen de portada")
    figure = etree.Element(XHTML + "figure", {"class": "cover"})
    figure.set(EPUB + "type", "cover")
    img = etree.SubElement(figure, XHTML + "img")
    img.set("src", _image_href(book, book.cover))
    img.set("alt", "Portada de %s" % (book.title or book.source_dir.name))
    img.set("role", "doc-cover")
    return _xhtml_document(
        "Portada", [figure], css_href="css/styles.css", lang=book.language,
        detect_languages=book.detect_languages,
        language_candidates=book.language_candidates,
        tag_words=book.tag_words,
        word_options=book.word_options,
    )


def build_titlepage_xhtml(book: BookInfo) -> str:
    section = etree.Element(
        XHTML + "section",
        {"class": "title-page", "aria-labelledby": "titulo-libro"},
    )
    h1 = etree.SubElement(
        section, XHTML + "h1", {"class": "titulo-libro", "id": "titulo-libro"}
    )
    h1.text = book.title or book.source_dir.name
    if book.subtitle:
        p = etree.SubElement(section, XHTML + "p", {"class": "subtitulo"})
        p.text = book.subtitle
    for author in book.creators:
        p = etree.SubElement(section, XHTML + "p", {"class": "autor"})
        p.text = author
    if book.role:
        p = etree.SubElement(section, XHTML + "p", {"class": "rol"})
        p.text = book.role
    if book.publisher:
        p = etree.SubElement(section, XHTML + "p", {"class": "editorial"})
        p.text = book.publisher
    if book.date:
        p = etree.SubElement(section, XHTML + "p", {"class": "fecha"})
        p.text = book.date
    return _xhtml_document(
        "Portadilla", [section], css_href="css/styles.css", lang=book.language,
        detect_languages=book.detect_languages,
        language_candidates=book.language_candidates,
        tag_words=book.tag_words,
        word_options=book.word_options,
    )


# --------------------------------------------------------------------------- #
# TOC / navegación
# --------------------------------------------------------------------------- #


@dataclass
class TocItem:
    text: str
    href: str | None = None
    children: list["TocItem"] = field(default_factory=list)


def _parse_toc_ol(ol) -> list[TocItem]:
    items: list[TocItem] = []
    for li in ol.xpath("./li"):
        anchors = li.xpath("./a[1]")
        href = None
        if anchors:
            text = re.sub(r"\s+", " ", anchors[0].text_content()).strip()
            href = anchors[0].get("href")
        else:
            text = re.sub(r"\s+", " ", li.text_content()).strip()
        sub = li.xpath("./ol[1]")
        children = _parse_toc_ol(sub[0]) if sub else []
        items.append(TocItem(text=text, href=href, children=children))
    return items


def _toc_items_from_documents(book: BookInfo) -> list[TocItem]:
    items: list[TocItem] = []
    for doc in book.documents:
        if doc.kind not in ("body",):
            continue
        children: list[TocItem] = []
        if doc.source is not None and doc.source.is_file():
            try:
                parsed = lxml_html.fromstring(_read_text(doc.source))
                for h in parsed.xpath("//h2[@id]"):
                    text = re.sub(r"\s+", " ", h.text_content()).strip()
                    if text:
                        children.append(TocItem(text=text, href="%s#%s" % (doc.href, h.get("id"))))
            except Exception:
                pass
        items.append(TocItem(text=doc.title, href=doc.href, children=children))
    return items


def _page_list_items(book: BookInfo) -> list[TocItem]:
    """Marcas de página del HTML de origen, en orden de documentos."""
    items: list[TocItem] = []
    seen: set[tuple[str, str]] = set()
    for doc in book.documents:
        if doc.source is None or not doc.source.is_file():
            continue
        try:
            parsed = lxml_html.fromstring(_read_text(doc.source))
        except Exception:  # noqa: BLE001
            continue
        for marker in parsed.xpath("//span"):
            if _epub_type_of(marker) != "pagebreak":
                continue
            marker_id = (marker.get("id") or "").strip()
            if not marker_id:
                continue
            key = (doc.href, marker_id)
            if key in seen:
                continue
            seen.add(key)
            label = (marker.get("title") or marker.text or marker_id).strip()
            items.append(TocItem(text=label, href="%s#%s" % (doc.href, marker_id)))
    return items


def _render_toc_items(items: list[TocItem], *, css_class: str = "toc-capitulos") -> etree._Element:
    ol = etree.Element(XHTML + "ol", {"class": css_class})
    for item in items:
        li = etree.SubElement(ol, XHTML + "li")
        if item.href:
            a = etree.SubElement(li, XHTML + "a", href=_rewrite_href(item.href))
            a.text = item.text
        else:
            span = etree.SubElement(li, XHTML + "span")
            span.text = item.text
        if item.children:
            li.append(_render_toc_items(item.children, css_class="toc-secciones"))
    return ol


def build_toc_xhtml(book: BookInfo) -> str:
    items: list[TocItem] = []
    if book.source_toc is not None and book.source_toc.is_file():
        try:
            doc = lxml_html.fromstring(_read_text(book.source_toc))
            ols = doc.xpath("//nav//ol") or doc.xpath("//ol")
            if ols:
                items = _parse_toc_ol(ols[0])
        except Exception:
            items = []
    if not items:
        items = _toc_items_from_documents(book)

    nav = etree.Element(
        XHTML + "nav",
        {"id": "toc", "role": "doc-toc", "aria-labelledby": "toc-title"},
    )
    nav.set(EPUB + "type", "toc")
    h1 = etree.SubElement(nav, XHTML + "h1", {"id": "toc-title"})
    h1.text = "Índice"
    nav.append(_render_toc_items(items))

    page_items = _page_list_items(book)
    page_list = None
    if page_items:
        page_list = etree.Element(
            XHTML + "nav",
            {"id": "page-list", "hidden": "hidden", "role": "doc-pagelist"},
        )
        page_list.set(EPUB + "type", "page-list")
        pol = etree.SubElement(page_list, XHTML + "ol")
        for item in page_items:
            li = etree.SubElement(pol, XHTML + "li")
            a = etree.SubElement(li, XHTML + "a", href=_rewrite_href(item.href or ""))
            a.set("aria-label", "Página %s" % item.text)
            a.text = item.text

    landmarks = etree.Element(XHTML + "nav", {"hidden": "hidden"})
    landmarks.set(EPUB + "type", "landmarks")
    lol = etree.SubElement(landmarks, XHTML + "ol")
    if book.cover is not None:
        li = etree.SubElement(lol, XHTML + "li")
        a = etree.SubElement(li, XHTML + "a", href="cover.xhtml")
        a.set(EPUB + "type", "cover")
        a.text = "Portada"
    li = etree.SubElement(lol, XHTML + "li")
    a = etree.SubElement(li, XHTML + "a", href="toc.xhtml")
    a.set(EPUB + "type", "toc")
    a.text = "Índice"
    first_body = next((d for d in book.documents if d.kind == "body"), None)
    if first_body is not None:
        li = etree.SubElement(lol, XHTML + "li")
        a = etree.SubElement(li, XHTML + "a", href=first_body.href)
        a.set(EPUB + "type", "bodymatter")
        a.text = "Inicio"

    children = [nav]
    if page_list is not None:
        children.append(page_list)
    children.append(landmarks)
    return _xhtml_document(
        "Índice", children, css_href="css/styles.css", lang=book.language,
        detect_languages=book.detect_languages,
        language_candidates=book.language_candidates,
        tag_words=book.tag_words,
        word_options=book.word_options,
    )


# --------------------------------------------------------------------------- #
# OPF / container
# --------------------------------------------------------------------------- #


def _marc_role(role: str) -> str:
    role = (role or "").lower()
    if "coord" in role or "edit" in role or "compil" in role:
        return "edt"
    if "autor" in role or "author" in role:
        return "aut"
    return ""


def _doc_item_id(doc: DocInfo, index: int) -> str:
    return {
        "cover": "cover",
        "title": "titlepage",
        "title2": "titlepage2",
        "legales": "legales",
        "disclaimer": "disclaimer",
    }.get(doc.kind, "doc%d" % (index + 1))


def _image_item_id(book: BookInfo, image: Path, index: int) -> str:
    if book.cover is not None and image == book.cover:
        return "cover-image"
    stem = _safe_id(image.stem, "image")
    return "img-%d-%s" % (index + 1, stem)


def _content_properties(html_text: str) -> set[str]:
    """Propiedades del manifiesto inferidas del XHTML generado."""
    props: set[str] = set()
    try:
        root = etree.fromstring(html_text.encode("utf-8"))
    except Exception:  # noqa: BLE001
        try:
            root = lxml_html.fromstring(html_text)
        except Exception:  # noqa: BLE001
            return props
    for el in root.iter():
        if not isinstance(el.tag, str):
            continue
        name = etree.QName(el).localname.lower()
        if name == "svg":
            props.add("svg")
        elif name == "math":
            props.add("mathml")
        elif name in ("script", "form"):
            props.add("scripted")
        if name in ("img", "audio", "video", "source", "track", "object", "embed", "iframe", "link", "script"):
            for attr in ("src", "href", "data", "poster"):
                value = (el.get(attr) or "").strip()
                if value and _REMOTE_URL_RE.match(value):
                    props.add("remote-resources")
            srcset = (el.get("srcset") or "").strip()
            if srcset and _REMOTE_URL_RE.search(srcset):
                props.add("remote-resources")
    return props


def _css_has_remote(css_text: str) -> bool:
    return bool(_CSS_REMOTE_RE.search(css_text or ""))


def build_opf(book: BookInfo) -> str:
    root = etree.Element(
        OPF + "package",
        nsmap={None: OPF_NS, "dc": DC_NS},
        version="3.0",
        **{"unique-identifier": "bookid"},
    )
    root.set(XML + "lang", book.language or "es")

    metadata = etree.SubElement(root, OPF + "metadata")
    identifier = etree.SubElement(metadata, DC + "identifier", id="bookid")
    identifier.text = book.identifier or _new_identifier(book.source_dir, book.title)

    # EPUB 3.3 recomienda un único dc:title para evitar que los lectores
    # combinen o ignoren los segmentos de forma inconsistente.
    full_title = book.title or book.source_dir.name
    if book.subtitle:
        full_title = "%s: %s" % (full_title, book.subtitle)
    title_el = etree.SubElement(metadata, DC + "title", id="title-main")
    title_el.text = full_title
    meta = etree.SubElement(metadata, OPF + "meta", refines="#title-main", property="title-type")
    meta.text = "main"

    role = _marc_role(book.role)
    for i, creator in enumerate(book.creators, start=1):
        el = etree.SubElement(metadata, DC + "creator", id="creator%d" % i)
        el.text = creator
        if role:
            meta = etree.SubElement(
                metadata,
                OPF + "meta",
                refines="#creator%d" % i,
                property="role",
                scheme="marc:relators",
            )
            meta.text = role

    if book.publisher:
        el = etree.SubElement(metadata, DC + "publisher")
        el.text = book.publisher
    if book.date:
        el = etree.SubElement(metadata, DC + "date")
        el.text = book.date
    el = etree.SubElement(metadata, DC + "language")
    el.text = book.language or "es"
    if book.rights:
        el = etree.SubElement(metadata, DC + "rights")
        el.text = book.rights
    if book.description:
        el = etree.SubElement(metadata, DC + "description")
        el.text = book.description
    doi = re.sub(
        r"^\s*(?:https?://(?:dx\.)?doi\.org/|doi:\s*)",
        "",
        book.doi or "",
        flags=re.IGNORECASE,
    ).strip()
    if doi:
        el = etree.SubElement(metadata, DC + "source")
        el.text = "https://doi.org/" + doi
        doi_el = etree.SubElement(metadata, DC + "identifier", id="doi-id")
        doi_el.text = "https://doi.org/" + doi
        meta = etree.SubElement(
            metadata,
            OPF + "meta",
            refines="#doi-id",
            property="identifier-type",
            scheme="onix:codelist5",
        )
        meta.text = "06"
    isbn_clean = re.sub(r"[^0-9Xx]", "", book.isbn or "")
    if isbn_clean:
        el = etree.SubElement(metadata, DC + "identifier", id="isbn-id")
        el.text = "urn:isbn:" + isbn_clean
        meta = etree.SubElement(
            metadata,
            OPF + "meta",
            refines="#isbn-id",
            property="identifier-type",
            scheme="onix:codelist5",
        )
        meta.text = "15"
    if book.collection:
        el = etree.SubElement(metadata, OPF + "meta", property="belongs-to-collection", id="collection")
        el.text = book.collection
        meta = etree.SubElement(metadata, OPF + "meta", refines="#collection", property="collection-type")
        meta.text = "series"

    meta = etree.SubElement(metadata, OPF + "meta", property="dcterms:modified")
    meta.text = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    if _page_list_items(book):
        meta = etree.SubElement(metadata, OPF + "meta", property="pageBreakSource")
        meta.text = "none"

    # Metadatos de descubrimiento de EPUB Accessibility 1.1.
    # No se declara dcterms:conformsTo hasta completar la auditoría manual.
    access_modes = ["textual"]
    if book.images or book.cover is not None:
        access_modes.append("visual")
    for mode in access_modes:
        meta = etree.SubElement(metadata, OPF + "meta", property="schema:accessMode")
        meta.text = mode
    if len(access_modes) > 1:
        meta = etree.SubElement(
            metadata, OPF + "meta", property="schema:accessModeSufficient"
        )
        meta.text = "textual,visual"

    features = ["readingOrder", "structuralNavigation", "tableOfContents"]
    if book.images or book.cover is not None:
        features.append("alternativeText")
    for feature in features:
        meta = etree.SubElement(metadata, OPF + "meta", property="schema:accessibilityFeature")
        meta.text = feature

    meta = etree.SubElement(metadata, OPF + "meta", property="schema:accessibilityHazard")
    meta.text = "none"
    meta = etree.SubElement(metadata, OPF + "meta", property="schema:accessibilitySummary")
    meta.text = (
        "Publicación con texto estructurado, orden de lectura, índice navegable, "
        "tablas con encabezados y texto alternativo en las imágenes. "
        "Las figuras complejas pueden requerir una descripción ampliada."
    )
    if book.accessibility_conforms:
        meta = etree.SubElement(metadata, OPF + "meta", property="dcterms:conformsTo")
        meta.text = "EPUB Accessibility 1.1 - WCAG 2.2 Level AA"

    if book.cover is not None:
        etree.SubElement(metadata, OPF + "meta", name="cover", content="cover-image")

    manifest = etree.SubElement(root, OPF + "manifest")
    spine = etree.SubElement(root, OPF + "spine")

    # Portada.
    if book.cover is not None:
        etree.SubElement(
            manifest,
            OPF + "item",
            id="cover",
            href="cover.xhtml",
            **{"media-type": "application/xhtml+xml"},
        )
    # Índice (siempre es el nav).
    etree.SubElement(
        manifest,
        OPF + "item",
        id="toc",
        href="toc.xhtml",
        **{"media-type": "application/xhtml+xml", "properties": "nav"},
    )

    for i, doc in enumerate(book.documents):
        if doc.kind == "cover":
            continue
        item_id = _doc_item_id(doc, i)
        attrs = {
            "id": item_id,
            "href": doc.href,
            "media-type": "application/xhtml+xml",
        }
        if doc.properties:
            attrs["properties"] = " ".join(sorted(doc.properties))
        etree.SubElement(manifest, OPF + "item", **attrs)

    css_attrs = {
        "id": "css",
        "href": "css/styles.css",
        "media-type": "text/css",
    }
    if book.css is not None and book.css.is_file() and _css_has_remote(_read_text(book.css)):
        css_attrs["properties"] = "remote-resources"
    etree.SubElement(manifest, OPF + "item", **css_attrs)

    image_ids: dict[Path, str] = {}
    for i, image in enumerate(book.images):
        item_id = _image_item_id(book, image, i)
        image_ids[image] = item_id
        attrs = {
            "id": item_id,
            "href": _image_href(book, image),
            "media-type": _media_type(image),
        }
        if book.cover is not None and image == book.cover:
            attrs["properties"] = "cover-image"
        etree.SubElement(manifest, OPF + "item", **attrs)

    # Spine: portada, materia frontal, índice, cuerpo.
    if book.cover is not None:
        etree.SubElement(spine, OPF + "itemref", idref="cover")
    toc_inserted = False
    for i, doc in enumerate(book.documents):
        if doc.kind == "cover":
            continue
        if doc.kind == "body" and book.include_toc_in_spine and not toc_inserted:
            etree.SubElement(spine, OPF + "itemref", idref="toc")
            toc_inserted = True
        etree.SubElement(spine, OPF + "itemref", idref=_doc_item_id(doc, i))
    if book.include_toc_in_spine and not toc_inserted:
        etree.SubElement(spine, OPF + "itemref", idref="toc")

    guide = etree.SubElement(root, OPF + "guide")
    if book.cover is not None:
        etree.SubElement(guide, OPF + "reference", type="cover", href="cover.xhtml", title="Portada")
    etree.SubElement(guide, OPF + "reference", type="toc", href="toc.xhtml", title="Índice")
    first_body = next((d for d in book.documents if d.kind == "body"), None)
    if first_body is not None:
        etree.SubElement(guide, OPF + "reference", type="text", href=first_body.href, title="Inicio")

    return '<?xml version="1.0" encoding="UTF-8"?>\n' + etree.tostring(root, encoding="unicode", method="xml") + "\n"


def build_container_xml() -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<container version="1.0" xmlns="%s">\n'
        "  <rootfiles>\n"
        '    <rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml" />\n'
        "  </rootfiles>\n"
        "</container>\n" % CONTAINER_NS
    )


def _media_type(path: Path) -> str:
    ext = path.suffix.lower()
    return {
        ".xhtml": "application/xhtml+xml",
        ".html": "application/xhtml+xml",
        ".css": "text/css",
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".gif": "image/gif",
        ".svg": "image/svg+xml",
        ".webp": "image/webp",
    }.get(ext, "application/octet-stream")


# --------------------------------------------------------------------------- #
# Construcción de la carpeta EPUB
# --------------------------------------------------------------------------- #


EPUB_EXTRA_CSS = """

/* Añadidos por makerhtmlcaps para EPUB */
.cover {
  margin: 0;
  padding: 0;
  text-align: center;
  page-break-after: always;
}
.cover img {
  display: block;
  margin: 0 auto;
  max-width: 100%;
  max-height: 100%;
}
.title-page {
  text-align: center;
}
.title-page .titulo-libro {
  margin-top: 3em;
}
.title-page p {
  text-indent: 0;
  margin: 0.4em 0;
}
.title-page .subtitulo {
  font-style: italic;
}
img {
  max-width: 100%;
  height: auto;
}
"""


def refresh_metadata_warnings(book: BookInfo) -> None:
    """Recalcula avisos de metadatos tras editar el formulario."""
    book.warnings = [w for w in book.warnings if w.file not in ("metadata", "cover")]
    if book.cover is None:
        book.warnings.append(Issue("warning", "No hay portada; se usará la portadilla como portada.", "cover"))
    if not book.creators:
        book.warnings.append(Issue("warning", "No se indicaron autores.", "metadata"))
    if not book.doi:
        book.warnings.append(Issue("info", "No se indicó DOI.", "metadata"))
    if not book.isbn:
        book.warnings.append(Issue("info", "No se indicó ISBN.", "metadata"))
    if not (book.title or "").strip():
        book.warnings.append(Issue("warning", "El título está vacío; se usará el nombre de la carpeta.", "metadata"))
    if book.language and not _BCP47_RE.match(book.language):
        book.warnings.append(
            Issue(
                "warning",
                "El idioma '%s' no parece una etiqueta BCP 47 válida." % book.language,
                "metadata",
            )
        )


def _render_document(
    book: BookInfo,
    doc: DocInfo,
    lexicon=None,
) -> tuple[str, list[Issue]]:
    if doc.source is not None:
        text = _read_text(doc.source)
        return convert_html_to_xhtml(
            text,
            css_href="css/styles.css",
            lang=book.language,
            image_dir_name=book.image_dir.name if book.image_dir is not None else "image",
            image_src_map=book.image_src_map,
            tag_languages=book.detect_languages,
            language_candidates=book.language_candidates,
            tag_words=book.tag_words,
            word_options=book.word_options,
            lexicon=lexicon,
        )
    if doc.kind == "cover":
        return build_cover_xhtml(book), []
    if doc.kind == "title":
        return build_titlepage_xhtml(book), []
    if doc.html:
        return doc.html, []
    return "", [Issue("error", "Documento sin origen ni HTML generado.", doc.href)]


def build_epub_folder(book: BookInfo, out_dir: Path | str, *, overwrite: bool = True) -> tuple[Path, list[Issue]]:
    """Escribe la carpeta EPUB expandida y devuelve (ruta, incidencias)."""
    out_dir = Path(out_dir).expanduser().resolve()
    if out_dir == book.source_dir:
        raise ValueError("La salida no puede ser la misma carpeta de origen")
    if out_dir.exists():
        if not overwrite:
            raise FileExistsError("Ya existe la carpeta de salida: %s" % out_dir)
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    if book.cover is not None and book.cover not in book.images:
        book.images.append(book.cover)
    if book.cover is None:
        book.documents = [d for d in book.documents if d.kind != "cover"]
    elif not any(d.kind == "cover" for d in book.documents):
        book.documents.insert(0, DocInfo(href="cover.xhtml", kind="cover", title="Portada", order=0))

    _assign_image_hrefs(book)
    refresh_metadata_warnings(book)
    issues: list[Issue] = list(book.warnings)
    oebps = out_dir / "OEBPS"
    (out_dir / "META-INF").mkdir(parents=True, exist_ok=True)
    (oebps / "css").mkdir(parents=True, exist_ok=True)
    (oebps / "image").mkdir(parents=True, exist_ok=True)

    (out_dir / "mimetype").write_text(MIMETYPE, encoding="utf-8", newline="")
    (out_dir / "META-INF" / "container.xml").write_text(build_container_xml(), encoding="utf-8")

    # Un solo Lexicon por libro: los diccionarios ya están cacheados, pero así
    # también se reutiliza la caché de palabras entre capítulos.
    lexicon = None
    if book.tag_words:
        from dictionary_manager import Lexicon

        lexicon = Lexicon(book.language, book.language_candidates)

    # Documentos.
    for doc in book.documents:
        try:
            html, doc_issues = _render_document(book, doc, lexicon=lexicon)
        except Exception as exc:  # noqa: BLE001
            issues.append(Issue("error", "No se pudo convertir %s: %s" % (doc.href, exc), doc.href))
            continue
        issues.extend(Issue(i.level, i.message, i.file or doc.href) for i in doc_issues)
        doc.properties = _content_properties(html)
        if "remote-resources" in doc.properties:
            issues.append(
                Issue(
                    "warning",
                    "El documento referencia recursos remotos; deben ser accesibles con conexión.",
                    doc.href,
                )
            )
        (oebps / doc.href).write_text(html, encoding="utf-8", newline="")

    # Índice.
    (oebps / "toc.xhtml").write_text(build_toc_xhtml(book), encoding="utf-8", newline="")

    # CSS.
    css_text = ""
    if book.css is not None and book.css.is_file():
        css_text = _read_text(book.css)
    css_text += EPUB_EXTRA_CSS
    if _css_has_remote(css_text):
        issues.append(
            Issue(
                "warning",
                "El CSS referencia recursos remotos; deben ser accesibles con conexión.",
                "css/styles.css",
            )
        )
    (oebps / "css" / "styles.css").write_text(css_text, encoding="utf-8", newline="")

    # Imágenes.
    for image in book.images:
        target = oebps / _image_href(book, image)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(image, target)

    # OPF.
    (oebps / "content.opf").write_text(build_opf(book), encoding="utf-8", newline="")

    return out_dir, issues


# --------------------------------------------------------------------------- #
# Empaquetado
# --------------------------------------------------------------------------- #


def build_epub_bytes(folder: Path | str) -> bytes:
    """Genera el .epub con mimetype como primera entrada y sin comprimir."""
    folder = Path(folder)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as zf:
        info = zipfile.ZipInfo("mimetype")
        info.compress_type = zipfile.ZIP_STORED
        info.extra = b""
        info.create_system = 0
        info.external_attr = 0
        zf.writestr(info, MIMETYPE)
        if zf.infolist()[0].filename != "mimetype":
            raise RuntimeError("mimetype debe ser la primera entrada del EPUB")
        for path in sorted(folder.rglob("*")):
            if not path.is_file():
                continue
            rel = path.relative_to(folder).as_posix()
            if rel == "mimetype":
                continue
            compression = zipfile.ZIP_STORED if path.suffix.lower() in {
                ".jpg", ".jpeg", ".png", ".gif", ".webp"
            } else zipfile.ZIP_DEFLATED
            zf.write(path, rel, compress_type=compression)
    return buffer.getvalue()


def build_folder_zip_bytes(folder: Path | str) -> bytes:
    """ZIP normal de la carpeta expandida (para inspección/descarga)."""
    folder = Path(folder)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        for path in sorted(folder.rglob("*")):
            if path.is_file():
                zf.write(path, path.relative_to(folder).as_posix())
    return buffer.getvalue()


def build_epub_file(folder: Path | str, epub_path: Path | str) -> Path:
    epub_path = Path(epub_path)
    epub_path.write_bytes(build_epub_bytes(folder))
    return epub_path


def build_book(
    book: BookInfo,
    out_dir: Path | str,
    epub_path: Path | str | None = None,
    *,
    overwrite: bool = True,
) -> tuple[Path, Path | None, list[Issue]]:
    """Construye carpeta y .epub a partir de un BookInfo ya editado."""
    folder, issues = build_epub_folder(book, out_dir, overwrite=overwrite)
    epub = None
    if epub_path is not None:
        epub = build_epub_file(folder, epub_path)
    return folder, epub, issues
