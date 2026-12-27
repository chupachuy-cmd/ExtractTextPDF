"""Núcleo común para la importación de fuentes externas de siglas.

Modelo de datos de los adaptadores
----------------------------------
Cada adaptador (``nist_csrc``, ``wikipedia_it``) devuelve un diccionario
``entries`` con la forma::

    {
      "AES": {
        "key": "AES",
        "candidates": [
          {"expansion": "Advanced Encryption Standard",
           "normalized": "advanced encryption standard",
           "variants": [...],
           "origins": [{"source": "nist-csrc",
                        "expansion": "...",
                        "url": "..."}]}
        ],
        "excluded_reason": "",
        "review_reason": "",
        "type": "sigla",
        "language": "en",
        "applicability": "",
        "reference_text": "",
        "references": ["FIPS 197"],
        "source_url": "https://...",
        "notes": "",
        "has_definition": True
      }
    }

``build_merged_index`` fusiona las fuentes con ``acronyms/global.json`` (y
``acronyms/domains/*.json`` si existen) sin modificar nunca una entrada ya
aprobada: las discrepancias y ambigüedades se envían a ``revision.csv``.
Esta fase no escribe en ``acronyms/domains/`` ni en ``global.json``.
"""

from __future__ import annotations

import csv
import hashlib
import html
import json
import re
import unicodedata
import urllib.error
import urllib.request
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

USER_AGENT = "ExtractTextPDF/1.0 (acronym-source importer; local use)"

_ACRONYM_RE = re.compile(r"[A-Z0-9][A-Z0-9/&.\-]{1,11}")
_ANY_KEY_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9/&.\-]*")
_TAG_RE = re.compile(r"<[^>]+>")
_BLOCK_TAG_RE = re.compile(
    r"<br\s*/?>|</p\s*>|<p\b[^>]*>|<li\b[^>]*>|</li\s*>", re.IGNORECASE
)


class SourceError(RuntimeError):
    """Error al descargar, verificar o leer una fuente externa."""


class SourceFormatError(SourceError):
    """La fuente cambió de formato y no se puede interpretar con seguridad."""


class SourceChangedError(SourceError):
    """La fuente remota no coincide con el lock guardado."""


# --------------------------------------------------------------------------- #
# Utilidades de texto, JSON y red
# --------------------------------------------------------------------------- #


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_text(text: str) -> str:
    return sha256_bytes(text.encode("utf-8"))


def clean_text(value: Any) -> str:
    text = "" if value is None else str(value)
    text = text.replace("\ufeff", "").replace("\u00ad", "").replace("\u200b", "")
    text = text.replace("\u00a0", " ")
    return re.sub(r"\s+", " ", text).strip()


def strip_html(value: Any) -> str:
    text = "" if value is None else str(value)
    text = _BLOCK_TAG_RE.sub(" ", text)
    text = _TAG_RE.sub("", text)
    return clean_text(html.unescape(text))


def fold_text(value: Any) -> str:
    text = unicodedata.normalize("NFKD", clean_text(value))
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    return re.sub(r"\s+", " ", text.casefold()).strip()


def normalize_expansion(value: Any) -> str:
    """Clave de comparación de expansiones (no se usa para mostrar)."""
    text = fold_text(strip_html(value))
    text = text.replace("\u2019", "'").replace("\u2013", "-").replace("\u2014", "-")
    text = re.sub(r"\([^()]*\)", " ", text)
    text = re.sub(r"[\-_/]+", " ", text)
    text = re.sub(r"[^\w\s']+", " ", text)
    text = re.sub(r"\s+", " ", text).strip(" .,;:")
    if text.startswith("the "):
        text = text[4:]
    return text


def is_valid_key(key: str, *, allow_mixed: bool = False) -> bool:
    if not key or len(key) < 2 or len(key) > 12:
        return False
    if any(ch.isspace() for ch in key):
        return False
    if allow_mixed:
        if not _ANY_KEY_RE.fullmatch(key):
            return False
    elif not _ACRONYM_RE.fullmatch(key):
        return False
    return sum(1 for ch in key if ch.isalpha()) >= 2


