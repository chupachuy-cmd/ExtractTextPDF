"""Reglas de auditoría para un EPUB existente.

Reutiliza los validadores del proyecto en modo lectura (sin modificar el libro)
y añade reglas propias de auditoría: versión, cifrado/DRM, metadatos de
accesibilidad ausentes, contraste entre lo declarado en el OPF y el contenido
observado, y la lista de comprobaciones que solo puede hacer una persona.
"""

from __future__ import annotations

from typing import Any

from ace_validate import ace_finding_code, ace_impact_to_severity, run_ace
from aria_validate import validate_aria_folder
from epub_audit_loader import LoadedEpub
from epub_validate import run_epubcheck, validate_epub_file, validate_folder

# (código, criterio, sugerencia, subcadenas que deben aparecer en el mensaje)
_CLASSIFICATION_RULES: list[tuple[str, str, str, tuple[str, ...]]] = [
    (
        "IMG_ALT_MISSING",
        "WCAG 2.2 1.1.1 · EPUB Accessibility 1.1",
        "Añadir texto alternativo adecuado a la imagen (o alt=\"\" si es decorativa).",
        ("imagen sin atributo alt", "imagen sin alt", "sin alt"),
    ),
    (
        "FIG_CAPTION_MISSING",
        "WCAG 2.2 1.1.1",
        "Añadir <figcaption> o revisar si la figura necesita descripción.",
        ("figcaption",),
    ),
    (
        "TABLE_ACCESSIBILITY",
        "WCAG 2.2 1.3.1",
        "Añadir <caption>, encabezados <th> con scope/headers y revisar tablas complejas.",
        ("tabla",),
    ),
    (
        "LANGUAGE_TAGGING",
        "WCAG 2.2 3.1.1 · 3.1.2",
        "Declarar lang/xml:lang con etiquetas BCP 47 válidas y coherentes.",
        ("no declara lang", "bcp 47", "lang y xml:lang", "lang sin xml:lang", "xml:lang"),
    ),
    (
        "DOCUMENT_TITLE",
        "WCAG 2.2 2.4.2",
        "Añadir un <title> no vacío a cada documento XHTML.",
        ("<title>", "sin title"),
    ),
    (
        "LANDMARK_MAIN",
        "WCAG 2.2 1.3.1 · 2.4.1",
        "Incluir un landmark principal (<main> o role='main').",
        ("falta el landmark", "role='main'", "main"),
    ),
    (
        "NAV_ACCESSIBLE_NAME",
        "WCAG 2.2 4.1.2 · EPUB 3.3",
        "Dar nombre accesible a nav/secciones (aria-label, aria-labelledby o encabezado).",
        ("nav sin aria-label", "sin nombre accesible ni encabezado"),
    ),
    (
        "HEADING_STRUCTURE",
        "WCAG 2.2 1.3.1 · 2.4.6",
        "Corregir jerarquía de encabezados: un h1 por documento y sin saltos de nivel.",
        ("no hay ningún <h1>", "más de un <h1>", "primer encabezado", "salto de nivel"),
    ),
    (
        "LINK_PURPOSE",
        "WCAG 2.2 2.4.4",
        "Dar a cada enlace un nombre accesible y comprensible fuera de contexto.",
        ("enlace sin nombre", "nombre ambiguo", "enlace con nombre ambiguo"),
    ),
    (
        "MATHML_STRUCTURE",
        "EPUB 3.3 · EPUB Accessibility 1.1",
        "Revisar MathML: namespace, properties='mathml', display y ausencia de scripts.",
        ("mathml", "math "),
    ),
    (
        "EPUB_SEMANTICS",
        "EPUB 3.3 · EPUB SSV 1.1",
        "Usar términos epub:type vigentes y adecuados al elemento; evitar deprecados.",
        ("epub:type", "término", "semantic", "epub ss"),
    ),
    (
        "ARIA_VALIDATION",
        "WAI-ARIA 1.2 · DPUB-ARIA 1.1",
        "Corregir roles, IDREF y atributos ARIA (ver detalle en el mensaje).",
        ("aria", "rol ", "role=", "tabindex", "doc-"),
    ),
    (
        "ABBREVIATION",
        "WCAG 2.2 3.1.4",
        "Revisar el marcado <abbr> y su expansión.",
        ("abbr",),
    ),
    (
        "MISSING_ACCESS_MODE",
        "EPUB Accessibility 1.1 · schema:accessMode",
        "Añadir metadatos schema:accessMode al OPF.",
        ("falta schema:accessmode",),
    ),
    (
        "MISSING_ACCESSIBILITY_FEATURE",
        "EPUB Accessibility 1.1 · schema:accessibilityFeature",
        "Añadir metadatos schema:accessibilityFeature al OPF.",
        ("falta schema:accessibilityfeature",),
    ),
    (
        "ACCESSIBILITY_HAZARD",
        "EPUB Accessibility 1.1 · schema:accessibilityHazard",
        "Declarar exactamente un schema:accessibilityHazard (p. ej. none).",
        ("schema:accessibilityhazard",),
    ),
    (
        "MISSING_ACCESSIBILITY_SUMMARY",
        "EPUB Accessibility 1.1 · schema:accessibilitySummary",
        "Añadir un schema:accessibilitySummary que describa la experiencia accesible.",
        ("falta schema:accessibilitysummary",),
    ),
    (
        "MISSING_CONFORMANCE",
        "EPUB Accessibility 1.1 · dcterms:conformsTo",
        "Valorar declarar dcterms:conformsTo tras la revisión manual/ACE.",
        ("conformsto",),
    ),
    (
        "MISSING_TITLE",
        "EPUB 3.3 · metadatos",
        "Añadir un dc:title no vacío al OPF.",
        ("falta dc:title",),
    ),
    (
        "MISSING_LANGUAGE",
        "EPUB 3.3 · metadatos",
        "Añadir dc:language con una etiqueta BCP 47 válida.",
        ("falta dc:language", "dc:language no es"),
    ),
    (
        "MISSING_IDENTIFIER",
        "EPUB 3.3 · metadatos",
        "Añadir dc:identifier y un unique-identifier válido.",
        ("falta dc:identifier", "unique-identifier", "dc:identifier"),
    ),
    (
        "PACKAGE_METADATA",
        "EPUB 3.3 · package document",
        "Revisar dcterms:modified y metadatos del package document.",
        ("dcterms:modified", "más de un dc:title"),
    ),
    (
        "NAVIGATION_STRUCTURE",
        "EPUB 3.3 · navegación",
        "Revisar el documento de navegación: nav toc único, landmarks y page-list.",
        ("properties='nav'", "epub:type='toc'", "nav de tipo toc", "landmarks", "page-list", "pagebreaksource"),
    ),
    (
        "MANIFEST_SPINE",
        "EPUB 3.3 · manifiesto y spine",
        "Corregir manifiesto/spine: ids, hrefs, archivos ausentes o no declarados.",
        ("manifiesto", "manifest", "spine", "itemref", "rootfile", "id duplicado", "id xml inválido"),
    ),
    (
        "XHTML_STRUCTURE",
        "EPUB 3.3 · XHTML",
        "Corregir el XHTML (namespace, elementos prohibidos, recursos remotos).",
        ("xhtml", "namespace", "elemento no permitido", "<a>", "<p>", "<span>", "<div>"),
    ),
    (
        "CSS_RULES",
        "EPUB 3.3 · CSS",
        "Revisar CSS (direction/unicode-bidi, recursos remotos, codificación).",
        ("css",),
    ),
    (
        "CONTAINER",
        "EPUB 3.3 · OCF",
        "Corregir el contenedor: mimetype, container.xml, ZIP o nombres de archivo.",
        ("mimetype", "container", "epub está vacío", "zip", "nombre de archivo", "rootfile"),
    ),
    (
        "FILE_NAMES",
        "EPUB 3.3 · OCF",
        "Renombrar archivos con espacios, caracteres prohibidos o nombres demasiado largos.",
        ("nombre de archivo problemático", "archivo no declarado"),
    ),
]

