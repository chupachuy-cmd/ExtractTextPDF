"""Procesamiento por lotes de varios EPUB (auditar, corregir, convertir).

Servicio puro, sin Streamlit: recibe una lista de elementos (bytes subidos o
rutas locales de archivo/carpeta) y ejecuta la acción elegida sobre cada uno,
sin abortar el lote si un elemento falla. Genera un resumen tabular, CSV y un
ZIP con los artefactos producidos (EPUB corregidos/convertidos e informes).
"""

from __future__ import annotations

import csv
import io
import json
import zipfile
from pathlib import Path
from typing import Any

from epub2_upgrade import upgrade_epub2_bytes, upgrade_epub2_folder, upgrade_epub2_path
from epub_audit_service import (
    audit_epub_bytes,
    audit_epub_folder,
    audit_epub_path,
)
from epub_fix_service import fix_epub_bytes, fix_epub_folder, fix_epub_path

SCHEMA = "epub_batch/1"
ACTIONS = ("audit", "fix", "convert")


def _run_one(
    action: str,
    item: dict[str, Any],
    *,
    run_epubcheck: bool,
    epubcheck_jar: str | None,
    run_ace: bool,
    ace_path: str | None,
    epubcheck_timeout: int | str | None,
    ace_timeout: int | str | None,
) -> dict[str, Any]:
    name = str(item.get("name") or "").strip() or "libro.epub"
    external = {
        "run_epubcheck": run_epubcheck,
        "epubcheck_jar": epubcheck_jar,
        "run_ace": run_ace,
        "ace_path": ace_path,
        "epubcheck_timeout": epubcheck_timeout,
        "ace_timeout": ace_timeout,
    }
    data = item.get("data")
    path_value = item.get("path")
    if data is not None:
        data = bytes(data)
        if action == "audit":
            return audit_epub_bytes(data, name, **external)
        if action == "fix":
            return fix_epub_bytes(data, name, **external)
        return upgrade_epub2_bytes(data, name, **external)
    if not path_value:
        raise ValueError("Elemento de lote sin datos ni ruta.")
    path = Path(str(path_value)).expanduser().resolve()
    if not path.exists():
        raise FileNotFoundError("No existe la ruta: %s" % path)
    is_dir = path.is_dir()
    name = path.name if is_dir else path.name
    if action == "audit":
        return (
            audit_epub_folder(path, **external)
            if is_dir
            else audit_epub_path(path, **external)
        )
    if action == "fix":
        return (
            fix_epub_folder(path, **external)
            if is_dir
            else fix_epub_path(path, **external)
        )
    return (
        upgrade_epub2_folder(path, **external)
        if is_dir
        else upgrade_epub2_path(path, **external)
    )


def _summarize_item(action: str, name: str, result: dict[str, Any]) -> dict[str, Any]:
    if action == "audit":
        report = result
        summary = report.get("summary") or {}
        status = str(report.get("status") or "")
        detail = "%s hallazgo(s): %s error(es), %s aviso(s), %s bloqueante(s)" % (
            summary.get("total_findings", 0),
            summary.get("errors", 0),
            summary.get("warnings", 0),
            summary.get("blockers", 0),
        )
        artifacts = [
            {
                "name": "%s_auditoria.json" % Path(name).stem,
                "data": json.dumps(report, ensure_ascii=False, indent=2).encode(
                    "utf-8"
                ),
            }
        ]
        return {
            "name": name,
            "action": action,
            "ok": True,
            "status": status,
            "detail": detail,
            "errors": int(summary.get("errors", 0)) + int(summary.get("blockers", 0)),
            "warnings": int(summary.get("warnings", 0)),
            "changes": 0,
            "pending": int(summary.get("manual_checks", 0)),
            "epub_name": "",
            "artifacts": artifacts,
            "result": result,
        }
    if action == "fix":
        fix_report = result.get("report") or {}
        summary = fix_report.get("summary") or {}
        verification = fix_report.get("verification") or {}
        changed = bool(result.get("changed"))
        detail = (
            "EPUB corregido (%s cambio(s), %s pendiente(s)); verificación: %s"
            % (summary.get("changes", 0), summary.get("pending", 0), verification.get("status") or "—")
            if changed
            else "Sin cambios automáticos; %s pendiente(s)" % summary.get("pending", 0)
        )
        artifacts = [
            {
                "name": "%s_correccion.json" % Path(name).stem,
                "data": json.dumps(fix_report, ensure_ascii=False, indent=2).encode(
                    "utf-8"
                ),
            }
        ]
        epub_name = ""
        if changed and result.get("epub_bytes"):
            epub_name = str(result.get("epub_name") or _fixed_name(name))
            artifacts.append({"name": epub_name, "data": result["epub_bytes"]})
        return {
            "name": name,
            "action": action,
            "ok": True,
            "status": "changed" if changed else "unchanged",
            "detail": detail,
            "errors": 0,
            "warnings": 0,
            "changes": int(summary.get("changes", 0)),
            "pending": int(summary.get("pending", 0)),
            "epub_name": epub_name,
            "artifacts": artifacts,
            "result": result,
        }
    upgrade_report = result.get("report") or {}
    changes = upgrade_report.get("changes") or []
    verification = upgrade_report.get("verification") or {}
    detail = "EPUB 3 convertido (%d cambio(s)); auditoría: %s" % (
        len(changes),
        verification.get("status") or "—",
    )
    artifacts = [
        {
            "name": "%s_conversion.json" % Path(name).stem,
            "data": json.dumps(upgrade_report, ensure_ascii=False, indent=2).encode(
                "utf-8"
            ),
        }
    ]
    epub_name = ""
    if result.get("epub_bytes"):
        epub_name = str(result.get("epub_name") or _upgraded_name(name))
        artifacts.append({"name": epub_name, "data": result["epub_bytes"]})
    return {
        "name": name,
        "action": action,
        "ok": True,
        "status": str(verification.get("status") or "ok"),
        "detail": detail,
        "errors": 0,
        "warnings": 0,
        "changes": len(changes),
        "pending": 0,
        "epub_name": epub_name,
        "artifacts": artifacts,
        "result": result,
    }


