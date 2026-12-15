"""Valida la muestra piloto MathML de cc440.

Comprueba:
    * HTML convertible a XHTML5.
    * namespace MathML, display inline/block.
    * alttext y annotation LaTeX en cada fórmula.
    * ausencia de Content MathML fuera de annotation-xml.
    * ausencia de script/foreignObject.
    * estados y recuento del inventario.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from lxml import etree

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from epub_builder import convert_html_to_xhtml  # noqa: E402
from mathml_builder import MATHML_NS  # noqa: E402

PILOT = ROOT / "cc440_math_pilot"
CONTENT_MATHML = {
    "apply", "ci", "cn", "csymbol", "lambda", "bvar", "condition", "domainofapplication",
    "interval", "list", "matrix", "matrixrow", "piecewise", "piece", "otherwise",
    "reln", "fn", "declare", "semantics",
}


def main() -> int:
    html_path = PILOT / "index.html"
    html_text = html_path.read_text(encoding="utf-8")
    xhtml, issues = convert_html_to_xhtml(html_text, css_href="styles.css")
    (PILOT / "index.xhtml").write_text(xhtml, encoding="utf-8")

    errors = [f"{issue.level}: {issue.message}" for issue in issues if issue.level == "error"]
    root = etree.fromstring(xhtml.encode("utf-8"))
    math_nodes = root.xpath("//*[local-name()='math']")
    if not math_nodes:
        errors.append("No se encontró ningún elemento math")

    for math in math_nodes:
        if etree.QName(math).namespace != MATHML_NS:
            errors.append(f"math fuera del namespace MathML: {math.get('display')}")
        if math.get("display") not in ("inline", "block"):
            errors.append("math sin display inline/block")
        if not (math.get("alttext") or "").strip():
            errors.append("math sin alttext")
        annotations = math.xpath(".//*[local-name()='annotation' and @encoding='application/x-tex']")
        if not annotations:
            errors.append("math sin annotation LaTeX")
        if math.xpath(".//*[local-name()='script' or local-name()='foreignObject']"):
            errors.append("MathML con script/foreignObject")
        for element in math.iter():
            if not isinstance(element.tag, str):
                continue
            local = etree.QName(element).localname.lower()
            if local in CONTENT_MATHML and local != "semantics":
                if not element.xpath("ancestor::*[local-name()='annotation-xml']"):
                    errors.append(f"Content MathML fuera de annotation-xml: {local}")

    inventory = json.loads((PILOT / "formulas.json").read_text(encoding="utf-8"))
    formulas = inventory["formulas"]
    if inventory["total"] != len(formulas):
        errors.append("total del inventario no coincide con el número de fórmulas")
    annotations = {
        (node.text or "").strip()
        for node in root.xpath("//*[local-name()='annotation' and @encoding='application/x-tex']")
    }
    unique_latex = {(formula["latex"] or "").strip() for formula in formulas}
    if annotations != unique_latex:
        errors.append(
            "las anotaciones LaTeX del XHTML no coinciden con el inventario "
            f"({len(annotations)} != {len(unique_latex)})"
        )
    for formula in formulas:
        if formula.get("status") != "approved":
            errors.append(f"{formula['id']} no está aprobada")
        if not formula.get("alt"):
            errors.append(f"{formula['id']} sin alt")
        if not formula.get("mathml"):
            errors.append(f"{formula['id']} sin MathML")

    print(f"MathML: {len(math_nodes)} ({inventory['display']} display, {inventory['inline']} inline)")
    print(f"XHTML: {PILOT / 'index.xhtml'}")
    if errors:
        print(f"ERRORES ({len(errors)}):")
        for error in errors:
            print(" -", error)
        return 1
    print("Validación MathML: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
