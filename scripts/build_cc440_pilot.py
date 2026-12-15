"""Genera la muestra piloto MathML de `cc440` (Matemáticas discretas).

Produce:
    cc440_math_pilot/formulas.json
    cc440_math_pilot/index.html
    cc440_math_pilot/styles.css
"""

from __future__ import annotations

import html
import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from latex_mathml import latex_to_mathml  # noqa: E402
from mathml_builder import math_block_html, math_inline_html  # noqa: E402

PILOT = ROOT / "cc440_math_pilot"
SOURCE = PILOT / "formulas_source.json"

INTRO = {
    "Conjuntos": (
        "La teoría de conjuntos usa la unión {union}, la intersección y el complemento "
        "{complemento}. Estas operaciones se escriben con símbolos que deben conservar "
        "su estructura en el HTML."
    ),
    "Relaciones": (
        "Una relación binaria R sobre A se describe con pares ordenados. Decir que "
        "{par} es una forma abreviada de afirmar que a se relaciona con b."
    ),
    "Lógica": (
        "En lógica de predicados, la desigualdad {cuadrado} es una proposición que "
        "puede cuantificarse y negarse."
    ),
    "Álgebra booleana": (
        "El álgebra booleana usa la negación, la suma lógica y el producto lógico. "
        "Las barras sobre las variables son parte de la fórmula, no decoración."
    ),
    "Conteo": (
        "Las permutaciones y combinaciones se expresan con factoriales y fracciones. "
        "El principio de inclusión-exclusión usa cardinales entre barras verticales."
    ),
    "Inducción": (
        "Las sumas de enteros y de cuadrados se escriben con sumatorias y fracciones; "
        "son un buen caso para comprobar que el MathML conserva límites y exponentes."
    ),
}

INLINE_TEXT = {
    "cc440-p046-i01": "Por ejemplo, {formula} reúne los elementos de ambos conjuntos.",
    "cc440-p047-i01": "El complemento {formula} contiene los elementos que no están en A.",
    "cc440-p068-i01": "La expresión {formula} se lee como un par ordenado que pertenece a la relación.",
    "cc440-p099-i01": "La condición {formula} es verdadera para los números reales.",
}


def build() -> None:
    source = json.loads(SOURCE.read_text(encoding="utf-8"))
    formulas = source["formulas"]
    output = []
    mathml_by_id = {}
    for item in formulas:
        mathml, issues = latex_to_mathml(
            item["latex"],
            display=item["kind"],
            alttext=item["alt"],
        )
        if not mathml:
            raise SystemExit(f"No se pudo convertir {item['id']}: {issues}")
        mathml_by_id[item["id"]] = mathml
        output.append(
            {
                "id": item["id"],
                "page": item["page"],
                "topic": item["topic"],
                "kind": item["kind"],
                "bbox": item["bbox"],
                "latex": item["latex"],
                "mathml": mathml,
                "alt": item["alt"],
                "source": "manual",
                "status": "approved",
            }
        )

    payload = {
        "book": source["book"],
        "title": source["title"],
        "generated_by": "scripts/build_cc440_pilot.py",
        "total": len(output),
        "display": sum(1 for item in output if item["kind"] == "display"),
        "inline": sum(1 for item in output if item["kind"] == "inline"),
        "formulas": output,
    }
    (PILOT / "formulas.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    shutil.copyfile(ROOT / "styles.css", PILOT / "styles.css")

    bodies = []
    for topic, intro in INTRO.items():
        blocks = []
        topic_formulas = [item for item in output if item["topic"] == topic]
        intro_html = intro
        inline_ids = [item["id"] for item in topic_formulas if item["kind"] == "inline"]
        replacements = {
            "union": math_inline_html(mathml_by_id["cc440-p046-i01"], "cc440-p046-i01"),
            "complemento": math_inline_html(mathml_by_id["cc440-p047-i01"], "cc440-p047-i01"),
            "par": math_inline_html(mathml_by_id["cc440-p068-i01"], "cc440-p068-i01"),
            "cuadrado": math_inline_html(mathml_by_id["cc440-p099-i01"], "cc440-p099-i01"),
        }
        for key, value in replacements.items():
            intro_html = intro_html.replace("{" + key + "}", value)
        blocks.append(f"<p>{intro_html}</p>")

        for item in topic_formulas:
            mathml = mathml_by_id[item["id"]]
            if item["kind"] == "inline":
                sentence = INLINE_TEXT[item["id"]].replace(
                    "{formula}", math_inline_html(mathml, item["id"])
                )
                blocks.append(f"<p>{sentence}</p>")
            else:
                blocks.append(
                    math_block_html(
                        mathml,
                        eq_id=item["id"],
                        scrollable=len(item["latex"]) > 60,
                    )
                )
        bodies.append(
            "<section>\n<h2>%s</h2>\n%s\n</section>\n"
            % (html.escape(topic), "\n".join(blocks))
        )

    index = """<!DOCTYPE html>
<html lang="es">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Muestra MathML · %s</title>
<link rel="stylesheet" href="styles.css">
</head>
<body>
<main id="contenido">
<h1>Muestra MathML · %s</h1>
<p>Piloto de conversión de <strong>%s</strong> (<code>cc440</code>).
Se convirtieron <strong>%d fórmulas</strong>: %d desplegadas y %d inline.
Todas están en estado <code>approved</code> y conservan LaTeX en
<code>annotation</code> y texto alternativo en <code>alttext</code>.</p>
<p><a href="formulas.json">Ver inventario <code>formulas.json</code></a></p>
%s
</main>
</body>
</html>
""" % (
        html.escape(source["title"]),
        html.escape(source["title"]),
        html.escape(source["title"]),
        payload["total"],
        payload["display"],
        payload["inline"],
        "\n".join(bodies),
    )
    (PILOT / "index.html").write_text(index, encoding="utf-8")

    rows = []
    for item in output:
        if item["kind"] != "display":
            continue
        rendered = math_block_html(
            item["mathml"],
            eq_id=item["id"] + "-review",
            scrollable=len(item["latex"]) > 60,
        )
        rows.append(
            "<tr><td><code>%s</code><br>p. %d</td>"
            "<td><img src=\"crops/%s.png\" alt=\"Recorte de la fórmula %s en la página %d\"></td>"
            "<td>%s</td><td>%s</td></tr>"
            % (
                html.escape(item["id"]),
                item["page"],
                item["id"],
                html.escape(item["alt"]),
                item["page"],
                rendered,
                html.escape(item["alt"]),
            )
        )
    review = """<!DOCTYPE html>
<html lang="es">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Revisión visual · cc440</title>
<link rel="stylesheet" href="styles.css">
</head>
<body>
<main id="contenido">
<h1>Revisión visual · cc440</h1>
<p>Recorte del PDF frente a la fórmula MathML aprobada. Los recortes están en
<code>crops/</code> y el inventario en <code>formulas.json</code>.</p>
<table>
<thead><tr><th>ID / página</th><th>Recorte del PDF</th><th>MathML</th><th>Texto alternativo</th></tr></thead>
<tbody>
%s
</tbody>
</table>
</main>
</body>
</html>
""" % "\n".join(rows)
    (PILOT / "review.html").write_text(review, encoding="utf-8")
    print(f"Revisión: {PILOT / 'review.html'}")
    print(f"Formulas: {payload['total']} ({payload['display']} display, {payload['inline']} inline)")
    print(f"HTML: {PILOT / 'index.html'}")
    print(f"JSON: {PILOT / 'formulas.json'}")


if __name__ == "__main__":
    build()
