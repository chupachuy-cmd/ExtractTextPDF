"""Escanea todos los PDFs y actualiza la base de siglas/acrónimos.

Genera:
    acronyms/global.json       entradas globales (proposed/candidate/ambiguous)
    acronyms/by_book.json      inventario por obra
    acronyms/candidates.csv    listado para revisión
    INFORME_SIGLAS_PDFS.md     resumen del escaneo

No publica nada: las entradas quedan en estado ``proposed`` o ``candidate``.
La revisión humana las pasa a ``approved``.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import sys
import unicodedata
from collections import Counter
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path

import pymupdf

try:  # pragma: no cover - depende del entorno
    from wordfreq import zipf_frequency
except Exception:  # noqa: BLE001
    zipf_frequency = None

ROOT = Path(__file__).resolve().parent.parent
ACR_TOKEN = r"[A-ZÁÉÍÓÚÜÑ][A-Z0-9ÁÉÍÓÚÜÑ&.\-]{1,}"
ACR_RE = re.compile(rf"\b({ACR_TOKEN})\b")
DEF_AFTER = re.compile(rf"(?P<exp>[A-ZÁÉÍÓÚÜÑ][^()\n]{{8,180}}?)\s*\((?P<acr>{ACR_TOKEN})\)")
DEF_BEFORE = re.compile(rf"\b(?P<acr>{ACR_TOKEN})\s*\((?P<exp>[^()\n]{{8,180}})\)")
DEF_COLON = re.compile(rf"^\s*(?P<acr>{ACR_TOKEN})\s*[:\-–]\s*(?P<exp>[^\n]{{8,180}})$")
STOP = {
    "EL", "LA", "LOS", "LAS", "UN", "UNA", "UNOS", "UNAS", "DE", "DEL", "Y", "O",
    "EN", "CON", "POR", "PARA", "QUE", "SE", "SU", "SUS", "AL", "LO", "ES", "SON",
    "NO", "SI", "MÁS", "PERO", "COMO", "ESTE", "ESTA", "ESTO", "ESTOS", "ESTAS",
    "RESUMEN", "INTRODUCCIÓN", "INTRODUCCION", "CONCLUSIÓN", "CONCLUSION",
    "REFERENCIAS", "BIBLIOGRAFÍA", "BIBLIOGRAFIA", "ANEXO", "ANEXOS",
    "CAPÍTULO", "CAPITULO", "TABLA", "FIGURA", "FUENTE", "PÁGINA", "PAGINA",
    "MÉXICO", "MEXICO", "ISBN", "ISSN", "DOI", "ORCID", "URL", "HTTP", "HTTPS",
    "PDF", "HTML", "EPUB", "XML", "CSS", "PNG", "JPG", "JPEG",
    "I", "II", "III", "IV", "V", "VI", "VII", "VIII", "IX", "X", "XI", "XII",
    "XIII", "XIV", "XV", "XVI", "XVII", "XVIII", "XIX", "XX", "XXI",
    "KG", "KM", "CM", "MM", "MW", "KW", "HZ", "MHZ", "GHZ", "ML", "MG", "µG",
    "CO2", "H2O", "N2O", "CH4", "O2", "N2", "SO2", "NO2",
}
IDENTIFIERS = {"ORCID", "DOI", "ISBN", "ISSN", "URL", "HTTP", "HTTPS", "PDF", "HTML", "EPUB", "XML"}
BAD_EXP = re.compile(r"https?://|www\.|@|doi\.org|\?\?")
STOP_LEAD = {
    "de", "del", "la", "el", "los", "las", "y", "e", "o", "u", "en", "con",
    "para", "por", "al", "un", "una", "unos", "unas", "como", "que", "se",
    "su", "sus", "este", "esta", "estos", "estas", "desde", "hasta", "entre",
    "introducción", "introduccion", "resumen", "capítulo", "capitulo", "tabla",
    "figura", "anexo", "referencias", "conclusión", "conclusion", "presentación",
    "presentacion", "prólogo", "prologo",
}


def _ascii(value: str) -> str:
    return "".join(
        c for c in unicodedata.normalize("NFD", value) if unicodedata.category(c) != "Mn"
    )


def _clean(value: str) -> str:
    value = (value or "").replace("\u00ad", "").replace("\u200b", "")
    value = re.sub(r"(\w)-\s*\n\s*(\w)", r"\1\2", value)
    value = re.sub(r"\s+", " ", value).strip(" \t\n.,;:\"'“”")
    return value


def _lcs(a: str, b: str) -> int:
    """Longitud de la subsecuencia común más larga."""
    prev = [0] * (len(b) + 1)
    for ca in a:
        cur = [0]
        for j, cb in enumerate(b, 1):
            cur.append(prev[j - 1] + 1 if ca == cb else max(prev[j], cur[-1]))
        prev = cur
    return prev[-1]


def _initials_score(acronym: str, expansion: str) -> float:
    letters = re.sub(r"[^A-Z0-9]", "", _ascii(acronym).upper())
    words = re.findall(r"[A-Za-zÁÉÍÓÚÜÑáéíóúüñ]+", expansion)
    initials = "".join(_ascii(word)[0].upper() for word in words if word)
    if not letters or not initials:
        return 0.0
    return _lcs(letters, initials) / len(letters)


def _best_suffix(acronym: str, expansion: str) -> tuple[str, float]:
    """Busca el sufijo más corto que explica la sigla.

    Evita capturar una frase entera cuando la definición real es el sintagma
    inmediatamente anterior al paréntesis.
    """
    words = _clean(expansion).split()
    if not words:
        return expansion, 0.0
    best = (expansion, _initials_score(acronym, expansion))
    for size in range(2, min(len(words), 10) + 1):
        suffix = " ".join(words[-size:])
        score = _initials_score(acronym, suffix)
        if score >= 0.75 and (
            score > best[1] or (score == best[1] and len(suffix) < len(best[0]))
        ):
            best = (suffix, score)
    return best


def _strip_leading_stops(expansion: str) -> str:
    expansion = re.sub(r"^\s*(?:\d+[.)]|[-•●▪])\s*", "", expansion)
    words = expansion.split()
    while len(words) > 1 and _ascii(words[0]).lower() in STOP_LEAD:
        words = words[1:]
    return " ".join(words)


def _suffix_ok(expansion: str) -> bool:
    """Evita expansiones de una sola palabra genérica ('salud')."""
    return len(expansion) >= 8 and (
        len(expansion.split()) >= 2 or "-" in expansion
    )


def _valid_definition(acronym: str, expansion: str) -> tuple[bool, str]:
    acronym = _clean(acronym).upper().strip(".-")
    expansion = _clean(expansion)
    if len(acronym) < 2 or len(acronym) > 12:
        return False, "sigla de longitud no válida"
    if acronym in STOP or acronym in IDENTIFIERS:
        return False, "palabra común o identificador"
    if not re.search(r"[A-ZÁÉÍÓÚÜÑ]{2}", acronym):
        return False, "sin dos mayúsculas"
    if len(expansion) < 8 or len(expansion) > 180:
        return False, "expansión de longitud no válida"
    if BAD_EXP.search(expansion):
        return False, "expansión con URL/DOI/correo"
    if expansion.upper() == acronym:
        return False, "expansión igual a la sigla"
    if len(expansion.split()) > 12:
        return False, "expansión demasiado larga"
    _suffix, score = _best_suffix(acronym, expansion)
    if score < 0.75:
        return False, "iniciales no coincidentes (%.2f)" % score
    return True, "ok"


def _token_ok(token: str) -> bool:
    token = token.strip(".-")
    if len(token) < 2 or len(token) > 14:
        return False
    if token in STOP or token in IDENTIFIERS:
        return False
    if sum(1 for c in token if c.isupper()) < 2:
        return False
    if token.isdigit():
        return False
    if token.startswith(("HTTP", "WWW", "BY-")):
        return False
    if "." in token and token not in {"S.A", "C.V", "EE.UU", "U.S"}:
        return False
    return True


def _join_uppercase_breaks(text: str) -> str:
    """Une palabras en mayúsculas partidas por salto de línea.

    Ejemplo: ``DEMOCRATIZACI\\nÓN`` → ``DEMOCRATIZACIÓN``. No une palabras
    completas como ``UNAM`` + ``LA``.
    """
    lines = text.splitlines()
    merged: list[str] = []
    for line in lines:
        if merged and line.strip():
            prev = merged[-1].rstrip()
            prev_words = prev.split()
            first, _, rest = line.strip().partition(" ")
            if (
                prev_words
                and first.isupper()
                and 1 <= len(first) <= 4
                and len(prev_words[-1]) >= 5
                and prev_words[-1].isupper()
                and first not in STOP
                and not prev.endswith((".", ",", ":", ";", "?", "!"))
            ):
                merged[-1] = prev + first + (" " + rest if rest else "")
                continue
        merged.append(line)
    return "\n".join(merged)


@lru_cache(maxsize=20000)
def _freq(word: str) -> float:
    if zipf_frequency is None or not word:
        return 0.0
    return max(zipf_frequency(word.lower(), "es"), zipf_frequency(word.lower(), "en"))


def _should_join_lines(prev: str, line: str) -> bool:
    prev = prev.rstrip()
    line = line.strip()
    if not prev or not line or prev.endswith((".", ",", ":", ";", "?", "!")):
        return False
    last = prev.split()[-1] if prev.split() else ""
    first = line.split()[0] if line.split() else ""
    if not last.isalpha() or not first.isalpha():
        return False
    if len(last) < 2 or len(first) < 2 or len(last) > 14 or len(first) > 14:
        return False
    joined = last + first
    score = _freq(joined)
    if score < 2.5:
        return False
    return score > max(_freq(last), _freq(first)) + 0.8


def _join_split_words_in_line(line: str) -> str:
    """Une palabras separadas por un espacio espurio dentro de la línea."""
    words = line.split()
    if len(words) < 2:
        return line
    out: list[str] = []
    index = 0
    while index < len(words):
        if index + 1 < len(words):
            left = words[index]
            right = words[index + 1]
            if (
                left.isalpha()
                and right.isalpha()
                and 2 <= len(left) <= 12
                and 2 <= len(right) <= 12
            ):
                joined = left + right
                score = _freq(joined)
                if score >= 2.5 and score > max(_freq(left), _freq(right)) + 0.8:
                    out.append(joined)
                    index += 2
                    continue
        out.append(words[index])
        index += 1
    return " ".join(out)


def _join_broken_words(text: str) -> str:
    """Une palabras partidas por salto de línea o por espacio espurio."""
    lines = text.splitlines()
    merged: list[str] = []
    for line in lines:
        if merged and _should_join_lines(merged[-1], line):
            merged[-1] = merged[-1].rstrip() + line.strip()
        else:
            merged.append(line)
    return "\n".join(_join_split_words_in_line(line) for line in merged)


def _is_letter_spaced(line: str) -> bool:
    """Detecta versalitas con tracking: 'L O S   E S T U D I O S'."""
    words = [w for w in line.split() if w]
    if len(words) < 4:
        return False
    singles = sum(1 for w in words if len(w) == 1 and w.isalpha() and w.isupper())
    return singles >= 2 and singles / len(words) >= 0.15


def _is_noise_line(line: str) -> bool:
    """Descarta titulares, índices y versalitas con tracking."""
    if _is_letter_spaced(line):
        return True
    words = [word for word in line.split() if any(char.isalpha() for char in word)]
    letters = [char for char in line if char.isalpha()]
    if words and all(word.isupper() for word in words) and len(words) <= 5:
        return True
    if len(letters) >= 8:
        upper = sum(1 for char in letters if char.isupper())
        if upper / len(letters) >= 0.9:
            return True
    return False


def _definitions(text: str) -> list[tuple[str, str, float]]:
    raw_lines = [line for line in text.splitlines() if not _is_noise_line(line)]
    raw = "\n".join(raw_lines)
    text = re.sub(r"(\w)-\s*\n\s*(\w)", r"\1\2", raw)
    text = re.sub(r"\s+", " ", text)
    found: list[tuple[str, str, float]] = []
    seen: set[tuple[str, str]] = set()
    patterns = [DEF_AFTER, DEF_BEFORE]
    for pattern in patterns:
        for match in pattern.finditer(text):
            acronym = _clean(match.group("acr")).upper().strip(".-")
            expansion = match.group("exp")
            ok, _reason = _valid_definition(acronym, expansion)
            if not ok:
                continue
            suffix, score = _best_suffix(acronym, expansion)
            suffix = _join_split_words_in_line(_strip_leading_stops(suffix))
            if not _suffix_ok(suffix):
                continue
            key = (acronym, _clean(suffix).lower())
            if key in seen:
                continue
            seen.add(key)
            found.append((acronym, _clean(suffix), score))
    for line in raw.splitlines():
        match = DEF_COLON.match(line.strip())
        if not match:
            continue
        acronym = _clean(match.group("acr")).upper().strip(".-")
        expansion = match.group("exp")
        ok, _reason = _valid_definition(acronym, expansion)
        if not ok:
            continue
        suffix, score = _best_suffix(acronym, expansion)
        suffix = _join_split_words_in_line(_strip_leading_stops(suffix))
        if not _suffix_ok(suffix):
            continue
        key = (acronym, _clean(suffix).lower())
        if key in seen:
            continue
        seen.add(key)
        found.append((acronym, _clean(suffix), score))
    return found


def _text_for_page(page) -> str:
    try:
        return page.get_text("text")
    except Exception:
        return ""


def _scan_pdf(path: Path, max_pages: int | None = None) -> dict:
    doc = pymupdf.open(path)
    try:
        pages = doc.page_count if not max_pages else min(doc.page_count, max_pages)
        tokens: Counter = Counter()
        first_pages: dict[str, int] = {}
        definitions: list[dict] = []
        examples: dict[str, str] = {}
        for index in range(pages):
            text = _join_broken_words(_text_for_page(doc[index]))
            text = _join_uppercase_breaks(text)
            if not text:
                continue
            page_number = index + 1
            for acronym, expansion, score in _definitions(text):
                definitions.append(
                    {
                        "acronym": acronym,
                        "expansion": expansion,
                        "page": page_number,
                        "score": round(score, 2),
                    }
                )
            for line in text.splitlines():
                if _is_noise_line(line):
                    continue
                for match in ACR_RE.finditer(line):
                    token = match.group(1).strip(".-")
                    if not _token_ok(token):
                        continue
                    tokens[token] += 1
                    first_pages.setdefault(token, page_number)
                    if token not in examples:
                        start = max(0, match.start() - 70)
                        end = min(len(line), match.end() + 90)
                        examples[token] = _clean(line[start:end])
        return {
            "path": str(path.relative_to(ROOT)) if path.is_relative_to(ROOT) else str(path),
            "pages": pages,
            "tokens": dict(tokens),
            "first_pages": first_pages,
            "definitions": definitions,
            "examples": examples,
        }
    finally:
        doc.close()


def _dedupe_paths(paths: list[Path]) -> list[Path]:
    seen: dict[str, Path] = {}
    unique: list[Path] = []
    for path in paths:
        try:
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
        except Exception:
            continue
        if digest in seen:
            continue
        seen[digest] = path
        unique.append(path)
    return unique


def _collect_entries(books: dict[str, dict], min_occurrences: int) -> dict[str, dict]:
    entries: dict[str, dict] = {}
    for book_name, book in books.items():
        for acronym, count in book["tokens"].items():
            entry = entries.setdefault(
                acronym,
                {
                    "expansion": "",
                    "type": "sigla",
                    "language": "",
                    "category": "",
                    "scope": "global",
                    "status": "candidate",
                    "source": "scan_all_pdfs",
                    "source_url": "",
                    "occurrences": 0,
                    "books": [],
                    "first_page": None,
                    "confidence": 0.0,
                    "expansions": {},
                    "examples": [],
                    "notes": "Generado por escaneo; revisar.",
                },
            )
            entry["occurrences"] += count
            if book_name not in entry["books"]:
                entry["books"].append(book_name)
            if entry["first_page"] is None:
                entry["first_page"] = book.get("first_pages", {}).get(acronym, 1)
            if count and acronym in book["examples"]:
                example = book["examples"][acronym]
                if example not in entry["examples"] and len(entry["examples"]) < 2:
                    entry["examples"].append(example)
        for definition in book["definitions"]:
            acronym = definition["acronym"]
            entry = entries.setdefault(
                acronym,
                {
                    "expansion": "",
                    "type": "sigla",
                    "language": "",
                    "category": "",
                    "scope": "global",
                    "status": "candidate",
                    "source": "scan_all_pdfs",
                    "source_url": "",
                    "occurrences": 0,
                    "books": [],
                    "first_page": definition["page"],
                    "confidence": 0.0,
                    "expansions": {},
                    "examples": [],
                    "notes": "Generado por escaneo; revisar.",
                },
            )
            key = _clean(definition["expansion"]).lower()
            slot = entry["expansions"].setdefault(
                key, {"text": definition["expansion"], "count": 0}
            )
            slot["count"] += 1
            if book_name not in entry["books"]:
                entry["books"].append(book_name)

    result: dict[str, dict] = {}
    for acronym, entry in entries.items():
        if not entry["occurrences"] and not entry["expansions"]:
            continue
        if entry["occurrences"] < min_occurrences and not entry["expansions"]:
            continue
        expansions = entry.pop("expansions")
        if expansions:
            best = max(expansions.values(), key=lambda item: item["count"])
            entry["expansion"] = best["text"]
            entry["confidence"] = round(min(0.95, 0.55 + best["count"] * 0.05), 2)
            if len(expansions) > 1:
                entry["status"] = "ambiguous"
                entry["notes"] = "Varias expansiones: " + " | ".join(
                    f"{item['text']} ({item['count']})"
                    for item in sorted(
                        expansions.values(), key=lambda item: -item["count"]
                    )[:5]
                )
            else:
                entry["status"] = "proposed"
        else:
            entry["confidence"] = 0.3
            entry["status"] = "candidate"
        entry["books"] = sorted(entry["books"])
        entry["book_count"] = len(entry["books"])
        result[acronym] = entry
    return result


def _write_outputs(books: dict[str, dict], entries: dict[str, dict], out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    generated = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    global_payload = {
        "version": 1,
        "generated_at": generated,
        "generated_by": "scripts/scan_acronyms.py",
        "review_required": True,
        "count": len(entries),
        "entries": entries,
    }
    (out_dir / "global.json").write_text(
        json.dumps(global_payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (out_dir / "by_book.json").write_text(
        json.dumps(
            {
                "generated_at": generated,
                "books": {
                    name: {
                        "path": book["path"],
                        "pages": book["pages"],
                        "definitions": book["definitions"],
                        "top_tokens": Counter(book["tokens"]).most_common(60),
                    }
                    for name, book in books.items()
                },
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    with (out_dir / "candidates.csv").open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            [
                "sigla",
                "estado",
                "expansion",
                "confianza",
                "ocurrencias",
                "obras",
                "primera_pagina",
                "ejemplo",
            ]
        )
        for acronym, entry in sorted(
            entries.items(), key=lambda item: (-item[1]["occurrences"], item[0])
        ):
            writer.writerow(
                [
                    acronym,
                    entry["status"],
                    entry["expansion"],
                    entry["confidence"],
                    entry["occurrences"],
                    entry["book_count"],
                    entry["first_page"],
                    (entry["examples"][0] if entry["examples"] else "")[:180],
                ]
            )

    proposed = [e for e in entries.values() if e["status"] == "proposed"]
    ambiguous = [e for e in entries.values() if e["status"] == "ambiguous"]
    candidates = [e for e in entries.values() if e["status"] == "candidate"]
    top = sorted(entries.items(), key=lambda item: -item[1]["occurrences"])[:40]
    report = [
        "# Informe · escaneo de siglas en todos los PDFs",
        "",
        f"**Generado:** {generated}",
        f"**Obras escaneadas:** {len(books)}",
        f"**Entradas:** {len(entries)}",
        f"**Propuestas:** {len(proposed)} · **Ambigüedades:** {len(ambiguous)} · **Candidatas:** {len(candidates)}",
        "",
        "Las entradas quedan en `proposed`, `ambiguous` o `candidate`; ninguna se",
        "publica hasta revisión humana.",
        "",
        "## Top por ocurrencias",
        "",
        "| Sigla | Expansión | Estado | Ocurrencias | Obras |",
        "|---|---|---|---:|---:|",
    ]
    for acronym, entry in top:
        report.append(
            "| `%s` | %s | %s | %d | %d |"
            % (
                acronym,
                entry["expansion"] or "—",
                entry["status"],
                entry["occurrences"],
                entry["book_count"],
            )
        )
    report.extend(
        [
            "",
            "## Definiciones encontradas",
            "",
            "| Sigla | Expansión | Ocurrencias | Obras |",
            "|---|---|---:|---:|",
        ]
    )
    for acronym, entry in sorted(
        ((a, e) for a, e in entries.items() if e["expansion"]),
        key=lambda item: -item[1]["occurrences"],
    )[:80]:
        report.append(
            "| `%s` | %s | %d | %d |"
            % (acronym, entry["expansion"], entry["occurrences"], entry["book_count"])
        )
    report.extend(
        [
            "",
            "## Siguiente paso",
            "",
            "1. Revisar `acronyms/candidates.csv`, empezando por `proposed`.",
            "2. Confirmar cada expansión contra la obra o una fuente oficial.",
            "3. Pasar a `approved` las entradas verificadas.",
            "4. Promocionar a `domains/` o `global.json` solo las estables.",
            "",
        ]
    )
    (ROOT / "INFORME_SIGLAS_PDFS.md").write_text("\n".join(report), encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--roots", nargs="+", default=[".", "ccpdfs"])
    parser.add_argument("--out", type=Path, default=Path("acronyms"))
    parser.add_argument("--max-pages", type=int, default=None)
    parser.add_argument("--max-files", type=int, default=None)
    parser.add_argument("--min-occurrences", type=int, default=3)
    args = parser.parse_args()

    paths: list[Path] = []
    for root in args.roots:
        base = ROOT / root
        if base.is_dir():
            paths.extend(sorted(base.glob("*.pdf")))
    if args.max_files:
        paths = paths[: args.max_files]
    unique = _dedupe_paths(paths)
    print(f"PDFs encontrados: {len(paths)}; únicos: {len(unique)}", flush=True)

    books: dict[str, dict] = {}
    for index, path in enumerate(unique, 1):
        try:
            data = _scan_pdf(path, args.max_pages)
        except Exception as exc:  # noqa: BLE001
            print(f"  ERROR {path.name}: {exc}", flush=True)
            continue
        books[data["path"]] = data
        print(
            f"  [{index}/{len(unique)}] {path.name}: "
            f"{len(data['tokens'])} siglas, {len(data['definitions'])} definiciones",
            flush=True,
        )
    entries = _collect_entries(books, args.min_occurrences)
    _write_outputs(books, entries, ROOT / args.out)
    print(f"Entradas: {len(entries)} -> {args.out / 'global.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
