"""Adaptador para ``List of information technology initialisms`` (Wikipedia).

Se obtiene el wikitexto por la API de MediaWiki (una sola petición pequeña,
sin raspar el HTML) y se fija el ``revid`` en el lock. Licencia CC BY-SA 4.0:
la atribución y el enlace a la revisión viajan en el lock y en el JSON
generado.

La tabla tiene cuatro columnas: Abbreviation, Meaning, Primary Applicability
y Normative Reference. El adaptador separa la expansión limpia de las notas
entre paréntesis, marca unidades/obsolescencias/no-siglas y deja los casos
dudosos en ``review_reason`` para que la fusión los envíe a revisión.
"""

from __future__ import annotations

import json
import re
import urllib.parse
from pathlib import Path

from .common import (
    SourceChangedError,
    SourceError,
    SourceFormatError,
    add_candidate,
    clean_text,
    finalize_candidates,
    fold_text,
    http_get,
    is_valid_key,
    normalize_expansion,
    read_json,
    sha256_text,
    strip_html,
    utc_now,
    write_json_if_changed,
    write_text_atomic,
)

SOURCE = "wikipedia-it"
PAGE_TITLE = "List of information technology initialisms"
PAGE_SLUG = "List_of_information_technology_initialisms"
LICENSE = "CC BY-SA 4.0"
LICENSE_URL = "https://creativecommons.org/licenses/by-sa/4.0/"
CACHE_DIR = Path("sources") / "raw" / SOURCE
LOCK_REL = Path("sources") / "wikipedia-it.lock.json"
MIN_ROWS = 100  # la revisión 1385907925 tiene 163 filas

# Significados genéricos o contextuales que no deben marcarse sin revisión.
GENERIC_KEYS = {"CAT", "MC"}
REVIEW_REASONS = {
    "SYN": "abreviatura contextual (TCP); revisar antes de marcar",
    "EOF": "significado dudoso: End of Frame frente a End of File",
    "IEEE": "erratas en el texto fuente; usar la expansión de global.json",
    "OUI": "erratas en el texto fuente ('Organization Unique Identifier')",
    "DAM": "múltiples acepciones en la misma página",
}


def api_url() -> str:
    return "https://en.wikipedia.org/w/api.php?" + urllib.parse.urlencode(
        {
            "action": "parse",
            "page": PAGE_TITLE,
            "prop": "wikitext|revid",
            "format": "json",
            "formatversion": "2",
        }
    )


def revid_url() -> str:
    return "https://en.wikipedia.org/w/api.php?" + urllib.parse.urlencode(
        {
            "action": "parse",
            "page": PAGE_TITLE,
            "prop": "revid",
            "format": "json",
            "formatversion": "2",
        }
    )


def fetch_current_revid(timeout: int = 60) -> int:
    """Consulta ligera para saber si la página cambió de revisión."""
    raw = http_get(revid_url(), timeout=timeout)
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise SourceFormatError(
            "La API de Wikipedia no devolvió JSON válido al consultar revid: %s" % exc
        ) from exc
    parse = payload.get("parse") if isinstance(payload, dict) else None
    if not isinstance(parse, dict):
        raise SourceFormatError(
            "Respuesta inesperada de la API de Wikipedia al consultar revid: %s"
            % str(payload)[:200]
        )
    title = str(parse.get("title") or "")
    if title and title.replace("_", " ").casefold() != PAGE_TITLE.casefold():
        raise SourceFormatError(
            "La API devolvió otro título al consultar revid: %r." % title
        )
    revid = int(parse.get("revid") or 0)
    if revid <= 0:
        raise SourceFormatError("La API de Wikipedia no devolvió revid.")
    return revid


# --------------------------------------------------------------------------- #
# Lock
# --------------------------------------------------------------------------- #


