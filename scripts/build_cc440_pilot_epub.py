"""Genera y valida el EPUB de la muestra MathML de cc440.

Empaqueta ``cc440_math_pilot/index.html`` como cuerpo del EPUB, con metadatos
básicos, y ejecuta los validadores propios más EPUBCheck si está disponible.
"""

from __future__ import annotations

import json
import re
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from epub_builder import analyze_folder  # noqa: E402
from epub_service import EpubBuildOptions, build_epub  # noqa: E402
from epub_validate import find_epubcheck_jar  # noqa: E402

PILOT = ROOT / "cc440_math_pilot"


def main() -> int:
    source_json = json.loads(
        (PILOT / "formulas_source.json").read_text(encoding="utf-8")
    )
    title = source_json.get("title") or "Matemáticas discretas"
    with tempfile.TemporaryDirectory(prefix="cc440_pilot_epub_") as tmp:
        tmp_path = Path(tmp)
        source = tmp_path / "source"
        source.mkdir()
        html_text = (PILOT / "index.html").read_text(encoding="utf-8")
        # El enlace web al JSON no aplica dentro del EPUB (no es recurso XHTML).
        html_text = re.sub(
            r'<p><a href="formulas\.json">.*?</a></p>',
            "<p>Inventario de fórmulas: <code>formulas.json</code> "
            "(archivo incluido junto a la muestra).</p>",
            html_text,
            flags=re.DOTALL,
        )
        (source / "index.html").write_text(html_text, encoding="utf-8")
        shutil.copy2(PILOT / "styles.css", source / "styles.css")
        book = analyze_folder(source)
        book.title = title
        book.language = "es"
        book.creators = book.creators or []
        book.description = (
            "Muestra MathML accesible de Matemáticas discretas (cc440): "
            "24 fórmulas aprobadas con LaTeX y texto alternativo."
        )
        options = EpubBuildOptions(
            out_dir=tmp_path / "epub_out",
            epub_path=PILOT / "cc440_math_pilot.epub",
            save_disk=True,
            overwrite=True,
            epubcheck=True,
            epubcheck_jar=find_epubcheck_jar(),
        )
        result = build_epub(book, options)
        report = {
            "epub": result.epub_name,
            "documents": result.documents,
            "validation_errors": sum(1 for i in result.validation if i.level == "error"),
            "validation_warnings": sum(1 for i in result.validation if i.level == "warning"),
            "validation_issues": [
                {"level": i.level, "file": i.file, "message": i.message}
                for i in result.validation
                if i.level in ("error", "warning")
            ],
            "epubcheck_available": bool(result.epubcheck and result.epubcheck.available),
            "epubcheck_ok": bool(result.epubcheck and result.epubcheck.ok),
            "epubcheck_output": (result.epubcheck.output if result.epubcheck else "")[-2000:],
        }
        (PILOT / "validation_report.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
    print(f"EPUB: {PILOT / 'cc440_math_pilot.epub'}")
    print(
        "Validación: %d errores, %d advertencias · EPUBCheck %s"
        % (
            report["validation_errors"],
            report["validation_warnings"],
            "OK" if report["epubcheck_ok"] else (
                "no disponible" if not report["epubcheck_available"] else "con errores"
            ),
        )
    )
    if report["epubcheck_output"] and not report["epubcheck_ok"]:
        print(report["epubcheck_output"].encode("ascii", "replace").decode("ascii"))
    return 0 if report["validation_errors"] == 0 and (
        not report["epubcheck_available"] or report["epubcheck_ok"]
    ) else 1


if __name__ == "__main__":
    raise SystemExit(main())
