"""Propuesta y aplicación de correcciones de metadatos sobre el OPF de un EPUB.

Trabaja sobre el árbol XML del package document ya extraído (nunca sobre el
archivo original). Separa dos pasos para poder mostrar propuestas en la UI:

1. ``build_proposals`` deriva, a partir del inventario de auditoría, qué
   metadatos faltan o son inválidos y qué valor se propone para cada uno.
2. ``apply_proposals`` aplica esas propuestas al OPF, respetando lo que ya
   existe y registrando cada cambio con su hallazgo de origen.

Solo se proponen valores con evidencia. ``dcterms:conformsTo``, los peligros
cuando hay medios y cualquier dato sin respaldo quedan pendientes de
confirmación explícita.
"""

from __future__ import annotations

import re
import uuid
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from lxml import etree

OPF_NS = "http://www.idpf.org/2007/opf"
DC_NS = "http://purl.org/dc/elements/1.1/"
XML_LANG = "{http://www.w3.org/XML/1998/namespace}lang"
OPF = "{%s}" % OPF_NS
DC = "{%s}" % DC_NS

BCP47_RE = re.compile(r"^[A-Za-z]{2,3}(?:-[A-Za-z0-9]{1,8})*$")
MODIFIED_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")

CONFORMS_TO_VALUE = "EPUB Accessibility 1.1 - WCAG 2.2 Level AA"

ACCESS_MODES = ("textual", "visual", "auditory", "tactile")
HAZARD_VALUES = (
    "none",
    "flashing",
    "motionSimulation",
    "sound",
    "unknown",
)
# Vocabulario EPUB Accessibility 1.1 de schema:accessibilityFeature.
ACCESSIBILITY_FEATURES = frozenset(
    {
        "ARIA",
        "MathML",
        "alternativeText",
        "audioDescription",
        "captions",
        "ChemML",
        "displayTransformability",
        "dyslexiaReadability",
        "fullRubyAnnotations",
        "highContrastDisplay",
        "index",
        "largePrint",
        "latex",
        "none",
        "pageBreakMarkers",
        "pageNavigation",
        "printPageNumbers",
        "readingOrder",
        "rubyAnnotations",
        "signLanguage",
        "spokenMathML",
        "structuralNavigation",
        "synchronizedAudioText",
        "tableOfContents",
        "taggedPDF",
        "tactileGraphic",
        "tactilePageNumber",
        "transcript",
    }
)
_DC_REPEATABLE = {"dc:creator", "dc:contributor", "dc:subject"}
_DC_SCALAR = {
    "dc:creator",
    "dc:contributor",
    "dc:publisher",
    "dc:date",
    "dc:description",
    "dc:rights",
    "dc:subject",
}
_KNOWN_KEYS = {
    "dc:title",
    "dc:language",
    "dc:identifier",
    "dcterms:modified",
    "schema:accessMode",
    "schema:accessModeSufficient",
    "schema:accessibilityFeature",
    "schema:accessibilityHazard",
    "schema:accessibilitySummary",
    "pageBreakSource",
    "dcterms:conformsTo",
    "package:unique-identifier",
    *_DC_SCALAR,
}

etree.register_namespace("dc", DC_NS)
etree.register_namespace("opf", OPF_NS)


class MetadataFixError(ValueError):
    """Propuesta o valor de metadato no válido para aplicar."""


def _norm(text: str | None) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def _local(el) -> str:
    return etree.QName(el).localname if isinstance(el.tag, str) else ""


def _metadata_element(opf_root, *, create: bool = False):
    found = opf_root.xpath(
        "/*[local-name()='package']/*[local-name()='metadata']"
    )
    if found:
        return found[0]
    found = opf_root.xpath("//*[local-name()='metadata']")
    if found:
        return found[0]
    if not create:
        return None
    metadata = etree.Element(OPF + "metadata")
    opf_root.insert(0, metadata)
    return metadata


def _dc_elements(metadata, local_name: str) -> list:
    return metadata.xpath("./*[local-name()=$name]", name=local_name)


def _dc_texts(metadata, local_name: str) -> list[str]:
    values = []
    for el in _dc_elements(metadata, local_name):
        value = _norm("".join(el.itertext()))
        if value:
            values.append(value)
    return values


def _meta_elements(metadata, prop: str) -> list:
    return metadata.xpath(
        "./*[local-name()='meta'][@property=$prop]", prop=prop
    )


def _meta_values(metadata, prop: str) -> list[str]:
    values = []
    for el in _meta_elements(metadata, prop):
        value = _norm(el.text)
        if value:
            values.append(value)
    return values


def _valid_bcp47(value: str) -> bool:
    return bool(BCP47_RE.match(_norm(value)))


def _valid_modified(value: str) -> bool:
    return bool(MODIFIED_RE.match(_norm(value)))


def _unique_id(metadata, base: str) -> str:
    used = {el.get("id") for el in metadata.iter() if isinstance(el.tag, str)}
    candidate = base
    index = 2
    while candidate in used:
        candidate = "%s%d" % (base, index)
        index += 1
    return candidate


def deterministic_identifier(source_key: str) -> str:
    """UUID estable derivado del contenido de origen (mismo origen → mismo id)."""
    seed = "epub-fix:%s" % (source_key or "epub")
    return "urn:uuid:%s" % uuid.uuid5(uuid.NAMESPACE_URL, seed)


