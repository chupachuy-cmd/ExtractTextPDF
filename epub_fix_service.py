"""Servicio de corrección de metadatos de EPUB existentes (MVP).

Flujo: carga segura → auditoría → propuestas → aplicación en copia temporal →
empaquetado → reauditoría de verificación → informe ``epub_fix/1``.

El archivo original nunca se modifica. Si la verificación detecta errores
nuevos o hallazgos objetivo que no desaparecen, no se entrega EPUB corregido.
"""

from __future__ import annotations

import hashlib
import re
import shutil
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from lxml import etree

from epub_audit_inventory import build_inventory
from epub_audit_loader import (
    LoadedEpub,
    cleanup_loaded,
    load_epub_bytes,
    load_epub_folder,
    load_epub_path,
)
from epub_audit_report import build_audit_report
from epub_audit_rules import run_rules
from epub_audit_service import audit_epub_bytes
from epub_acronyms_fix import (
    approved_entries,
    build_acronym_inventory,
    book_slug,
)
from epub_content_fix import (
    ContentFixError,
    apply_content_proposals,
    build_content_proposals,
)
from epub_fix_report import build_fix_report
from epub_fix_writer import pack_epub_folder, write_epub_file
from epub_metadata_fix import (
    MetadataFixError,
    apply_proposals,
    build_proposals,
    cleanup_empty_dc_elements,
    ensure_package_language,
    preview_package_language_fix,
    preview_unique_identifier_fix,
    touch_modified,
)
from safe_zip import cleanup_temp_root

_FIXABLE_FINDING_CODES = {
    "MISSING_TITLE",
    "MISSING_LANGUAGE",
    "MISSING_IDENTIFIER",
    "MISSING_ACCESS_MODE",
    "MISSING_ACCESSIBILITY_FEATURE",
    "ACCESSIBILITY_HAZARD",
    "MISSING_ACCESSIBILITY_SUMMARY",
    "MISSING_CONFORMANCE",
}


class EpubFixError(ValueError):
    """El EPUB no se puede corregir o la verificación posterior falló."""


def fixed_epub_name(source_name: str) -> str:
    """``libro.epub`` → ``libro.corregido.epub``."""
    raw = str(source_name or "").strip() or "libro.epub"
    path = Path(raw)
    stem = path.stem if path.suffix.lower() == ".epub" else path.name
    stem = stem or "libro"
    return "%s.corregido.epub" % stem


