"""Saneamiento y serialización de MathML para HTML/EPUB 3.3.

El PDF de Word puede contener MathML en la estructura etiquetada. Ese MathML
incluye colores, ``maligngroup`` y otros restos que no son necesarios para
nuestro subconjunto Core/EPUB. Aquí se normaliza sin intentar reinterpretar la
fórmula.
"""

from __future__ import annotations

import re
from lxml import etree

MATHML_NS = "http://www.w3.org/1998/Math/MathML"
M_NS = "{http://www.w3.org/1998/Math/MathML}"
_REMOVE_ATTRS = {"mathcolor", "mathbackground", "mathsize", "nonce", "style"}
_REMOVE_ELEMENTS = {"maligngroup", "malignmark"}
_ZERO_CHARS = re.compile(r"[\x00\u200b\u200c\u200d\ufeff]")
_ARITY = {
    "mfrac": 2,
    "mroot": 2,
    "msub": 2,
    "msup": 2,
    "munder": 2,
    "mover": 2,
    "munderover": 3,
}


def _local(el) -> str:
    return etree.QName(el).localname.lower() if isinstance(el.tag, str) else ""


def _clean_text(value: str | None) -> str | None:
    if value is None:
        return None
    return _ZERO_CHARS.sub("", value)


def sanitize_mathml(
    mathml: str,
    *,
    display: str | None = None,
    alttext: str | None = None,
) -> tuple[str | None, list[str]]:
    """Devuelve MathML saneado o ``None`` si no es XML válido.

    No inventa semántica: solo elimina adornos no portables y normaliza el
    namespace, el modo inline/block y el texto alternativo.
    """
    issues: list[str] = []
    if not mathml or not mathml.strip():
        return None, ["MathML vacío"]
    try:
        root = etree.fromstring(mathml.encode("utf-8"))
    except Exception as exc:  # noqa: BLE001
        return None, ["MathML no parseable: %s" % exc]

    if _local(root) != "math":
        return None, ["El nodo raíz no es <math>"]

    # Normalizar todos los elementos al namespace MathML y serializar con
    # namespace por defecto (evita prefijos ns0: en el XHTML final).
    for el in root.iter():
        if isinstance(el.tag, str) and not el.tag.startswith("{"):
            el.tag = M_NS + el.tag
    for el in root.iter():
        if not isinstance(el.tag, str):
            continue
        local = _local(el)
        expected = _ARITY.get(local)
        if expected is None:
            continue
        children = [c for c in el if isinstance(c.tag, str)]
        if len(children) != expected:
            el.tag = M_NS + "mrow"
            issues.append("%s con %d hijos convertido a mrow" % (local, len(children)))
    normalized = etree.Element(M_NS + "math", nsmap={None: MATHML_NS})
    for key, value in root.attrib.items():
        if key != "xmlns":
            normalized.set(key, value)
    normalized.text = root.text
    for child in list(root):
        normalized.append(child)
    root = normalized

    if display in ("inline", "block"):
        root.set("display", display)
    elif root.get("display") not in ("inline", "block"):
        root.set("display", "inline")

    for el in list(root.iter()):
        if not isinstance(el.tag, str):
            continue
        for attr in list(el.attrib):
            name = etree.QName(attr).localname.lower()
            if name in _REMOVE_ATTRS or name.startswith("on"):
                del el.attrib[attr]
        if _local(el) in _REMOVE_ELEMENTS:
            parent = el.getparent()
            if parent is not None:
                idx = parent.index(el)
                for child in list(el):
                    parent.insert(idx, child)
                    idx += 1
                parent.remove(el)
                issues.append("Elemento %s eliminado" % _local(el))
            continue
        if el.text:
            el.text = _clean_text(el.text)
        if el.tail:
            el.tail = _clean_text(el.tail)

    if alttext and alttext.strip():
        root.set("alttext", alttext.strip())

    return etree.tostring(root, encoding="unicode", method="xml"), issues


def math_block_html(
    mathml: str,
    *,
    number: str = "",
    eq_id: str = "",
    scrollable: bool = False,
    label: str = "",
) -> str:
    """Envuelve un MathML de bloque con su número de ecuación."""
    attrs = ' class="math-block"'
    if number:
        attrs = ' class="math-block has-number"'
    attrs += ' role="group"'
    if number:
        attrs += ' aria-label="Ecuación (%s)"' % number
    elif scrollable:
        attrs += ' aria-label="%s"' % (label or "Fórmula desplegada")
    if scrollable:
        attrs += ' tabindex="0"'
    if eq_id:
        attrs += ' id="%s"' % eq_id
    number_html = ""
    if number:
        number_html = '<span class="eq-number">(%s)</span>' % number
    return "<div%s>\n%s\n%s</div>\n" % (attrs, mathml, number_html)


def strip_equation_number(mathml: str, number: str) -> str:
    """Quita el número ``(n)`` duplicado al final del MathML de Word.

    Word incluye el número dentro de la fórmula. Como la plantilla EPUB lo
    coloca aparte para que quede al margen, se elimina solo la secuencia final
    que coincide exactamente con ``(number)``.
    """
    if not mathml or not number:
        return mathml
    target = "(%s)" % number
    try:
        root = etree.fromstring(mathml.encode("utf-8"))
    except Exception:  # noqa: BLE001
        return mathml

    def strip_in(container) -> bool:
        children = [child for child in container if isinstance(child.tag, str)]
        tail = []
        for child in reversed(children):
            tail.append(child)
            joined = "".join("".join(item.itertext()) for item in reversed(tail)).strip()
            if joined == target:
                for item in tail:
                    container.remove(item)
                return True
            if len(joined) > len(target) or not target.endswith(joined):
                break
        # El número puede estar dentro del último mrow (Word anida la
        # secuencia en una expresión). Descender solo por la rama final.
        for child in reversed(children):
            if "".join(child.itertext()).strip().endswith(target) and len(child):
                if strip_in(child):
                    if len(child) == 0 and not (child.text or "").strip():
                        container.remove(child)
                    return True
        return False

    strip_in(root)
    return etree.tostring(root, encoding="unicode", method="xml")


def math_inline_html(mathml: str, formula_id: str = "") -> str:
    attr = ' data-formula-id="%s"' % formula_id if formula_id else ""
    return '<span class="math-inline"%s>%s</span>' % (attr, mathml)