def unique_keep_order(items: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for item in items:
        text = clean_text(item)
        if text and text not in seen:
            seen.add(text)
            result.append(text)
    return result


def read_json(path: Path) -> Any:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise SourceError("No se pudo leer %s: %s" % (path, exc)) from exc


def write_json_if_changed(path: Path, payload: Any) -> bool:
    path = Path(path)
    text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    try:
        if path.is_file() and path.read_text(encoding="utf-8") == text:
            return False
    except OSError:
        pass
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)
    return True


def write_bytes_atomic(path: Path, data: bytes) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(data)
    tmp.replace(path)


def write_text_atomic(path: Path, text: str) -> None:
    write_bytes_atomic(path, text.encode("utf-8"))


def http_get(url: str, timeout: int = 60) -> bytes:
    request = urllib.request.Request(
        url, headers={"User-Agent": USER_AGENT, "Accept": "*/*"}
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.read()
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise SourceError("No se pudo descargar %s: %s" % (url, exc)) from exc


# --------------------------------------------------------------------------- #
# Candidatos de expansión
# --------------------------------------------------------------------------- #


def display_rank(expansion: str) -> tuple[int, int, int, str]:
    """Ordena variantes de una expansión: sin paréntesis final y con mayúsculas."""
    text = clean_text(expansion)
    trailing_paren = 1 if re.search(r"\([^()]*\)\s*$", text) else 0
    words = re.findall(r"[A-Za-z]+", text)
    uppercase_words = sum(1 for word in words if word[:1].isupper())
    return (trailing_paren, -uppercase_words, len(text), text.casefold())


def choose_display(values) -> str:
    cleaned = [clean_text(value) for value in values if clean_text(value)]
    if not cleaned:
        return ""
    return min(cleaned, key=lambda value: (display_rank(value), value))


def add_candidate(
    store: dict[str, dict],
    expansion: Any,
    *,
    source: str,
    source_url: str = "",
) -> None:
    display = clean_text(expansion)
    if not display:
        return
    normalized = normalize_expansion(display)
    if not normalized:
        return
    slot = store.setdefault(
        normalized, {"normalized": normalized, "variants": [], "origins": []}
    )
    if display not in slot["variants"]:
        slot["variants"].append(display)
    origin = {"source": source, "expansion": display, "url": source_url or ""}
    if origin not in slot["origins"]:
        slot["origins"].append(origin)


def finalize_candidates(store: dict[str, dict]) -> list[dict]:
    result: list[dict] = []
    for normalized, slot in store.items():
        variants = sorted(
            set(slot["variants"]), key=lambda value: (display_rank(value), value)
        )
        if not variants:
            continue
        result.append(
            {
                "expansion": variants[0],
                "normalized": normalized,
                "variants": variants,
                "origins": list(slot["origins"]),
            }
        )
    result.sort(
        key=lambda item: (display_rank(item["expansion"]), item["normalized"])
    )
    return result


def format_candidates(candidates: list[dict]) -> str:
    parts: list[str] = []
    for candidate in candidates:
        sources = sorted(
            {
                origin.get("source", "")
                for origin in candidate.get("origins", [])
                if origin.get("source")
            }
        )
        suffix = " [%s]" % ", ".join(sources) if sources else ""
        parts.append(candidate["expansion"] + suffix)
    return " | ".join(parts)


# --------------------------------------------------------------------------- #
# Base local y fusión
# --------------------------------------------------------------------------- #


def load_existing_approved(
    acronyms_dir: Path, *, include_domains: bool = True
) -> dict[str, dict]:
    """Aprobadas de ``global.json`` y ``domains/*.json`` (dominio pisa global).

    El índice externo debe construirse con ``include_domains=False`` para no
    realimentarse del dominio curado que se deriva de él.
    """
    base = Path(acronyms_dir)
    layers: list[Path] = [base / "global.json"]
    domain_dir = base / "domains"
    if include_domains and domain_dir.is_dir():
        layers.extend(sorted(domain_dir.glob("*.json")))
    result: dict[str, dict] = {}
    for path in layers:
        if not path.is_file():
            continue
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        entries = payload.get("entries", {}) if isinstance(payload, dict) else {}
        if not isinstance(entries, dict):
            continue
        for key, entry in entries.items():
            if not isinstance(entry, dict):
                continue
            if entry.get("status") != "approved" or not entry.get("expansion"):
                continue
            record = dict(entry)
            record["_layer"] = "domains/%s" % path.name if path.parent.name == "domains" else path.name
            result[key] = record
    return result


def _record_has_reference(record: dict) -> bool:
    return bool(
        record.get("has_definition")
        or record.get("references")
        or record.get("reference_text")
    )


def _provenance_item(name: str, record: dict) -> dict:
    candidates = record.get("candidates") or []
    return {
        "source": name,
        "expansion": choose_display([c.get("expansion", "") for c in candidates]),
        "url": record.get("source_url", ""),
        "references": list(record.get("references") or [])[:8],
        "excluded_reason": record.get("excluded_reason", ""),
        "review_reason": record.get("review_reason", ""),
    }


def _base_entry(
    key: str,
    expansion: str,
    *,
    status: str,
    confidence: float,
    source: str,
    source_url: str,
    references: list[str],
    provenance: list[dict],
    variants: list[str] | None = None,
    notes: str = "",
) -> dict:
    return {
        "acronym": key,
        "expansion": expansion,
        "status": status,
        "type": "sigla",
        "language": "en",
        "category": "tecnolog\u00eda",
        "glossary": True,
        "confidence": confidence,
        "source": source,
        "source_url": source_url,
        "references": references[:12],
        "variants": (variants or [])[:10],
        "provenance": provenance,
        "notes": notes,
    }


def build_merged_index(
    source_entries: dict[str, dict[str, dict]],
    existing_approved: dict[str, dict],
    generated_at: str | None = None,
) -> tuple[dict[str, dict], list[dict]]:
    """Fusiona fuentes externas y entradas aprobadas locales.

    Devuelve ``(entries, revision_rows)``. Reglas:

    * Una entrada aprobada en ``global.json``/``domains`` nunca cambia de
      expansión ni de estado; si una fuente externa discrepa se registra en
      ``conflicts`` y en la cola de revisión.
    * Acuerdo entre dos o más fuentes en la misma expansión normalizada:
      ``approved`` con confianza 1.0.
    * Una sola fuente con una sola expansión limpia: ``proposed``.
    * Varias expansiones, revisión manual, o una fuente la marca obsoleta
      mientras otra la respalda: ``ambiguous`` y va a la cola de revisión.
    * Todas las fuentes excluyen la sigla (unidad, no sigla, obsoleta,
      genérica): ``excluded``.
    * Sin expansión: ``candidate``.
    """
    del generated_at  # reservado para futuras anotaciones por entrada
    source_names = sorted(source_entries)
    keys: set[str] = set(existing_approved)
    for entries in source_entries.values():
        keys.update(entries)

    merged: dict[str, dict] = {}
    revision: list[dict] = []

    def add_revision(
        key: str,
        estado: str,
        motivo: str,
        expansion: str,
        candidates_text: str,
        fuentes: str,
        url: str,
    ) -> None:
        revision.append(
            {
                "sigla": key,
                "estado": estado,
                "motivo": motivo,
                "expansion": expansion,
                "candidatos": candidates_text,
                "fuentes": fuentes,
                "url": url,
            }
        )

    for key in sorted(keys, key=lambda value: (value.casefold(), value)):
        records = {
            name: source_entries[name][key]
            for name in source_names
            if key in source_entries[name]
        }
        global_entry = existing_approved.get(key)

        active_records = {
            name: record
            for name, record in records.items()
            if not record.get("excluded_reason")
        }
        excluded_records = {
            name: record
            for name, record in records.items()
            if record.get("excluded_reason")
        }

        active_store: dict[str, dict] = {}
        for name, record in active_records.items():
            for candidate in record.get("candidates") or []:
                add_candidate(
                    active_store,
                    candidate.get("expansion", ""),
                    source=name,
                    source_url=record.get("source_url", ""),
                )
        display_store: dict[str, dict] = {}
        for name, record in records.items():
            for candidate in record.get("candidates") or []:
                add_candidate(
                    display_store,
                    candidate.get("expansion", ""),
                    source=name,
                    source_url=record.get("source_url", ""),
                )
        candidates = finalize_candidates(active_store)

        references = unique_keep_order(
            [
                ref
                for record in records.values()
                for ref in (record.get("references") or [])
            ]
        )
        review_notes = []
        for name, record in records.items():
            reason = clean_text(record.get("review_reason"))
            if reason and not record.get("excluded_reason"):
                review_notes.append("%s: %s" % (name, reason))
        obsolete_notes = [
            "%s: entrada marcada como obsoleta" % name
            for name, record in excluded_records.items()
            if record.get("excluded_reason") == "obsoleta"
        ]
        provenance = [
            _provenance_item(name, records[name]) for name in source_names if name in records
        ]
        first_url = ""
        for name in source_names:
            record = records.get(name)
            if record and record.get("source_url"):
                first_url = str(record["source_url"])
                break

        # --- Ya aprobada en la base local: se conserva tal cual ------------ #
        if global_entry is not None:
            g_exp = clean_text(global_entry.get("expansion"))
            g_norm = normalize_expansion(g_exp)
            matched = [c for c in candidates if c["normalized"] == g_norm]
            others = [c for c in candidates if c["normalized"] != g_norm]
            global_prov = {
                "source": global_entry.get("_layer", "global.json"),
                "expansion": g_exp,
                "url": global_entry.get("source_url", ""),
                "references": [],
                "excluded_reason": "",
                "review_reason": "",
            }
            entry = {
                "acronym": key,
                "expansion": g_exp,
                "status": "approved",
                "type": global_entry.get("type") or "sigla",
                "language": global_entry.get("language") or "en",
                "category": global_entry.get("category") or "tecnolog\u00eda",
                "glossary": bool(global_entry.get("glossary", True)),
                "confidence": 1.0,
                "source": "global.json"
                + (("+" + "+".join(sorted(active_records))) if active_records else ""),
                "source_url": global_entry.get("source_url") or first_url,
                "references": references[:12],
                "variants": unique_keep_order(
                    [
                        variant
                        for candidate in matched
                        for variant in candidate.get("variants", [])
                        if clean_text(variant) != g_exp
                    ]
                )[:10],
                "provenance": [global_prov] + provenance,
                "notes": "",
            }
            if others:
                entry["conflicts"] = [
                    {
                        "expansion": candidate["expansion"],
                        "sources": sorted(
                            {
                                origin.get("source", "")
                                for origin in candidate.get("origins", [])
                                if origin.get("source")
                            }
                        ),
                    }
                    for candidate in others
                ]
                entry["notes"] = (
                    "Discrepancia con fuentes externas; se conserva la expansi\u00f3n "
                    "de global.json."
                )
                candidate_text = "global.json: %s | %s" % (
                    g_exp,
                    format_candidates(candidates),
                )
                add_revision(
                    key,
                    "conflicto_global",
                    "conflicto con global.json (se conserva la global)",
                    g_exp,
                    candidate_text,
                    ",".join(sorted(records)) or "global.json",
                    entry["source_url"],
                )
            notes_extra = review_notes + obsolete_notes
            if notes_extra:
                entry["notes"] = (entry["notes"] + " " + "; ".join(notes_extra)).strip()
            merged[key] = entry
            continue

        # --- Todas las fuentes excluyen la sigla --------------------------- #
        if records and not active_records:
            reasons = sorted(
                {
                    rec.get("excluded_reason", "")
                    for rec in records.values()
                    if rec.get("excluded_reason")
                }
            )
            expansion = choose_display(
                [c["expansion"] for c in finalize_candidates(display_store)]
            )
            entry = _base_entry(
                key,
                expansion,
                status="excluded",
                confidence=0.0,
                source="+".join(sorted(records)),
                source_url=first_url,
                references=references,
                provenance=provenance,
                notes="; ".join(reasons),
            )
            entry["glossary"] = False
            entry["excluded_reason"] = "; ".join(reasons)
            merged[key] = entry
            continue

        # --- Sin candidatos de expansión ----------------------------------- #
        if not candidates:
            notes = "; ".join(review_notes + obsolete_notes)
            entry = _base_entry(
                key,
                "",
                status="candidate",
                confidence=0.0,
                source="+".join(sorted(active_records)) or "+".join(sorted(records)),
                source_url=first_url,
                references=references,
                provenance=provenance,
                notes=notes,
            )
            merged[key] = entry
            if review_notes:
                add_revision(
                    key,
                    "ambiguous",
                    "; ".join(review_notes),
                    "",
                    "",
                    ",".join(sorted(active_records)),
                    first_url,
                )
            continue

        # --- Varias expansiones distintas ---------------------------------- #
        if len(candidates) > 1:
            best = sorted(
                candidates,
                key=lambda candidate: (
                    -len(
                        {
                            origin.get("source", "")
                            for origin in candidate.get("origins", [])
                            if origin.get("source")
                        }
                    ),
                    display_rank(candidate["expansion"]),
                    candidate["normalized"],
                ),
            )[0]
            expansion = best["expansion"]
            fuentes = sorted(
                {
                    origin.get("source", "")
                    for candidate in candidates
                    for origin in candidate.get("origins", [])
                    if origin.get("source")
                }
            )
            motivo = "m\u00faltiples expansiones"
            extra_notes = review_notes + obsolete_notes
            if extra_notes:
                motivo += "; " + "; ".join(extra_notes)
            entry = _base_entry(
                key,
                expansion,
                status="ambiguous",
                confidence=0.5,
                source="+".join(fuentes),
                source_url=first_url,
                references=references,
                provenance=provenance,
                notes=motivo,
            )
            entry["candidates"] = [
                {
                    "expansion": candidate["expansion"],
                    "normalized": candidate["normalized"],
                    "sources": sorted(
                        {
                            origin.get("source", "")
                            for origin in candidate.get("origins", [])
                            if origin.get("source")
                        }
                    ),
                }
                for candidate in candidates
            ]
            merged[key] = entry
            add_revision(
                key,
                "ambiguous",
                motivo,
                expansion,
                format_candidates(candidates),
                "+".join(fuentes),
                first_url,
            )
            continue

        # --- Una única expansión normalizada ------------------------------- #
        only = candidates[0]
        expansion = only["expansion"]
        fuentes = sorted(
            {
                origin.get("source", "")
                for origin in only.get("origins", [])
                if origin.get("source")
            }
        )
        variants = [v for v in only.get("variants", []) if v != expansion]

        if review_notes or obsolete_notes:
            motivo = "; ".join(review_notes + obsolete_notes)
            entry = _base_entry(
                key,
                expansion,
                status="ambiguous",
                confidence=0.6,
                source="+".join(fuentes),
                source_url=first_url,
                references=references,
                provenance=provenance,
                variants=variants,
                notes=motivo,
            )
            entry["candidates"] = [
                {
                    "expansion": expansion,
                    "normalized": only["normalized"],
                    "sources": fuentes,
                }
            ]
            merged[key] = entry
            add_revision(
                key,
                "ambiguous",
                motivo,
                expansion,
                format_candidates(candidates),
                "+".join(fuentes),
                first_url,
            )
            continue

        if len(fuentes) >= 2:
            merged[key] = _base_entry(
                key,
                expansion,
                status="approved",
                confidence=1.0,
                source="+".join(fuentes),
                source_url=first_url,
                references=references,
                provenance=provenance,
                variants=variants,
            )
            continue

        source_name = fuentes[0] if fuentes else ""
        record = active_records.get(source_name, {})
        has_ref = _record_has_reference(record)
        merged[key] = _base_entry(
            key,
            expansion,
            status="proposed",
            confidence=0.9 if has_ref else 0.8,
            source=source_name,
            source_url=first_url,
            references=references,
            provenance=provenance,
            variants=variants,
        )

    return merged, revision


def revision_counts(entries: dict[str, dict]) -> dict[str, int]:
    counter = Counter(entry.get("status", "") for entry in entries.values())
    return dict(sorted(counter.items()))


def write_revision_csv(path: Path, rows: list[dict]) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    columns = ["sigla", "estado", "motivo", "expansion", "candidatos", "fuentes", "url"]
    tmp = path.with_name(path.name + ".tmp")
    with tmp.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        for row in sorted(rows, key=lambda item: (item["sigla"].casefold(), item["sigla"])):
            writer.writerow(row)
    tmp.replace(path)
