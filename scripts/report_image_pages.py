"""Reporte de páginas-lámina detectadas en una carpeta de PDFs.

Recorre los PDFs, aplica ``normalizer.detect_image_page`` y escribe un JSON y
un CSV con la página, la cobertura de imagen, el pie/fuente y el tamaño máximo
de letra. Sirve para revisar la regla antes/después de integrar la extracción.

La regla busca páginas dominadas por una imagen (foto, escaneo, mapa o cuadro)
que no tienen un pie "Figura N" —esos ya los maneja el detector de figuras— y
cuyo texto restante es breve (<= 3 líneas, <= 10,5 pt). Para el reporte se
omiten las primeras 8 páginas y la última de cada PDF, que suelen ser portada,
páginas de título y contraportada.

Uso:
    python scripts/report_image_pages.py
    python scripts/report_image_pages.py --pdfs ccpdfs --json laminas.json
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

from normalizer import detect_image_page, mupdf_quiet  # noqa: E402

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:  # noqa: BLE001
    pass

CSV_FIELDS = (
    "archivo",
    "paginas",
    "pagina_pdf",
    "cobertura",
    "imagenes",
    "lineas",
    "tam_max",
    "texto",
)

# Portada, páginas de título/legales y contraportada.
REPORT_SKIP_FRONT = 8
REPORT_SKIP_BACK = 1


def _pdfs(folder: Path):
    return sorted(p for p in folder.glob("*.pdf") if p.is_file())


def _page_row(filename, page_count, page, info):
    lines = sum(item["lines"] for item in info["blocks"])
    sizes = [size for item in info["blocks"] for size in item["sizes"]]
    return {
        "archivo": filename,
        "paginas": page_count,
        "pagina_pdf": page.number + 1,
        "cobertura": round(info["coverage"], 3),
        "imagenes": info.get("images", 0),
        "lineas": lines,
        "tam_max": round(max(sizes), 1) if sizes else 0.0,
        "texto": info["text"],
    }


def scan_folder(folder: Path):
    books = []
    errors = []
    for path in _pdfs(folder):
        try:
            with mupdf_quiet():
                doc = pymupdf.open(path)
                try:
                    page_count = doc.page_count
                    last = page_count - REPORT_SKIP_BACK
                    rows = []
                    for page_index in range(REPORT_SKIP_FRONT, max(REPORT_SKIP_FRONT, last)):
                        page = doc[page_index]
                        info = detect_image_page(page)
                        if info is not None:
                            rows.append(_page_row(path.name, page_count, page, info))
                finally:
                    doc.close()
        except Exception as exc:  # noqa: BLE001
            errors.append({"archivo": path.name, "error": str(exc)})
            continue
        books.append({
            "archivo": path.name,
            "paginas": page_count,
            "laminas": rows,
        })
    return books, errors


def write_json(path: Path, folder: Path, books, errors):
    payload = {
        "generado": datetime.now().isoformat(timespec="seconds"),
        "carpeta": str(folder),
        "total_pdfs": len(books) + len(errors),
        "pdfs_con_laminas": sum(1 for book in books if book["laminas"]),
        "total_laminas": sum(len(book["laminas"]) for book in books),
        "libros": books,
        "errores": errors,
    }
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def write_csv(path: Path, books):
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=CSV_FIELDS)
        writer.writeheader()
        for book in books:
            for row in book["laminas"]:
                writer.writerow(row)


def print_summary(books, errors):
    with_plates = [book for book in books if book["laminas"]]
    total = sum(len(book["laminas"]) for book in books)
    print("PDFs revisados: %d" % (len(books) + len(errors)))
    print("PDFs con páginas-lámina: %d" % len(with_plates))
    print("Páginas-lámina detectadas: %d" % total)
    if errors:
        print("PDFs con error: %d" % len(errors))
        for error in errors:
            print("  ! %s: %s" % (error["archivo"], error["error"]))
    print()
    for book in with_plates:
        print("%s (%d págs., %d láminas)" % (
            book["archivo"], book["paginas"], len(book["laminas"])
        ))
        for row in book["laminas"][:8]:
            print("  pág. %-4d cobertura=%.2f %s" % (
                row["pagina_pdf"], row["cobertura"],
                ("— " + row["texto"][:70]) if row["texto"] else "",
            ))
        if len(book["laminas"]) > 8:
            print("  … y %d más" % (len(book["laminas"]) - 8))


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Detecta páginas-lámina (fotos/escaneos a página completa)."
    )
    parser.add_argument(
        "--pdfs",
        default=str(ROOT / "ccpdfs"),
        help="Carpeta con PDFs (por defecto: ccpdfs).",
    )
    parser.add_argument(
        "--json",
        default=str(ROOT / "laminas_reporte.json"),
        help="Ruta del JSON de salida.",
    )
    parser.add_argument(
        "--csv",
        default=str(ROOT / "laminas_reporte.csv"),
        help="Ruta del CSV de salida.",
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
    print_summary(books, errors)

    if not args.sin_archivos:
        write_json(Path(args.json), folder, books, errors)
        write_csv(Path(args.csv), books)
        print("\nJSON: %s" % args.json)
        print("CSV:  %s" % args.csv)

    return 0 if not errors else 1


if __name__ == "__main__":
    raise SystemExit(main())