def _title_candidates(inventory: dict[str, Any], source_name: str) -> list[dict]:
    docs = {
        doc.get("href"): doc
        for doc in inventory.get("documents") or []
        if doc.get("href")
    }
    ordered: list[str] = []
    for entry in inventory.get("spine") or []:
        href = entry.get("href")
        if href and href not in ordered:
            ordered.append(href)
    for href in docs:
        if href not in ordered:
            ordered.append(href)

    candidates: list[dict] = []
    seen: set[str] = set()

    def push(value: str, origin: str, source: str) -> None:
        value = _norm(value)
        if not value:
            return
        folded = value.casefold()
        if folded in seen:
            return
        seen.add(folded)
        candidates.append(
            {"value": value, "origin": origin, "source": source}
        )

    for href in ordered:
        doc = docs.get(href) or {}
        push(doc.get("title") or "", "derived_content", "%s:<title>" % href)
        push(doc.get("h1") or "", "derived_content", "%s:h1" % href)

    stem = Path(source_name or "").stem.replace("_", " ").replace("-", " ").strip()
    if stem:
        push(stem, "filename", "nombre del archivo")
    push("Libro sin título", "convention", "valor por defecto")
    return candidates


def _language_candidates(inventory: dict[str, Any]) -> list[str]:
    counts: Counter[str] = Counter()
    order: list[str] = []
    for doc in inventory.get("documents") or []:
        lang = _norm(doc.get("language"))
        if lang and _valid_bcp47(lang):
            counts[lang] += 1
            if lang not in order:
                order.append(lang)
    return sorted(order, key=lambda item: (-counts[item], order.index(item)))


def _detect_language_from_text(text: str) -> str:
    if not text or len(text.strip()) < 40:
        return ""
    try:
        from language_tagger import detect_language
    except Exception:  # noqa: BLE001
        return ""
    try:
        guess = detect_language(text, base_lang="es")
    except Exception:  # noqa: BLE001
        return ""
    if not guess:
        return ""
    lang = _norm(getattr(guess, "lang", ""))
    if (
        lang
        and _valid_bcp47(lang)
        and float(getattr(guess, "confidence", 0)) >= 0.7
        and float(getattr(guess, "margin", 0)) >= 0.1
    ):
        return lang
    return ""


def _document_features(
    inventory: dict[str, Any], *, layout: str, has_images: bool
) -> list[str]:
    content = inventory.get("content") or {}
    nav = inventory.get("navigation") or {}
    features: list[str] = []
    documents = int(content.get("documents") or 0)
    spine = int(inventory.get("spine_count") or 0)
    if documents > 0 and spine > 0:
        features.append("readingOrder")
    if nav.get("toc") and spine > 0:
        features.append("structuralNavigation")
    if nav.get("toc"):
        features.append("tableOfContents")
    if layout == "reflowable":
        features.append("displayTransformability")
    images = int(content.get("images") or 0)
    if has_images and images > 0 and int(content.get("images_missing_alt") or 0) == 0:
        features.append("alternativeText")
    if int(content.get("math") or 0) > 0:
        features.append("MathML")
    if content.get("aria_roles"):
        features.append("ARIA")
    if int(content.get("pagebreaks") or 0) > 0:
        features.append("printPageNumbers")
    if nav.get("page_list"):
        features.append("pageNavigation")
    return features


def _summary_text(
    inventory: dict[str, Any], *, layout: str, added_features: list[str]
) -> str:
    nav = inventory.get("navigation") or {}
    parts = ["orden de lectura"]
    if nav.get("toc"):
        parts.append("índice navegable")
    if "alternativeText" in added_features:
        parts.append("texto alternativo en las imágenes")
    if "MathML" in added_features:
        parts.append("matemáticas accesibles como MathML")
    if "printPageNumbers" in added_features or nav.get("page_list"):
        parts.append("referencias de página")
    kind = "reflowable" if layout == "reflowable" else "de maquetación fija"
    base = "Publicación EPUB %s con %s" % (kind, ", ".join(parts))
    if "displayTransformability" in added_features:
        base += "; el tamaño y tipo de letra, el espaciado y los colores pueden ajustarse desde el lector"
    base += (
        ". El contenido textual puede leerse con síntesis de voz o braille "
        "cuando el lector lo permite. Las figuras complejas pueden requerir "
        "una descripción ampliada. La conformidad y certificación deben "
        "verificarse manualmente."
    )
    return base