def build_lock(wikitext: str, revid: int, pageid: int, fetched_at: str) -> dict:
    return {
        "schema": 1,
        "source": SOURCE,
        "page": PAGE_TITLE,
        "pageid": int(pageid),
        "revid": int(revid),
        "oldid_url": "https://en.wikipedia.org/w/index.php?oldid=%d" % int(revid),
        "permalink": "https://en.wikipedia.org/wiki/%s?oldid=%d" % (PAGE_SLUG, int(revid)),
        "fetched_at": fetched_at,
        "wikitext_size": len(wikitext.encode("utf-8")),
        "wikitext_sha256": sha256_text(wikitext),
        "license": LICENSE,
        "license_url": LICENSE_URL,
        "attribution": (
            'Wikipedia contributors, "%s", Wikipedia, The Free Encyclopedia, '
            "oldid %d, CC BY-SA 4.0" % (PAGE_TITLE, int(revid))
        ),
    }


def check_lock(lock: dict, revid: int, wikitext: str) -> str | None:
    if int(lock.get("revid") or 0) != int(revid):
        return "Wikipedia cambió de revisión (%s != %s)." % (lock.get("revid"), revid)
    expected = clean_text(lock.get("wikitext_sha256") or "")
    if expected and expected != sha256_text(wikitext):
        return "El wikitexto de Wikipedia cambió sin cambiar de revid (hash distinto)."
    return None


# --------------------------------------------------------------------------- #
# Parseo del wikitexto
# --------------------------------------------------------------------------- #


def clean_wikitext(value: str) -> str:
    text = value or ""
    text = re.sub(r"<!--.*?-->", " ", text, flags=re.S)
    text = re.sub(r"<ref[^>]*/>", " ", text, flags=re.I)
    text = re.sub(r"<ref\b[^>]*>.*?</ref>", " ", text, flags=re.S | re.I)
    previous = None
    while previous != text:
        previous = text
        text = re.sub(r"\{\{[^{}]*\}\}", " ", text)
    text = re.sub(r"\[\[([^\]|]+)\|([^\]]+)\]\]", r"\2", text)
    text = re.sub(r"\[\[([^\]]+)\]\]", r"\1", text)
    text = re.sub(r"\[(https?://[^\s\]]+)\s+([^\]]+)\]", r"\2", text)
    text = re.sub(r"\[(https?://[^\s\]]+)\]", " ", text)
    text = re.sub(r"'''''|'''|''", "", text)
    return strip_html(text)


def _split_top_level(text: str, separator: str) -> list[str]:
    parts: list[str] = []
    buffer: list[str] = []
    i = 0
    link_depth = 0
    template_depth = 0
    size = len(text)
    while i < size:
        if text.startswith("[[", i):
            link_depth += 1
            buffer.append("[[")
            i += 2
            continue
        if text.startswith("]]", i) and link_depth:
            link_depth -= 1
            buffer.append("]]")
            i += 2
            continue
        if text.startswith("{{", i):
            template_depth += 1
            buffer.append("{{")
            i += 2
            continue
        if text.startswith("}}", i) and template_depth:
            template_depth -= 1
            buffer.append("}}")
            i += 2
            continue
        if (
            link_depth == 0
            and template_depth == 0
            and text.startswith(separator, i)
        ):
            parts.append("".join(buffer))
            buffer = []
            i += len(separator)
            continue
        buffer.append(text[i])
        i += 1
    parts.append("".join(buffer))
    return parts


def _strip_cell_attributes(cell: str) -> str:
    parts = _split_top_level(cell, "|")
    if len(parts) > 1 and "=" in parts[0]:
        return "|".join(parts[1:]).strip()
    return cell.strip()


def _parse_row_lines(row_lines: list[str]) -> list[str]:
    cells: list[str] = []
    current: str | None = None
    for line in row_lines:
        stripped = line.strip()
        if stripped.startswith("|+") and current is None:
            continue
        if stripped.startswith("|") and not stripped.startswith("|}"):
            if current is not None:
                cells.append(current)
            pieces = _split_top_level(stripped[1:], "||")
            cells.extend(pieces[:-1])
            current = pieces[-1]
        elif stripped.startswith("!"):
            if current is not None:
                cells.append(current)
            pieces = _split_top_level(stripped[1:], "!!")
            cells.extend(pieces[:-1])
            current = pieces[-1]
        elif stripped and current is not None:
            current += " " + stripped
    if current is not None:
        cells.append(current)
    return [_strip_cell_attributes(cell) for cell in cells]