_CRITERION_BY_CODE = {
    code: criterion for code, criterion, _hint, _needles in _CLASSIFICATION_RULES
}
_FIX_HINT_BY_CODE = {
    code: hint for code, _criterion, hint, _needles in _CLASSIFICATION_RULES
}

MANUAL_CHECKS: list[dict[str, str]] = [
    {
        "id": "contrast",
        "label": "Contraste de color suficiente (texto/fondo)",
        "criterion": "WCAG 2.2 1.4.3 · 1.4.6",
        "note": "Requiere revisión visual en navegador/lector.",
    },
    {
        "id": "reflow",
        "label": "Reflow, zoom y espaciado sin pérdida de contenido",
        "criterion": "WCAG 2.2 1.4.4 · 1.4.10 · 1.4.12",
        "note": "Probar con distintos tamaños de ventana y tamaño de fuente.",
    },
    {
        "id": "focus",
        "label": "Foco visible y orden de tabulación lógico",
        "criterion": "WCAG 2.2 2.4.3 · 2.4.7 · 2.4.11",
        "note": "Requiere navegación con teclado en un lector real.",
    },
    {
        "id": "reading_order",
        "label": "Orden de lectura y estructura semántica coherentes",
        "criterion": "WCAG 2.2 1.3.2 · 2.4.6",
        "note": "Revisar manualmente el orden con lector de pantalla.",
    },
    {
        "id": "alt_quality",
        "label": "Calidad y adecuación de los textos alternativos",
        "criterion": "WCAG 2.2 1.1.1",
        "note": "La presencia de alt no garantiza que describa bien la imagen.",
    },
    {
        "id": "color_not_sole",
        "label": "El color no es el único medio de transmitir información",
        "criterion": "WCAG 2.2 1.4.1",
        "note": "Revisar gráficos, tablas y resaltados.",
    },
    {
        "id": "screen_reader",
        "label": "Prueba con lector de pantalla (NVDA/VoiceOver/TalkBack)",
        "criterion": "EPUB Accessibility 1.1",
        "note": "Ninguna comprobación automática sustituye esta prueba.",
    },
    {
        "id": "math_description",
        "label": "Calidad de la descripción de MathML y figuras complejas",
        "criterion": "WCAG 2.2 1.1.1 · EPUB Accessibility 1.1",
        "note": "Comprobar si las fórmulas y figuras requieren descripción ampliada.",
    },
    {
        "id": "audio_video",
        "label": "Alternativas de audio/video y controles accesibles",
        "criterion": "WCAG 2.2 1.2.x · 2.1.1",
        "note": "Solo si el EPUB incluye audio, vídeo o contenido interactivo.",
    },
]