def _claim_conflicts(inventory: dict[str, Any]) -> list[dict[str, Any]]:
    claims = inventory.get("claims") or {}
    content = inventory.get("content") or {}
    nav = inventory.get("navigation") or {}
    features = {
        str(value).strip().lower()
        for value in claims.get("accessibility_features") or []
        if str(value).strip()
    }
    pending: list[dict[str, Any]] = []

    def add(code: str, message: str, options: list[str]) -> None:
        pending.append(
            {
                "kind": "conflict",
                "key": "conflict:%s" % code,
                "field": "schema:accessibilityFeature",
                "finding_code": code,
                "message": message,
                "options": options,
            }
        )

    images = int(content.get("images") or 0)
    missing_alt = int(content.get("images_missing_alt") or 0)
    if "alternativetext" in features and images > 0 and missing_alt > 0:
        add(
            "CLAIM_ALT_MISMATCH",
            "El OPF declara accessibilityFeature 'alternativeText', pero %d de %d "
            "imágenes carecen de atributo alt." % (missing_alt, images),
            ["remove_claim", "fix_content_manually", "keep"],
        )
    math_count = int(content.get("math") or 0)
    if "mathml" in features and math_count == 0:
        add(
            "CLAIM_MATHML_MISMATCH",
            "El OPF declara accessibilityFeature 'MathML', pero no hay MathML en el contenido.",
            ["remove_claim", "fix_content_manually", "keep"],
        )
    if "tableofcontents" in features and not nav.get("toc"):
        add(
            "CLAIM_TOC_MISMATCH",
            "El OPF declara accessibilityFeature 'tableOfContents', pero no hay índice navegable.",
            ["remove_claim", "add_navigation_manually", "keep"],
        )
    page_claims = features & {"printpagenumbers", "pagenavigation"}
    if (
        page_claims
        and int(content.get("pagebreaks") or 0) == 0
        and not nav.get("page_list")
    ):
        add(
            "CLAIM_PAGES_MISMATCH",
            "El OPF declara numeración de páginas (%s), pero no hay saltos de "
            "página ni page-list." % ", ".join(sorted(page_claims)),
            ["remove_claim", "fix_content_manually", "keep"],
        )
    if "aria" in features and not content.get("aria_roles"):
        add(
            "CLAIM_ARIA_MISMATCH",
            "El OPF declara accessibilityFeature 'ARIA', pero no se encontraron roles ARIA.",
            ["remove_claim", "fix_content_manually", "keep"],
        )
    if "structuralnavigation" in features and int(inventory.get("spine_count") or 0) == 0:
        add(
            "CLAIM_NAVIGATION_MISMATCH",
            "El OPF declara 'structuralNavigation', pero el spine está vacío.",
            ["remove_claim", "fix_content_manually", "keep"],
        )
    return pending


