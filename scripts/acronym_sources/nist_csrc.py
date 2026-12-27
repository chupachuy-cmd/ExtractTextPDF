"""Adaptador para el Glossary del NIST CSRC.

Fuente oficial (sin scraping): export JSON diario
``https://csrc.nist.gov/csrc/media/glossary/glossary-export.zip`` verificado
contra ``glossary-export.meta`` (sha256, tamaño del ZIP y del JSON).

El export trae ``parentTerms`` con ``term``, ``link``, ``abbrSyn``,
``definitions`` y ``seeAlso``. Aquí se separan dos índices:

* ``terms``: todos los registros normalizados con sus definiciones y fuentes
  (para consulta y para el futuro glosario EPUB).
* ``entries``: siglas con candidatos de expansión normalizados, listos para
  fusionarse con las demás fuentes en :func:`common.build_merged_index`.
"""

from __future__ import annotations

import io
import json
import re
import zipfile
from pathlib import Path
from typing import Any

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
    sha256_bytes,
    strip_html,
    unique_keep_order,
    utc_now,
    write_bytes_atomic,
    write_text_atomic,
)

SOURCE = "nist-csrc"
EXPORT_URL = "https://csrc.nist.gov/csrc/media/glossary/glossary-export.zip"
META_URL = "https://csrc.nist.gov/csrc/media/glossary/glossary-export.meta"
ZIP_MEMBER = "glossary-export.json"
CACHE_DIR = Path("sources") / "raw" / SOURCE
LOCK_REL = Path("sources") / "nist-csrc.lock.json"


# --------------------------------------------------------------------------- #
# Metadatos, lock y descarga
# --------------------------------------------------------------------------- #


def parse_meta(text: str) -> dict:
    meta: dict[str, str] = {}
    for line in (text or "").splitlines():
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        meta[clean_text(key).lower()] = clean_text(value)
    if not meta.get("sha256"):
        raise SourceFormatError("glossary-export.meta no trae sha256.")
    return meta


def _int_or_none(value: Any) -> int | None:
    text = clean_text(value)
    return int(text) if text.isdigit() else None


def build_lock(meta: dict, raw_json: bytes, fetched_at: str, total_records: int) -> dict:
    json_size = _int_or_none(meta.get("size"))
    return {
        "schema": 1,
        "source": SOURCE,
        "url": EXPORT_URL,
        "meta_url": META_URL,
        "fetched_at": fetched_at,
        "last_modified": clean_text(meta.get("lastmodifieddate") or ""),
        "sha256": clean_text(meta.get("sha256") or "").casefold(),
        "zip_size": _int_or_none(meta.get("zipsize")),
        "json_size": json_size if json_size is not None else len(raw_json),
        "json_sha256": sha256_bytes(raw_json),
        "total_records": total_records,
        "citation_policy": (
            "Citar la publicación fuente (NIST SP/FIPS/CNSSI), no la web del glosario."
        ),
        "attribution": (
            "NIST Computer Security Resource Center (CSRC) Glossary — "
            "https://csrc.nist.gov/glossary"
        ),
    }


def check_lock(lock: dict, meta: dict) -> str | None:
    expected = clean_text(meta.get("sha256") or "").casefold()
    current = clean_text(lock.get("sha256") or "").casefold()
    if expected and current and expected != current:
        return "El export del NIST cambió (sha256 %s != %s)." % (
            current[:12],
            expected[:12],
        )
    for meta_key, lock_key in (("zipsize", "zip_size"), ("size", "json_size")):
        meta_value = _int_or_none(meta.get(meta_key))
        lock_value = lock.get(lock_key)
        if meta_value is not None and lock_value is not None and meta_value != int(lock_value):
            return "El tamaño del export del NIST cambió (%s)." % meta_key
    return None


def zip_member_bytes(zip_bytes: bytes, member_name: str = ZIP_MEMBER) -> bytes:
    try:
        with zipfile.ZipFile(io.BytesIO(zip_bytes)) as archive:
            names = archive.namelist()
            if member_name not in names:
                matches = [name for name in names if Path(name).name == member_name]
                if not matches:
                    raise SourceFormatError(
                        "El ZIP del NIST no contiene %s (archivos: %s)."
                        % (member_name, ", ".join(names[:5]))
                    )
                member_name = matches[0]
            return archive.read(member_name)
    except zipfile.BadZipFile as exc:
        raise SourceFormatError("ZIP del NIST corrupto: %s" % exc) from exc


# --------------------------------------------------------------------------- #
# Parseo del export
# --------------------------------------------------------------------------- #


def _parse_abbr_list(raw: Any) -> list[dict]:
    result: list[dict] = []
    for item in raw or []:
        if isinstance(item, dict):
            text = clean_text(item.get("text") or "")
            link = clean_text(item.get("link") or "")
        else:
            text = clean_text(item)
            link = ""
        if text:
            result.append({"text": text, "link": link})
    return result