def _fixed_name(source_name: str) -> str:
    path = Path(source_name or "libro.epub")
    stem = path.stem if path.suffix.lower() == ".epub" else path.name
    return "%s.corregido.epub" % (stem or "libro")


def _upgraded_name(source_name: str) -> str:
    path = Path(source_name or "libro.epub")
    stem = path.stem if path.suffix.lower() == ".epub" else path.name
    return "%s.epub3.epub" % (stem or "libro")


def run_epub_batch(
    action: str,
    items: list[dict[str, Any]],
    *,
    run_epubcheck: bool = False,
    epubcheck_jar: str | None = None,
    run_ace: bool = False,
    ace_path: str | None = None,
    epubcheck_timeout: int | str | None = None,
    ace_timeout: int | str | None = None,
) -> dict[str, Any]:
    """Ejecuta ``audit``, ``fix`` o ``convert`` sobre cada elemento del lote."""
    action = str(action or "").strip().lower()
    if action not in ACTIONS:
        raise ValueError("Acción de lote no válida: %s" % action)
    results: list[dict[str, Any]] = []
    for index, item in enumerate(items or [], start=1):
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        if not name:
            name = Path(str(item.get("path") or "")).name or "libro_%d.epub" % index
        try:
            raw_result = _run_one(
                action,
                {**item, "name": name},
                run_epubcheck=run_epubcheck,
                epubcheck_jar=epubcheck_jar,
                run_ace=run_ace,
                ace_path=ace_path,
                epubcheck_timeout=epubcheck_timeout,
                ace_timeout=ace_timeout,
            )
            results.append(_summarize_item(action, name, raw_result))
        except Exception as exc:  # noqa: BLE001
            results.append(
                {
                    "name": name,
                    "action": action,
                    "ok": False,
                    "status": "error",
                    "detail": str(exc),
                    "errors": 1,
                    "warnings": 0,
                    "changes": 0,
                    "pending": 0,
                    "epub_name": "",
                    "artifacts": [],
                    "error": str(exc),
                }
            )
    ok_count = sum(1 for item in results if item.get("ok"))
    return {
        "schema": SCHEMA,
        "action": action,
        "total": len(results),
        "ok": ok_count,
        "failed": len(results) - ok_count,
        "items": results,
    }


def batch_summary_rows(result: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Filas de resumen legibles para UI/CSV."""
    rows: list[dict[str, Any]] = []
    for item in (result or {}).get("items") or []:
        rows.append(
            {
                "Archivo": item.get("name") or "",
                "Acción": item.get("action") or "",
                "Estado": item.get("status") or "",
                "Detalle": item.get("detail") or item.get("error") or "",
                "Cambios": item.get("changes", 0),
                "Pendientes": item.get("pending", 0),
                "Errores": item.get("errors", 0),
                "Avisos": item.get("warnings", 0),
                "EPUB de salida": item.get("epub_name") or "",
            }
        )
    return rows


def batch_summary_csv(result: dict[str, Any] | None) -> str:
    rows = batch_summary_rows(result)
    columns = [
        "Archivo",
        "Acción",
        "Estado",
        "Detalle",
        "Cambios",
        "Pendientes",
        "Errores",
        "Avisos",
        "EPUB de salida",
    ]
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=columns, lineterminator="\n")
    writer.writeheader()
    for row in rows:
        writer.writerow(row)
    return buffer.getvalue()


def build_batch_zip(result: dict[str, Any] | None) -> bytes:
    """ZIP con todos los EPUB/informes generados por el lote."""
    buffer = io.BytesIO()
    used: set[str] = set()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for item in (result or {}).get("items") or []:
            for artifact in item.get("artifacts") or []:
                name = str(artifact.get("name") or "archivo")
                if name in used:
                    stem = Path(name).stem
                    suffix = Path(name).suffix
                    index = 2
                    while "%s (%d)%s" % (stem, index, suffix) in used:
                        index += 1
                    name = "%s (%d)%s" % (stem, index, suffix)
                used.add(name)
                data = artifact.get("data") or b""
                if isinstance(data, str):
                    data = data.encode("utf-8")
                archive.writestr(name, data)
    return buffer.getvalue()