def build_proposals(
    inventory: dict[str, Any],
    *,
    source_name: str = "libro.epub",
    source_key: str = "",
    text_sample: str = "",
    now: str | None = None,
) -> dict[str, Any]:
    """Devuelve propuestas automáticas y decisiones pendientes para el inventario."""
    metadata = inventory.get("metadata") or {}
    claims = inventory.get("claims") or {}
    content = inventory.get("content") or {}
    nav = inventory.get("navigation") or {}
    package = inventory.get("package") or {}
    layout = str(package.get("layout") or "reflowable")
    timestamp = now or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    proposals: list[dict[str, Any]] = []
    pending: list[dict[str, Any]] = []

    def propose(
        key: str,
        value: Any,
        finding_code: str,
        origin: str,
        note: str,
        *,
        action: str = "add",
        auto: bool = True,
        **extra: Any,
    ) -> None:
        entry = {
            "key": key,
            "field": key,
            "action": action,
            "value": value,
            "finding_code": finding_code,
            "origin": origin,
            "auto": auto,
            "confirmed": auto,
            "note": note,
        }
        entry.update(extra)
        proposals.append(entry)

    # --- Metadatos de descubrimiento -------------------------------------
    title = _norm(metadata.get("title"))
    if not title:
        candidates = _title_candidates(inventory, source_name)
        chosen = candidates[0]
        propose(
            "dc:title",
            chosen["value"],
            "MISSING_TITLE",
            chosen["origin"],
            "Título ausente; candidato tomado de %s." % chosen["source"],
            candidates=candidates,
        )

    language = _norm(metadata.get("language"))
    if not language or not _valid_bcp47(language):
        languages = _language_candidates(inventory)
        detected = _detect_language_from_text(text_sample)
        action = "replace" if language else "add"
        if languages:
            propose(
                "dc:language",
                languages[0],
                "MISSING_LANGUAGE",
                "derived_content",
                "Idioma tomado de los atributos lang/xml:lang de los documentos.",
                action=action,
                candidates=languages,
            )
        elif detected:
            propose(
                "dc:language",
                detected,
                "MISSING_LANGUAGE",
                "derived_content",
                "Idioma detectado a partir del texto del libro.",
                action=action,
            )
        else:
            pending.append(
                {
                    "kind": "missing_evidence",
                    "key": "dc:language",
                    "field": "dc:language",
                    "finding_code": "MISSING_LANGUAGE",
                    "value": "",
                    "message": "No se pudo deducir el idioma del libro; indícalo para corregirlo.",
                    "options": ["user_value"],
                }
            )

    identifiers = [
        _norm(value) for value in metadata.get("identifiers") or [] if _norm(value)
    ]
    if not identifiers:
        propose(
            "dc:identifier",
            deterministic_identifier(source_key or source_name),
            "MISSING_IDENTIFIER",
            "convention",
            "Identificador UUID generado de forma determinista a partir del EPUB de origen.",
        )

    modified = _norm(metadata.get("modified"))
    if not modified or not _valid_modified(modified):
        propose(
            "dcterms:modified",
            timestamp,
            "PACKAGE_METADATA",
            "convention",
            "Fecha de última modificación en formato UTC requerido por EPUB 3.",
            action="replace" if modified else "add",
        )

    # --- Metadatos de accesibilidad --------------------------------------
    existing_modes = [
        value.strip()
        for value in claims.get("access_modes") or []
        if value.strip()
    ]
    if not existing_modes:
        has_images = bool(content.get("images")) or bool(
            (inventory.get("resources") or {}).get("images")
        )
        modes = ["textual"]
        if (
            has_images
            or int(content.get("svg") or 0) > 0
            or int(content.get("math") or 0) > 0
            or layout == "fixed"
        ):
            modes.append("visual")
        propose(
            "schema:accessMode",
            modes,
            "MISSING_ACCESS_MODE",
            "derived_evidence",
            "Modos de acceso deducidos del texto, imágenes, matemáticas y layout.",
        )

    existing_sufficient = [
        value.strip()
        for value in claims.get("access_mode_sufficient") or []
        if value.strip()
    ]
    if not existing_sufficient:
        has_images = bool(content.get("images")) or bool(
            (inventory.get("resources") or {}).get("images")
        )
        missing_alt = int(content.get("images_missing_alt") or 0)
        if layout == "fixed" or (has_images and missing_alt > 0):
            sufficient = "textual,visual"
            note = (
                "Hay contenido visual sin alternativa textual completa o layout fijo; "
                "se propone combinación textual,visual."
            )
        else:
            sufficient = "textual"
            note = "El texto y las alternativas textuales cubren todo el contenido."
        propose(
            "schema:accessModeSufficient",
            sufficient,
            "MISSING_ACCESS_MODE",
            "derived_evidence",
            note,
        )

    existing_features = {
        value.strip().lower()
        for value in claims.get("accessibility_features") or []
        if value.strip()
    }
    derived_features = _document_features(
        inventory, layout=layout, has_images=bool(content.get("images"))
    )
    missing_features = [
        feature
        for feature in derived_features
        if feature.lower() not in existing_features
    ]
    if missing_features:
        propose(
            "schema:accessibilityFeature",
            missing_features,
            "MISSING_ACCESSIBILITY_FEATURE",
            "derived_evidence",
            "Características respaldadas por el contenido observado: %s."
            % ", ".join(missing_features),
            action="add" if existing_features else "add",
        )

    has_media = any(
        int(content.get(key) or 0) > 0 for key in ("audio", "video", "scripts")
    ) or bool((inventory.get("resources") or {}).get("audio")) or bool(
        (inventory.get("resources") or {}).get("video")
    )
    existing_hazards = [
        value.strip() for value in claims.get("hazards") or [] if value.strip()
    ]
    if not existing_hazards:
        if has_media:
            propose(
                "schema:accessibilityHazard",
                "none",
                "ACCESSIBILITY_HAZARD",
                "derived_evidence",
                "Hay audio, vídeo o scripts: confirma si procede declarar 'none' u otro peligro.",
                auto=False,
                options=list(HAZARD_VALUES),
            )
        else:
            propose(
                "schema:accessibilityHazard",
                "none",
                "ACCESSIBILITY_HAZARD",
                "derived_evidence",
                "Sin audio, vídeo, animaciones ni scripts; se declara sin peligros conocidos.",
            )

    summary = _norm(claims.get("summary"))
    if not summary:
        propose(
            "schema:accessibilitySummary",
            _summary_text(inventory, layout=layout, added_features=derived_features),
            "MISSING_ACCESSIBILITY_SUMMARY",
            "derived_evidence",
            "Resumen generado solo con características respaldadas por el contenido.",
        )

    if not _norm(claims.get("page_break_source")) and nav.get("page_list"):
        propose(
            "pageBreakSource",
            "none",
            "NAVIGATION_STRUCTURE",
            "convention",
            "Existe page-list y no se declara el origen de los saltos de página.",
        )

    if not claims.get("conforms_to"):
        propose(
            "dcterms:conformsTo",
            CONFORMS_TO_VALUE,
            "MISSING_CONFORMANCE",
            "derived_evidence",
            "Declarar conformidad requiere revisión manual o Ace; confírmalo expresamente.",
            auto=False,
        )

    pending.extend(_claim_conflicts(inventory))
    return {"proposals": proposals, "pending": pending}


# --------------------------------------------------------------------------- #
# Aplicación sobre el XML del OPF
# --------------------------------------------------------------------------- #


def _add_dc(metadata, local_name: str, value: str):
    el = etree.SubElement(metadata, DC + local_name)
    el.text = value
    return el


def _add_meta(metadata, prop: str, value: str):
    el = etree.SubElement(metadata, OPF + "meta", property=prop)
    el.text = value
    return el


def _set_dc_scalar(metadata, local_name: str, value: str) -> tuple[str, str] | None:
    """Fija un dc:* escalar. Devuelve (acción, valor_anterior) o None si no cambia."""
    elements = _dc_elements(metadata, local_name)
    current = _norm("".join(elements[0].itertext())) if elements else ""
    if current == value:
        return None
    if elements:
        target = elements[0]
        for extra in elements[1:]:
            if not _norm("".join(extra.itertext())):
                extra.getparent().remove(extra)
        for child in list(target):
            target.remove(child)
        target.text = value
        return "replace", current
    _add_dc(metadata, local_name, value)
    return "add", ""


def _set_dc_repeatable(
    metadata, local_name: str, values: list[str]
) -> tuple[str, list[str]] | None:
    current = _dc_texts(metadata, local_name)
    known = {value.casefold() for value in current}
    additions = [value for value in values if value.casefold() not in known]
    if not additions:
        return None
    for value in additions:
        _add_dc(metadata, local_name, value)
    return "add", additions