def _extract_table(wikitext: str) -> tuple[list[str], list[list[str]]]:
    blocks: list[list[str]] = []
    current: list[str] | None = None
    for line in wikitext.splitlines():
        stripped = line.strip()
        if current is None:
            if stripped.startswith("{|"):
                current = [line]
        else:
            current.append(line)
            if stripped.startswith("|}"):
                blocks.append(current)
                current = None
    for block in blocks:
        header_cells: list[str] | None = None
        rows: list[list[str]] = []
        segments: list[list[str]] = [[]]
        for line in block[1:]:
            stripped = line.strip()
            if stripped.startswith("|}"):
                continue
            if stripped.startswith("|-"):
                segments.append([])
            else:
                segments[-1].append(line)
        for index, segment in enumerate(segments):
            if not any(line.strip() for line in segment):
                continue
            cells = _parse_row_lines(segment)
            if not cells:
                continue
            is_header = any(line.strip().startswith("!") for line in segment)
            if is_header and header_cells is None:
                header_cells = cells
            elif header_cells is not None or index > 0:
                rows.append(cells)
        if header_cells:
            normalized = [clean_wikitext(cell).casefold() for cell in header_cells]
            if any("abbreviation" in cell for cell in normalized) and any(
                "meaning" in cell for cell in normalized
            ):
                return header_cells, rows
    raise SourceFormatError(
        "No se encontró la tabla de siglas con columnas Abbreviation/Meaning."
    )


def _wiki_target(raw_cell: str) -> str:
    match = re.search(
        r"\[\[([^\]|#]+)(?:#[^\]|]*)?(?:\|[^\]]*)?\]\]", raw_cell or ""
    )
    if not match:
        return ""
    target = match.group(1).replace("\\", "").strip().replace(" ", "_")
    if not target:
        return ""
    return "https://en.wikipedia.org/wiki/" + urllib.parse.quote(
        target, safe="/:_(),'-"
    )


def _external_links(raw_cell: str) -> list[dict]:
    links: list[dict] = []
    for url, label in re.findall(
        r"\[(https?://[^\s\]]+)\s+([^\]]+)\]", raw_cell or ""
    ):
        label_clean = clean_wikitext(label)
        if label_clean:
            links.append({"text": label_clean, "url": url})
    return links


def _split_abbr_annotations(raw: str) -> tuple[str, list[str]]:
    annotations: list[str] = []
    key = clean_text(raw)
    while True:
        match = re.search(r"\s*\(([^()]*)\)\s*$", key)
        if not match:
            break
        annotations.insert(0, clean_text(match.group(1)))
        key = key[: match.start()].strip()
    return key, annotations


def _split_meaning(meaning: str) -> tuple[str, str]:
    notes: list[str] = []

    def replace(match: re.Match) -> str:
        inner = clean_text(match.group(1))
        if inner:
            notes.append(inner)
        return " "

    base = clean_text(re.sub(r"\(([^()]*)\)", replace, meaning)).strip(" ;,.-")
    if not base:
        base = clean_text(meaning)
    return base, "; ".join(notes)


def _header_index(headers: list[str], prefix: str) -> int:
    for index, header in enumerate(headers):
        if header.startswith(prefix):
            return index
    return -1


