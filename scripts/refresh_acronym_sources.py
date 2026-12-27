"""Fase 4: refresco seguro y verificación continua de fuentes de siglas.

Comprueba si NIST o Wikipedia cambiaron desde el lock guardado. Si no cambió
nada, no toca ningún archivo. Si hay cambios (o con ``--force``/``--offline``)
reconstruye en memoria todos los artefactos de las fases 1-3, valida la
curaduría antes de escribir y genera un reporte de diferencias.

Nunca modifica ``acronyms/curation/informatica_editorial.json`` ni
``acronyms/global.json``: las entradas nuevas quedan en ``revision.csv``/
``revision_pending.csv`` y el dominio solo cambia por las reglas editoriales ya
aprobadas. Si un cambio de fuente invalida la curaduría (por ejemplo, desaparece
un candidato resuelto), el refresco falla sin tocar los artefactos existentes.

Uso::

    python scripts/refresh_acronym_sources.py              # comprueba y actualiza si hace falta
    python scripts/refresh_acronym_sources.py --check      # solo comprueba (CI): 0 ok, 3 cambios, 1 error
    python scripts/refresh_acronym_sources.py --force      # reconstruye aunque no haya cambios
    python scripts/refresh_acronym_sources.py --offline --force  # usa caché local
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import build_acronym_domain as domain_builder
from acronym_sources import common, nist_csrc, wikipedia_it

ROOT = Path(__file__).resolve().parent.parent
REPORT_JSON = Path("external") / "refresh_report.json"
REPORT_TXT = Path("external") / "refresh_report.txt"
INDEX_REL = Path("external") / "acronyms_index.json"
REVISION_REL = Path("external") / "revision.csv"
PENDING_REL = Path("external") / "revision_pending.csv"
DOMAIN_REL = domain_builder.DOMAIN_FILE
CURATION_REPORT_REL = domain_builder.REPORT_FILE

INDEX_FIELDS = ("status", "expansion", "source", "confidence")
DOMAIN_FIELDS = (
    "expansion",
    "status",
    "curation_tier",
    "source",
    "definition",
    "definition_sources",
)


# --------------------------------------------------------------------------- #
# Diferencias
# --------------------------------------------------------------------------- #


def _key_order(value: str) -> tuple[str, str]:
    return (value.casefold(), value)


def _domain_value(entry: dict, field: str):
    if field == "definition":
        definition = entry.get("definition")
        if isinstance(definition, dict):
            return common.clean_text(definition.get("text", ""))
        return ""
    if field == "definition_sources":
        definition = entry.get("definition")
        if not isinstance(definition, dict):
            return ""
        return "; ".join(
            common.clean_text(source.get("text", ""))
            for source in definition.get("sources", [])
            if isinstance(source, dict) and source.get("text")
        )
    return entry.get(field)


def _summary_item(key: str, entry: dict, kind: str) -> dict:
    if kind == "domain":
        return {
            "acronym": key,
            "expansion": entry.get("expansion", ""),
            "curation_tier": entry.get("curation_tier", ""),
            "with_definition": bool(entry.get("definition")),
        }
    return {
        "acronym": key,
        "status": entry.get("status", ""),
        "expansion": entry.get("expansion", ""),
    }


def diff_entries(
    old_entries: dict[str, dict],
    new_entries: dict[str, dict],
    fields: tuple[str, ...],
    *,
    kind: str = "index",
) -> dict:
    """Calcula altas, bajas y cambios de un diccionario de entradas."""
    getter = (
        _domain_value if kind == "domain" else (lambda entry, field: entry.get(field))
    )
    added = [
        _summary_item(key, new_entries[key], kind)
        for key in sorted(new_entries, key=_key_order)
        if key not in old_entries
    ]
    removed = [
        _summary_item(key, old_entries[key], kind)
        for key in sorted(old_entries, key=_key_order)
        if key not in new_entries
    ]
    changed: list[dict] = []
    for key in sorted(set(old_entries) & set(new_entries), key=_key_order):
        old_entry = old_entries[key]
        new_entry = new_entries[key]
        changes: dict[str, dict] = {}
        for field in fields:
            old_value = getter(old_entry, field)
            new_value = getter(new_entry, field)
            if old_value != new_value:
                changes[field] = {"old": old_value, "new": new_value}
        if changes:
            item = {"acronym": key, "changes": changes}
            if kind == "domain":
                item["expansion"] = new_entry.get("expansion", "")
            changed.append(item)
    return {
        "added": added,
        "removed": removed,
        "changed": changed,
        "counts": {
            "added": len(added),
            "removed": len(removed),
            "changed": len(changed),
        },
    }


# --------------------------------------------------------------------------- #
# Comprobación remota y local
# --------------------------------------------------------------------------- #


def check_upstream(acronyms_dir: Path, timeout: int = 60) -> dict:
    """Compara NIST/Wikipedia con los locks sin descargar los exports completos."""
    acronyms_dir = Path(acronyms_dir)
    result: dict = {"changed": False, "sources": {}}

    nist_lock = domain_builder.read_json(acronyms_dir / nist_csrc.LOCK_REL)
    nist_info: dict = {
        "changed": False,
        "old": nist_lock or {},
        "new": {},
        "detail": "",
    }
    try:
        if not nist_lock:
            nist_info["changed"] = True
            nist_info["detail"] = "No hay lock local del NIST; hay que importar la fuente."
        else:
            raw_meta = common.http_get(nist_csrc.META_URL, timeout=timeout)
            meta = nist_csrc.parse_meta(raw_meta.decode("utf-8", errors="replace"))
            nist_info["new"] = {
                "sha256": common.clean_text(meta.get("sha256") or "").casefold(),
                "last_modified": common.clean_text(meta.get("lastmodifieddate") or ""),
                "zip_size": nist_csrc._int_or_none(meta.get("zipsize")),
                "json_size": nist_csrc._int_or_none(meta.get("size")),
            }
            problem = nist_csrc.check_lock(nist_lock, meta)
            if problem:
                nist_info["changed"] = True
                nist_info["detail"] = problem
    except common.SourceError as exc:
        nist_info["error"] = str(exc)
        nist_info["detail"] = "No se pudo comprobar el NIST: %s" % exc
    result["sources"][nist_csrc.SOURCE] = nist_info
    if nist_info["changed"]:
        result["changed"] = True

    wiki_lock = domain_builder.read_json(acronyms_dir / wikipedia_it.LOCK_REL)
    wiki_info: dict = {
        "changed": False,
        "old": wiki_lock or {},
        "new": {},
        "detail": "",
    }
    try:
        if not wiki_lock:
            wiki_info["changed"] = True
            wiki_info["detail"] = "No hay lock local de Wikipedia; hay que importar la fuente."
        else:
            revid = wikipedia_it.fetch_current_revid(timeout=timeout)
            wiki_info["new"] = {
                "revid": revid,
                "oldid_url": "https://en.wikipedia.org/w/index.php?oldid=%d" % revid,
            }
            if int(wiki_lock.get("revid") or 0) != revid:
                wiki_info["changed"] = True
                wiki_info["detail"] = "Wikipedia cambió de revisión (%s -> %s)." % (
                    wiki_lock.get("revid"),
                    revid,
                )
    except common.SourceError as exc:
        wiki_info["error"] = str(exc)
        wiki_info["detail"] = "No se pudo comprobar Wikipedia: %s" % exc
    result["sources"][wikipedia_it.SOURCE] = wiki_info
    if wiki_info["changed"]:
        result["changed"] = True
    return result


def _embedded_lock_problem(label: str, payload: dict, expected: dict) -> str | None:
    embedded = payload.get("lock") if isinstance(payload, dict) else None
    if embedded != expected:
        return "Lock embebido distinto en %s." % label
    return None


def local_consistency(acronyms_dir: Path) -> list[str]:
    """Verifica que locks, artefactos, índice y dominio curado sean coherentes."""
    base = Path(acronyms_dir)
    problems: list[str] = []
    required = {
        "lock NIST": base / nist_csrc.LOCK_REL,
        "lock Wikipedia": base / wikipedia_it.LOCK_REL,
        "glossary NIST": base / "nist" / "glossary.json",
        "acronyms NIST": base / "nist" / "acronyms.json",
        "initialisms Wikipedia": base / "wiki" / "initialisms.json",
        "índice externo": base / INDEX_REL,
        "revisión": base / REVISION_REL,
        "dominio curado": base / DOMAIN_REL,
        "reporte de curaduría": base / CURATION_REPORT_REL,
    }
    for label, path in required.items():
        if not path.is_file():
            problems.append("Falta %s (%s)." % (label, path.name))
    if problems:
        return problems

    nist_lock = domain_builder.read_json(base / nist_csrc.LOCK_REL)
    wiki_lock = domain_builder.read_json(base / wikipedia_it.LOCK_REL)
    locks = {nist_csrc.SOURCE: nist_lock, wikipedia_it.SOURCE: wiki_lock}
    if not nist_lock:
        problems.append("Lock NIST vacío o ilegible.")
    if not wiki_lock:
        problems.append("Lock Wikipedia vacío o ilegible.")

    glossary = domain_builder.read_json(base / "nist" / "glossary.json")
    nist_acronyms = domain_builder.read_json(base / "nist" / "acronyms.json")
    wiki = domain_builder.read_json(base / "wiki" / "initialisms.json")
    index_payload = domain_builder.read_json(base / INDEX_REL)
    for label, payload, expected in (
        ("nist/glossary.json", glossary, nist_lock),
        ("nist/acronyms.json", nist_acronyms, nist_lock),
        ("wiki/initialisms.json", wiki, wiki_lock),
    ):
        problem = _embedded_lock_problem(label, payload, expected)
        if problem:
            problems.append(problem)

    embedded_sources = (
        index_payload.get("sources", {}) if isinstance(index_payload, dict) else {}
    )
    for name, lock in locks.items():
        if embedded_sources.get(name) != lock:
            problems.append("Lock en índice externo distinto para %s." % name)

    try:
        payload, report = domain_builder.build_payload(base)
    except domain_builder.CurationError as exc:
        problems.append(str(exc))
        return problems

    domain_path = base / DOMAIN_REL
    expected_domain = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    try:
        current_domain = domain_path.read_text(encoding="utf-8")
    except OSError:
        current_domain = ""
    if current_domain != expected_domain:
        problems.append(
            "Dominio curado desactualizado; ejecuta scripts/build_acronym_domain.py."
        )
    report_payload = dict(report)
    report_payload.pop("included_keys", None)
    report_path = base / CURATION_REPORT_REL
    expected_report = json.dumps(report_payload, ensure_ascii=False, indent=2) + "\n"
    try:
        current_report = report_path.read_text(encoding="utf-8")
    except OSError:
        current_report = ""
    if current_report != expected_report:
        problems.append(
            "curation_report.json desactualizado; ejecuta scripts/build_acronym_domain.py."
        )
    return problems


# --------------------------------------------------------------------------- #
# Construcción en memoria y escritura
# --------------------------------------------------------------------------- #


def build_bundle(
    acronyms_dir: Path,
    *,
    offline: bool,
    timeout: int,
    now: str,
) -> dict:
    """Ejecuta fases 1-3 en memoria; no escribe artefactos todavía."""
    acronyms_dir = Path(acronyms_dir)
    nist_result = nist_csrc.run(
        acronyms_dir,
        offline=offline,
        update_lock=not offline,
        timeout=timeout,
    )
    wiki_result = wikipedia_it.run(
        acronyms_dir,
        offline=offline,
        update_lock=not offline,
        timeout=timeout,
    )
    nist_lock = nist_result["lock"]
    parsed_nist = nist_result["parsed"]
    wiki_lock = wiki_result["lock"]
    parsed_wiki = wiki_result["parsed"]

    nist_terms = parsed_nist["terms"]
    nist_entries = parsed_nist["entries"]
    wiki_entries = parsed_wiki["entries"]

    nist_glossary_payload = {
        "schema": 1,
        "source": nist_csrc.SOURCE,
        "generated_at": now,
        "generated_by": "scripts/refresh_acronym_sources.py",
        "lock": nist_lock,
        "count": len(nist_terms),
        "terms": nist_terms,
    }
    nist_acronyms_payload = {
        "schema": 1,
        "source": nist_csrc.SOURCE,
        "generated_at": now,
        "generated_by": "scripts/refresh_acronym_sources.py",
        "lock": nist_lock,
        "count": len(nist_entries),
        "stats": nist_csrc.stats(nist_entries),
        "entries": nist_entries,
    }
    wiki_payload = {
        "schema": 1,
        "source": wikipedia_it.SOURCE,
        "generated_at": now,
        "generated_by": "scripts/refresh_acronym_sources.py",
        "lock": wiki_lock,
        "license": wikipedia_it.LICENSE,
        "license_url": wikipedia_it.LICENSE_URL,
        "attribution": wiki_lock.get("attribution", ""),
        "count": len(wiki_entries),
        "stats": parsed_wiki["stats"],
        "entries": wiki_entries,
    }

    source_entries = {
        nist_csrc.SOURCE: nist_entries,
        wikipedia_it.SOURCE: wiki_entries,
    }
    existing = common.load_existing_approved(acronyms_dir, include_domains=False)
    merged, revision = common.build_merged_index(source_entries, existing, now)
    index_payload = {
        "schema": 1,
        "generated_at": now,
        "generated_by": "scripts/refresh_acronym_sources.py",
        "policy": (
            "Índice externo de Fase 1: no modifica acronyms/global.json "
            "ni acronyms/domains/."
        ),
        "counts": common.revision_counts(merged),
        "sources": {
            nist_csrc.SOURCE: nist_lock,
            wikipedia_it.SOURCE: wiki_lock,
        },
        "entries": merged,
    }

    editorial = domain_builder.load_editorial(
        acronyms_dir / domain_builder.EDITORIAL_FILE
    )
    existing_layers = domain_builder.load_existing_layers(
        acronyms_dir, acronyms_dir / DOMAIN_REL
    )
    domain_payload, domain_report = domain_builder.build_payload_from(
        acronyms_dir,
        index_payload,
        editorial,
        existing_layers,
        nist_glossary=nist_glossary_payload,
        nist_acronyms=nist_entries,
        source_locks={
            nist_csrc.SOURCE: nist_lock,
            wikipedia_it.SOURCE: wiki_lock,
        },
    )
    return {
        "nist_lock": nist_lock,
        "nist_glossary_payload": nist_glossary_payload,
        "nist_acronyms_payload": nist_acronyms_payload,
        "wiki_lock": wiki_lock,
        "wiki_payload": wiki_payload,
        "index_payload": index_payload,
        "revision": revision,
        "domain_payload": domain_payload,
        "domain_report": domain_report,
    }


def write_bundle(acronyms_dir: Path, bundle: dict) -> int:
    base = Path(acronyms_dir)
    common.write_json_if_changed(base / nist_csrc.LOCK_REL, bundle["nist_lock"])
    common.write_json_if_changed(
        base / "nist" / "glossary.json", bundle["nist_glossary_payload"]
    )
    common.write_json_if_changed(
        base / "nist" / "acronyms.json", bundle["nist_acronyms_payload"]
    )
    common.write_json_if_changed(base / wikipedia_it.LOCK_REL, bundle["wiki_lock"])
    common.write_json_if_changed(
        base / "wiki" / "initialisms.json", bundle["wiki_payload"]
    )
    common.write_json_if_changed(base / INDEX_REL, bundle["index_payload"])
    common.write_revision_csv(base / REVISION_REL, bundle["revision"])
    report_payload = dict(bundle["domain_report"])
    report_payload.pop("included_keys", None)
    common.write_json_if_changed(base / DOMAIN_REL, bundle["domain_payload"])
    common.write_json_if_changed(base / CURATION_REPORT_REL, report_payload)
    pending = domain_builder.write_pending_revision(
        base / PENDING_REL,
        base / REVISION_REL,
        set(bundle["domain_report"]["included_keys"]),
    )
    return pending


def _source_report(acronyms_dir: Path, bundle: dict, upstream: dict | None) -> dict:
    base = Path(acronyms_dir)
    old_nist = domain_builder.read_json(base / nist_csrc.LOCK_REL)
    old_wiki = domain_builder.read_json(base / wikipedia_it.LOCK_REL)
    new_nist = bundle["nist_lock"]
    new_wiki = bundle["wiki_lock"]
    nist_changed = (
        old_nist.get("sha256") != new_nist.get("sha256")
        or old_nist.get("last_modified") != new_nist.get("last_modified")
        or bool((upstream or {}).get("sources", {}).get(nist_csrc.SOURCE, {}).get("changed"))
    )
    wiki_changed = int(old_wiki.get("revid") or 0) != int(new_wiki.get("revid") or 0) or bool(
        (upstream or {}).get("sources", {}).get(wikipedia_it.SOURCE, {}).get("changed")
    )
    return {
        nist_csrc.SOURCE: {
            "changed": nist_changed,
            "old_sha256": old_nist.get("sha256", ""),
            "new_sha256": new_nist.get("sha256", ""),
            "old_last_modified": old_nist.get("last_modified", ""),
            "new_last_modified": new_nist.get("last_modified", ""),
            "detail": (upstream or {}).get("sources", {}).get(nist_csrc.SOURCE, {}).get("detail", ""),
        },
        wikipedia_it.SOURCE: {
            "changed": wiki_changed,
            "old_revid": old_wiki.get("revid"),
            "new_revid": new_wiki.get("revid"),
            "detail": (upstream or {}).get("sources", {}).get(wikipedia_it.SOURCE, {}).get("detail", ""),
        },
    }


def _build_report(
    acronyms_dir: Path,
    bundle: dict,
    *,
    old_index: dict,
    old_domain: dict,
    upstream: dict | None,
    now: str,
    pending: int,
) -> dict:
    base = Path(acronyms_dir)
    new_index = bundle["index_payload"]["entries"]
    new_domain = bundle["domain_payload"]["entries"]
    index_diff = diff_entries(old_index, new_index, INDEX_FIELDS, kind="index")
    domain_diff = diff_entries(
        old_domain, new_domain, DOMAIN_FIELDS, kind="domain"
    )
    editorial = domain_builder.load_editorial(
        base / domain_builder.EDITORIAL_FILE
    )
    review_attention = [
        item
        for item in index_diff["added"]
        if item.get("status") not in ("approved",)
    ]
    has_diff = bool(
        sum(index_diff["counts"].values()) + sum(domain_diff["counts"].values())
    )
    return {
        "schema": 1,
        "checked_at": now,
        "status": "updated" if has_diff else "up_to_date",
        "sources": _source_report(base, bundle, upstream),
        "index": {
            "old_count": len(old_index),
            "new_count": len(new_index),
            **index_diff,
        },
        "domain": {
            "old_count": len(old_domain),
            "new_count": len(new_domain),
            **domain_diff,
        },
        "counts": bundle["index_payload"]["counts"],
        "domain_tiers": bundle["domain_payload"]["tiers"],
        "definitions": bundle["domain_payload"]["with_definition"],
        "revision_rows": len(bundle["revision"]),
        "review_pending": pending,
        "new_unapproved_keys": review_attention,
        "editorial": {
            "allow": len(editorial["allow"]),
            "resolve": len(editorial["resolve"]),
            "deny": len(editorial.get("deny", [])),
        },
    }


def render_report_text(report: dict) -> str:
    lines = [
        "Reporte de actualización de siglas",
        "Fecha: %s" % report.get("checked_at", ""),
        "Estado: %s" % report.get("status", ""),
    ]
    if report.get("error"):
        lines.append("Error: %s" % report["error"])
        return "\n".join(lines) + "\n"
    lines.append("Fuentes:")
    for name, info in report.get("sources", {}).items():
        state = "CAMBIÓ" if info.get("changed") else "sin cambios"
        detail = info.get("detail") or ""
        if name == nist_csrc.SOURCE:
            extra = "sha256 %s -> %s" % (
                (info.get("old_sha256") or "")[:12],
                (info.get("new_sha256") or "")[:12],
            )
        else:
            extra = "revid %s -> %s" % (info.get("old_revid"), info.get("new_revid"))
        lines.append(
            "  - %s: %s (%s)%s" % (name, state, extra, (" %s" % detail) if detail else "")
        )
    index = report.get("index", {})
    domain = report.get("domain", {})
    counts = index.get("counts", {})
    domain_counts = domain.get("counts", {})
    lines.append(
        "Índice externo: %s -> %s (altas: %d, bajas: %d, cambios: %d)"
        % (
            index.get("old_count", 0),
            index.get("new_count", 0),
            counts.get("added", 0),
            counts.get("removed", 0),
            counts.get("changed", 0),
        )
    )
    lines.append(
        "Dominio curado: %s -> %s (altas: %d, bajas: %d, cambios: %d; con definición: %s)"
        % (
            domain.get("old_count", 0),
            domain.get("new_count", 0),
            domain_counts.get("added", 0),
            domain_counts.get("removed", 0),
            domain_counts.get("changed", 0),
            report.get("definitions", 0),
        )
    )
    lines.append(
        "Revisión pendiente: %s filas; claves nuevas sin aprobar: %d"
        % (
            report.get("review_pending", 0),
            len(report.get("new_unapproved_keys", [])),
        )
    )
    limit = 40
    for label, items_key, kind in (
        ("Altas en dominio", "domain", "added"),
        ("Bajas en dominio", "domain", "removed"),
    ):
        items = report.get("domain", {}).get(items_key, [])
        if items:
            lines.append("%s (%d):" % (label, len(items)))
            for item in items[:limit]:
                lines.append(
                    "  + %s -> %s [%s]"
                    % (
                        item.get("acronym", ""),
                        item.get("expansion", ""),
                        item.get("curation_tier", ""),
                    )
                )
            if len(items) > limit:
                lines.append("  ... y %d más (ver JSON)" % (len(items) - limit))
    changed_domain = report.get("domain", {}).get("changed", [])
    if changed_domain:
        lines.append("Cambios en dominio (%d):" % len(changed_domain))
        for item in changed_domain[:limit]:
            fields = ", ".join(sorted(item.get("changes", {}).keys()))
            lines.append("  ~ %s (%s)" % (item.get("acronym", ""), fields))
        if len(changed_domain) > limit:
            lines.append("  ... y %d más (ver JSON)" % (len(changed_domain) - limit))
    added_index = report.get("index", {}).get("added", [])
    if added_index:
        lines.append("Altas en índice externo (%d):" % len(added_index))
        for item in added_index[:limit]:
            lines.append(
                "  + %s [%s] %s"
                % (
                    item.get("acronym", ""),
                    item.get("status", ""),
                    item.get("expansion", ""),
                )
            )
        if len(added_index) > limit:
            lines.append("  ... y %d más (ver JSON)" % (len(added_index) - limit))
    return "\n".join(lines) + "\n"


def write_report(acronyms_dir: Path, report: dict) -> None:
    base = Path(acronyms_dir)
    common.write_json_if_changed(base / REPORT_JSON, report)
    text = render_report_text(report)
    path = base / REPORT_TXT
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        if path.is_file() and path.read_text(encoding="utf-8") == text:
            return
    except OSError:
        pass
    common.write_text_atomic(path, text)


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Refresco seguro de fuentes de siglas y reporte de diferencias."
    )
    parser.add_argument(
        "--acronyms-dir",
        default=str(ROOT / "acronyms"),
        help="Carpeta de la base de siglas (por defecto, acronyms/).",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="No escribe: 0 si todo está al día, 3 si hay cambios remotos, 1 si hay error.",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Reconstruye y genera reporte aunque las fuentes no hayan cambiado.",
    )
    parser.add_argument(
        "--offline",
        action="store_true",
        help="Usa la caché local sin comprobar ni descargar fuentes.",
    )
    parser.add_argument("--timeout", type=int, default=60)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    base = Path(args.acronyms_dir).resolve()
    now = common.utc_now()

    if args.check:
        upstream: dict = {"changed": False, "sources": {}}
        if not args.offline:
            upstream = check_upstream(base, args.timeout)
            errors = [
                (name, info.get("detail", ""))
                for name, info in upstream["sources"].items()
                if info.get("error")
            ]
            if errors:
                print(
                    "ERROR comprobando fuentes: "
                    + "; ".join("%s: %s" % item for item in errors),
                    file=sys.stderr,
                )
                return 1
        problems = local_consistency(base)
        if problems:
            print("Artefactos locales inconsistentes:", file=sys.stderr)
            for problem in problems:
                print("  - %s" % problem, file=sys.stderr)
            return 1
        if upstream.get("changed"):
            print(
                "Hay cambios disponibles en las fuentes. "
                "Ejecuta python scripts/refresh_acronym_sources.py"
            )
            return 3
        print("Fuentes y artefactos al día.")
        return 0

    upstream = {"changed": False, "sources": {}}
    if not args.offline and not args.force:
        upstream = check_upstream(base, args.timeout)
        errors = [
            (name, info.get("detail", ""))
            for name, info in upstream["sources"].items()
            if info.get("error")
        ]
        if errors:
            print(
                "ERROR comprobando fuentes: "
                + "; ".join("%s: %s" % item for item in errors),
                file=sys.stderr,
            )
            return 1
        if not upstream["changed"]:
            print(
                "Sin cambios en las fuentes (NIST/Wikipedia). No se tocó ningún archivo. "
                "Usa --force para reconstruir o edita la curaduría y ejecuta "
                "scripts/build_acronym_domain.py."
            )
            return 0

    old_index = _load_entries(base / INDEX_REL)
    old_domain = _load_entries(base / DOMAIN_REL)
    try:
        bundle = build_bundle(base, offline=args.offline, timeout=args.timeout, now=now)
    except domain_builder.CurationError as exc:
        report = {
            "schema": 1,
            "checked_at": now,
            "status": "error",
            "error": str(exc),
        }
        write_report(base, report)
        print("ERROR de curaduría: %s" % exc, file=sys.stderr)
        return 1
    except common.SourceError as exc:
        print("ERROR: %s" % exc, file=sys.stderr)
        return 1

    included_keys = set(bundle["domain_report"]["included_keys"])
    pending = sum(
        1 for row in bundle["revision"] if row.get("sigla") not in included_keys
    )
    report = _build_report(
        base,
        bundle,
        old_index=old_index,
        old_domain=old_domain,
        upstream=upstream,
        now=now,
        pending=pending,
    )
    pending = write_bundle(base, bundle)
    report["review_pending"] = pending
    write_report(base, report)
    print(render_report_text(report), end="")
    return 0


def _load_entries(path: Path) -> dict:
    payload = domain_builder.read_json(path)
    entries = payload.get("entries", {}) if isinstance(payload, dict) else {}
    return entries if isinstance(entries, dict) else {}


if __name__ == "__main__":
    raise SystemExit(main())