def _set_meta_scalar(
    metadata, prop: str, value: str, *, before_override: str | None = None
) -> tuple[str, str] | None:
    elements = _meta_elements(metadata, prop)
    before = before_override
    if before is None:
        before = _norm(elements[0].text) if elements else ""
    if before == value and elements:
        return None
    if elements:
        elements[0].text = value
        for extra in elements[1:]:
            extra.getparent().remove(extra)
        return "replace", before
    _add_meta(metadata, prop, value)
    return "add", ""


def _set_meta_repeatable(
    metadata, prop: str, values: list[str]
) -> tuple[list[str], list[str]] | None:
    current = _meta_values(metadata, prop)
    known = {value.casefold() for value in current}
    additions = [value for value in values if value.casefold() not in known]
    if not additions:
        return None
    for value in additions:
        _add_meta(metadata, prop, value)
    return current, additions


def _replace_meta_repeatable(
    metadata, prop: str, values: list[str]
) -> tuple[str, list[str], list[str]] | None:
    """Sustituye el conjunto completo de valores de una propiedad ``meta``."""
    current = _meta_values(metadata, prop)
    if current == values:
        return None
    for el in _meta_elements(metadata, prop):
        parent = el.getparent()
        if parent is not None:
            parent.remove(el)
    for value in values:
        _add_meta(metadata, prop, value)
    return "replace", current, values


def _replace_dc_repeatable(
    metadata, local_name: str, values: list[str]
) -> tuple[str, list[str], list[str]] | None:
    """Sustituye el conjunto completo de elementos ``dc:*`` repetibles."""
    current = _dc_texts(metadata, local_name)
    if current == values:
        return None
    for el in _dc_elements(metadata, local_name):
        parent = el.getparent()
        if parent is not None:
            parent.remove(el)
    for value in values:
        _add_dc(metadata, local_name, value)
    return "replace", current, values


def _validate_features(values: list[str]) -> list[str]:
    cleaned: list[str] = []
    for raw in values:
        value = _norm(raw)
        if not value:
            continue
        if value not in ACCESSIBILITY_FEATURES:
            raise MetadataFixError(
                "schema:accessibilityFeature no reconocido: %s" % value
            )
        if value not in cleaned:
            cleaned.append(value)
    if "none" in cleaned and len(cleaned) > 1:
        raise MetadataFixError("'none' no puede combinarse con otras características.")
    return cleaned


def _as_list(value: Any) -> list[str]:
    if isinstance(value, (list, tuple, set)):
        return [str(item) for item in value]
    return [str(value)]


