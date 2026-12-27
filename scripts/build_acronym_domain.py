"""Fase 2: construye el dominio curado ``acronyms/domains/nist-csrc.json``.

Lee el índice externo de Fase 1 (``acronyms/external/acronyms_index.json``),
el archivo editorial (``acronyms/curation/informatica_editorial.json``) y las
entradas ya aprobadas de ``global.json`` y otros dominios. Aplica reglas
conservadoras y escribe el dominio que el pipeline de EPUB cargará con
prioridad ``global < domains < libro``.

Reglas:
    * Nunca incluye una clave con significado local: aprobada en ``global.json``
      u otro dominio, o en cualquier estado de ``global.json`` con expansión
      no vacía (los candidatos sin expansión sí se pueden promover).
    * ``approved`` externo (acuerdo NIST↔Wikipedia): se incluye.
    * ``proposed``: solo si está en ``allow`` con la expansión esperada, o si
      es de Wikipedia con referencia normativa y no está en ``deny``.
    * ``ambiguous``: solo si está en ``resolve`` y la expansión elegida
      coincide (normalizada) con uno de sus candidatos.
    * ``deny``: nunca se incluye.
    * ``excluded`` y ``candidate``: no se incluyen.

Uso::

    python scripts/build_acronym_domain.py
    python scripts/build_acronym_domain.py --check   # falla si el dominio está desactualizado
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from collections import Counter
from pathlib import Path

from acronym_sources import common, nist_csrc, wikipedia_it

ROOT = Path(__file__).resolve().parent.parent
DOMAIN_FILE = Path("domains") / "nist-csrc.json"
EDITORIAL_FILE = Path("curation") / "informatica_editorial.json"
INDEX_FILE = Path("external") / "acronyms_index.json"
REPORT_FILE = Path("external") / "curation_report.json"
PENDING_FILE = Path("external") / "revision_pending.csv"


class CurationError(ValueError):
    """El archivo editorial no es coherente con el índice externo."""


_STUB_DEFINITION_RE = re.compile(r"^(see|same as|synonym|refer to)\b", re.I)
_SUPERSEDED_NOTE_RE = re.compile(r"supersed|withdraw|retir", re.I)


# --------------------------------------------------------------------------- #
# Definiciones NIST para el glosario EPUB (Fase 3)
# --------------------------------------------------------------------------- #


def _stem_tokens(value: str) -> set[str]:
    tokens = common.normalize_expansion(value).split()
    return {
        token[:-1] if len(token) > 3 and token.endswith("s") else token
        for token in tokens
    }


def _underterm_score(under_term: str, key: str, expansion: str) -> int:
    under_tokens = _stem_tokens(under_term)
    if not under_tokens:
        return 0
    exp_tokens = _stem_tokens(expansion)
    if exp_tokens and exp_tokens <= under_tokens:
        return 3
    if key.casefold() in under_tokens and exp_tokens & under_tokens:
        return 2
    if under_tokens <= exp_tokens:
        return 2
    if exp_tokens:
        overlap = exp_tokens & under_tokens
        if len(overlap) >= max(1, (len(exp_tokens) + 1) // 2):
            return 1
    return 0


def _source_is_current(source: dict) -> bool:
    note = common.clean_text(source.get("note") or "")
    return not _SUPERSEDED_NOTE_RE.search(note)


def build_nist_definition_index(nist_glossary: dict | None) -> dict:
    """Índices de ``nist/glossary.json`` por enlace y por título normalizado."""
    index = {"by_link": {}, "by_norm": {}, "available": False}
    if not isinstance(nist_glossary, dict):
        return index
    terms = nist_glossary.get("terms")
    if not isinstance(terms, list):
        return index
    index["available"] = True
    for term in terms:
        if not isinstance(term, dict):
            continue
        link = common.clean_text(term.get("link") or "")
        if link:
            index["by_link"][link] = term
        normalized = common.normalize_expansion(term.get("term") or "")
        if normalized:
            index["by_norm"].setdefault(normalized, []).append(term)
    return index


def _candidate_term_links(
    key: str,
    expansion: str,
    entry: dict,
    nist_acronyms: dict | None,
    nist_index: dict,
) -> list[str]:
    links: list[str] = []

    def add(link: str) -> None:
        link = common.clean_text(link)
        if link and link in nist_index["by_link"] and link not in links:
            links.append(link)

    target_norm = common.normalize_expansion(expansion)
    nist_entry = (nist_acronyms or {}).get(key)
    if isinstance(nist_entry, dict):
        for candidate in nist_entry.get("candidates") or []:
            if candidate.get("normalized") != target_norm:
                continue
            for origin in candidate.get("origins") or []:
                if origin.get("source") == nist_csrc.SOURCE:
                    add(origin.get("url", ""))
    for record in entry.get("provenance") or []:
        if record.get("source") == nist_csrc.SOURCE:
            add(record.get("url", ""))
    if nist_csrc.SOURCE in str(entry.get("source", "")):
        add(entry.get("source_url", ""))
    for term in nist_index["by_norm"].get(target_norm, []):
        add(term.get("link", ""))
    return links


def select_nist_definition(
    key: str,
    expansion: str,
    entry: dict,
    nist_acronyms: dict | None,
    nist_index: dict,
) -> dict | None:
    """Elige una definición NIST citable y con sentido para la expansión."""
    if not nist_index.get("available"):
        return None
    links = _candidate_term_links(key, expansion, entry, nist_acronyms, nist_index)
    if not links:
        return None
    ranked: list[tuple[int, int, int, str, list[dict], dict]] = []
    order = 0
    target_norm = common.normalize_expansion(expansion)
    for link in links:
        term = nist_index["by_link"].get(link)
        if not term:
            continue
        term_bonus = (
            4
            if common.normalize_expansion(term.get("term") or "") == target_norm
            else 0
        )
        for definition in term.get("definitions") or []:
            text = common.strip_html(definition.get("text") or "")
            if len(text) < 40 or _STUB_DEFINITION_RE.match(text):
                continue
            raw_sources = [
                source
                for source in definition.get("sources") or []
                if isinstance(source, dict)
            ]
            if not raw_sources:
                continue
            current_sources = [s for s in raw_sources if _source_is_current(s)]
            if not current_sources:
                continue
            score = term_bonus + max(
                (
                    _underterm_score(s.get("underTerm") or "", key, expansion)
                    for s in raw_sources
                ),
                default=0,
            )
            ranked.append((score, -len(text), -order, text, current_sources[:3], term))
            order += 1
    if not ranked:
        return None
    ranked.sort(key=lambda item: item[:3], reverse=True)
    _, _, _, text, sources, term = ranked[0]
    clean_sources: list[dict] = []
    for source in sources:
        label = common.clean_text(source.get("text") or "")
        if not label:
            continue
        clean_sources.append(
            {
                "text": label,
                "link": common.clean_text(source.get("link") or ""),
            }
        )
    if not clean_sources:
        return None
    return {
        "text": text,
        "sources": clean_sources,
        "term": common.clean_text(term.get("term") or ""),
        "term_link": common.clean_text(term.get("link") or ""),
    }


def read_json(path: Path) -> dict:
    path = Path(path)
    if not path.is_file():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return payload if isinstance(payload, dict) else {}


def load_editorial(path: Path) -> dict:
    editorial = read_json(path)
    if not editorial:
        raise CurationError("No se pudo leer el archivo editorial: %s" % path)
    for field in ("reviewed_at", "reviewed_by", "allow", "resolve"):
        if field not in editorial:
            raise CurationError("Falta el campo %r en %s" % (field, path))
    if not isinstance(editorial["allow"], dict) or not isinstance(
        editorial["resolve"], dict
    ):
        raise CurationError("'allow' y 'resolve' deben ser objetos en %s" % path)
    return editorial


def load_existing_layers(acronyms_dir: Path, target: Path) -> dict[str, dict]:
    """Entradas locales de global.json y otros dominios (sin el destino).

    Se conserva el estado y la expansión de cualquier estado, no solo
    ``approved``: una clave ``proposed``/``ambiguous`` de ``global.json`` con
    expansión en español también es un conflicto de sentido y no debe ser
    pisada por el dominio externo.
    """
    base = Path(acronyms_dir)
    layers: list[tuple[str, Path]] = [("global.json", base / "global.json")]
    domain_dir = base / "domains"
    target_resolved = target.resolve()
    if domain_dir.is_dir():
        for path in sorted(domain_dir.glob("*.json")):
            if path.resolve() == target_resolved:
                continue
            layers.append(("domains/" + path.name, path))
    result: dict[str, dict] = {}
    for layer_name, path in layers:
        payload = read_json(path)
        entries = payload.get("entries", {})
        if not isinstance(entries, dict):
            continue
        for key, entry in entries.items():
            if not isinstance(entry, dict):
                continue
            result[key] = {
                "layer": layer_name,
                "status": entry.get("status", ""),
                "expansion": common.clean_text(entry.get("expansion", "")),
            }
    return result


def _local_conflict(existing: dict | None) -> bool:
    """True si la base local ya da un significado a la clave."""
    if not existing:
        return False
    if existing.get("layer") != "global.json":
        return True  # cualquier entrada de otro dominio manda
    if existing.get("status") == "approved":
        return True
    return bool(existing.get("expansion"))


def load_existing_approved(acronyms_dir: Path, target: Path) -> dict[str, dict]:
    """Compatibilidad: solo aprobadas locales (se conserva para reportes)."""
    layers = load_existing_layers(acronyms_dir, target)
    return {
        key: value
        for key, value in layers.items()
        if value.get("layer") != "global.json" or value.get("status") == "approved"
    }


def validate_editorial(
    editorial: dict, index_entries: dict[str, dict]
) -> list[str]:
    errors: list[str] = []
    allow = editorial.get("allow", {})
    resolve = editorial.get("resolve", {})
    deny = set(editorial.get("deny", []))

    for key in sorted(set(allow) & set(resolve)):
        errors.append("%s: está en allow y en resolve a la vez." % key)
    for key in sorted((set(allow) | set(resolve)) & deny):
        errors.append("%s: está en deny y en allow/resolve a la vez." % key)

    for key, expected in sorted(allow.items()):
        entry = index_entries.get(key)
        if entry is None:
            errors.append("%s: allow pero no existe en el índice externo." % key)
            continue
        status = entry.get("status")
        if status not in ("proposed", "approved"):
            errors.append(
                "%s: allow sobre estado %r (usa resolve para ambiguous)."
                % (key, status)
            )
            continue
        if status == "approved" and str(entry.get("source", "")).startswith("global"):
            errors.append("%s: ya está aprobada en global.json." % key)
            continue
        if common.normalize_expansion(expected) != common.normalize_expansion(
            entry.get("expansion", "")
        ):
            errors.append(
                "%s: allow espera %r pero el índice tiene %r."
                % (key, expected, entry.get("expansion", ""))
            )

    for key, rule in sorted(resolve.items()):
        entry = index_entries.get(key)
        if entry is None:
            errors.append("%s: resolve pero no existe en el índice externo." % key)
            continue
        status = entry.get("status")
        if status != "ambiguous":
            errors.append(
                "%s: resolve sobre estado %r (debe ser ambiguous)." % (key, status)
            )
            continue
        expansion = rule.get("expansion") if isinstance(rule, dict) else str(rule)
        normalized = common.normalize_expansion(expansion or "")
        candidates = {
            candidate.get("normalized")
            for candidate in entry.get("candidates", [])
            if candidate.get("normalized")
        }
        if not normalized or normalized not in candidates:
            available = " | ".join(
                candidate.get("expansion", "")
                for candidate in entry.get("candidates", [])
            )
            errors.append(
                "%s: %r no coincide con ningún candidato (%s)."
                % (key, expansion, available)
            )
    return errors


def _wiki_has_reference(entry: dict) -> bool:
    for record in entry.get("provenance", []):
        if record.get("source") == wikipedia_it.SOURCE and record.get("references"):
            return True
    return bool(entry.get("references"))


def _domain_entry(
    key: str,
    entry: dict,
    *,
    expansion: str,
    tier: str,
    reviewed_at: str,
    reviewed_by: str,
    extra_note: str = "",
) -> dict:
    notes_parts = [extra_note] if extra_note else []
    if entry.get("notes"):
        notes_parts.append(str(entry["notes"]))
    domain_entry = {
        "acronym": key,
        "expansion": expansion,
        "status": "approved",
        "type": "sigla",
        "language": entry.get("language") or "en",
        "category": entry.get("category") or "tecnolog\u00eda",
        "glossary": bool(entry.get("glossary", True)),
        "confidence": 1.0,
        "source": entry.get("source", ""),
        "source_url": entry.get("source_url", ""),
        "references": list(entry.get("references", [])),
        "provenance": list(entry.get("provenance", [])),
        "variants": list(entry.get("variants", [])),
        "notes": "; ".join(part for part in notes_parts if part),
        "reviewed_at": reviewed_at,
        "reviewed_by": reviewed_by,
        "curation_tier": tier,
    }
    return domain_entry


def build_domain(
    index_payload: dict,
    editorial: dict,
    existing_layers: dict[str, dict],
    *,
    nist_glossary: dict | None = None,
    nist_acronyms: dict | None = None,
) -> tuple[dict[str, dict], dict]:
    """Devuelve ``(entries, report)`` sin tocar disco."""
    index_entries = index_payload.get("entries", {})
    if not isinstance(index_entries, dict):
        raise CurationError("El índice externo no trae 'entries'.")
    errors = validate_editorial(editorial, index_entries)
    if errors:
        raise CurationError(
            "Errores de curaduría:\n  - " + "\n  - ".join(errors)
        )

    reviewed_at = str(editorial["reviewed_at"])
    reviewed_by = str(editorial["reviewed_by"])
    allow = editorial["allow"]
    resolve = editorial["resolve"]
    deny = set(editorial.get("deny", []))
    nist_index = build_nist_definition_index(nist_glossary)
    with_definition = 0

    entries: dict[str, dict] = {}
    tiers: Counter[str] = Counter()
    included_keys: set[str] = set()
    skipped: Counter[str] = Counter()
    local_conflicts: list[dict] = []

    for key in sorted(index_entries, key=lambda value: (value.casefold(), value)):
        entry = index_entries[key]
        status = entry.get("status", "")
        existing = existing_layers.get(key)
        if _local_conflict(existing):
            skipped["conflicto_base_local"] += 1
            local_conflicts.append(
                {
                    "sigla": key,
                    "capa": existing.get("layer", ""),
                    "estado_local": existing.get("status", ""),
                    "expansion_local": existing.get("expansion", ""),
                    "expansion_externa": entry.get("expansion", ""),
                }
            )
            continue
        if key in deny:
            skipped["deny"] += 1
            continue

        expansion = ""
        tier = ""
        extra_note = ""

        if status == "approved" and not str(entry.get("source", "")).startswith("global"):
            expansion = str(entry.get("expansion") or "")
            tier = "acuerdo_fuentes"
        elif status == "proposed" and key in allow:
            expansion = str(allow[key])
            tier = "curaduria_allow"
        elif (
            status == "proposed"
            and entry.get("source") == wikipedia_it.SOURCE
            and _wiki_has_reference(entry)
        ):
            expansion = str(entry.get("expansion") or "")
            tier = "wikipedia_con_referencia"
        elif status == "ambiguous" and key in resolve:
            rule = resolve[key]
            expansion = (
                str(rule.get("expansion", "")) if isinstance(rule, dict) else str(rule)
            )
            note = str(rule.get("note", "")) if isinstance(rule, dict) else ""
            tier = "curaduria_resolve"
            candidates = common.unique_keep_order(
                [
                    candidate.get("expansion", "")
                    for candidate in entry.get("candidates", [])
                    if common.normalize_expansion(candidate.get("expansion", ""))
                    != common.normalize_expansion(expansion)
                ]
            )
            extra_note = note
            if candidates:
                extra_note = (
                    (extra_note + " " if extra_note else "")
                    + "Otras acepciones descartadas: "
                    + "; ".join(candidates[:5])
                    + "."
                )
        else:
            skipped["estado_" + (status or "desconocido")] += 1
            continue

        if not expansion or "<" in expansion or ">" in expansion:
            skipped["expansion_invalida"] += 1
            continue
        if common.normalize_expansion(expansion) != common.normalize_expansion(
            entry.get("expansion", "")
        ) and not (
            status == "ambiguous"
            and key in resolve
            and common.normalize_expansion(expansion)
            in {
                candidate.get("normalized")
                for candidate in entry.get("candidates", [])
            }
        ):
            skipped["expansion_no_coincide"] += 1
            continue

        entries[key] = _domain_entry(
            key,
            entry,
            expansion=expansion,
            tier=tier,
            reviewed_at=reviewed_at,
            reviewed_by=reviewed_by,
            extra_note=extra_note,
        )
        definition = select_nist_definition(
            key, expansion, entry, nist_acronyms, nist_index
        )
        if definition:
            entries[key]["definition"] = definition
            with_definition += 1
        if status == "ambiguous":
            entries[key]["reviewed_candidates"] = common.unique_keep_order(
                [
                    candidate.get("expansion", "")
                    for candidate in entry.get("candidates", [])
                ]
            )
        included_keys.add(key)
        tiers[tier] += 1

    report = {
        "reviewed_at": reviewed_at,
        "reviewed_by": reviewed_by,
        "count": len(entries),
        "with_definition": with_definition,
        "without_definition": len(entries) - with_definition,
        "tiers": dict(sorted(tiers.items())),
        "skipped": dict(sorted(skipped.items())),
        "included_keys": sorted(included_keys),
        "local_conflicts": local_conflicts,
        "editorial_allow": len(allow),
        "editorial_resolve": len(resolve),
        "editorial_deny": len(deny),
        "index_counts": index_payload.get("counts", {}),
    }
    return entries, report


def write_pending_revision(
    path: Path, revision_path: Path, included_keys: set[str]
) -> int:
    if not revision_path.is_file():
        return 0
    with revision_path.open(encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    pending = [row for row in rows if row.get("sigla") not in included_keys]
    columns = ["sigla", "estado", "motivo", "expansion", "candidatos", "fuentes", "url"]
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with tmp.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        for row in pending:
            writer.writerow(row)
    tmp.replace(path)
    return len(pending)


def assemble_domain_payload(
    acronyms_dir: Path,
    index_payload: dict,
    entries: dict[str, dict],
    report: dict,
    source_locks: dict[str, dict] | None = None,
) -> dict:
    """Arma el JSON final del dominio con locks y atribución."""
    acronyms_dir = Path(acronyms_dir)
    if source_locks is None:
        source_locks = {}
        for name, relative in (
            (nist_csrc.SOURCE, nist_csrc.LOCK_REL),
            (wikipedia_it.SOURCE, wikipedia_it.LOCK_REL),
        ):
            lock = read_json(acronyms_dir / relative)
            if lock:
                source_locks[name] = lock
    has_wikipedia = any(
        wikipedia_it.SOURCE in str(entry.get("source", ""))
        or any(
            record.get("source") == wikipedia_it.SOURCE
            for record in entry.get("provenance", [])
        )
        for entry in entries.values()
    )
    return {
        "schema": 1,
        "scope": "domain",
        "domain": "inform\u00e1tica",
        "generated_by": "scripts/build_acronym_domain.py",
        "generated_from_index": index_payload.get("generated_at", ""),
        "reviewed_at": report["reviewed_at"],
        "reviewed_by": report["reviewed_by"],
        "policy": (
            "Dominio curado de Fase 2: solo entradas aprobadas editorialmente; "
            "no sobrescribe global.json ni otros dominios."
        ),
        "count": len(entries),
        "with_definition": report["with_definition"],
        "tiers": report["tiers"],
        "sources": source_locks,
        "attribution": (
            source_locks.get(wikipedia_it.SOURCE, {}).get("attribution", "")
            if has_wikipedia
            else ""
        ),
        "entries": entries,
    }


def build_payload_from(
    acronyms_dir: Path,
    index_payload: dict,
    editorial: dict,
    existing_layers: dict[str, dict],
    *,
    nist_glossary: dict | None = None,
    nist_acronyms: dict | None = None,
    source_locks: dict[str, dict] | None = None,
) -> tuple[dict, dict]:
    """Como :func:`build_payload` pero con el índice ya en memoria."""
    entries, report = build_domain(
        index_payload,
        editorial,
        existing_layers,
        nist_glossary=nist_glossary,
        nist_acronyms=nist_acronyms,
    )
    payload = assemble_domain_payload(
        acronyms_dir,
        index_payload,
        entries,
        report,
        source_locks=source_locks,
    )
    report["attribution"] = payload["attribution"]
    report["report"] = {
        "tiers": report["tiers"],
        "skipped": report["skipped"],
    }
    return payload, report


def build_payload(acronyms_dir: Path) -> tuple[dict, dict]:
    acronyms_dir = Path(acronyms_dir)
    index_payload = read_json(acronyms_dir / INDEX_FILE)
    if not index_payload:
        raise CurationError(
            "Falta %s; ejecuta primero scripts/import_acronym_sources.py --source all."
            % (acronyms_dir / INDEX_FILE)
        )
    editorial = load_editorial(acronyms_dir / EDITORIAL_FILE)
    existing = load_existing_layers(acronyms_dir, acronyms_dir / DOMAIN_FILE)
    nist_glossary = read_json(acronyms_dir / "nist" / "glossary.json")
    nist_payload = read_json(acronyms_dir / "nist" / "acronyms.json")
    nist_acronyms = (
        nist_payload.get("entries", {}) if isinstance(nist_payload, dict) else {}
    )
    return build_payload_from(
        acronyms_dir,
        index_payload,
        editorial,
        existing,
        nist_glossary=nist_glossary,
        nist_acronyms=nist_acronyms if isinstance(nist_acronyms, dict) else {},
    )


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Construye el dominio curado a partir del índice externo."
    )
    parser.add_argument(
        "--acronyms-dir",
        default=str(ROOT / "acronyms"),
        help="Carpeta de la base de siglas (por defecto, acronyms/).",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="No escribe; falla si el dominio o la cola pendiente no coinciden.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    acronyms_dir = Path(args.acronyms_dir).resolve()
    try:
        payload, report = build_payload(acronyms_dir)
    except CurationError as exc:
        print("ERROR: %s" % exc, file=sys.stderr)
        return 1

    domain_path = acronyms_dir / DOMAIN_FILE
    csv_path = acronyms_dir / PENDING_FILE
    report_path = acronyms_dir / REPORT_FILE

    domain_text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    report_payload = dict(report)
    report_payload.pop("included_keys", None)
    report_text = json.dumps(report_payload, ensure_ascii=False, indent=2) + "\n"

    if args.check:
        problems: list[str] = []
        if not domain_path.is_file() or domain_path.read_text(encoding="utf-8") != domain_text:
            problems.append(str(domain_path))
        if not report_path.is_file() or report_path.read_text(encoding="utf-8") != report_text:
            problems.append(str(report_path))
        if problems:
            print(
                "Desactualizado: %s. Ejecuta python scripts/build_acronym_domain.py."
                % ", ".join(problems),
                file=sys.stderr,
            )
            return 1
        print("Dominio curado al día: %d entradas." % payload["count"])
        return 0

    common.write_json_if_changed(domain_path, payload)
    common.write_json_if_changed(report_path, report_payload)
    pending = write_pending_revision(
        csv_path, acronyms_dir / "external" / "revision.csv", set(report["included_keys"])
    )
    print(
        "Dominio curado: %d entradas %s -> %s (revisión pendiente: %d)"
        % (payload["count"], payload["tiers"], domain_path, pending)
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
