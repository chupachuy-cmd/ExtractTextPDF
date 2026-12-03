"""Reporte de portadillas de sección detectadas en una carpeta de PDFs.

Fase 1 del PLAN_SECCIONES_HTML.md: no genera HTML todavía. Recorre los PDFs,
aplica `extractor.detect_section_dividers` y escribe un JSON y un CSV con la
etiqueta, el título, la página y los tamaños tipográficos de cada portadilla.

Uso:
    python scripts/report_sections.py
    python scripts/report_sections.py --pdfs ccpdfs --json secciones.json
    python scripts/report_sections.py --solo-con-secciones
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pymupdf  # noqa: E402

from extractor import detect_section_dividers  # noqa: E402
from normalizer import mupdf_quiet  # noqa: E402

# La consola de Windows suele usar cp1252; los títulos traen acentos.
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:  # noqa: BLE001
    pass

CSV_FIELDS = (
    "archivo",
    "paginas",
    "tipo",
    "etiqueta",
    "numero",
    "titulo",
    "pagina_pdf",
    "tam_etiqueta",
    "tam_titulo",
)


def _pdfs(folder: Path):
    return sorted(p for p in folder.glob("*.pdf") if p.is_file())


def scan_folder(folder: Path):
    """Devuelve (libros, errores) con las portadillas de cada PDF."""
    books = []
    errors = []
    for path in _pdfs(folder):
        try:
            with mupdf_quiet():
                doc = pymupdf.open(path)
                try:
                    dividers = detect_section_dividers(doc)
                    pages = doc.page_count
                finally:
                    doc.close()
        except Exception as exc:  # noqa: BLE001
            errors.append({"archivo": path.name, "error": str(exc)})
            continue
        books.append({
            "archivo": path.name,
            "paginas": pages,
            "portadillas": dividers,
        })
    return books, errors


def write_json(path: Path, folder: Path, books, errors):
    payload = {
        "generado": datetime.now().isoformat(timespec="seconds"),
        "carpeta": str(folder),
        "total_pdfs": len(books) + len(errors),
        "pdfs_con_secciones": sum(1 for b in books if b["portadillas"]),
        "total_portadillas": sum(len(b["portadillas"]) for b in books),
        "libros": books,
        "errores": errors,
    }
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def write_csv(path: Path, books):
    # BOM para que Excel abra los acentos correctamente (misma convención que
    # los CSV de auditoría del repositorio).
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=CSV_FIELDS)
        writer.writeheader()
        for book in books:
            for divider in book["portadillas"]:
                writer.writerow({
                    "archivo": book["archivo"],
                    "paginas": book["paginas"],
                    "tipo": divider["kind"],
                    "etiqueta": divider["label"],
                    "numero": divider["number"],
                    "titulo": divider["title"],
                    "pagina_pdf": divider["page_number"],
                    "tam_etiqueta": divider["label_size"],
                    "tam_titulo": divider["title_size"],
                })


def print_summary(books, errors, only_with_sections):
    with_sections = [b for b in books if b["portadillas"]]
    total = sum(len(b["portadillas"]) for b in books)
    print("PDFs revisados: %d" % (len(books) + len(errors)))
    print("PDFs con portadillas: %d" % len(with_sections))
    print("Portadillas detectadas: %d" % total)
    if errors:
        print("PDFs con error: %d" % len(errors))
        for error in errors:
            print("  ! %s: %s" % (error["archivo"], error["error"]))
    print()
    for book in with_sections:
        print("%s (%d págs.)" % (book["archivo"], book["paginas"]))
        for index, divider in enumerate(book["portadillas"], 1):
            print("  %2d  pág. %-4d  %s — %s" % (
                index,
                divider["page_number"],
                divider["label"],
                divider["title"],
            ))
    if not only_with_sections:
        empty = len(books) - len(with_sections)
        print("\nSin portadillas: %d PDFs" % empty)


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Detecta portadillas de sección en los PDFs de una carpeta."
    )
    parser.add_argument(
        "--pdfs",
        default=str(ROOT / "ccpdfs"),
        help="Carpeta con PDFs (por defecto: ccpdfs).",
    )
    parser.add_argument(
        "--json",
        default=str(ROOT / "secciones_reporte.json"),
        help="Ruta del JSON de salida.",
    )
    parser.add_argument(
        "--csv",
        default=str(ROOT / "secciones_reporte.csv"),
        help="Ruta del CSV de salida.",
    )
    parser.add_argument(
        "--solo-con-secciones",
        action="store_true",
        help="No lista los PDFs sin portadillas en la consola.",
    )
    parser.add_argument(
        "--sin-archivos",
        action="store_true",
        help="Solo imprime el resumen; no escribe JSON ni CSV.",
    )
    args = parser.parse_args(argv)

    folder = Path(args.pdfs)
    if not folder.is_dir():
        parser.error("No existe la carpeta: %s" % folder)

    books, errors = scan_folder(folder)
    print_summary(books, errors, args.solo_con_secciones)

    if not args.sin_archivos:
        write_json(Path(args.json), folder, books, errors)
        write_csv(Path(args.csv), books)
        print("\nJSON: %s" % args.json)
        print("CSV:  %s" % args.csv)

    return 0 if not errors else 1


if __name__ == "__main__":
    raise SystemExit(main())
