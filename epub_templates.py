"""Plantillas reutilizables de decisiones de corrección y ONIX manual.

Una plantilla guarda solo decisiones estables y reutilizables entre libros:
qué confirmaciones de metadatos se aceptan, qué tipos de corrección de
contenido se confirman y los valores manuales de conformidad/certificación
ONIX. No guarda valores específicos de un libro (título, autores, etc.).
"""

from __future__ import annotations

import json
from typing import Any

SCHEMA = "epub_fix_template/1"


class TemplateError(ValueError):
    """Plantilla de decisiones inválida."""


def _clean_list(values: Any) -> list[str]:
    if not isinstance(values, (list, tuple, set)):
        return []
    result: list[str] = []
    for value in values:
        text = str(value or "").strip()
        if text and text not in result:
            result.append(text)
    return sorted(result)


def _clean_onix_manual(values: Any) -> dict[str, Any]:
    if not isinstance(values, dict):
        return {}
    cleaned: dict[str, Any] = {}
    for key, value in values.items():
        field = str(key or "").strip()
        if not field:
            continue
        if isinstance(value, bool):
            cleaned[field] = value
        else:
            text = str(value if value is not None else "").strip()
            if text:
                cleaned[field] = text
    return dict(sorted(cleaned.items()))


def _clean_acronyms(values: Any) -> dict[str, dict[str, Any]]:
    if not isinstance(values, dict):
        return {}
    cleaned: dict[str, dict[str, Any]] = {}
    for key, entry in values.items():
        acronym = str(key or "").strip()
        if not acronym or not isinstance(entry, dict):
            continue
        status = str(entry.get("status") or "approved").strip().lower()
        if status not in ("approved", "ignored"):
            status = "approved"
        expansion = str(entry.get("expansion") or "").strip()
        if status == "approved" and not expansion:
            continue
        cleaned[acronym] = {
            "status": status,
            "expansion": expansion,
            "glossary": bool(entry.get("glossary", False)),
        }
    return dict(sorted(cleaned.items()))


def build_template(
    *,
    name: str = "",
    metadata_confirm_keys: Any = None,
    content_confirm_kinds: Any = None,
    onix_manual: Any = None,
    acronyms: Any = None,
) -> dict[str, Any]:
    """Construye una plantilla normalizada y serializable."""
    return {
        "schema": SCHEMA,
        "name": str(name or "").strip(),
        "metadata_confirm_keys": _clean_list(metadata_confirm_keys),
        "content_confirm_kinds": _clean_list(content_confirm_kinds),
        "onix_manual": _clean_onix_manual(onix_manual),
        "acronyms": _clean_acronyms(acronyms),
    }


def validate_template(data: Any) -> dict[str, Any]:
    """Valida y normaliza una plantilla cargada desde JSON."""
    if not isinstance(data, dict):
        raise TemplateError("La plantilla debe ser un objeto JSON.")
    if data.get("schema") != SCHEMA:
        raise TemplateError(
            "Esquema de plantilla no reconocido: %s" % data.get("schema")
        )
    metadata_keys = data.get("metadata_confirm_keys")
    content_kinds = data.get("content_confirm_kinds")
    onix_manual = data.get("onix_manual")
    acronyms = data.get("acronyms")
    if metadata_keys is not None and not isinstance(metadata_keys, list):
        raise TemplateError("metadata_confirm_keys debe ser una lista.")
    if content_kinds is not None and not isinstance(content_kinds, list):
        raise TemplateError("content_confirm_kinds debe ser una lista.")
    if onix_manual is not None and not isinstance(onix_manual, dict):
        raise TemplateError("onix_manual debe ser un objeto.")
    if acronyms is not None and not isinstance(acronyms, dict):
        raise TemplateError("acronyms debe ser un objeto.")
    return build_template(
        name=str(data.get("name") or ""),
        metadata_confirm_keys=metadata_keys,
        content_confirm_kinds=content_kinds,
        onix_manual=onix_manual,
        acronyms=acronyms,
    )


def template_to_json(template: dict[str, Any]) -> str:
    return json.dumps(validate_template(template), ensure_ascii=False, indent=2) + "\n"


def template_from_json(text: str) -> dict[str, Any]:
    try:
        data = json.loads(text)
    except Exception as exc:  # noqa: BLE001
        raise TemplateError("JSON de plantilla no válido: %s" % exc) from exc
    return validate_template(data)
