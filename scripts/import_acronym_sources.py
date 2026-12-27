"""Importa fuentes externas de siglas y genera los índices de la Fase 1.

Fuentes:
    * ``nist-csrc``: export JSON oficial del Glossary del NIST CSRC.
    * ``wikipedia-it``: tabla wikitexto de
      ``List of information technology initialisms`` (Wikipedia, CC BY-SA 4.0).

Uso::

    python scripts/import_acronym_sources.py --source all
    python scripts/import_acronym_sources.py --source nist --offline
    python scripts/import_acronym_sources.py --source all --update-lock

Salidas (dentro de ``acronyms/``)::

    sources/nist-csrc.lock.json          procedencia y hash del export NIST
    sources/wikipedia-it.lock.json       revid, hash y atribución CC BY-SA
    nist/glossary.json                   todos los términos + definiciones + fuentes
    nist/acronyms.json                   siglas NIST con candidatos normalizados
    wiki/initialisms.json                siglas de Wikipedia normalizadas
    external/acronyms_index.json         índice fusionado con estado y confianza
    external/revision.csv                cola de revisión (ambiguas y conflictos)

No modifica ``acronyms/global.json`` ni ``acronyms/domains/``: activar entradas
en el marcado del EPUB es trabajo de la Fase 2/3.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from acronym_sources import common, nist_csrc, wikipedia_it

ROOT = Path(__file__).resolve().parent.parent


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Importa NIST CSRC Glossary y Wikipedia IT initialisms."
    )
    parser.add_argument(
        "--source",
        choices=("nist", "wikipedia", "all"),
        default="all",
        help="Fuente a importar (por defecto, ambas).",
    )
    parser.add_argument(
        "--offline",
        action="store_true",
        help="Usa la caché local sin descargar (verifica contra el lock).",
    )
    parser.add_argument(
        "--update-lock",
        action="store_true",
        help="Acepta cambios remotos y reescribe el lock (no usar en CI).",
    )
    parser.add_argument(
        "--acronyms-dir",
        default=str(ROOT / "acronyms"),
        help="Carpeta de la base de siglas (por defecto, acronyms/).",
    )
    parser.add_argument("--timeout", type=int, default=60)
    return parser.parse_args(argv)


def _run_nist(acronyms_dir: Path, args: argparse.Namespace, now: str) -> dict:
    result = nist_csrc.run(
        acronyms_dir,
        offline=args.offline,
        update_lock=args.update_lock,
        timeout=args.timeout,
    )
    lock = result["lock"]
    parsed = result["parsed"]
    entries = parsed["entries"]
    terms = parsed["terms"]
    common.write_json_if_changed(acronyms_dir / nist_csrc.LOCK_REL, lock)
    common.write_json_if_changed(
        acronyms_dir / "nist" / "glossary.json",
        {
            "schema": 1,
            "source": nist_csrc.SOURCE,
            "generated_at": now,
            "generated_by": "scripts/import_acronym_sources.py",
            "lock": lock,
            "count": len(terms),
            "terms": terms,
        },
    )
    common.write_json_if_changed(
        acronyms_dir / "nist" / "acronyms.json",
        {
            "schema": 1,
            "source": nist_csrc.SOURCE,
            "generated_at": now,
            "generated_by": "scripts/import_acronym_sources.py",
            "lock": lock,
            "count": len(entries),
            "stats": nist_csrc.stats(entries),
            "entries": entries,
        },
    )
    return {"lock": lock, "terms": len(terms), "entries": len(entries)}


def _run_wikipedia(acronyms_dir: Path, args: argparse.Namespace, now: str) -> dict:
    result = wikipedia_it.run(
        acronyms_dir,
        offline=args.offline,
        update_lock=args.update_lock,
        timeout=args.timeout,
    )
    lock = result["lock"]
    parsed = result["parsed"]
    entries = parsed["entries"]
    common.write_json_if_changed(acronyms_dir / wikipedia_it.LOCK_REL, lock)
    common.write_json_if_changed(
        acronyms_dir / "wiki" / "initialisms.json",
        {
            "schema": 1,
            "source": wikipedia_it.SOURCE,
            "generated_at": now,
            "generated_by": "scripts/import_acronym_sources.py",
            "lock": lock,
            "license": wikipedia_it.LICENSE,
            "license_url": wikipedia_it.LICENSE_URL,
            "attribution": lock.get("attribution", ""),
            "count": len(entries),
            "stats": parsed["stats"],
            "entries": entries,
        },
    )
    return {"lock": lock, "stats": parsed["stats"], "entries": len(entries)}


def _read_lock(acronyms_dir: Path, relative: Path) -> dict | None:
    path = acronyms_dir / relative
    if not path.is_file():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return payload if isinstance(payload, dict) else None


def _read_entries(path: Path) -> dict:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    entries = payload.get("entries", {}) if isinstance(payload, dict) else {}
    return entries if isinstance(entries, dict) else {}


def merge_outputs(acronyms_dir: Path, now: str) -> dict:
    source_entries: dict[str, dict[str, dict]] = {}
    nist_entries = _read_entries(acronyms_dir / "nist" / "acronyms.json")
    if nist_entries:
        source_entries[nist_csrc.SOURCE] = nist_entries
    wiki_entries = _read_entries(acronyms_dir / "wiki" / "initialisms.json")
    if wiki_entries:
        source_entries[wikipedia_it.SOURCE] = wiki_entries

    existing = common.load_existing_approved(acronyms_dir, include_domains=False)
    merged, revision = common.build_merged_index(source_entries, existing, now)
    counts = common.revision_counts(merged)

    sources_meta: dict[str, dict] = {}
    for name, relative in (
        (nist_csrc.SOURCE, nist_csrc.LOCK_REL),
        (wikipedia_it.SOURCE, wikipedia_it.LOCK_REL),
    ):
        lock = _read_lock(acronyms_dir, relative)
        if lock is not None:
            sources_meta[name] = lock

    common.write_json_if_changed(
        acronyms_dir / "external" / "acronyms_index.json",
        {
            "schema": 1,
            "generated_at": now,
            "generated_by": "scripts/import_acronym_sources.py",
            "policy": (
                "Índice externo de Fase 1: no modifica acronyms/global.json "
                "ni acronyms/domains/."
            ),
            "counts": counts,
            "sources": sources_meta,
            "entries": merged,
        },
    )
    common.write_revision_csv(acronyms_dir / "external" / "revision.csv", revision)
    return {"counts": counts, "total": len(merged), "revision": len(revision)}


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    acronyms_dir = Path(args.acronyms_dir).resolve()
    now = common.utc_now()
    try:
        if args.source in ("nist", "all"):
            nist_info = _run_nist(acronyms_dir, args, now)
            print(
                "NIST: %d términos, %d siglas -> %s"
                % (
                    nist_info["terms"],
                    nist_info["entries"],
                    acronyms_dir / "nist",
                )
            )
        if args.source in ("wikipedia", "all"):
            wiki_info = _run_wikipedia(acronyms_dir, args, now)
            print(
                "Wikipedia: %d siglas (filas usadas: %d) -> %s"
                % (
                    wiki_info["entries"],
                    wiki_info["stats"].get("rows_used", 0),
                    acronyms_dir / "wiki",
                )
            )
        merged_info = merge_outputs(acronyms_dir, now)
        print(
            "Índice fusionado: %d siglas %s; revisión: %d filas -> %s"
            % (
                merged_info["total"],
                merged_info["counts"],
                merged_info["revision"],
                acronyms_dir / "external",
            )
        )
    except common.SourceError as exc:
        print("ERROR: %s" % exc, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