def _parse_definitions(raw: Any) -> list[dict]:
    result: list[dict] = []
    for item in raw or []:
        if not isinstance(item, dict):
            continue
        text = strip_html(item.get("text") or "")
        sources: list[dict] = []
        for source in item.get("sources") or []:
            if not isinstance(source, dict):
                continue
            entry = {
                "text": strip_html(source.get("text") or ""),
                "link": clean_text(source.get("link") or ""),
            }
            note = strip_html(source.get("note") or "")
            if note:
                entry["note"] = note
            under = strip_html(source.get("underTerm") or "")
            if under:
                entry["underTerm"] = under
            if entry["text"] or entry["link"]:
                sources.append(entry)
        if text or sources:
            result.append({"text": text, "sources": sources})
    return result


def _parse_see_also(raw: Any) -> list[dict]:
    result: list[dict] = []
    for item in raw or []:
        if isinstance(item, dict):
            text = clean_text(item.get("text") or "")
            link = clean_text(item.get("link") or "")
            if text:
                result.append({"text": text, "link": link})
        else:
            text = clean_text(item)
            if text:
                result.append({"text": text, "link": ""})
    return result


def _ensure_record(acronyms: dict[str, dict], key: str, source_url: str) -> dict:
    record = acronyms.get(key)
    if record is None:
        record = {
            "key": key,
            "candidates": {},
            "references": [],
            "source_url": source_url,
            "has_definition": False,
        }
        acronyms[key] = record
    elif not record.get("source_url") and source_url:
        record["source_url"] = source_url
    return record


def _add_nist_candidate(record: dict, expansion: str, key: str, source_url: str) -> None:
    display = clean_text(expansion)
    if not display:
        return
    # "Transport Layer Security (TLS)" -> "Transport Layer Security"
    display = re.sub(
        r"\s*\(\s*" + re.escape(key) + r"\s*\)\s*$", "", display, flags=re.IGNORECASE
    )
    display = display.strip(" .,;:")
    normalized = normalize_expansion(display)
    if not normalized or normalized == fold_text(key) or len(normalized) < 4:
        return
    add_candidate(
        record["candidates"], display, source=SOURCE, source_url=source_url
    )


def _append_refs(record: dict, refs: list[str]) -> None:
    existing = record["references"]
    for ref in refs:
        if ref and ref not in existing:
            existing.append(ref)