def parse_wikitext(
    wikitext: str, *, min_rows: int = MIN_ROWS, list_url: str = ""
) -> dict:
    """Extrae la tabla de siglas del wikitexto y la normaliza."""
    header_cells, raw_rows = _extract_table(wikitext)
    headers = [clean_wikitext(cell).casefold() for cell in header_cells]
    idx_abbr = _header_index(headers, "abbreviation")
    idx_meaning = _header_index(headers, "meaning")
    idx_app = _header_index(headers, "primary applicability")
    idx_ref = _header_index(headers, "normative reference")
    if min(idx_abbr, idx_meaning, idx_app, idx_ref) < 0:
        raise SourceFormatError(
            "Cabeceras inesperadas en la tabla de Wikipedia: %r" % (headers,)
        )
    if len(raw_rows) < min_rows:
        raise SourceFormatError(
            "La tabla de Wikipedia tiene %d filas, menos del mínimo %d."
            % (len(raw_rows), min_rows)
        )

    entries: dict[str, dict] = {}
    skipped = 0
    used_rows = 0

    for cells in raw_rows:
        def cell(index: int) -> str:
            return cells[index] if 0 <= index < len(cells) else ""

        raw_abbr_cell = cell(idx_abbr)
        abbr_clean = clean_wikitext(raw_abbr_cell)
        if not abbr_clean:
            skipped += 1
            continue
        key, annotations = _split_abbr_annotations(abbr_clean)
        if not is_valid_key(key, allow_mixed=True):
            skipped += 1
            continue

        meaning_raw = clean_wikitext(cell(idx_meaning))
        application = clean_wikitext(cell(idx_app))
        reference_raw = cell(idx_ref)
        reference_text = clean_wikitext(reference_raw)
        reference_links = _external_links(reference_raw)
        expansion, meaning_notes = _split_meaning(meaning_raw)

        combined_obsolete = " ".join(annotations) + " " + meaning_raw
        obsolete = bool(
            re.search(r"\bobs\.?\b|obsolet|deprecat|rarely", combined_obsolete, re.I)
        )
        excluded_reason = ""
        if obsolete:
            excluded_reason = "obsoleta"
        elif re.search(r"per second", meaning_raw, re.I):
            excluded_reason = "unidad"
        elif key.casefold() == "www" or key == "Wi-Fi":
            excluded_reason = "no_sigla"
        elif key in GENERIC_KEYS:
            excluded_reason = "generico"
        review_reason = "" if excluded_reason else REVIEW_REASONS.get(key, "")

        article_url = _wiki_target(raw_abbr_cell) or list_url
        notes_parts = [
            annotation
            for annotation in annotations
            if not re.fullmatch(r"obs\.?", annotation, re.I)
        ]
        if meaning_notes:
            notes_parts.append(meaning_notes)
        notes = "; ".join(notes_parts)

        record = entries.get(key)
        if record is None:
            record = {
                "key": key,
                "abbr_raw": abbr_clean,
                "candidates": {},
                "excluded_reason": excluded_reason,
                "review_reason": review_reason,
                "obsolete": obsolete,
                "type": (
                    "unidad"
                    if excluded_reason == "unidad"
                    else "no_sigla"
                    if excluded_reason == "no_sigla"
                    else "sigla"
                ),
                "language": "en",
                "applicability": application,
                "reference_text": reference_text,
                "references": [],
                "reference_links": [],
                "source_url": article_url,
                "notes": notes,
                "rows": 0,
                "has_definition": bool(reference_text),
            }
            entries[key] = record

        normalized = normalize_expansion(expansion)
        if expansion and normalized and normalized != fold_text(key):
            add_candidate(
                record["candidates"],
                expansion,
                source=SOURCE,
                source_url=article_url,
            )
        if reference_text and reference_text not in record["references"]:
            record["references"].append(reference_text)
        for link in reference_links:
            if link not in record["reference_links"]:
                record["reference_links"].append(link)
        if notes and notes not in record["notes"]:
            record["notes"] = (record["notes"] + "; " + notes).strip("; ")
        record["rows"] += 1
        used_rows += 1

    final_entries: dict[str, dict] = {}
    for key in sorted(entries, key=lambda value: (value.casefold(), value)):
        record = entries[key]
        record["candidates"] = finalize_candidates(record.pop("candidates"))
        final_entries[key] = record

    stats = {
        "rows": len(raw_rows),
        "rows_used": used_rows,
        "skipped": skipped,
        "unique": len(final_entries),
        "obsolete": sum(1 for record in final_entries.values() if record["obsolete"]),
        "excluded": sum(
            1 for record in final_entries.values() if record["excluded_reason"]
        ),
    }
    return {"entries": final_entries, "stats": stats}