def _finding(
    code: str,
    severity: str,
    criterion: str,
    message: str,
    *,
    file: str = "",
    fix_hint: str = "",
    source: str = "audit",
    category: str = "",
) -> dict[str, Any]:
    return {
        "code": code,
        "severity": severity,
        "criterion": criterion,
        "message": message,
        "file": file or "",
        "fix_hint": fix_hint,
        "source": source,
        "category": category or _category_for(criterion),
    }


def _category_for(criterion: str) -> str:
    text = criterion.lower()
    if "wcag" in text:
        return "accesibilidad"
    if "schema:" in text or "accessibility" in text:
        return "accesibilidad"
    if "aria" in text:
        return "aria"
    if "semantic" in text or "ssv" in text:
        return "semantica"
    return "estructura"


def classify_issue(message: str, file: str = "") -> tuple[str, str, str]:
    """Devuelve ``(code, criterion, fix_hint)`` para un mensaje de validador."""
    lowered = (message or "").lower()
    for code, criterion, hint, needles in _CLASSIFICATION_RULES:
        if any(needle in lowered for needle in needles):
            return code, criterion, hint
    return (
        "EPUB_GENERAL",
        "EPUB 3.3",
        "Revisar la incidencia con el detalle indicado.",
    )


def _issue_finding(issue: Any, source: str) -> dict[str, Any]:
    level = str(getattr(issue, "level", "") or "info")
    message = str(getattr(issue, "message", "") or "")
    file = str(getattr(issue, "file", "") or "")
    code, criterion, hint = classify_issue(message, file)
    severity = level if level in ("error", "warning", "info") else "info"
    return _finding(
        code,
        severity,
        criterion,
        message,
        file=file,
        fix_hint=hint,
        source=source,
    )