def _audit_loaded_fix(
    loaded: LoadedEpub,
    *,
    run_epubcheck: bool,
    epubcheck_jar: str | None,
    run_ace: bool,
    ace_path: str | None,
    epubcheck_timeout: int | str | None,
    ace_timeout: int | str | None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    inventory = build_inventory(loaded)
    findings, epubcheck, ace, limitations = run_rules(
        loaded,
        inventory,
        run_epubcheck_check=run_epubcheck,
        epubcheck_jar=epubcheck_jar,
        run_ace_check=run_ace,
        ace_path=ace_path,
        epubcheck_timeout=epubcheck_timeout,
        ace_timeout=ace_timeout,
    )
    report = build_audit_report(
        loaded,
        inventory,
        findings,
        epubcheck=epubcheck,
        ace=ace,
        limitations=limitations,
    )
    return inventory, report


def _collect_text_sample(
    loaded: LoadedEpub, inventory: dict[str, Any], *, limit: int = 6000
) -> str:
    """Texto de los primeros documentos del spine para detectar idioma."""
    hrefs = [
        str(entry.get("href") or "")
        for entry in inventory.get("spine") or []
        if entry.get("href")
    ]
    if not hrefs:
        hrefs = [
            str(doc.get("href") or "")
            for doc in inventory.get("documents") or []
            if doc.get("href")
        ]
    chunks: list[str] = []
    total = 0
    parser = etree.XMLParser(
        resolve_entities=False, no_network=True, recover=True
    )
    for href in hrefs:
        path = loaded.package_dir / href
        if not path.is_file():
            continue
        try:
            root = etree.parse(str(path), parser).getroot()
        except Exception:  # noqa: BLE001
            continue
        for bad in root.xpath(
            "//*[local-name()='script' or local-name()='style']"
        ):
            parent = bad.getparent()
            if parent is not None:
                parent.remove(bad)
        text = re.sub(r"\s+", " ", " ".join(root.itertext())).strip()
        if not text:
            continue
        chunks.append(text)
        total += len(text)
        if total >= limit:
            break
    return " ".join(chunks)[:limit]


def _content_digest(root: Path) -> str:
    """Hash estable del contenido de una carpeta EPUB (para IDs deterministas)."""
    digest = hashlib.sha256()
    files = sorted(
        (path for path in root.rglob("*") if path.is_file()),
        key=lambda path: path.relative_to(root).as_posix(),
    )
    for path in files:
        rel = path.relative_to(root).as_posix().encode("utf-8")
        digest.update(rel)
        digest.update(b"\0")
        digest.update(path.read_bytes())
        digest.update(b"\0")
    return digest.hexdigest()


def _severe_keys(report: dict[str, Any]) -> set[tuple[str, str]]:
    keys: set[tuple[str, str]] = set()
    for finding in report.get("findings") or []:
        code = str(finding.get("code") or "")
        if code == "EPUBCHECK":
            continue
        if finding.get("severity") in ("blocker", "error"):
            keys.add((code, str(finding.get("file") or "")))
    return keys


def _epubcheck_signatures(report: dict[str, Any]) -> set[str]:
    """Firma de errores de EPUBCheck sin ruta temporal ni línea/columna."""
    check = report.get("epubcheck") or {}
    output = str(check.get("output") or "")
    signatures: set[str] = set()
    for raw_line in output.splitlines():
        line = raw_line.strip()
        if not (line.startswith("ERROR(") or line.startswith("FATAL(")):
            continue
        normalized = re.sub(
            r"^(ERROR|FATAL)\(([^)]+)\):\s*", r"\1(\2): ", line
        )
        normalized = re.sub(
            r"^(ERROR|FATAL)\([^)]+\):\s*.*?\.epub[/\\]",
            lambda match: match.group(0).split(":", 1)[0] + ": ",
            normalized,
            flags=re.IGNORECASE,
        )
        normalized = re.sub(r"\(\d+,\d+\)", "", normalized)
        signatures.add(normalized)
    return signatures


def _find_finding_message(
    report: dict[str, Any], code: str, file_name: str
) -> str:
    for finding in report.get("findings") or []:
        if (
            str(finding.get("code") or "") == code
            and str(finding.get("file") or "") == file_name
            and finding.get("severity") in ("blocker", "error")
        ):
            message = re.sub(r"\s+", " ", str(finding.get("message") or "")).strip()
            return message[:240]
    return ""


def _build_verification(
    before: dict[str, Any],
    after: dict[str, Any],
    target_codes: set[str],
) -> dict[str, Any]:
    before_findings = before.get("findings") or []
    after_findings = after.get("findings") or []
    before_codes = {str(item.get("code") or "") for item in before_findings}
    after_codes = {str(item.get("code") or "") for item in after_findings}
    new_keys = sorted(_severe_keys(after) - _severe_keys(before))
    new_error_findings: list[str] = []
    for code, file_name in new_keys:
        label = "%s (%s)" % (code, file_name) if file_name else code
        message = _find_finding_message(after, code, file_name)
        if message and code != "EPUBCHECK":
            label = "%s: %s" % (label, message)
        new_error_findings.append(label)
    new_epubcheck = sorted(
        _epubcheck_signatures(after) - _epubcheck_signatures(before)
    )
    for signature in new_epubcheck:
        new_error_findings.append("EPUBCHECK: %s" % signature[:300])
    new_error_codes = sorted({code for code, _ in new_keys})
    if new_epubcheck:
        new_error_codes = sorted(set(new_error_codes) | {"EPUBCHECK"})
    unresolved = sorted(
        target_codes & after_codes & _FIXABLE_FINDING_CODES
    )
    resolved = sorted(before_codes - after_codes)
    return {
        "status": after.get("status", ""),
        "summary": after.get("summary") or {},
        "resolved_codes": resolved,
        "remaining_codes": sorted(after_codes),
        "new_error_codes": new_error_codes,
        "new_error_findings": new_error_findings,
        "new_epubcheck_signatures": new_epubcheck,
        "unresolved_targets": unresolved,
    }


def _fix_loaded(
    loaded: LoadedEpub,
    *,
    overrides: dict[str, Any] | None = None,
    confirmed: list[str] | tuple[str, ...] | set[str] | None = None,
    replace_fields: list[str] | tuple[str, ...] | set[str] | None = None,
    now: str | None = None,
    run_epubcheck: bool = False,
    epubcheck_jar: str | None = None,
    run_ace: bool = False,
    ace_path: str | None = None,
    epubcheck_timeout: int | str | None = None,
    ace_timeout: int | str | None = None,
) -> dict[str, Any]:
    if loaded.drm_detected:
        raise EpubFixError(
            "El EPUB contiene DRM/cifrado no admitido; no se puede corregir."
        )
    version = str(loaded.version or "").strip()
    if not version.startswith("3"):
        raise EpubFixError(
            "Solo se corrige EPUB 3.x; este EPUB declara la versión %s."
            % (version or "desconocida")
        )

    inventory, before = _audit_loaded_fix(
        loaded,
        run_epubcheck=run_epubcheck,
        epubcheck_jar=epubcheck_jar,
        run_ace=run_ace,
        ace_path=ace_path,
        epubcheck_timeout=epubcheck_timeout,
        ace_timeout=ace_timeout,
    )
    timestamp = now or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    source_hash = loaded.sha256 or _content_digest(loaded.root)
    source_key = source_hash
    text_sample = _collect_text_sample(loaded, inventory)
    proposals = build_proposals(
        inventory,
        source_name=loaded.source_name,
        source_key=source_key,
        text_sample=text_sample,
        now=timestamp,
    )

    try:
        tree = etree.parse(
            str(loaded.opf_path),
            etree.XMLParser(resolve_entities=False, no_network=True),
        )
    except Exception as exc:  # noqa: BLE001
        raise EpubFixError("El package document no es XML válido: %s" % exc) from exc
    opf_root = tree.getroot()
    all_overrides = dict(overrides or {})
    content_overrides = {
        str(key): value
        for key, value in all_overrides.items()
        if str(key).startswith("content:")
    }
    metadata_overrides = {
        str(key): value
        for key, value in all_overrides.items()
        if not str(key).startswith("content:")
    }
    confirmed_set = {str(item) for item in (confirmed or [])}
    content_confirmed = [
        key for key in confirmed_set if key.startswith("content:")
    ]
    metadata_confirmed = [
        key for key in confirmed_set if not key.startswith("content:")
    ]
    metadata_replace = {
        str(key)
        for key in (replace_fields or [])
        if not str(key).startswith("content:")
    }
    try:
        applied = apply_proposals(
            opf_root,
            proposals["proposals"],
            overrides=metadata_overrides,
            confirmed=metadata_confirmed,
            replace_fields=metadata_replace,
            now=timestamp,
            source_key=source_key,
        )
    except MetadataFixError as exc:
        raise EpubFixError(str(exc)) from exc
    empty_dc_changes = cleanup_empty_dc_elements(opf_root)
    package_language_change = ensure_package_language(opf_root)

    try:
        wants_existing_alt = any(
            key.startswith("content:img_alt:") for key in content_overrides
        )
        wants_language_parts = any(
            key.startswith("content:language_parts:")
            for key in content_confirmed
        )
        wants_acronyms = "content:acronyms" in content_confirmed
        wants_glossary = "content:acronyms_glossary" in content_confirmed
        acronym_slug = book_slug(loaded.source_name)
        acronym_entries = approved_entries(acronym_slug)
        content_built = build_content_proposals(
            loaded,
            inventory,
            opf_root,
            include_existing_alt=wants_existing_alt,
            include_language_parts=wants_language_parts,
            include_acronyms=wants_acronyms,
            include_glossary=wants_glossary,
            acronym_entries=acronym_entries,
            acronym_slug=acronym_slug,
        )
        if wants_existing_alt:
            content_built["proposals"] = [
                item
                for item in content_built.get("proposals") or []
                if not (
                    item.get("content_kind") == "image_alt"
                    and item.get("is_existing")
                    and item.get("key") not in content_overrides
                )
            ]
        effective_content_confirmed = set(content_confirmed)
        if str(metadata_overrides.get("dc:language") or "").strip():
            # La persona acaba de indicar el idioma del libro: las correcciones
            # mecánicas de lang/xml:lang de los documentos quedan habilitadas.
            effective_content_confirmed.update(
                item["key"]
                for item in content_built.get("proposals") or []
                if item.get("content_kind") == "html_lang" and item.get("key")
            )
        content_applied = apply_content_proposals(
            loaded,
            opf_root,
            content_built.get("proposals") or [],
            overrides=content_overrides,
            confirmed=effective_content_confirmed,
        )
    except ContentFixError as exc:
        raise EpubFixError(str(exc)) from exc

    reconciled_changes: list[dict[str, Any]] = []
    if content_applied.get("changes"):
        # El contenido cambió (p. ej. se añadió un alt o un glosario):
        # recalcular solo las propuestas automáticas de metadatos que ahora
        # estén respaldadas, con el OPF ya actualizado en la copia temporal.
        try:
            loaded.opf_path.write_bytes(
                etree.tostring(tree, xml_declaration=True, encoding="UTF-8")
            )
            fresh_inventory = build_inventory(loaded)
            fresh_built = build_proposals(
                fresh_inventory,
                source_name=loaded.source_name,
                source_key=source_hash,
                text_sample=text_sample,
                now=timestamp,
            )
            auto_only = [
                item
                for item in fresh_built.get("proposals") or []
                if item.get("auto")
            ]
            if auto_only:
                rec = apply_proposals(
                    opf_root,
                    auto_only,
                    overrides={},
                    confirmed=[],
                    now=timestamp,
                    source_key=source_hash,
                )
                reconciled_changes = list(rec.get("changes") or [])
        except MetadataFixError as exc:
            raise EpubFixError(str(exc)) from exc

    changes = (
        list(applied.get("changes") or [])
        + list(empty_dc_changes or [])
        + ([package_language_change] if package_language_change else [])
        + list(content_applied.get("changes") or [])
        + reconciled_changes
    )
    if changes and not any(
        item.get("field") == "dcterms:modified" for item in changes
    ):
        touched = touch_modified(opf_root, timestamp)
        if touched:
            changes.append(touched)
    pending = (
        list(proposals.get("pending") or [])
        + list(applied.get("unapplied") or [])
        + list(content_built.get("pending") or [])
        + list(content_applied.get("unapplied") or [])
        + list(content_applied.get("pending") or [])
    )
    limitations = list(before.get("limitations") or [])
    if loaded.encrypted and not loaded.drm_detected:
        note = (
            "El EPUB contiene recursos cifrados (posible ofuscación de fuentes); "
            "se conservan sin cambios."
        )
        if note not in limitations:
            limitations.append(note)

    common_source = {
        "source_name": loaded.source_name,
        "source_sha256": source_hash,
        "source_kind": loaded.source_kind,
        "source_size": loaded.size,
        "source_version": loaded.version,
    }

    if not changes:
        report = build_fix_report(
            **common_source,
            audit_before=before,
            changes=[],
            pending=pending,
            verification={},
            limitations=limitations,
        )
        return {
            "report": report,
            "epub_bytes": None,
            "epub_name": None,
            "changed": False,
        }

    try:
        opf_bytes = etree.tostring(
            tree, xml_declaration=True, encoding="UTF-8"
        )
        loaded.opf_path.write_bytes(opf_bytes)
        output_bytes = pack_epub_folder(loaded.root)
    except Exception as exc:  # noqa: BLE001
        raise EpubFixError("No se pudo escribir el EPUB corregido: %s" % exc) from exc

    output_name = fixed_epub_name(loaded.source_name)
    try:
        after = audit_epub_bytes(
            output_bytes,
            output_name,
            run_epubcheck=run_epubcheck,
            epubcheck_jar=epubcheck_jar,
            run_ace=run_ace,
            ace_path=ace_path,
            epubcheck_timeout=epubcheck_timeout,
            ace_timeout=ace_timeout,
        )
    except Exception as exc:  # noqa: BLE001
        raise EpubFixError(
            "No se pudo verificar el EPUB corregido: %s" % exc
        ) from exc

    target_codes = {
        str(change.get("finding_code") or "")
        for change in changes
        if change.get("finding_code")
    }
    verification = _build_verification(before, after, target_codes)
    if verification["new_error_findings"] or verification["unresolved_targets"]:
        details = list(verification["new_error_findings"]) + [
            "sin resolver: %s" % code for code in verification["unresolved_targets"]
        ]
        raise EpubFixError(
            "La verificación posterior detectó problemas; no se entrega el EPUB corregido: %s"
            % "; ".join(details)
        )

    report = build_fix_report(
        **common_source,
        audit_before=before,
        changes=changes,
        pending=pending,
        verification=verification,
        output_name=output_name,
        output_sha256=hashlib.sha256(output_bytes).hexdigest(),
        output_size=len(output_bytes),
        limitations=limitations,
    )
    return {
        "report": report,
        "epub_bytes": output_bytes,
        "epub_name": output_name,
        "changed": True,
        "audit_after": after,
    }


def _proposal_loaded(
    loaded: LoadedEpub,
    *,
    now: str | None = None,
    include_existing_alt: bool = False,
    include_language_parts: bool = False,
    include_glossary: bool = False,
) -> dict[str, Any]:
    if loaded.drm_detected:
        return {
            "blocked": True,
            "reason": "El EPUB contiene DRM/cifrado no admitido; no se puede corregir.",
            "proposals": [],
            "pending": [],
            "metadata": {},
            "input": {},
        }
    version = str(loaded.version or "").strip()
    if not version.startswith("3"):
        return {
            "blocked": True,
            "reason": "Solo se corrige EPUB 3.x; este EPUB declara la versión %s."
            % (version or "desconocida"),
            "proposals": [],
            "pending": [],
            "metadata": {},
            "input": {},
        }
    inventory, _before = _audit_loaded_fix(
        loaded,
        run_epubcheck=False,
        epubcheck_jar=None,
        run_ace=False,
        ace_path=None,
        epubcheck_timeout=None,
        ace_timeout=None,
    )
    timestamp = now or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    source_hash = loaded.sha256 or _content_digest(loaded.root)
    text_sample = _collect_text_sample(loaded, inventory)
    built = build_proposals(
        inventory,
        source_name=loaded.source_name,
        source_key=source_hash,
        text_sample=text_sample,
        now=timestamp,
    )

    metadata = inventory.get("metadata") or {}

    def effective(meta_key: str, meta_field: str) -> str:
        for proposal in built.get("proposals") or []:
            if (
                proposal.get("key") == meta_key
                and proposal.get("auto")
                and isinstance(proposal.get("value"), str)
                and proposal["value"].strip()
            ):
                return proposal["value"].strip()
        return str(metadata.get(meta_field) or "").strip()

    content_built: dict[str, Any] = {"proposals": [], "pending": []}
    unique_identifier_proposal: dict[str, Any] | None = None
    package_language_proposal: dict[str, Any] | None = None
    try:
        opf_tree = etree.parse(
            str(loaded.opf_path),
            etree.XMLParser(resolve_entities=False, no_network=True),
        )
        opf_root = opf_tree.getroot()
        unique_identifier_proposal = preview_unique_identifier_fix(opf_root)
        package_language_proposal = preview_package_language_fix(
            opf_root, effective("dc:language", "language")
        )
        acronym_slug = book_slug(loaded.source_name)
        content_built = build_content_proposals(
            loaded,
            inventory,
            opf_root,
            book_language=effective("dc:language", "language"),
            book_title=effective("dc:title", "title"),
            include_existing_alt=include_existing_alt,
            include_language_parts=include_language_parts,
            include_acronyms=True,
            include_glossary=include_glossary,
            acronym_entries=approved_entries(acronym_slug),
            acronym_slug=acronym_slug,
        )
    except Exception:  # noqa: BLE001
        content_built = {"proposals": [], "pending": []}

    metadata_proposals = list(built.get("proposals") or [])
    if package_language_proposal is not None:
        metadata_proposals.append(package_language_proposal)
    if unique_identifier_proposal is not None:
        metadata_proposals.append(unique_identifier_proposal)
    return {
        "blocked": False,
        "reason": "",
        "proposals": metadata_proposals
        + list(content_built.get("proposals") or []),
        "pending": list(built.get("pending") or [])
        + list(content_built.get("pending") or []),
        "metadata": metadata,
        "claims": inventory.get("claims") or {},
        "acronyms": build_acronym_inventory(loaded, inventory),
        "input": {
            "name": loaded.source_name,
            "kind": loaded.source_kind,
            "version": loaded.version,
            "sha256": source_hash,
        },
    }


def propose_metadata_fixes_bytes(
    data: bytes,
    name: str = "libro.epub",
    *,
    now: str | None = None,
    include_existing_alt: bool = False,
    include_language_parts: bool = False,
    include_glossary: bool = False,
) -> dict[str, Any]:
    """Propuestas de metadatos para un EPUB en bytes (sin modificar nada)."""
    loaded = load_epub_bytes(data, name)
    try:
        return _proposal_loaded(
            loaded,
            now=now,
            include_existing_alt=include_existing_alt,
            include_language_parts=include_language_parts,
            include_glossary=include_glossary,
        )
    finally:
        cleanup_loaded(loaded)


def propose_metadata_fixes_path(
    path: Path | str,
    *,
    now: str | None = None,
    include_existing_alt: bool = False,
    include_language_parts: bool = False,
    include_glossary: bool = False,
) -> dict[str, Any]:
    """Propuestas de metadatos para un archivo ``.epub`` del disco."""
    loaded = load_epub_path(path)
    try:
        return _proposal_loaded(
            loaded,
            now=now,
            include_existing_alt=include_existing_alt,
            include_language_parts=include_language_parts,
            include_glossary=include_glossary,
        )
    finally:
        cleanup_loaded(loaded)


def propose_metadata_fixes_folder(
    folder: Path | str,
    *,
    now: str | None = None,
    include_existing_alt: bool = False,
    include_language_parts: bool = False,
    include_glossary: bool = False,
) -> dict[str, Any]:
    """Propuestas de metadatos para una carpeta EPUB expandida (solo lectura)."""
    loaded = load_epub_folder(folder)
    try:
        return _proposal_loaded(
            loaded,
            now=now,
            include_existing_alt=include_existing_alt,
            include_language_parts=include_language_parts,
            include_glossary=include_glossary,
        )
    finally:
        cleanup_loaded(loaded)


def _common_options(
    *,
    overrides: dict[str, Any] | None,
    confirmed: list[str] | tuple[str, ...] | set[str] | None,
    replace_fields: list[str] | tuple[str, ...] | set[str] | None,
    now: str | None,
    run_epubcheck: bool,
    epubcheck_jar: str | None,
    run_ace: bool,
    ace_path: str | None,
    epubcheck_timeout: int | str | None,
    ace_timeout: int | str | None,
) -> dict[str, Any]:
    return {
        "overrides": overrides,
        "confirmed": confirmed,
        "replace_fields": replace_fields,
        "now": now,
        "run_epubcheck": run_epubcheck,
        "epubcheck_jar": epubcheck_jar,
        "run_ace": run_ace,
        "ace_path": ace_path,
        "epubcheck_timeout": epubcheck_timeout,
        "ace_timeout": ace_timeout,
    }


def fix_epub_bytes(
    data: bytes,
    name: str = "libro.epub",
    *,
    overrides: dict[str, Any] | None = None,
    confirmed: list[str] | tuple[str, ...] | set[str] | None = None,
    replace_fields: list[str] | tuple[str, ...] | set[str] | None = None,
    now: str | None = None,
    run_epubcheck: bool = False,
    epubcheck_jar: str | None = None,
    run_ace: bool = False,
    ace_path: str | None = None,
    epubcheck_timeout: int | str | None = None,
    ace_timeout: int | str | None = None,
) -> dict[str, Any]:
    """Corrige los metadatos de un EPUB recibido como bytes sin tocar el original."""
    loaded = load_epub_bytes(data, name)
    try:
        return _fix_loaded(
            loaded,
            **_common_options(
                overrides=overrides,
                confirmed=confirmed,
                replace_fields=replace_fields,
                now=now,
                run_epubcheck=run_epubcheck,
                epubcheck_jar=epubcheck_jar,
                run_ace=run_ace,
                ace_path=ace_path,
                epubcheck_timeout=epubcheck_timeout,
                ace_timeout=ace_timeout,
            ),
        )
    finally:
        cleanup_loaded(loaded)


def fix_epub_path(
    path: Path | str,
    *,
    overrides: dict[str, Any] | None = None,
    confirmed: list[str] | tuple[str, ...] | set[str] | None = None,
    replace_fields: list[str] | tuple[str, ...] | set[str] | None = None,
    now: str | None = None,
    run_epubcheck: bool = False,
    epubcheck_jar: str | None = None,
    run_ace: bool = False,
    ace_path: str | None = None,
    epubcheck_timeout: int | str | None = None,
    ace_timeout: int | str | None = None,
) -> dict[str, Any]:
    """Corrige un archivo ``.epub`` del disco sin modificarlo."""
    loaded = load_epub_path(path)
    try:
        return _fix_loaded(
            loaded,
            **_common_options(
                overrides=overrides,
                confirmed=confirmed,
                replace_fields=replace_fields,
                now=now,
                run_epubcheck=run_epubcheck,
                epubcheck_jar=epubcheck_jar,
                run_ace=run_ace,
                ace_path=ace_path,
                epubcheck_timeout=epubcheck_timeout,
                ace_timeout=ace_timeout,
            ),
        )
    finally:
        cleanup_loaded(loaded)


def fix_epub_folder(
    folder: Path | str,
    *,
    overrides: dict[str, Any] | None = None,
    confirmed: list[str] | tuple[str, ...] | set[str] | None = None,
    replace_fields: list[str] | tuple[str, ...] | set[str] | None = None,
    now: str | None = None,
    run_epubcheck: bool = False,
    epubcheck_jar: str | None = None,
    run_ace: bool = False,
    ace_path: str | None = None,
    epubcheck_timeout: int | str | None = None,
    ace_timeout: int | str | None = None,
) -> dict[str, Any]:
    """Corrige una carpeta EPUB expandida trabajando sobre una copia temporal."""
    source = Path(folder).expanduser().resolve()
    if not source.is_dir():
        raise EpubFixError("No existe la carpeta EPUB: %s" % folder)
    copy_root = Path(tempfile.mkdtemp(prefix="epub_fix_"))
    try:
        book_copy = copy_root / source.name
        shutil.copytree(source, book_copy)
        loaded = load_epub_folder(book_copy)
        return _fix_loaded(
            loaded,
            **_common_options(
                overrides=overrides,
                confirmed=confirmed,
                replace_fields=replace_fields,
                now=now,
                run_epubcheck=run_epubcheck,
                epubcheck_jar=epubcheck_jar,
                run_ace=run_ace,
                ace_path=ace_path,
                epubcheck_timeout=epubcheck_timeout,
                ace_timeout=ace_timeout,
            ),
        )
    finally:
        cleanup_temp_root(copy_root)


def save_fixed_epub(
    result: dict[str, Any], path: Path | str, *, overwrite: bool = False
) -> Path:
    """Guarda el EPUB corregido en disco sin sobrescribir por defecto."""
    data = result.get("epub_bytes") if isinstance(result, dict) else None
    if not data:
        raise EpubFixError("No hay EPUB corregido que guardar.")
    return write_epub_file(data, path, overwrite=overwrite)