# --------------------------------------------------------------------------- #
# Ejecución
# --------------------------------------------------------------------------- #


def run(
    acronyms_dir: Path,
    *,
    offline: bool = False,
    update_lock: bool = False,
    timeout: int = 60,
) -> dict:
    acronyms_dir = Path(acronyms_dir)
    cache_dir = acronyms_dir / CACHE_DIR
    lock_path = acronyms_dir / LOCK_REL
    lock = read_json(lock_path) if lock_path.is_file() else None

    if offline and update_lock:
        raise SourceError("--offline no se combina con --update-lock.")

    if offline:
        wikitext_path = cache_dir / "wikitext.txt"
        if not wikitext_path.is_file():
            raise SourceError(
                "No hay caché de Wikipedia en %s; ejecuta sin --offline una vez."
                % wikitext_path
            )
        wikitext = wikitext_path.read_text(encoding="utf-8")
        meta_path = cache_dir / "meta.json"
        cached_meta = read_json(meta_path) if meta_path.is_file() else {}
        effective_lock = lock
        if effective_lock is not None:
            problem = check_lock(
                effective_lock,
                int(cached_meta.get("revid") or effective_lock.get("revid") or 0),
                wikitext,
            )
            if problem:
                raise SourceChangedError(
                    problem + " Usa --update-lock sin --offline."
                )
        else:
            if not cached_meta:
                raise SourceError(
                    "Falta el lock de Wikipedia y meta.json en caché; "
                    "ejecuta sin --offline."
                )
            effective_lock = build_lock(
                wikitext,
                int(cached_meta.get("revid") or 0),
                int(cached_meta.get("pageid") or 0),
                str(cached_meta.get("fetched_at") or utc_now()),
            )
    else:
        raw = http_get(api_url(), timeout=timeout)
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise SourceFormatError(
                "La API de Wikipedia no devolvió JSON válido: %s" % exc
            ) from exc
        parse = payload.get("parse") if isinstance(payload, dict) else None
        if not isinstance(parse, dict) or "wikitext" not in parse:
            raise SourceFormatError(
                "Respuesta inesperada de la API de Wikipedia: %s"
                % str(payload)[:200]
            )
        title = str(parse.get("title") or "")
        if title.replace("_", " ").casefold() != PAGE_TITLE.casefold():
            raise SourceFormatError(
                "La API devolvió otro título: %r (se esperaba %r)."
                % (title, PAGE_TITLE)
            )
        wikitext = str(parse.get("wikitext") or "")
        if not wikitext:
            raise SourceFormatError("La API de Wikipedia devolvió wikitexto vacío.")
        revid = int(parse.get("revid") or 0)
        pageid = int(parse.get("pageid") or 0)
        if revid <= 0:
            raise SourceFormatError("La API de Wikipedia no devolvió revid.")
        if lock is not None and not update_lock:
            problem = check_lock(lock, revid, wikitext)
            if problem:
                raise SourceChangedError(
                    problem + " Usa --update-lock para aceptar la nueva versión."
                )
        fetched_at = (
            str(lock.get("fetched_at") or utc_now())
            if lock is not None and not update_lock
            else utc_now()
        )
        write_text_atomic(cache_dir / "wikitext.txt", wikitext)
        write_json_if_changed(
            cache_dir / "meta.json",
            {
                "title": PAGE_TITLE,
                "pageid": pageid,
                "revid": revid,
                "wikitext_sha256": sha256_text(wikitext),
                "fetched_at": fetched_at,
            },
        )
        effective_lock = (
            lock
            if lock is not None and not update_lock
            else build_lock(wikitext, revid, pageid, fetched_at)
        )

    list_url = str(effective_lock.get("oldid_url") or effective_lock.get("permalink") or "")
    parsed = parse_wikitext(wikitext, list_url=list_url)
    return {"lock": effective_lock, "parsed": parsed}