def parse_export(raw_bytes: bytes) -> dict:
    """Interpreta ``glossary-export.json`` (con BOM) y devuelve índices."""
    try:
        payload = json.loads(raw_bytes.decode("utf-8-sig"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise SourceFormatError("El export del NIST no es JSON UTF-8 válido: %s" % exc) from exc
    if not isinstance(payload, dict) or not isinstance(payload.get("parentTerms"), list):
        raise SourceFormatError("El export del NIST no trae la lista 'parentTerms'.")
    parent_terms = payload["parentTerms"]
    total_records = payload.get("totalRecords")
    if not isinstance(total_records, int) or total_records != len(parent_terms):
        raise SourceFormatError(
            "totalRecords (%r) no coincide con parentTerms (%d)."
            % (total_records, len(parent_terms))
        )

    terms_out: list[dict] = []
    acronyms: dict[str, dict] = {}

    for raw_term in parent_terms:
        if not isinstance(raw_term, dict):
            raise SourceFormatError("Entrada de parentTerms que no es objeto.")
        raw_text = raw_term.get("term")
        if not isinstance(raw_text, str) or not raw_text.strip():
            raise SourceFormatError("Entrada de parentTerms sin 'term'.")
        term = strip_html(raw_text)
        link = clean_text(raw_term.get("link") or "")
        abbr_list = _parse_abbr_list(raw_term.get("abbrSyn"))
        definitions = _parse_definitions(raw_term.get("definitions"))
        see_also = _parse_see_also(raw_term.get("seeAlso"))
        refs = unique_keep_order(
            [source["text"] for definition in definitions for source in definition["sources"]]
        )
        has_definitions = bool(definitions)

        terms_out.append(
            {
                "term": term,
                "term_raw": clean_text(raw_text),
                "term_norm": fold_text(term),
                "link": link,
                "abbrSyn": abbr_list,
                "definitions": definitions,
                "seeAlso": see_also,
                "has_definitions": has_definitions,
                "has_synonyms": bool(abbr_list),
            }
        )

        if is_valid_key(term, allow_mixed=False):
            record = _ensure_record(acronyms, term, link)
            record["has_definition"] = record["has_definition"] or has_definitions
            _append_refs(record, refs)
            for abbr in abbr_list:
                _add_nist_candidate(
                    record, abbr["text"], term, abbr["link"] or link
                )

        for abbr in abbr_list:
            synonym = abbr["text"]
            if not is_valid_key(synonym, allow_mixed=False):
                continue
            if len(synonym) >= len(term):
                continue
            if not term or normalize_expansion(term) == fold_text(synonym):
                continue
            record = _ensure_record(acronyms, synonym, abbr["link"] or link)
            record["has_definition"] = record["has_definition"] or has_definitions
            _append_refs(record, refs)
            _add_nist_candidate(record, term, synonym, link or abbr["link"])

    entries: dict[str, dict] = {}
    for key in sorted(acronyms, key=lambda value: (value.casefold(), value)):
        record = acronyms[key]
        candidates = finalize_candidates(record["candidates"])
        refs = unique_keep_order(record["references"])
        entries[key] = {
            "key": key,
            "abbr_raw": key,
            "candidates": candidates,
            "excluded_reason": "",
            "review_reason": "",
            "type": "sigla",
            "language": "en",
            "applicability": "",
            "reference_text": "; ".join(refs[:5]),
            "references": refs[:12],
            "source_url": record.get("source_url") or "",
            "notes": "",
            "has_definition": bool(record.get("has_definition")),
        }
    return {"total_records": total_records, "terms": terms_out, "entries": entries}


def stats(entries: dict[str, dict]) -> dict[str, int]:
    single = ambiguous = no_expansion = 0
    for entry in entries.values():
        count = len(entry.get("candidates") or [])
        if count == 0:
            no_expansion += 1
        elif count == 1:
            single += 1
        else:
            ambiguous += 1
    return {
        "total": len(entries),
        "single": single,
        "ambiguous": ambiguous,
        "no_expansion": no_expansion,
        "with_definitions": sum(1 for entry in entries.values() if entry.get("has_definition")),
    }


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
        json_path = cache_dir / ZIP_MEMBER
        if not json_path.is_file():
            raise SourceError(
                "No hay caché del NIST en %s; ejecuta sin --offline una vez." % json_path
            )
        raw_json = json_path.read_bytes()
        meta_path = cache_dir / "glossary-export.meta"
        meta: dict | None = None
        if meta_path.is_file():
            meta = parse_meta(meta_path.read_text(encoding="utf-8", errors="replace"))
        if lock is not None:
            expected = clean_text(lock.get("json_sha256") or "")
            if expected and sha256_bytes(raw_json) != expected:
                raise SourceChangedError(
                    "La caché del NIST no coincide con el lock; usa --update-lock sin --offline."
                )
            if meta is None:
                meta = {
                    "sha256": lock.get("sha256", ""),
                    "zipsize": lock.get("zip_size"),
                    "size": lock.get("json_size"),
                    "lastmodifieddate": lock.get("last_modified", ""),
                }
            fetched_at = str(lock.get("fetched_at") or utc_now())
        else:
            if meta is None:
                raise SourceError(
                    "Falta el lock del NIST y los metadatos en caché; ejecuta sin --offline."
                )
            fetched_at = utc_now()
    else:
        meta_bytes = http_get(META_URL, timeout=timeout)
        meta = parse_meta(meta_bytes.decode("utf-8", errors="replace"))
        if lock is not None and not update_lock:
            problem = check_lock(lock, meta)
            if problem:
                raise SourceChangedError(
                    problem + " Usa --update-lock para aceptar la nueva versión."
                )
        json_path = cache_dir / ZIP_MEMBER
        raw_json = b""
        reused = False
        if lock is not None and not update_lock and json_path.is_file():
            cached = json_path.read_bytes()
            if cached and sha256_bytes(cached) == clean_text(
                lock.get("json_sha256") or ""
            ):
                raw_json = cached
                reused = True
        if not reused:
            zip_bytes = http_get(EXPORT_URL, timeout=timeout)
            zip_size = _int_or_none(meta.get("zipsize"))
            if zip_size is not None and zip_size != len(zip_bytes):
                raise SourceChangedError(
                    "El tamaño del ZIP no coincide con glossary-export.meta."
                )
            raw_json = zip_member_bytes(zip_bytes, ZIP_MEMBER)
            json_size = _int_or_none(meta.get("size"))
            if json_size is not None and json_size != len(raw_json):
                raise SourceChangedError(
                    "El tamaño del JSON no coincide con glossary-export.meta."
                )
            # El sha256 de glossary-export.meta es el del JSON descomprimido.
            expected = clean_text(meta.get("sha256") or "").casefold()
            if expected and sha256_bytes(raw_json) != expected:
                raise SourceChangedError(
                    "El sha256 del JSON no coincide con glossary-export.meta."
                )
            write_bytes_atomic(cache_dir / "glossary-export.zip", zip_bytes)
            write_bytes_atomic(json_path, raw_json)
            write_text_atomic(
                cache_dir / "glossary-export.meta",
                meta_bytes.decode("utf-8", errors="replace"),
            )
        fetched_at = (
            str(lock.get("fetched_at") or utc_now())
            if lock is not None and not update_lock
            else utc_now()
        )

    parsed = parse_export(raw_json)
    if lock is not None and not update_lock:
        effective_lock = lock
    else:
        effective_lock = build_lock(meta, raw_json, fetched_at, parsed["total_records"])
    return {"lock": effective_lock, "parsed": parsed}
