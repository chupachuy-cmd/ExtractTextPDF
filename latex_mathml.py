"""LaTeX → MathML de presentación para el pipeline HTML/EPUB.

La conversión es una ayuda editorial: el resultado se sanea y se revisa antes
de publicarse. Si ``latex2mathml`` no está instalado, se devuelve un error
explícito en lugar de inventar MathML.
"""

from __future__ import annotations

import re

from lxml import etree

from mathml_builder import M_NS, sanitize_mathml

_DELIMITERS = (
    (r"^\s*\$\$(.*)\$\$\s*$", 1),
    (r"^\s*\$(.*)\$\s*$", 1),
    (r"^\s*\\\[(.*)\\\]\s*$", 1),
    (r"^\s*\\\((.*)\\\)\s*$", 1),
)


def clean_latex(latex: str) -> str:
    """Quita delimitadores y normaliza espacios exteriores."""
    value = (latex or "").strip()
    for pattern, group in _DELIMITERS:
        match = re.match(pattern, value, re.DOTALL)
        if match:
            return match.group(group).strip()
    return value


def _fix_overbars(root) -> None:
    """Convierte los acentos horizontales de ``mover`` en ``menclose``.

    Chrome no estira el acento de ``mover``: una barra de grupo queda sobre
    una sola letra. ``menclose notation="top"`` es MathML 3 válido y, con la
    regla CSS de ``styles.css``, dibuja una barra continua sobre toda la
    expresión. La semántica de negación se conserva.
    """
    for mover in reversed(list(root.iter(M_NS + "mover"))):
        children = [child for child in mover if isinstance(child.tag, str)]
        if len(children) != 2:
            continue
        base, accent = children
        if accent.tag != M_NS + "mo":
            continue
        text = (accent.text or "").strip()
        if text not in {"‾", "―", "¯", "_"}:
            continue
        parent = mover.getparent()
        if parent is None:
            continue
        menclose = etree.Element(M_NS + "menclose")
        menclose.set("notation", "top")
        if base.tag == M_NS + "mrow":
            for child in list(base):
                menclose.append(child)
        else:
            menclose.append(base)
        parent.replace(mover, menclose)


def latex_to_mathml(
    latex: str,
    *,
    display: str = "inline",
    alttext: str = "",
    keep_annotation: bool = True,
) -> tuple[str | None, list[str]]:
    """Convierte LaTeX a MathML saneado.

    Devuelve ``(mathml, issues)``. ``mathml`` es ``None`` si la conversión
    falla o si ``latex2mathml`` no está disponible.
    """
    issues: list[str] = []
    source = clean_latex(latex)
    if not source:
        return None, ["LaTeX vacío"]
    try:
        from latex2mathml.converter import convert
    except Exception:  # noqa: BLE001
        return None, ["latex2mathml no instalado"]

    try:
        converted = convert(source)
        root = etree.fromstring(converted.encode("utf-8"))
    except Exception as exc:  # noqa: BLE001
        return None, ["LaTeX no convertible: %s" % exc]

    if keep_annotation:
        # Reagrupar el contenido en <semantics><mrow>…</mrow><annotation/>.
        children = [child for child in list(root) if isinstance(child.tag, str)]
        for child in children:
            root.remove(child)
        semantics = etree.SubElement(root, M_NS + "semantics")
        mrow = etree.SubElement(semantics, M_NS + "mrow")
        for child in children:
            mrow.append(child)
        annotation = etree.SubElement(semantics, M_NS + "annotation")
        annotation.set("encoding", "application/x-tex")
        annotation.text = source

    root.set("display", "block" if display in ("block", "display") else "inline")
    if alttext.strip():
        root.set("alttext", alttext.strip())

    _fix_overbars(root)
    mode = "block" if display in ("block", "display") else "inline"
    cleaned, clean_issues = sanitize_mathml(
        etree.tostring(root, encoding="unicode", method="xml"),
        display=mode,
        alttext=alttext,
    )
    issues.extend(clean_issues)
    return cleaned, issues