def _apply_key(
    opf_root,
    metadata,
    key: str,
    value: Any,
    *,
    action_hint: str = "add",
    origin: str = "",
    confirmed: bool = True,
    finding_code: str = "",
    note: str = "",
    replace: bool = False,
) -> dict[str, Any] | None:
    """Aplica un único campo. Devuelve el registro de cambio o None."""
    if key == "dc:title":
        text = _norm(str(value))
        if not text:
            raise MetadataFixError("dc:title no puede quedar vacío.")
        result = _set_dc_scalar(metadata, "title", text)
        if result is None:
            return None
        action, before = result
        return _change(key, action, before, text, finding_code, origin, confirmed, note)

    if key == "dc:language":
        text = _norm(str(value))
        if not _valid_bcp47(text):
            raise MetadataFixError("dc:language no es BCP 47 válido: %s" % text)
        result = _set_dc_scalar(metadata, "language", text)
        if result is None:
            return None
        action, before = result
        return _change(key, action, before, text, finding_code, origin, confirmed, note)

    if key == "dc:identifier":
        text = _norm(str(value))
        if not text:
            raise MetadataFixError("dc:identifier no puede quedar vacío.")
        identifiers = [
            el
            for el in _dc_elements(metadata, "identifier")
            if _norm("".join(el.itertext()))
        ]
        if identifiers:
            result = _set_dc_scalar(metadata, "identifier", text)
            if result is None:
                return None
            action, before = result
            return _change(
                key, action, before, text, finding_code, origin, confirmed, note
            )
        package_uid = _norm(opf_root.get("unique-identifier"))
        used = {el.get("id") for el in metadata.iter() if isinstance(el.tag, str)}
        target_id = (
            package_uid
            if package_uid and package_uid not in used
            else _unique_id(metadata, "pub-id")
        )
        el = etree.SubElement(metadata, DC + "identifier", id=target_id)
        el.text = text
        if package_uid != target_id:
            opf_root.set("unique-identifier", target_id)
        return _change(key, "add", "", text, finding_code, origin, confirmed, note)

    if key == "dcterms:modified":
        text = _norm(str(value))
        if not _valid_modified(text):
            raise MetadataFixError(
                "dcterms:modified debe usar YYYY-MM-DDTHH:MM:SSZ: %s" % text
            )
        result = _set_meta_scalar(metadata, "dcterms:modified", text)
        if result is None:
            return None
        action, before = result
        return _change(key, action, before, text, finding_code, origin, confirmed, note)

    if key == "schema:accessMode":
        values = []
        for raw in _as_list(value):
            mode = _norm(raw)
            if mode not in ACCESS_MODES:
                raise MetadataFixError("schema:accessMode no válido: %s" % mode)
            if mode not in values:
                values.append(mode)
        if not values:
            raise MetadataFixError("schema:accessMode no puede quedar vacío.")
        if replace:
            replaced = _replace_meta_repeatable(metadata, "schema:accessMode", values)
            if replaced is None:
                return None
            _, before, after = replaced
            return _change(
                key, "replace", before, after, finding_code, origin, confirmed, note
            )
        result = _set_meta_repeatable(metadata, "schema:accessMode", values)
        if result is None:
            return None
        before, additions = result
        return _change(
            key, "add", before, additions, finding_code, origin, confirmed, note
        )

    if key == "schema:accessModeSufficient":
        if isinstance(value, (list, tuple, set)):
            tokens = [
                token.strip()
                for item in value
                for token in str(item).split(",")
                if token.strip()
            ]
        else:
            tokens = [token.strip() for token in str(value).split(",") if token.strip()]
        for token in tokens:
            if token not in ACCESS_MODES:
                raise MetadataFixError(
                    "schema:accessModeSufficient no válido: %s" % token
                )
        text = ",".join(dict.fromkeys(tokens))
        if not text:
            raise MetadataFixError("schema:accessModeSufficient no puede quedar vacío.")
        result = _set_meta_scalar(metadata, "schema:accessModeSufficient", text)
        if result is None:
            return None
        action, before = result
        return _change(key, action, before, text, finding_code, origin, confirmed, note)

    if key == "schema:accessibilityFeature":
        values = _validate_features(_as_list(value))
        if not values:
            raise MetadataFixError(
                "schema:accessibilityFeature no puede quedar vacío."
            )
        if replace:
            replaced = _replace_meta_repeatable(
                metadata, "schema:accessibilityFeature", values
            )
            if replaced is None:
                return None
            _, before, after = replaced
            return _change(
                key, "replace", before, after, finding_code, origin, confirmed, note
            )
        result = _set_meta_repeatable(
            metadata, "schema:accessibilityFeature", values
        )
        if result is None:
            return None
        before, additions = result
        return _change(
            key, "add", before, additions, finding_code, origin, confirmed, note
        )

    if key == "schema:accessibilityHazard":
        values = []
        for raw in _as_list(value):
            hazard = _norm(raw)
            if hazard not in HAZARD_VALUES:
                raise MetadataFixError(
                    "schema:accessibilityHazard no válido: %s" % hazard
                )
            if hazard not in values:
                values.append(hazard)
        if not values:
            raise MetadataFixError("schema:accessibilityHazard no puede quedar vacío.")
        if "none" in values and len(values) > 1:
            raise MetadataFixError("'none' no puede combinarse con otros peligros.")
        if replace:
            replaced = _replace_meta_repeatable(
                metadata, "schema:accessibilityHazard", values
            )
            if replaced is None:
                return None
            _, before, after = replaced
            return _change(
                key, "replace", before, after, finding_code, origin, confirmed, note
            )
        if len(values) == 1:
            text = values[0]
            result = _set_meta_scalar(metadata, "schema:accessibilityHazard", text)
            if result is None:
                return None
            action, before = result
            return _change(
                key, action, before, text, finding_code, origin, confirmed, note
            )
        result_list = _set_meta_repeatable(
            metadata, "schema:accessibilityHazard", values
        )
        if result_list is None:
            return None
        before, additions = result_list
        return _change(
            key, "add", before, additions, finding_code, origin, confirmed, note
        )

    if key in ("schema:accessibilitySummary", "pageBreakSource", "dcterms:conformsTo"):
        text = _norm(str(value))
        if not text:
            raise MetadataFixError("%s no puede quedar vacío." % key)
        result = _set_meta_scalar(metadata, key, text)
        if result is None:
            return None
        action, before = result
        return _change(key, action, before, text, finding_code, origin, confirmed, note)

    if key in _DC_SCALAR or key == "package:unique-identifier":
        if key == "package:unique-identifier":
            text = _norm(str(value))
            if not text:
                raise MetadataFixError("unique-identifier no puede quedar vacío.")
            before = _norm(opf_root.get("unique-identifier"))
            if before == text:
                return None
            opf_root.set("unique-identifier", text)
            return _change(key, "replace" if before else "add", before, text, finding_code, origin, confirmed, note)
        local_name = key.split(":", 1)[1]
        if key in _DC_REPEATABLE:
            values = [_norm(str(item)) for item in _as_list(value) if _norm(str(item))]
            if not values:
                raise MetadataFixError("%s no puede quedar vacío." % key)
            if replace:
                replaced = _replace_dc_repeatable(metadata, local_name, values)
                if replaced is None:
                    return None
                _, before, after = replaced
                return _change(
                    key, "replace", before, after, finding_code, origin, confirmed, note
                )
            result = _set_dc_repeatable(metadata, local_name, values)
            if result is None:
                return None
            action, additions = result
            return _change(
                key, action, [], additions, finding_code, origin, confirmed, note
            )
        text = _norm(str(value))
        if not text:
            return None
        result_scalar = _set_dc_scalar(metadata, local_name, text)
        if result_scalar is None:
            return None
        action, before = result_scalar
        return _change(
            key, action, before, text, finding_code, origin, confirmed, note
        )

    raise MetadataFixError("Campo de metadato no soportado: %s" % key)


def _change(
    field: str,
    action: str,
    before: Any,
    after: Any,
    finding_code: str,
    origin: str,
    confirmed: bool,
    note: str,
) -> dict[str, Any]:
    return {
        "field": field,
        "action": action,
        "before": before,
        "after": after,
        "finding_code": finding_code,
        "origin": origin,
        "confirmed": confirmed,
        "note": note,
    }


