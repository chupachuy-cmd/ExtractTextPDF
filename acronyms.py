"""Marca siglas y acrónimos aprobados con ``<abbr title="...">``.

Solo usa entradas ``approved`` de ``acronyms/global.json`` y de los overrides
de obra (``acronyms/books/<obra>.json``). No inventa expansiones. Por defecto
marca la primera aparición de cada sigla; ``tag_html_files`` puede compartir el
alcance de «primera aparición» entre todos los documentos de un libro. No entra
en enlaces, código, MathML, bibliografía ni atributos.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from html import escape as _html_escape
from pathlib import Path

from lxml import etree, html as lxml_html

from ui_labels import language_key, ui_label

_EPUB_TYPE_ATTR = "{http://www.idpf.org/2007/ops}type"

FORBIDDEN_TAGS = {
    "a", "abbr", "code", "pre", "math", "script", "style", "title",
    "textarea", "option", "nav", "svg", "head",
}
FORBIDDEN_CLASSES = {
    "bibliografia", "bibliografía", "bibliografia-lista", "referencia",
    "referencias", "references", "reference", "bibliography",
}
# Solo se enmascaran los tramos de URL/correo, no el párrafo completo.
SKIP_TEXT = re.compile(
    r"https?://\S+|www\.\S+|\bdoi\.org/\S+|\b[\w.+-]+@[\w.-]+\.\w+",
    re.IGNORECASE,
)
_COMMON_UPPER = {
    "EL", "LA", "DE", "DEL", "LOS", "LAS", "Y", "O", "PARA", "POR", "CON",
    "RESUMEN", "ABSTRACT", "INTRODUCCIÓN", "INTRODUCCION", "CAPÍTULO",
    "CAPITULO", "TABLA", "FIGURA", "CUADRO", "ANEXO", "APÉNDICE", "APENDICE",
    "DOI", "ISBN", "ISSN", "URL", "HTTP", "HTTPS", "PDF", "HTML", "EPUB",
    "XML", "CSS", "JSON", "NO", "SÍ", "SI", "II", "III", "IV", "VI", "VII",
    "VIII", "IX", "XI", "XII", "XIII", "XIV", "XV", "XVI", "XVII", "XVIII",
    "XIX", "XX", "XXI",
}
_CANDIDATE_RE = re.compile(
    r"(?<![A-Za-zÁÉÍÓÚÜÑ0-9])"
    r"([A-ZÁÉÍÓÚÜÑ][A-ZÁÉÍÓÚÜÑ0-9-]{1,11})"
    r"(?![A-Za-zÁÉÍÓÚÜÑ0-9])"
)


def _read_entries_file(path: Path) -> dict:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {}
    entries = data.get("entries", {}) if isinstance(data, dict) else {}
    return entries if isinstance(entries, dict) else {}


def load_entry_records(
    db_path: Path | str,
    book_path: Path | str | None = None,
    status: str = "approved",
    domain_paths: list[Path | str] | None = None,
) -> dict[str, dict]:
    """Carga entradas completas con precedencia ``libro > dominio > global``.

    Devuelve ``{sigla: entrada}``. Solo incluye entradas con el estado pedido y
    con ``expansion`` no vacía.
    """
    base = Path(db_path).resolve().parent
    if domain_paths is None:
        domain_dir = base / "domains"
        domain_paths = sorted(domain_dir.glob("*.json")) if domain_dir.is_dir() else []
    # De menor a mayor precedencia: global < dominios < libro.
    layers: list[Path] = [Path(db_path)]
    layers.extend(Path(p) for p in domain_paths)
    if book_path is not None:
        layers.append(Path(book_path))

    result: dict[str, dict] = {}
    for layer in layers:
        if not layer.is_file():
            continue
        for key, entry in _read_entries_file(layer).items():
            if not isinstance(entry, dict):
                continue
            if entry.get("status") != status or not entry.get("expansion"):
                continue
            merged = dict(entry)
            merged.setdefault("acronym", key)
            result[key] = merged
    return result


def load_entries(
    db_path: Path | str,
    book_path: Path | str | None = None,
    status: str = "approved",
    domain_paths: list[Path | str] | None = None,
) -> dict[str, str]:
    """Devuelve ``{sigla: expansión}`` con la misma precedencia que los registros."""
    records = load_entry_records(
        db_path, book_path, status=status, domain_paths=domain_paths
    )
    return {key: entry["expansion"] for key, entry in records.items()}


def _localname(el) -> str:
    if not isinstance(el.tag, str):
        return ""
    try:
        return etree.QName(el).localname.lower()
    except Exception:  # noqa: BLE001
        return str(el.tag).lower()


def _text(el) -> str:
    if el is None:
        return ""
    return re.sub(r"\s+", " ", "".join(el.itertext())).strip()


def _epub_types(el) -> set[str]:
    value = " ".join(
        part
        for part in (
            (el.get("data-epub-type") or "").strip(),
            (el.get(_EPUB_TYPE_ATTR) or "").strip(),
        )
        if part
    )
    return set(value.split())


def _is_forbidden_context(el) -> str:
    """Devuelve el ancestro prohibido (o cadena vacía) para un nodo."""
    current = el
    while current is not None:
        if not isinstance(current.tag, str):
            current = current.getparent()
            continue
        name = _localname(current)
        if name in FORBIDDEN_TAGS:
            return name
        classes = set((current.get("class") or "").lower().split())
        if classes & FORBIDDEN_CLASSES:
            return "bibliografia"
        if (current.get("role") or "") == "doc-bibliography":
            return "bibliografia"
        if "bibliography" in _epub_types(current):
            return "bibliografia"
        current = current.getparent()
    return ""


def _forbidden(el) -> bool:
    # El propio nodo puede ser un contenedor prohibido (se comprueba al subir).
    current = el
    while current is not None:
        if not isinstance(current.tag, str):
            current = current.getparent()
            continue
        if _localname(current) in FORBIDDEN_TAGS:
            return True
        classes = set((current.get("class") or "").lower().split())
        if classes & FORBIDDEN_CLASSES:
            return True
        if (current.get("role") or "") == "doc-bibliography":
            return True
        if "bibliography" in _epub_types(current):
            return True
        current = current.getparent()
    return False


def _pattern(entries: dict[str, str]) -> re.Pattern:
    keys = sorted(entries, key=len, reverse=True)
    body = "|".join(re.escape(key) for key in keys)
    return re.compile(rf"(?<![A-Za-z0-9])(?P<acr>{body})(?![A-Za-z0-9])")


def _overlaps_skip(text: str, start: int, end: int) -> bool:
    for match in SKIP_TEXT.finditer(text):
        if start < match.end() and end > match.start():
            return True
    return False


def _wrap_text(
    owner,
    attr: str,
    text: str,
    pattern,
    entries,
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
    matches = selected
    if not matches:
        return False

    first_text = text[: matches[0].start()]
    nodes = []
    for index, match in enumerate(matches):
        key = match.group("acr")
        abbr = etree.Element("abbr")
        abbr.set("title", entries[key])
        abbr.set("data-acronym", key)
        abbr.text = key
        after = (
            text[match.end(): matches[index + 1].start()]
            if index + 1 < len(matches)
            else text[match.end():]
        )
        abbr.tail = after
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


def _tag_tree(
    root,
    entries: dict[str, str],
    *,
    first_occurrence: bool = True,
    used: set[str] | None = None,
) -> dict:
    pattern = _pattern(entries)
    if first_occurrence:
        if used is None:
            used = set()
        # Las marcas ya presentes en el documento cuentan como apariciones.
        for existing in root.xpath("//abbr"):
            key = existing.get("data-acronym") or (existing.text or "").strip()
            if key in entries:
                used.add(key)
        local_used: set[str] | None = used
    else:
        local_used = None
    applied: Counter = Counter()
    for el in list(root.iter()):
        if not isinstance(el.tag, str):
            continue
        if not _forbidden(el):
            _wrap_text(el, "text", el.text or "", pattern, entries, local_used, applied)
        for child in list(el):
            if not _forbidden(el):
                _wrap_text(child, "tail", child.tail or "", pattern, entries, local_used, applied)
    return {"applied": dict(applied), "total": sum(applied.values())}


def tag_html(
    html_text: str,
    entries: dict[str, str],
    *,
    first_occurrence: bool = True,
    used: set[str] | None = None,
) -> tuple[str, dict]:
    root = lxml_html.fromstring(html_text)
    report = _tag_tree(
        root, entries, first_occurrence=first_occurrence, used=used
    )
    serialized = etree.tostring(root, encoding="unicode", method="html")
    if not serialized.lstrip().lower().startswith("<!doctype"):
        serialized = "<!DOCTYPE html>\n" + serialized
    return serialized, report


def tag_html_files(
    files: list[Path | str],
    entries: dict[str, str],
    *,
    first_occurrence: bool = True,
    used: set[str] | None = None,
) -> dict:
    """Marca varios HTML en orden, compartiendo el alcance de primera aparición.

    ``used`` puede pasarse para acumular las siglas ya marcadas entre llamadas;
    si no se pasa, se crea un conjunto nuevo. Devuelve un informe con el mismo
    formato que ``tag_folder`` más la lista ``used``.
    """
    used_set = used if used is not None else set()
    applied: Counter = Counter()
    per_file: dict[str, int] = {}
    total = 0
    changed = 0
    processed = 0
    for value in files:
        path = Path(value)
        if not path.is_file():
            continue
        processed += 1
        html_text = path.read_text(encoding="utf-8")
        tagged, report = tag_html(
            html_text,
            entries,
            first_occurrence=first_occurrence,
            used=used_set if first_occurrence else None,
        )
        if report["total"]:
            path.write_text(tagged, encoding="utf-8")
            changed += 1
            total += report["total"]
            applied.update(report["applied"])
            per_file[path.name] = report["total"]
        if not first_occurrence:
            used_set.update(report["applied"].keys())
    return {
        "files": processed,
        "changed": changed,
        "total": total,
        "applied": dict(applied),
        "per_file": per_file,
        "used": sorted(used_set),
    }


def get_used_entries(used_keys, entries: dict[str, str]) -> list[str]:
    return [key for key in sorted(set(used_keys), key=lambda k: k.casefold()) if key in entries]


def _glossary_definition(record: dict) -> tuple[str, list[str]]:
    """Devuelve ``(texto, fuentes)`` de la definición del registro, si existe."""
    raw = record.get("definition")
    if isinstance(raw, dict):
        text = re.sub(r"\s+", " ", str(raw.get("text") or "")).strip()
        raw_sources = raw.get("sources") or []
    elif isinstance(raw, str):
        text = re.sub(r"\s+", " ", raw).strip()
        raw_sources = record.get("definition_sources") or []
    else:
        return "", []
    sources: list[str] = []
    for source in raw_sources:
        if isinstance(source, dict):
            label = str(source.get("text") or "")
        else:
            label = str(source)
        label = re.sub(r"\s+", " ", label).strip()
        if label and label not in sources:
            sources.append(label)
        if len(sources) >= 3:
            break
    return text, sources


def build_glossary_html(
    entries: dict[str, str],
    used_keys,
    *,
    language: str = "es",
    records: dict[str, dict] | None = None,
    css_href: str | None = "styles.css",
) -> str:
    """Genera ``glosario.html`` con las siglas aprobadas usadas en la obra.

    Devuelve cadena vacía si no hay entradas que incluir. Respeta
    ``glossary: false`` en el registro de la entrada.
    """
    keys = []
    for key in get_used_entries(used_keys, entries):
        record = (records or {}).get(key) or {}
        if record.get("glossary") is False:
            continue
        keys.append(key)
    if not keys:
        return ""

    base_lang = language or "es"
    base_key = language_key(base_lang)
    title = ui_label(base_lang, "glossary_title")
    lines = [
        "<!DOCTYPE html>",
        '<html lang="%s">' % _html_escape(base_lang, quote=True),
        "<head>",
        '<meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        "<title>%s</title>" % _html_escape(title),
    ]
    if css_href:
        lines.append(
            '<link rel="stylesheet" href="%s">' % _html_escape(css_href, quote=True)
        )
    lines += [
        "</head>",
        "<body>",
        "<main>",
        '<section class="glosario" data-epub-type="glossary" role="doc-glossary" '
        'aria-labelledby="glosario-titulo">',
        '<h1 id="glosario-titulo">%s</h1>' % _html_escape(title),
        "<dl>",
    ]
    for key in keys:
        expansion = entries[key]
        record = (records or {}).get(key) or {}
        lang_attr = ""
        entry_lang = (record.get("language") or "").strip()
        if entry_lang and language_key(entry_lang) != base_key:
            lang_attr = ' lang="%s"' % _html_escape(entry_lang, quote=True)
        lines.append(
            '<dt><abbr title="%s" data-acronym="%s">%s</abbr></dt>'
            % (
                _html_escape(expansion, quote=True),
                _html_escape(key, quote=True),
                _html_escape(key),
            )
        )
        definition_text, definition_sources = _glossary_definition(record)
        if definition_text:
            detail = [
                '<span class="definicion">%s</span>'
                % _html_escape(definition_text)
            ]
            if definition_sources:
                detail.append(
                    '<span class="fuente">%s: %s</span>'
                    % (
                        _html_escape(ui_label(base_lang, "glossary_source")),
                        _html_escape("; ".join(definition_sources)),
                    )
                )
            lines.append(
                "<dd%s>%s %s</dd>"
                % (lang_attr, _html_escape(expansion), " ".join(detail))
            )
        else:
            lines.append(
                "<dd%s>%s</dd>" % (lang_attr, _html_escape(expansion))
            )
    lines += [
        "</dl>",
        "</section>",
        "</main>",
        "</body>",
        "</html>",
    ]
    return "\n".join(lines) + "\n"


def abbr_validation_issues(root) -> list[tuple[str, str]]:
    """Comprueba los ``<abbr>`` de un árbol HTML o XHTML ya parseado."""
    issues: list[tuple[str, str]] = []
    for abbr in root.iter():
        if not isinstance(abbr.tag, str) or _localname(abbr) != "abbr":
            continue
        # Los anidados se reportan una sola vez, en el abbr exterior.
        parent = abbr.getparent()
        nested_parent = False
        while parent is not None:
            if isinstance(parent.tag, str) and _localname(parent) == "abbr":
                nested_parent = True
                break
            parent = parent.getparent()
        if nested_parent:
            continue

        visible = _text(abbr)
        title = (abbr.get("title") or "").strip()
        if not title:
            issues.append(("error", "abbr sin atributo title no vacío."))
        elif "<" in title or ">" in title:
            issues.append(("error", "abbr con title que contiene HTML."))
        elif visible and title == visible:
            issues.append(("error", "abbr con title igual al texto visible: %s" % visible))
        if not visible:
            issues.append(("warning", "abbr vacío."))
        if abbr.xpath(".//*[local-name()='abbr']"):
            issues.append(("error", "abbr anidado: %s" % (visible or "?")))

        # El propio abbr no es contexto prohibido; se revisan sus ancestros.
        forbidden = _is_forbidden_context(abbr.getparent()) if abbr.getparent() is not None else ""
        if forbidden:
            issues.append(
                (
                    "error",
                    "abbr en contexto prohibido (%s): %s"
                    % (forbidden, visible or "?"),
                )
            )
        data_acronym = (abbr.get("data-acronym") or "").strip()
        if data_acronym and visible and visible != data_acronym:
            issues.append(
                (
                    "warning",
                    "data-acronym (%s) no coincide con el texto del abbr (%s)."
                    % (data_acronym, visible),
                )
            )
    return issues


def find_entries_in_text(text: str, entries: dict[str, str]) -> dict[str, int]:
    """Cuenta apariciones de las entradas aprobadas en un texto plano."""
    if not text or not entries:
        return {}
    counts = Counter(match.group("acr") for match in _pattern(entries).finditer(text))
    return dict(counts)


def find_unapproved_candidates(
    texts: str | list[str],
    known_keys,
    *,
    limit: int = 30,
    min_count: int = 2,
) -> list[dict]:
    """Heurística conservadora de posibles siglas sin aprobar (solo informe).

    No modifica el texto ni publica nada: devuelve tokens en mayúsculas que no
    están en el diccionario y aparecen al menos ``min_count`` veces.
    """
    if isinstance(texts, str):
        texts = [texts]
    known = {str(key) for key in (known_keys or [])}
    counts: Counter = Counter()
    for text in texts:
        for match in _CANDIDATE_RE.finditer(text or ""):
            token = match.group(1).strip("-")
            if len(token) < 2 or token in known or token in _COMMON_UPPER:
                continue
            if sum(ch.isalpha() for ch in token) < 2:
                continue
            counts[token] += 1
    rows = [
        {"acronym": token, "count": count}
        for token, count in counts.items()
        if count >= min_count
    ]
    rows.sort(key=lambda row: (-row["count"], row["acronym"]))
    return rows[:limit]


def tag_folder(
    folder: Path | str,
    db_path: Path | str,
    *,
    first_occurrence: bool = True,
    book_db: Path | str | None = None,
) -> dict:
    folder = Path(folder)
    entries = load_entries(db_path, book_db)
    order_file = folder / "orden.json"
    if order_file.is_file():
        try:
            order = json.loads(order_file.read_text(encoding="utf-8")).get("order", [])
        except Exception:  # noqa: BLE001
            order = []
    else:
        order = []
    files = [folder / name for name in order if (folder / name).is_file()]
    if not files:
        files = sorted(folder.glob("*.html"))
    return tag_html_files(files, entries, first_occurrence=first_occurrence)
