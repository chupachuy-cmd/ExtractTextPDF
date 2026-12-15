"""Exporta la base de siglas a JSON legible para revisión o intercambio."""

from __future__ import annotations

import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DB = ROOT / "acronyms" / "global.json"
FOUND = ROOT / "acronyms" / "siglas_encontradas.json"
APPROVED = ROOT / "acronyms" / "siglas_aprobadas.json"


def _row(acronym: str, entry: dict) -> dict:
    return {
        "sigla": acronym,
        "expansion": entry.get("expansion", ""),
        "estado": entry.get("status", ""),
        "tipo": entry.get("type", ""),
        "idioma": entry.get("language", ""),
        "categoria": entry.get("category", ""),
        "ocurrencias": entry.get("occurrences", 0),
        "obras": entry.get("book_count", len(entry.get("books", []))),
        "primera_pagina": entry.get("first_page"),
        "confianza": entry.get("confidence", 0),
        "fuente": entry.get("source", ""),
        "fuente_url": entry.get("source_url", ""),
        "glosario": entry.get("glossary", False),
        "notas": entry.get("notes", ""),
    }


def main() -> int:
    data = json.loads(DB.read_text(encoding="utf-8"))
    entries = data["entries"]
    rows = [_row(key, entry) for key, entry in entries.items()]
    rows.sort(key=lambda row: (-row["ocurrencias"], row["sigla"].upper()))
    counts = Counter(entry["status"] for entry in entries.values())
    generated = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    payload = {
        "generated_at": generated,
        "source": "acronyms/global.json",
        "total": len(rows),
        "por_estado": dict(counts),
        "siglas": rows,
    }
    FOUND.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    approved = [row for row in rows if row["estado"] == "approved"]
    APPROVED.write_text(
        json.dumps(
            {
                "generated_at": generated,
                "total": len(approved),
                "siglas": approved,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    print(f"Siglas encontradas: {len(rows)} -> {FOUND}")
    print(f"Siglas aprobadas: {len(approved)} -> {APPROVED}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