def _ensure_unique_identifier(
    opf_root, metadata, *, origin: str = "derived_content"
) -> dict[str, Any] | None:
    """Garantiza que unique-identifier apunte a un dc:identifier con texto."""
    identifiers = [
        el
        for el in _dc_elements(metadata, "identifier")
        if _norm("".join(el.itertext()))
    ]
    if not identifiers:
        return None
    current = _norm(opf_root.get("unique-identifier"))
    if current and any(el.get("id") == current for el in identifiers):
        return None
    chosen = next((el for el in identifiers if el.get("id")), identifiers[0])
    target = chosen.get("id") or _unique_id(metadata, "pub-id")
    if not chosen.get("id"):
        chosen.set("id", target)
    opf_root.set("unique-identifier", target)
    return _change(
        "package:unique-identifier",
        "replace" if current else "add",
        current,
        target,
        "",
        origin,
        True,
        "Alineado el atributo unique-identifier con un dc:identifier existente.",
    )


def apply_proposals(
    opf_root,
    proposals: list[dict[str, Any]],
    *,
    overrides: dict[str, Any] | None = None,
    confirmed: list[str] | tuple[str, ...] | set[str] | None = None,
    replace_fields: list[str] | tuple[str, ...] | set[str] | None = None,
    now: str | None = None,
    source_key: str = "",
) -> dict[str, Any]:
    """Aplica propuestas y overrides al árbol OPF (lo modifica in situ).

    Devuelve ``{"changes": [...], "unapplied": [...], "pending": [...]}``.
    Los overrides tienen prioridad y se consideran confirmados; para campos
    de lista (modos/características) indican los valores que se añaden si no
    existen.
    """
    if opf_root.tag != OPF + "package" and _local(opf_root) != "package":
        raise MetadataFixError("El documento no es un package document OPF.")
    metadata = _metadata_element(opf_root, create=True)
    overrides = dict(overrides or {})
    confirmed_set = {str(item) for item in (confirmed or [])}
    replace_set = {str(item) for item in (replace_fields or [])}
    timestamp = now or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    if not _valid_modified(timestamp):
        raise MetadataFixError("now debe usar YYYY-MM-DDTHH:MM:SSZ: %s" % timestamp)

    changes: list[dict[str, Any]] = []
    unapplied: list[dict[str, Any]] = []
    consumed: set[str] = set()
    modified_field_applied = False

    for proposal in proposals:
        key = str(proposal.get("key") or "")
        if not key:
            continue
        if key in overrides:
            value = overrides[key]
            origin = "user_input"
            is_confirmed = True
            consumed.add(key)
        else:
            value = proposal.get("value")
            origin = str(proposal.get("origin") or "derived_evidence")
            is_confirmed = bool(proposal.get("auto")) or key in confirmed_set
            if key in confirmed_set:
                origin = "user_input"
        if not is_confirmed:
            unapplied.append(
                {
                    "kind": "confirmation_required",
                    "key": key,
                    "field": str(proposal.get("field") or key),
                    "finding_code": str(proposal.get("finding_code") or ""),
                    "value": value,
                    "message": proposal.get("note") or "",
                    "options": proposal.get("options") or ["confirm", "skip"],
                }
            )
            if key in consumed:
                consumed.discard(key)
            continue
        change = _apply_key(
            opf_root,
            metadata,
            key,
            value,
            origin=origin,
            confirmed=True,
            finding_code=str(proposal.get("finding_code") or ""),
            note=str(proposal.get("note") or ""),
        )
        if change is not None:
            changes.append(change)
            if key == "dcterms:modified":
                modified_field_applied = True

    # Overrides de campos que no estaban propuestos (edición explícita o
    # campos opcionales como autor, editorial, etc.).
    for key, value in overrides.items():
        if key in consumed:
            continue
        if key not in _KNOWN_KEYS:
            raise MetadataFixError("Campo de metadato no soportado: %s" % key)
        change = _apply_key(
            opf_root,
            metadata,
            key,
            value,
            origin="user_input",
            confirmed=True,
            finding_code="",
            note="Valor indicado por la persona usuaria.",
            replace=key in replace_set,
        )
        if change is not None:
            changes.append(change)
            if key == "dcterms:modified":
                modified_field_applied = True

    # Alinear unique-identifier con un identificador existente.
    alignment = _ensure_unique_identifier(opf_root, metadata)
    if alignment is not None:
        changes.append(alignment)

    # dcterms:modified debe reflejar la última modificación si hubo cambios.
    if changes and not modified_field_applied:
        existing_modified = _meta_elements(metadata, "dcterms:modified")
        before = _norm(existing_modified[0].text) if existing_modified else ""
        if before != timestamp:
            result = _set_meta_scalar(
                metadata, "dcterms:modified", timestamp, before_override=before
            )
            if result is not None:
                action, old = result
                changes.append(
                    _change(
                        "dcterms:modified",
                        action,
                        old,
                        timestamp,
                        "",
                        "convention",
                        True,
                        "Actualizado porque se aplicaron otros cambios de metadatos.",
                    )
                )

    return {"changes": changes, "unapplied": unapplied, "pending": unapplied}