def _has_code(findings: list[dict[str, Any]], code: str) -> bool:
    return any(item["code"] == code for item in findings)


def _dedupe(findings: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: set[tuple[str, str, str, str]] = set()
    result: list[dict[str, Any]] = []
    for item in findings:
        key = (
            item["severity"],
            item["code"],
            item.get("file") or "",
            item.get("message") or "",
        )
        if key in seen:
            continue
        seen.add(key)
        result.append(item)
    return result


def _declared_vs_observed(
    inventory: dict[str, Any],
    findings: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    extra: list[dict[str, Any]] = []
    claims = inventory.get("claims") or {}
    features = {
        value.strip().lower()
        for value in claims.get("accessibility_features") or []
        if value
    }
    content = inventory.get("content") or {}
    nav = inventory.get("navigation") or {}

    def add(code: str, severity: str, crystal: str, message: str, hint: str) -> None:
        extra.append(
            _finding(
                code,
                severity,
                crystal,
                message,
                fix_hint=hint,
                source="audit",
                category="accesibilidad",
            )
        )

    images = int(content.get("images") or 0)
    missing_alt = int(content.get("images_missing_alt") or 0)
    if "alternativetext" in features and images > 0 and missing_alt > 0:
        add(
            "CLAIM_ALT_MISMATCH",
            "error",
            "EPUB Accessibility 1.1 · WCAG 2.2 1.1.1",
            "El OPF declara accessibilityFeature 'alternativeText', pero %d de %d imágenes carecen de atributo alt."
            % (missing_alt, images),
            "Corregir las imágenes sin alt o retirar la declaración hasta que sea cierta.",
        )
    if "alternativetext" not in features and images > 0 and missing_alt == 0:
        add(
            "ALT_NOT_DECLARED",
            "info",
            "EPUB Accessibility 1.1",
            "Las imágenes tienen texto alternativo, pero el OPF no declara accessibilityFeature 'alternativeText'.",
            "Añadir 'alternativeText' a schema:accessibilityFeature.",
        )

    math_count = int(content.get("math") or 0)
    if "mathml" in features and math_count == 0:
        add(
            "CLAIM_MATHML_MISMATCH",
            "error",
            "EPUB Accessibility 1.1",
            "El OPF declara accessibilityFeature 'MathML', pero no se encontró ningún elemento MathML en el contenido.",
            "Retirar la declaración o añadir el MathML que falta.",
        )
    if "mathml" not in features and math_count > 0:
        add(
            "MATHML_NOT_DECLARED",
            "warning",
            "EPUB Accessibility 1.1",
            "Hay %d elemento(s) MathML, pero el OPF no declara accessibilityFeature 'MathML'." % math_count,
            "Añadir 'MathML' a schema:accessibilityFeature y properties='mathml' en los documentos.",
        )

    if "tableofcontents" in features and not nav.get("toc"):
        add(
            "CLAIM_TOC_MISMATCH",
            "error",
            "EPUB Accessibility 1.1",
            "El OPF declara accessibilityFeature 'tableOfContents', pero no se encontró índice navegable (nav toc o NCX).",
            "Añadir un documento de navegación con epub:type='toc' o retirar la declaración.",
        )

    page_claims = features & {"printpagenumbers", "pagenavigation"}
    pagebreaks = int(content.get("pagebreaks") or 0)
    if page_claims and pagebreaks == 0 and not nav.get("page_list"):
        add(
            "CLAIM_PAGES_MISMATCH",
            "error",
            "EPUB Accessibility 1.1",
            "El OPF declara numeración de páginas (%s), pero no hay saltos de página ni page-list."
            % ", ".join(sorted(page_claims)),
            "Añadir doc-pagebreak/page-list o retirar la declaración.",
        )

    if "aria" in features and not content.get("aria_roles"):
        add(
            "CLAIM_ARIA_MISMATCH",
            "warning",
            "EPUB Accessibility 1.1",
            "El OPF declara accessibilityFeature 'ARIA', pero no se encontraron roles ARIA en el contenido.",
            "Revisar la declaración o añadir los roles necesarios.",
        )

    if "structuralnavigation" in features and int(inventory.get("spine_count") or 0) == 0:
        add(
            "CLAIM_NAVIGATION_MISMATCH",
            "error",
            "EPUB Accessibility 1.1",
            "El OPF declara 'structuralNavigation', pero el spine está vacío.",
            "Revisar el spine y la navegación estructural.",
        )
    return extra


def _missing_metadata_findings(
    inventory: dict[str, Any],
    findings: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    extra: list[dict[str, Any]] = []
    metadata = inventory.get("metadata") or {}
    claims = inventory.get("claims") or {}
    is_epub3 = bool((inventory.get("package") or {}).get("is_epub3"))

    def add(code: str, severity: str, message: str, hint: str) -> None:
        if not _has_code(findings, code) and not _has_code(extra, code):
            extra.append(
                _finding(
                    code,
                    severity,
                    _CRITERION_BY_CODE.get(code, "EPUB Accessibility 1.1"),
                    message,
                    fix_hint=hint,
                    source="audit",
                    category="accesibilidad",
                )
            )

    if not claims.get("access_modes"):
        add(
            "MISSING_ACCESS_MODE",
            "error" if is_epub3 else "warning",
            "Falta schema:accessMode en los metadatos del OPF.",
            "Añadir schema:accessMode (p. ej. textual, visual).",
        )
    if not claims.get("accessibility_features"):
        add(
            "MISSING_ACCESSIBILITY_FEATURE",
            "error" if is_epub3 else "warning",
            "Falta schema:accessibilityFeature en los metadatos del OPF.",
            "Declarar las características de accesibilidad verificadas.",
        )
    if not claims.get("hazards"):
        add(
            "ACCESSIBILITY_HAZARD",
            "error" if is_epub3 else "warning",
            "Falta schema:accessibilityHazard en los metadatos del OPF.",
            "Declarar el riesgo de accesibilidad (normalmente 'none').",
        )
    if not claims.get("summary"):
        add(
            "MISSING_ACCESSIBILITY_SUMMARY",
            "warning",
            "Falta schema:accessibilitySummary en los metadatos del OPF.",
            "Añadir un resumen de accesibilidad legible.",
        )
    if not metadata.get("title"):
        add(
            "MISSING_TITLE",
            "error",
            "Falta dc:title en los metadatos del OPF.",
            "Añadir el título del libro.",
        )
    if not metadata.get("language"):
        add(
            "MISSING_LANGUAGE",
            "error",
            "Falta dc:language en los metadatos del OPF.",
            "Añadir el idioma principal con una etiqueta BCP 47.",
        )
    if not metadata.get("identifier"):
        add(
            "MISSING_IDENTIFIER",
            "error",
            "Falta dc:identifier en los metadatos del OPF.",
            "Añadir un identificador único.",
        )
    return extra


def _epubcheck_finding(result: dict[str, Any], source_name: str) -> list[dict[str, Any]]:
    if not result.get("available") or result.get("ok"):
        return []
    excerpt = (result.get("output") or "").strip()
    if len(excerpt) > 500:
        excerpt = excerpt[:500] + "…"
    return [
        _finding(
            "EPUBCHECK",
            "error",
            "EPUB 3.3 · EPUBCheck",
            "EPUBCheck encontró problemas (código de salida %s): %s"
            % (result.get("returncode"), excerpt or "sin salida"),
            file=source_name,
            fix_hint="Revisar la salida completa de EPUBCheck y corregir los errores.",
            source="epubcheck",
            category="estructura",
        )
    ]


def _resolve_ace_file(loaded: LoadedEpub, value: str) -> str:
    """Ace suele reportar solo el nombre base de los documentos; lo resolvemos
    a su ruta relativa dentro del EPUB cuando sea inequívoca."""
    name = (value or "").replace("\\", "/").strip().lstrip("./")
    if not name:
        return loaded.source_name
    if "/" in name or loaded.root is None:
        return name
    root = loaded.root
    try:
        if not root.is_dir():
            return name
        direct = root / name
        if direct.is_file():
            return name
        matches = [p for p in root.rglob(name) if p.is_file()]
    except OSError:
        return name
    if len(matches) == 1:
        return matches[0].relative_to(root).as_posix()
    opf_dir = (root / loaded.opf_rel).parent if loaded.opf_rel else root
    preferred = [p for p in matches if p.parent == opf_dir]
    if len(preferred) == 1:
        return preferred[0].relative_to(root).as_posix()
    if matches:
        # Si hay varias coincidencias, preferimos la primera en orden estable.
        return sorted(matches, key=lambda p: p.as_posix())[0].relative_to(root).as_posix()
    return name


def _ace_findings(ace_info: dict[str, Any], loaded: LoadedEpub) -> list[dict[str, Any]]:
    """Convierte las violaciones de Ace by DAISY en hallazgos de auditoría."""
    if not ace_info.get("available"):
        return []
    findings: list[dict[str, Any]] = []
    for violation in ace_info.get("violations") or []:
        raw_file = str(violation.get("file") or "").strip()
        file_name = _resolve_ace_file(loaded, raw_file) if raw_file else loaded.source_name
        rule = str(violation.get("rule") or "unknown")
        impact = str(violation.get("impact") or "moderate").lower()
        severity = ace_impact_to_severity(impact)
        description = (
            violation.get("description")
            or violation.get("test_description")
            or rule
        )
        message = "Ace by DAISY · %s: %s" % (rule, str(description).strip())
        selector = str(violation.get("selector") or "").strip()
        cfi = str(violation.get("cfi") or "").strip()
        if selector:
            message += " [selector: %s]" % selector
        elif cfi:
            message += " [CFI: %s]" % cfi
        help_url = str(violation.get("help_url") or "").strip()
        hint = str(
            violation.get("help_description")
            or violation.get("test_description")
            or ""
        ).strip()
        if help_url:
            hint = (hint + " " if hint else "") + "Ver: %s" % help_url
        if not hint:
            hint = "Corregir la regla '%s' señalada por Ace by DAISY." % rule
        findings.append(
            _finding(
                ace_finding_code(rule),
                severity,
                "WCAG 2.2 · Ace by DAISY",
                message,
                file=file_name,
                fix_hint=hint,
                source="ace",
                category="accesibilidad",
            )
        )
    return findings


def run_rules(
    loaded: LoadedEpub,
    inventory: dict[str, Any],
    *,
    run_epubcheck_check: bool = False,
    epubcheck_jar: str | None = None,
    run_ace_check: bool = False,
    ace_path: str | None = None,
    epubcheck_timeout: int | str | None = None,
    ace_timeout: int | str | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any] | None, dict[str, Any] | None, list[str]]:
    """Ejecuta los validadores y reglas de auditoría.

    Devuelve ``(findings, epubcheck, ace, limitations)``.
    """
    findings: list[dict[str, Any]] = []
    limitations: list[str] = []
    is_epub3 = bool((inventory.get("package") or {}).get("is_epub3"))

    # Notas del contenedor (mimetype, container.xml ausente, etc.).
    for note in loaded.notes:
        if note.startswith("El EPUB contiene"):
            continue
        findings.append(
            _finding(
                "CONTAINER_NOTE",
                "warning",
                "EPUB 3.3 · OCF",
                note,
                file=loaded.source_name,
                fix_hint="Revisar el contenedor y el package document.",
                source="loader",
                category="estructura",
            )
        )

    if not is_epub3:
        findings.append(
            _finding(
                "EPUB_VERSION_NOT_3",
                "warning",
                "EPUB 3.3",
                "El package document declara versión '%s'; el estándar actual es EPUB 3."
                % (loaded.version or "desconocida"),
                file=loaded.opf_rel,
                fix_hint="Planificar la migración a EPUB 3 para accesibilidad y navegación modernas.",
                source="audit",
                category="estructura",
            )
        )
        limitations.append(
            "El EPUB no declara versión 3.x; se omiten las comprobaciones estrictas de EPUB 3.3."
        )

    if loaded.drm_detected:
        findings.append(
            _finding(
                "DRM_PROTECTED",
                "blocker",
                "EPUB Accessibility 1.1",
                "El EPUB contiene cifrado/DRM; no se puede garantizar la auditoría del contenido protegido.",
                file="META-INF",
                fix_hint="Auditar una versión sin DRM o revisar el contrato de distribución.",
                source="loader",
                category="accesibilidad",
            )
        )
        limitations.append(
            "El EPUB parece tener DRM; algunas comprobaciones de contenido pueden no ser fiables."
        )
    elif loaded.encrypted:
        findings.append(
            _finding(
                "ENCRYPTED_RESOURCES",
                "warning",
                "EPUB 3.3 · OCF",
                "El EPUB contiene recursos cifrados u ofuscados (habitualmente fuentes).",
                file="META-INF/encryption.xml",
                fix_hint="Verificar que los recursos cifrados no bloquean la lectura ni la accesibilidad.",
                source="loader",
                category="estructura",
            )
        )

    # Validadores propios reutilizados en modo lectura.
    issues: list[Any] = []
    if loaded.epub_path is not None and loaded.epub_path.is_file():
        try:
            issues.extend(validate_epub_file(loaded.epub_path))
        except Exception as exc:  # noqa: BLE001
            limitations.append("No se pudo validar el ZIP del EPUB: %s" % exc)
    try:
        issues.extend(
            validate_folder(
                loaded.root,
                check_accessibility=True,
                check_spec=is_epub3,
            )
        )
    except Exception as exc:  # noqa: BLE001
        limitations.append("No se pudo ejecutar la validación estructural: %s" % exc)
    try:
        issues.extend(validate_aria_folder(loaded.root))
    except Exception as exc:  # noqa: BLE001
        limitations.append("No se pudo ejecutar la validación ARIA: %s" % exc)

    for issue in issues:
        findings.append(_issue_finding(issue, "validator"))

    findings.extend(_missing_metadata_findings(inventory, findings))
    findings.extend(_declared_vs_observed(inventory, findings))

    # EPUBCheck opcional.
    epubcheck_info: dict[str, Any] | None = None
    if run_epubcheck_check:
        target = loaded.epub_path if loaded.epub_path is not None else loaded.root
        try:
            result = run_epubcheck(
                target, epubcheck_jar, timeout=epubcheck_timeout
            )
            epubcheck_info = {
                "available": bool(result.available),
                "ok": bool(result.ok),
                "returncode": result.returncode,
                "output": result.output,
                "command": result.command,
            }
        except Exception as exc:  # noqa: BLE001
            epubcheck_info = {
                "available": False,
                "ok": False,
                "returncode": None,
                "output": str(exc),
                "command": "",
            }
        if not epubcheck_info.get("available"):
            limitations.append(
                "EPUBCheck no disponible: %s" % (epubcheck_info.get("output") or "sin detalle")
            )
        else:
            findings.extend(_epubcheck_finding(epubcheck_info, loaded.source_name))

    # Ace by DAISY opcional.
    ace_info: dict[str, Any] | None = None
    if run_ace_check:
        target = loaded.epub_path if loaded.epub_path is not None else loaded.root
        try:
            ace_result = run_ace(target, ace_path, timeout=ace_timeout)
            ace_info = ace_result.as_dict()
        except Exception as exc:  # noqa: BLE001
            ace_info = {
                "available": False,
                "ok": False,
                "returncode": None,
                "output": str(exc),
                "command": "",
                "version": "",
                "violations": [],
                "counts": {
                    "critical": 0,
                    "serious": 0,
                    "moderate": 0,
                    "minor": 0,
                    "total": 0,
                },
                "rules": [],
                "report_found": False,
            }
        if not ace_info.get("available"):
            limitations.append(
                "Ace by DAISY no disponible: %s"
                % (ace_info.get("output") or "sin detalle")
            )
        else:
            findings.extend(_ace_findings(ace_info, loaded))
            if ace_info.get("returncode") not in (0, None):
                limitations.append(
                    "Ace by DAISY terminó con errores (código %s); sus resultados pueden estar incompletos."
                    % ace_info.get("returncode")
                )

    limitations.append(
        "La auditoría automática no sustituye la revisión manual ni una prueba con lector de pantalla."
    )
    return _dedupe(findings), epubcheck_info, ace_info, limitations


def allowed_manual_checks() -> list[dict[str, str]]:
    return [dict(item) for item in MANUAL_CHECKS]
