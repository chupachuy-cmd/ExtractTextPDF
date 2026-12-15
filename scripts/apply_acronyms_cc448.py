"""Aplica las siglas aprobadas a una copia de cc448 y genera su EPUB."""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from acronyms import tag_folder  # noqa: E402
from epub_builder import analyze_folder, build_epub_file, build_epub_folder  # noqa: E402

SOURCE = ROOT / "cc448"
HTML_OUT = ROOT / "cc448_abbr"
EPUB_OUT = ROOT / "cc448_abbr_epub"
EPUB_FILE = ROOT / "cc448_abbr.epub"
DB = ROOT / "acronyms" / "global.json"
REPORT = ROOT / "INFORME_ABBR_CC448.md"


def main() -> int:
    if HTML_OUT.exists():
        shutil.rmtree(HTML_OUT)
    shutil.copytree(SOURCE, HTML_OUT)
    result = tag_folder(
        HTML_OUT,
        DB,
        first_occurrence=True,
        book_db=ROOT / "acronyms" / "books" / "cc448.json",
    )

    book = analyze_folder(HTML_OUT)
    book.title = book.title or "Producción de café en Nayarit"
    if EPUB_OUT.exists():
        shutil.rmtree(EPUB_OUT)
    folder, issues = build_epub_folder(book, EPUB_OUT)
    build_epub_file(folder, EPUB_FILE)

    lines = [
        "# Informe · `<abbr>` aplicado a cc448",
        "",
        f"**Fuente:** `{SOURCE.name}`",
        f"**HTML con siglas:** `{HTML_OUT.name}`",
        f"**EPUB:** `{EPUB_FILE.name}`",
        "",
        "## Resultado",
        "",
        f"- Documentos HTML procesados: {result['files']}",
        f"- Documentos modificados: {result['changed']}",
        f"- `<abbr>` insertados: **{result['total']}**",
        f"- Siglas distintas: {len(result['applied'])}",
        "",
        "| Sigla | Apariciones |",
        "|---|---:|",
    ]
    for key, count in sorted(result["applied"].items(), key=lambda item: (-item[1], item[0])):
        lines.append(f"| `{key}` | {count} |")
    lines.extend(
        [
            "",
            "## Archivos con marcas",
            "",
            "| Archivo | `<abbr>` |",
            "|---|---:|",
        ]
    )
    for name, count in sorted(result["per_file"].items(), key=lambda item: item[0]):
        lines.append(f"| `{name}` | {count} |")
    lines.extend(
        [
            "",
            "## Incidencias de conversión",
            "",
            f"- Incidencias del EPUB: {len(issues)}",
        ]
    )
    for issue in issues[:20]:
        lines.append(f"- {issue.level}: {issue.message} ({issue.file})")
    lines.extend(
        [
            "",
            "## Reglas aplicadas",
            "",
            "- Solo entradas `approved` de `acronyms/global.json`.",
            "- Primera aparición por documento.",
            "- Sin `<abbr>` en enlaces, código, MathML, bibliografía ni atributos.",
            "- `title` con la expansión aprobada.",
            "- No se modificaron DOI, tablas, imágenes, notas ni `xml:lang`.",
            "",
        ]
    )
    REPORT.write_text("\n".join(lines), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    print(f"EPUB: {EPUB_FILE}")
    print(f"Informe: {REPORT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