def _resolve_book_language(opf_root, language: str = "") -> str:
    candidate = _norm(language)
    if candidate and _valid_bcp47(candidate):
        return candidate
    metadata = _metadata_element(opf_root)
    if metadata is not None:
        for value in _dc_texts(metadata, "language"):
            if _valid_bcp47(value):
                return value
    return ""


def preview_package_language_fix(
    opf_root, language: str = ""
) -> dict[str, Any] | None:
    """Propuesta visible para declarar ``xml:lang`` en el elemento package."""
    target = _resolve_book_language(opf_root, language)
    if not target:
        return None
    current = _norm(opf_root.get(XML_LANG))
    if current == target:
        return None
    return {
        "key": "package:xml:lang",
        "field": "package:xml:lang",
        "action": "replace" if current else "add",
        "value": target,
        "finding_code": "",
        "origin": "derived_content",
        "auto": True,
        "confirmed": True,
        "note": "Declarar xml:lang=\"%s\" en <package> (requerido por EPUB 3/Ace)."
        % target,
    }


def ensure_package_language(
    opf_root, language: str = ""
) -> dict[str, Any] | None:
    """Alinea ``xml:lang`` del package con dc:language si falta o difiere."""
    target = _resolve_book_language(opf_root, language)
    if not target:
        return None
    current = _norm(opf_root.get(XML_LANG))
    if current == target:
        return None
    opf_root.set(XML_LANG, target)
    return _change(
        "package xml:lang",
        "replace" if current else "add",
        current,
        target,
        "",
        "derived_content",
        True,
        "Idioma del package document alineado con dc:language.",
    )


def cleanup_empty_dc_elements(opf_root) -> list[dict[str, Any]]:
    """Elimina elementos dc:* vacíos que EPUBCheck rechaza en EPUB 3."""
    metadata = _metadata_element(opf_root)
    if metadata is None:
        return []
    removed: list[str] = []
    for el in list(metadata):
        if not isinstance(el.tag, str):
            continue
        try:
            qname = etree.QName(el)
        except Exception:  # noqa: BLE001
            continue
        if qname.namespace != DC_NS or len(el) > 0:
            continue
        if _norm("".join(el.itertext())):
            continue
        removed.append(qname.localname)
        metadata.remove(el)
    if not removed:
        return []
    return [
        _change(
            "empty dc:* metadata",
            "remove",
            ", ".join("dc:%s" % name for name in removed),
            "",
            "PACKAGE_METADATA",
            "derived_content",
            True,
            "Elementos dc:* vacíos retirados; EPUBCheck no permite cadenas vacías en metadatos.",
        )
    ]


def preview_unique_identifier_fix(opf_root) -> dict[str, Any] | None:
    """Propuesta visible para alinear ``unique-identifier`` con un identificador."""
    metadata = _metadata_element(opf_root)
    if metadata is None:
        return None
    identifiers = [
        el
        for el in _dc_elements(metadata, "identifier")
        if _norm("".join(el.itertext()))
    ]
    if not identifiers:
        return None
    current = _norm(opf_root.get("unique-identifier"))
    if current and any(el.get("id") == current for el in identifiers):
        return None
    chosen = next((el for el in identifiers if el.get("id")), identifiers[0])
    target = chosen.get("id") or _unique_id(metadata, "pub-id")
    return {
        "key": "package:unique-identifier",
        "field": "package:unique-identifier",
        "action": "replace" if current else "add",
        "value": target,
        "finding_code": "",
        "origin": "derived_content",
        "auto": True,
        "confirmed": True,
        "note": "Alinear el atributo unique-identifier con un dc:identifier existente (id=%s)."
        % target,
    }


def touch_modified(opf_root, timestamp: str) -> dict[str, Any] | None:
    """Actualiza ``dcterms:modified`` (lo añade si falta) tras un cambio."""
    if not _valid_modified(timestamp):
        raise MetadataFixError(
            "dcterms:modified debe usar YYYY-MM-DDTHH:MM:SSZ: %s" % timestamp
        )
    metadata = _metadata_element(opf_root, create=True)
    elements = _meta_elements(metadata, "dcterms:modified")
    before = _norm(elements[0].text) if elements else ""
    if before == timestamp:
        return None
    result = _set_meta_scalar(
        metadata, "dcterms:modified", timestamp, before_override=before
    )
    if result is None:
        return None
    action, old = result
    return _change(
        "dcterms:modified",
        action,
        old,
        timestamp,
        "",
        "convention",
        True,
        "Actualizado porque se aplicaron otros cambios.",
    )


def fix_metadata(
    opf_root,
    inventory: dict[str, Any],
    *,
    source_name: str = "libro.epub",
    source_key: str = "",
    text_sample: str = "",
    overrides: dict[str, Any] | None = None,
    confirmed: list[str] | tuple[str, ...] | set[str] | None = None,
    now: str | None = None,
) -> dict[str, Any]:
    """Conveniencia: propone y aplica en un solo paso."""
    built = build_proposals(
        inventory,
        source_name=source_name,
        source_key=source_key,
        text_sample=text_sample,
        now=now,
    )
    result = apply_proposals(
        opf_root,
        built["proposals"],
        overrides=overrides,
        confirmed=confirmed,
        now=now,
        source_key=source_key,
    )
    pending = list(built["pending"]) + list(result["unapplied"])
    return {
        "changes": result["changes"],
        "pending": pending,
        "proposals": built["proposals"],
    }
