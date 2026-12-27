"""Interfaz Streamlit para auditar EPUB existentes."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

import streamlit as st

import epub2_upgrade
import epub_acronyms_fix
import epub_audit_onix
import epub_audit_service
import epub_fix_service
import epub_templates
from ace_validate import find_ace_executable
from audit_view import (
    AUDIT_ONIX_FIELDS,
    MANUAL_REVIEW_STATUS_OPTIONS,
    SEVERITY_OPTIONS,
    build_audit_onix_manual,
    build_audit_report_view,
    build_fix_payload,
    build_fix_result_view,
    build_manual_review_export,
    build_manual_review_rows,
    build_metadata_fix_view,
    manual_review_to_csv,
    summarize_manual_review,
)
from epub_acronyms_fix import acronym_inventory_to_csv
from epub_audit_report import (
    audit_checklist_to_csv,
    audit_findings_to_csv,
    audit_report_to_markdown,
)
from epub_fix_report import fix_report_to_csv, fix_report_to_markdown
from epub_language_fix import language_matrix_to_csv
from epub_validate import find_epubcheck_jar
from runtime_config import (
    DEFAULT_ACE_TIMEOUT,
    DEFAULT_EPUBCHECK_TIMEOUT,
    resolve_timeout,
)


def _show_message(level: str, message: str) -> None:
    {"error": st.error, "warning": st.warning, "success": st.success}.get(
        level, st.info
    )(message)


def _render_onix_manual_fields(key_prefix: str) -> dict:
    state: dict = {}
    template = st.session_state.get("epub_fix_template")
    template_version = int(st.session_state.get("epub_fix_template_version", 0) or 0)
    applied = st.session_state.setdefault("epub_fix_template_applied", {})
    marker = "onix:%s" % key_prefix
    if template and applied.get(marker) != template_version:
        defaults = template.get("onix_manual") or {}
        for field in AUDIT_ONIX_FIELDS:
            widget_key = "%s_manual_%s" % (key_prefix, field["key"])
            if field["key"] in defaults:
                value = defaults[field["key"]]
                st.session_state[widget_key] = (
                    bool(value)
                    if field.get("kind") == "checkbox"
                    else str(value)
                )
            else:
                st.session_state.pop(widget_key, None)
        applied[marker] = template_version
    for field in AUDIT_ONIX_FIELDS:
        widget_key = "%s_manual_%s" % (key_prefix, field["key"])
        label = field["label"]
        kind = field.get("kind") or "text"
        if kind == "checkbox":
            state[field["key"]] = st.checkbox(
                label, key=widget_key, value=False
            )
        elif kind == "select":
            options = list(field.get("options") or [""])
            current = st.session_state.get(widget_key)
            index = options.index(current) if current in options else 0
            state[field["key"]] = st.selectbox(
                label,
                options=options,
                index=index,
                key=widget_key,
            )
        elif kind == "textarea":
            state[field["key"]] = st.text_area(
                label, key=widget_key, height=60
            )
        else:
            state[field["key"]] = st.text_input(
                label,
                key=widget_key,
                placeholder=field.get("placeholder") or "",
            )
    return state


def render_onix_accessibility_section(
    audit_report: dict,
    *,
    stem: str,
    key_prefix: str,
    caption: str = "",
) -> None:
    """Muestra y permite descargar el perfil ONIX List 196 de una auditoría."""
    with st.expander("ONIX de accesibilidad (List 196)", expanded=False):
        if caption:
            st.caption(caption)
        with st.expander(
            "Conformidad y certificación manual (opcional)", expanded=False
        ):
            st.caption(
                "Solo se emite lo que confirmes aquí. La evidencia automática "
                "no declara conformidad ni certificación por sí sola."
            )
            manual_state = _render_onix_manual_fields(key_prefix)
        manual = build_audit_onix_manual(manual_state)
        try:
            payload = epub_audit_onix.build_onix_from_audit_report(
                audit_report, manual=manual
            )
        except Exception as exc:  # noqa: BLE001
            st.warning("No se pudo generar el perfil ONIX: %s" % exc)
            return
        profile = payload["profile"]
        features = profile.get("features") or []
        withheld = profile.get("withheld") or []
        st.caption(
            "Códigos respaldados por la evidencia: %d · omitidos por requerir "
            "confirmación manual/certificación: %d."
            % (len(features), len(withheld))
        )
        if features:
            st.dataframe(
                [
                    {
                        "Código": item.get("code"),
                        "Etiqueta": item.get("label"),
                        "Descripción": item.get("description") or "",
                        "Estado": item.get("status") or "",
                    }
                    for item in features
                ],
                width="stretch",
                hide_index=True,
            )
        else:
            st.info("La auditoría no aporta evidencia suficiente para códigos automáticos.")
        if withheld:
            st.caption(
                "Pendientes de confirmación manual: "
                + ", ".join(
                    "%s (%s)" % (item.get("code"), item.get("label"))
                    for item in withheld
                )
            )
        for warning in profile.get("warnings") or []:
            st.caption("Aviso ONIX: %s" % warning)
        c1, c2 = st.columns(2)
        with c1:
            st.download_button(
                "Descargar ONIX accesibilidad (XML)",
                data=payload["onix_xml"].encode("utf-8"),
                file_name="%s_onix_accesibilidad.xml" % stem,
                mime="application/xml",
                key="%s_onix_xml" % key_prefix,
            )
        with c2:
            st.download_button(
                "Descargar auditoría ONIX (JSON)",
                data=json.dumps(
                    payload["onix_audit"], ensure_ascii=False, indent=2
                ).encode("utf-8"),
                file_name="%s_onix_accesibilidad.json" % stem,
                mime="application/json",
                key="%s_onix_json" % key_prefix,
            )


def render_audit_report(report: dict) -> None:
    st.subheader("Resultado de la auditoría")
    severity_choice = st.session_state.get("audit_findings_severity", "Todos")
    view = build_audit_report_view(report, severity=severity_choice)
    metrics = view["metrics"]

    c1, c2, c3, c4, c5 = st.columns(5)
    c1.metric("Versión", metrics["version"])
    c2.metric("Documentos", metrics["documents"])
    c3.metric("Imágenes", metrics["images"])
    c4.metric("Errores", metrics["errors"])
    c5.metric("Advertencias", metrics["warnings"])
    st.caption(view["caption"])

    _show_message(view["status_kind"], view["status_message"])

    for limitation in view["limitations"]:
        st.info("Limitación: %s" % limitation)

    st.markdown("#### Checklist: qué tiene y qué le falta")
    st.dataframe(view["checklist_rows"], width="stretch", hide_index=True)

    findings = view["findings"]
    st.markdown("#### Hallazgos (%d)" % len(findings))
    if findings:
        severity_choice = st.selectbox(
            "Filtrar por severidad",
            SEVERITY_OPTIONS,
            key="audit_findings_severity",
        )
        view = build_audit_report_view(report, severity=severity_choice)
        st.dataframe(view["finding_rows"], width="stretch", hide_index=True)
    else:
        st.success("Sin hallazgos automáticos.")

    suffix = _fix_state_suffix(report)
    manual_checks = report.get("manual_checks") or []
    manual_rows: list[dict[str, str]] = []
    with st.expander(
        "Comprobaciones manuales y registro de revisión", expanded=False
    ):
        statuses: dict[int, str] = {}
        notes: dict[int, str] = {}
        for index, check in enumerate(manual_checks):
            st.markdown(
                "**%s** · %s"
                % (check.get("label") or "", check.get("criterion") or "")
            )
            if check.get("note"):
                st.caption(str(check.get("note")))
            c1, c2 = st.columns([1, 2])
            with c1:
                statuses[index] = st.selectbox(
                    "Estado",
                    MANUAL_REVIEW_STATUS_OPTIONS,
                    key="audit_manual_status_%s_%d" % (suffix, index),
                )
            with c2:
                notes[index] = st.text_input(
                    "Nota / evidencia",
                    key="audit_manual_note_%s_%d" % (suffix, index),
                )
        manual_rows = build_manual_review_rows(manual_checks, statuses, notes)
        manual_summary = summarize_manual_review(manual_rows)
        if manual_checks:
            st.caption(
                "Revisión manual: %d pendiente(s) · %d conforme(s) · "
                "%d no conforme(s) · %d no aplica."
                % (
                    manual_summary["pendientes"],
                    manual_summary["conformes"],
                    manual_summary["no_conformes"],
                    manual_summary["no_aplica"],
                )
            )
            manual_export = build_manual_review_export(report, manual_rows)
            m1, m2 = st.columns(2)
            with m1:
                st.download_button(
                    "Descargar revisión manual (JSON)",
                    data=json.dumps(
                        manual_export, ensure_ascii=False, indent=2
                    ).encode("utf-8"),
                    file_name="%s_revision_manual.json" % Path(view["stem"]).stem,
                    mime="application/json",
                    key="audit_manual_dl_json_%s" % suffix,
                )
            with m2:
                st.download_button(
                    "Descargar revisión manual (CSV)",
                    data=manual_review_to_csv(manual_rows).encode("utf-8-sig"),
                    file_name="%s_revision_manual.csv" % Path(view["stem"]).stem,
                    mime="text/csv",
                    key="audit_manual_dl_csv_%s" % suffix,
                )
    if manual_rows:
        report_export = {
            **report,
            "manual_review": build_manual_review_export(report, manual_rows),
        }
    else:
        report_export = report

    languages = report.get("languages") or {}
    if languages:
        lang_summary = languages.get("summary") or {}
        with st.expander("Idiomas por documento", expanded=False):
            st.caption(
                "dc:language: %s (válido: %s) · package xml:lang: %s (%s) · "
                "coherentes: %d/%d · parciales: %d · ausentes: %d · incoherentes: %d."
                % (
                    languages.get("dc_language") or "—",
                    "sí" if languages.get("dc_language_valid") else "no",
                    languages.get("package_xml_lang") or "—",
                    languages.get("package_status") or "—",
                    lang_summary.get("coherente", 0),
                    lang_summary.get("total", 0),
                    lang_summary.get("parcial", 0),
                    lang_summary.get("ausente", 0),
                    lang_summary.get("incoherente", 0),
                )
            )
            st.dataframe(
                [
                    {
                        "Documento": row.get("href") or row.get("document"),
                        "html lang": row.get("html_lang") or "—",
                        "html xml:lang": row.get("html_xml_lang") or "—",
                        "body lang": row.get("body_lang") or "—",
                        "body xml:lang": row.get("body_xml_lang") or "—",
                        "Estado": row.get("status") or "",
                        "Detalle": row.get("detail") or "",
                    }
                    for row in languages.get("documents") or []
                ],
                width="stretch",
                hide_index=True,
            )
            st.download_button(
                "Descargar idiomas (CSV)",
                data=language_matrix_to_csv(languages).encode("utf-8-sig"),
                file_name="%s_idiomas_epub.csv" % Path(view["stem"]).stem,
                mime="text/csv",
                key="audit_language_csv_%s" % _fix_state_suffix(report),
            )

    acronyms_inventory = report.get("acronyms") or {}
    acronym_rows = acronyms_inventory.get("candidates") or []
    if acronym_rows:
        acr_summary = acronyms_inventory.get("summary") or {}
        with st.expander(
            "Siglas y abreviaturas (%d candidato(s))" % len(acronym_rows),
            expanded=False,
        ):
            st.caption(
                "Libro: %s · aprobadas: %d · propuestas: %d · candidatas: %d · ignoradas: %d. "
                "Solo se marcan con <abbr> las aprobadas explícitamente."
                % (
                    acronyms_inventory.get("book_slug") or "—",
                    acr_summary.get("approved", 0),
                    acr_summary.get("proposed", 0),
                    acr_summary.get("candidate", 0),
                    acr_summary.get("ignored", 0),
                )
            )
            st.dataframe(
                [
                    {
                        "Sigla": row.get("acronym") or "",
                        "Apariciones": row.get("count", 0),
                        "Documentos": ", ".join(row.get("documents") or []),
                        "Estado": row.get("status") or "",
                        "Expansión": row.get("expansion") or "",
                        "Glosario": "sí" if row.get("glossary") else "no",
                        "Contexto": row.get("context") or "",
                    }
                    for row in acronym_rows[:60]
                ],
                width="stretch",
                hide_index=True,
            )
            st.download_button(
                "Descargar siglas (CSV)",
                data=acronym_inventory_to_csv(acronyms_inventory).encode("utf-8-sig"),
                file_name="%s_siglas_epub.csv" % Path(view["stem"]).stem,
                mime="text/csv",
                key="audit_acronyms_csv_%s" % _fix_state_suffix(report),
            )

    stem = Path(view["stem"]).stem
    d1, d2, d3, d4 = st.columns(4)
    with d1:
        st.download_button(
            "Descargar auditoría (JSON)",
            data=json.dumps(report_export, ensure_ascii=False, indent=2).encode(
                "utf-8"
            ),
            file_name="%s_auditoria_epub.json" % stem,
            mime="application/json",
            key="audit_download_json",
        )
    with d2:
        st.download_button(
            "Descargar auditoría (MD)",
            data=audit_report_to_markdown(report_export).encode("utf-8"),
            file_name="%s_auditoria_epub.md" % stem,
            mime="text/markdown",
            key="audit_download_md",
        )
    with d3:
        st.download_button(
            "Descargar hallazgos (CSV)",
            data=audit_findings_to_csv(report).encode("utf-8-sig"),
            file_name="%s_auditoria_epub.csv" % stem,
            mime="text/csv",
            key="audit_download_csv",
        )
    with d4:
        st.download_button(
            "Descargar checklist (CSV)",
            data=audit_checklist_to_csv(report).encode("utf-8-sig"),
            file_name="%s_checklist_epub.csv" % stem,
            mime="text/csv",
            key="audit_download_checklist_csv",
        )
    render_onix_accessibility_section(
        report,
        stem="%s_auditoria" % stem,
        key_prefix="audit_%s" % suffix,
        caption=(
            "Perfil ONIX derivado de la evidencia de esta auditoría. La "
            "conformidad y certificación no confirmadas no se declaran."
        ),
    )

    check = view["epubcheck"]
    if check is not None:
        with st.expander("EPUBCheck", expanded=False):
            _show_message(check["level"], check["message"])
            if check["output"]:
                st.code(check["output"], language="text")

    ace = view["ace"]
    if ace is not None:
        with st.expander("Ace by DAISY", expanded=False):
            _show_message(ace["level"], ace["message"])
            if ace["version"]:
                st.caption("Versión de Ace: %s" % ace["version"])
            if ace["violation_rows"]:
                st.dataframe(
                    ace["violation_rows"],
                    width="stretch",
                    hide_index=True,
                    alt="Violaciones de accesibilidad detectadas por Ace by DAISY, con regla, impacto y archivo.",
                )
            if ace["output"]:
                st.code(ace["output"], language="text")

    with st.expander("Metadatos declarados de accesibilidad", expanded=False):
        st.json(view["claims"])

    with st.expander("Inventario completo (JSON)", expanded=False):
        st.json(view["inventory"])

    with st.expander("Informe Markdown", expanded=False):
        st.markdown(audit_report_to_markdown(report_export))


def _external_validation_options() -> dict:
    jar = str(st.session_state.get("audit_epubcheck_jar", "")).strip() or None
    run_ec = bool(st.session_state.get("audit_run_epubcheck", True))
    ace_path = str(st.session_state.get("audit_ace_path", "")).strip() or None
    run_ace_flag = bool(st.session_state.get("audit_run_ace", True))
    ec_timeout = int(
        st.session_state.get(
            "audit_epubcheck_timeout", DEFAULT_EPUBCHECK_TIMEOUT
        )
    )
    ace_timeout = int(
        st.session_state.get("audit_ace_timeout", DEFAULT_ACE_TIMEOUT)
    )
    return {
        "run_epubcheck": run_ec,
        "epubcheck_jar": jar,
        "run_ace": run_ace_flag,
        "ace_path": ace_path,
        "epubcheck_timeout": ec_timeout,
        "ace_timeout": ace_timeout,
    }


def _audit_target_from_state():
    raw = str(st.session_state.get("audit_epub_path", ""))
    return epub_audit_service.resolve_audit_target(raw)


def _run_audit_from_state(uploaded=None) -> dict:
    common = _external_validation_options()
    if uploaded is not None:
        return epub_audit_service.audit_epub_bytes(
            uploaded.getvalue(), uploaded.name, **common
        )
    target = _audit_target_from_state()
    if target.is_dir():
        return epub_audit_service.audit_epub_folder(target, **common)
    return epub_audit_service.audit_epub_path(target, **common)


def _run_fix_from_state(
    uploaded=None,
    *,
    overrides: dict | None = None,
    confirmed: list[str] | None = None,
    replace_fields: list[str] | None = None,
) -> dict:
    common = _external_validation_options()
    if uploaded is not None:
        return epub_fix_service.fix_epub_bytes(
            uploaded.getvalue(),
            uploaded.name,
            overrides=overrides,
            confirmed=confirmed,
            replace_fields=replace_fields,
            **common,
        )
    target = _audit_target_from_state()
    if target.is_dir():
        return epub_fix_service.fix_epub_folder(
            target,
            overrides=overrides,
            confirmed=confirmed,
            replace_fields=replace_fields,
            **common,
        )
    return epub_fix_service.fix_epub_path(
        target,
        overrides=overrides,
        confirmed=confirmed,
        replace_fields=replace_fields,
        **common,
    )


def _run_upgrade_from_state(uploaded=None) -> dict:
    common = _external_validation_options()
    if uploaded is not None:
        return epub2_upgrade.upgrade_epub2_bytes(
            uploaded.getvalue(), uploaded.name, **common
        )
    target = _audit_target_from_state()
    if target.is_dir():
        return epub2_upgrade.upgrade_epub2_folder(target, **common)
    return epub2_upgrade.upgrade_epub2_path(target, **common)


def _load_metadata_proposals_from_state(
    uploaded=None,
    *,
    include_existing_alt: bool = False,
    include_language_parts: bool = False,
    include_glossary: bool = False,
) -> dict:
    if uploaded is not None:
        return epub_fix_service.propose_metadata_fixes_bytes(
            uploaded.getvalue(),
            uploaded.name,
            include_existing_alt=include_existing_alt,
            include_language_parts=include_language_parts,
            include_glossary=include_glossary,
        )
    target = _audit_target_from_state()
    if target.is_dir():
        return epub_fix_service.propose_metadata_fixes_folder(
            target,
            include_existing_alt=include_existing_alt,
            include_language_parts=include_language_parts,
            include_glossary=include_glossary,
        )
    return epub_fix_service.propose_metadata_fixes_path(
        target,
        include_existing_alt=include_existing_alt,
        include_language_parts=include_language_parts,
        include_glossary=include_glossary,
    )


def _fix_state_suffix(report: dict) -> str:
    input_info = report.get("input") or {}
    seed = "%s|%s|%s" % (
        input_info.get("name") or "",
        input_info.get("sha256") or "",
        report.get("generated_at") or "",
    )
    return hashlib.sha256(seed.encode("utf-8")).hexdigest()[:10]


def _fix_widget_key(suffix: str, key: str) -> str:
    safe = re.sub(r"[^A-Za-z0-9_]+", "_", key)
    return "epub_fix_w_%s_%s" % (safe, suffix)


def _get_metadata_proposals(
    report: dict,
    uploaded=None,
    *,
    include_existing_alt: bool = False,
    include_language_parts: bool = False,
    include_glossary: bool = False,
) -> dict:
    suffix = _fix_state_suffix(report)
    acronyms_version = int(
        st.session_state.get("epub_fix_acronyms_version", 0) or 0
    )
    cache_key = (
        suffix
        + ("|alt" if include_existing_alt else "")
        + ("|langparts" if include_language_parts else "")
        + ("|glos" if include_glossary else "")
        + "|acr%d" % acronyms_version
    )
    if st.session_state.get("epub_fix_proposals_key") != cache_key:
        st.session_state["epub_fix_proposals_key"] = cache_key
        try:
            data = _load_metadata_proposals_from_state(
                uploaded,
                include_existing_alt=include_existing_alt,
                include_language_parts=include_language_parts,
                include_glossary=include_glossary,
            )
        except Exception as exc:  # noqa: BLE001
            data = {
                "blocked": True,
                "reason": "No se pudieron calcular las propuestas de metadatos: %s" % exc,
                "proposals": [],
                "pending": [],
                "metadata": {},
                "input": {},
            }
        st.session_state["epub_fix_proposals"] = data
        st.session_state.pop("epub_fix_result", None)
        st.session_state.pop("epub_fix_error", None)
    return st.session_state.get("epub_fix_proposals") or {}


def _fix_confirm_default(descriptor: dict) -> bool:
    """Las correcciones de contenido se confirman por defecto; metadatos no."""
    return bool(
        descriptor.get("requires_confirmation")
        and descriptor.get("category") == "content"
    )


def _render_fix_field(descriptor: dict, suffix: str) -> None:
    wkey = _fix_widget_key(suffix, descriptor["key"])
    label = descriptor["label"]
    help_text = descriptor["note"] or None
    kind = descriptor["kind"]
    if kind == "multiselect":
        st.multiselect(
            label,
            options=descriptor["options"],
            default=descriptor["value"],
            key=wkey,
            help=help_text,
        )
    elif kind == "select":
        options = list(descriptor["options"])
        default = str(descriptor["value"] or "")
        index = options.index(default) if default in options else 0
        st.selectbox(
            label,
            options=options,
            index=index,
            key=wkey,
            help=help_text,
        )
    elif kind == "textarea":
        st.text_area(
            label,
            value=str(descriptor["value"]),
            key=wkey,
            help=help_text,
            height=120,
        )
    elif kind == "lines":
        current = descriptor["value"]
        if isinstance(current, (list, tuple)):
            current = "\n".join(str(item) for item in current)
        st.text_area(
            label,
            value=str(current),
            key=wkey,
            help=help_text,
            height=90,
        )
    elif kind == "image_alt":
        st.text_input(
            label,
            value=str(descriptor.get("value") or ""),
            key=wkey,
            help=help_text,
            placeholder="Descripción breve de la imagen…",
        )
        st.checkbox(
            'Marcar como decorativa (alt="")',
            key=wkey + "_decorative",
            value=False,
        )
    elif kind == "readonly":
        st.text_input(
            label,
            value=str(descriptor["value"]),
            key=wkey,
            disabled=True,
            help=help_text,
        )
    else:
        st.text_input(
            label,
            value=str(descriptor["value"]),
            key=wkey,
            help=help_text,
            placeholder=(
                "Ej.: es, en, fr…"
                if descriptor["pending_missing_evidence"]
                else None
            ),
        )
    details = []
    if descriptor["origin_label"] and not descriptor["pending_missing_evidence"]:
        details.append("Origen: %s" % descriptor["origin_label"])
    if descriptor["note"]:
        details.append(descriptor["note"])
    if len(descriptor["candidates"]) > 1:
        details.append(
            "Candidatos detectados: %s"
            % " · ".join(descriptor["candidates"][:4])
        )
    if details:
        st.caption(" ".join(details))
    preview_diff = descriptor.get("preview_diff") or ""
    if preview_diff:
        st.code(preview_diff, language="diff")
    if descriptor["requires_confirmation"]:
        st.checkbox(
            descriptor.get("confirm_label")
            or "Confirmar este valor (%s)" % descriptor["key"],
            key=wkey + "_confirm",
            value=_fix_confirm_default(descriptor),
        )


def _apply_template_to_fix_form(view: dict, suffix: str) -> None:
    template = st.session_state.get("epub_fix_template")
    if not template:
        return
    template_version = int(st.session_state.get("epub_fix_template_version", 0) or 0)
    applied = st.session_state.setdefault("epub_fix_template_applied", {})
    marker = "form:%s" % suffix
    if applied.get(marker) == template_version:
        return
    metadata_keys = set(template.get("metadata_confirm_keys") or [])
    content_kinds = set(template.get("content_confirm_kinds") or [])
    for descriptor in view.get("fields") or []:
        if not descriptor.get("requires_confirmation"):
            continue
        key = descriptor["key"]
        confirm_key = _fix_widget_key(suffix, key) + "_confirm"
        if descriptor.get("category") == "content":
            enabled = descriptor.get("content_kind") in content_kinds
        else:
            enabled = key in metadata_keys
        if enabled:
            st.session_state[confirm_key] = True
        elif descriptor.get("category") == "content":
            st.session_state[confirm_key] = False
        else:
            st.session_state.pop(confirm_key, None)
    applied[marker] = template_version


def _current_template_from_state(
    report: dict, view: dict, suffix: str
) -> dict:
    metadata_keys: list[str] = []
    content_kinds: list[str] = []
    for descriptor in view.get("fields") or []:
        if not descriptor.get("requires_confirmation"):
            continue
        confirm_key = _fix_widget_key(suffix, descriptor["key"]) + "_confirm"
        if not st.session_state.get(
            confirm_key, _fix_confirm_default(descriptor)
        ):
            continue
        if descriptor.get("category") == "content":
            kind = descriptor.get("content_kind")
            if kind:
                content_kinds.append(kind)
        else:
            metadata_keys.append(descriptor["key"])
    onix_state: dict = {}
    for field in AUDIT_ONIX_FIELDS:
        key = "audit_%s_manual_%s" % (suffix, field["key"])
        if field.get("kind") == "checkbox":
            onix_state[field["key"]] = bool(st.session_state.get(key, False))
        else:
            onix_state[field["key"]] = st.session_state.get(key, "")
    onix_manual = build_audit_onix_manual(onix_state) or {}
    slug = epub_acronyms_fix.book_slug(
        str((report.get("input") or {}).get("name") or "")
    )
    acronyms = {}
    for key, record in epub_acronyms_fix.approved_records(slug).items():
        acronyms[key] = {
            "status": "approved",
            "expansion": str(record.get("expansion") or ""),
            "glossary": bool(record.get("glossary", False)),
        }
    return epub_templates.build_template(
        name=str((report.get("input") or {}).get("name") or ""),
        metadata_confirm_keys=metadata_keys,
        content_confirm_kinds=content_kinds,
        onix_manual=onix_manual,
        acronyms=acronyms,
    )


def render_epub2_upgrade_section(report: dict, uploaded=None) -> None:
    container = report.get("container") or {}
    if container.get("drm_detected"):
        st.info(
            "No se puede convertir: el EPUB 2 contiene DRM/cifrado no admitido."
        )
        return
    suffix = _fix_state_suffix(report)
    if st.session_state.get("epub2_upgrade_key") != suffix:
        st.session_state["epub2_upgrade_key"] = suffix
        st.session_state.pop("epub2_upgrade_result", None)
        st.session_state.pop("epub2_upgrade_error", None)
    st.markdown("#### Convertir a EPUB 3 (flujo aparte)")
    st.caption(
        "Genera un EPUB 3 estructural (package 3.0, navegación nav.xhtml desde "
        "el NCX/guide y portada como cover-image). El contenido XHTML se conserva "
        "y el EPUB 2 original no se modifica. Después puedes auditar y corregir "
        "el EPUB convertido con el flujo existente."
    )
    if st.button(
        "Convertir a EPUB 3",
        key="epub2_upgrade_run_%s" % suffix,
        type="primary",
    ):
        try:
            with st.spinner("Convirtiendo a EPUB 3 y verificando…"):
                result = _run_upgrade_from_state(uploaded)
            st.session_state["epub2_upgrade_result"] = result
            st.session_state.pop("epub2_upgrade_error", None)
        except Exception as exc:  # noqa: BLE001
            st.session_state["epub2_upgrade_error"] = str(exc)
            st.session_state.pop("epub2_upgrade_result", None)

    error = st.session_state.get("epub2_upgrade_error")
    if error:
        st.error("No se pudo convertir el EPUB: %s" % error)

    result = st.session_state.get("epub2_upgrade_result")
    if not result:
        return
    up_report = result.get("report") or {}
    epub_name = result.get("epub_name") or "libro.epub3.epub"
    st.success("EPUB 3 convertido: %s" % epub_name)
    verification = up_report.get("verification") or {}
    v_summary = verification.get("summary") or {}
    st.caption(
        "Auditoría del resultado: estado %s · %s hallazgo(s) · versión %s."
        % (
            verification.get("status") or "—",
            v_summary.get("total_findings", 0),
            verification.get("epub_version") or "3.0",
        )
    )
    stem = Path(epub_name).stem
    d1, d2, d3 = st.columns(3)
    with d1:
        st.download_button(
            "Descargar EPUB 3",
            data=result.get("epub_bytes") or b"",
            file_name=epub_name,
            mime="application/epub+zip",
            key="epub2_upgrade_dl_epub_%s" % suffix,
        )
    with d2:
        st.download_button(
            "Descargar informe de conversión (JSON)",
            data=json.dumps(up_report, ensure_ascii=False, indent=2).encode("utf-8"),
            file_name="%s_conversion_epub3.json" % stem,
            mime="application/json",
            key="epub2_upgrade_dl_json_%s" % suffix,
        )
    with d3:
        st.download_button(
            "Descargar cambios (CSV)",
            data=fix_report_to_csv(up_report).encode("utf-8-sig"),
            file_name="%s_conversion_epub3.csv" % stem,
            mime="text/csv",
            key="epub2_upgrade_dl_csv_%s" % suffix,
        )
    changes = up_report.get("changes") or []
    if changes:
        st.dataframe(
            [
                {
                    "Campo": item.get("field") or "",
                    "Archivo": item.get("file") or "",
                    "Antes": item.get("before") or "",
                    "Después": item.get("after") or "",
                    "Nota": item.get("note") or "",
                }
                for item in changes
            ],
            width="stretch",
            hide_index=True,
        )
    for limitation in up_report.get("limitations") or []:
        st.info(limitation)
    audit_after = result.get("audit_after")
    if isinstance(audit_after, dict) and audit_after:
        render_onix_accessibility_section(
            audit_after,
            stem=stem,
            key_prefix="epub2_upgrade_%s" % suffix,
            caption="Perfil ONIX calculado sobre el EPUB 3 convertido.",
        )


def render_metadata_fix_section(report: dict, uploaded=None) -> None:
    if not isinstance(report, dict) or report.get("schema") != "epub_audit/1":
        return
    st.divider()
    st.subheader("Corregir metadatos")
    st.caption(
        "Rellena los metadatos de descubrimiento y accesibilidad ausentes o "
        "inválidos sobre una copia corregida. El EPUB original no se modifica."
    )
    container = report.get("container") or {}
    if container.get("drm_detected"):
        st.info(
            "No se puede corregir: el EPUB contiene DRM/cifrado no admitido."
        )
        return
    if not str(container.get("version") or "").startswith("3"):
        st.info(
            "La corrección de metadatos del MVP solo admite EPUB 3.x; este EPUB "
            "declara la versión %s. Puedes convertirlo primero a EPUB 3."
            % (container.get("version") or "desconocida")
        )
        render_epub2_upgrade_section(report, uploaded)
        return

    suffix = _fix_state_suffix(report)
    include_existing_alt = st.checkbox(
        "Permitir editar textos alternativos de imágenes que ya tienen alt",
        key="epub_fix_edit_alt_%s" % suffix,
        value=False,
        help=(
            "Las imágenes con alt existente no se muestran por defecto. Actívalo "
            "para revisarlas o cambiarlas; no se modifica ninguna si no cambias su valor."
        ),
    )
    include_language_parts = st.checkbox(
        "Analizar y proponer partes en otro idioma (lang/xml:lang)",
        key="epub_fix_lang_parts_%s" % suffix,
        value=False,
        help=(
            "Ejecuta la detección de idioma por fragmentos con language_tagger y "
            "propone lang/xml:lang en citas o bloques en otro idioma. Cada "
            "propuesta se revisa y confirma antes de aplicarse."
        ),
    )
    include_glossary = st.checkbox(
        "Generar glosario EPUB con siglas aprobadas usadas",
        key="epub_fix_glossary_%s" % suffix,
        value=False,
        help=(
            "Además de marcar las siglas aprobadas con <abbr>, crea un "
            "glosario.xhtml accesible y lo añade al manifiesto, spine e índice."
        ),
    )
    proposal_data = _get_metadata_proposals(
        report,
        uploaded,
        include_existing_alt=include_existing_alt,
        include_language_parts=include_language_parts,
        include_glossary=include_glossary,
    )
    view = build_metadata_fix_view(proposal_data)
    if view["blocked"]:
        st.info(view["reason"])
        return
    edit_existing = st.checkbox(
        "Permitir editar metadatos que ya existen",
        key="epub_fix_edit_existing_%s" % suffix,
        value=False,
        help=(
            "Los metadatos existentes se conservan por defecto. Actívalo para "
            "mostrarlos como campos editables; solo se reemplazarán los que cambies."
        ),
    )
    if edit_existing:
        view = build_metadata_fix_view(proposal_data, edit_existing=True)

    with st.expander("Metadatos actuales que se conservan", expanded=False):
        st.dataframe(view["existing_rows"], width="stretch", hide_index=True)

    if view["pending"]:
        lines = [
            "- **%s** (%s): %s"
            % (item["field"], item["finding_code"], item["message"])
            for item in view["pending"]
        ]
        st.warning(
            "Decisiones que no se aplican automáticamente:\n" + "\n".join(lines)
        )

    acronym_data = proposal_data.get("acronyms") or {}
    acronym_candidates = acronym_data.get("candidates") or []
    acronym_slug = str(acronym_data.get("book_slug") or "")
    if acronym_slug and acronym_candidates:
        with st.expander(
            "Siglas del libro (revisión y aprobación)", expanded=False
        ):
            st.caption(
                "Inventario del libro: %d candidato(s). Solo las aprobadas "
                "explícitamente se marcan con <abbr>; nunca se inventan "
                "expansiones. Archivo del libro: %s."
                % (len(acronym_candidates), acronym_data.get("book_file") or "—")
            )
            st.dataframe(
                [
                    {
                        "Sigla": row.get("acronym") or "",
                        "Apariciones": row.get("count", 0),
                        "Estado": row.get("status") or "",
                        "Expansión": row.get("expansion") or "",
                        "Contexto": row.get("context") or "",
                    }
                    for row in acronym_candidates[:30]
                ],
                width="stretch",
                hide_index=True,
            )
            st.download_button(
                "Descargar inventario de siglas (CSV)",
                data=acronym_inventory_to_csv(acronym_data).encode("utf-8-sig"),
                file_name="%s_siglas_libro.csv" % acronym_slug,
                mime="text/csv",
                key="epub_fix_acronyms_csv_%s" % suffix,
            )
            by_acronym = {
                row["acronym"]: row for row in acronym_candidates if row.get("acronym")
            }
            options = list(by_acronym)
            selected_acronym = st.selectbox(
                "Sigla a revisar",
                options=options,
                format_func=lambda key: "%s (%d) · %s"
                % (
                    key,
                    by_acronym.get(key, {}).get("count", 0),
                    by_acronym.get(key, {}).get("status") or "candidate",
                ),
                key="epub_fix_acr_select_%s" % suffix,
            )
            selected_row = by_acronym.get(selected_acronym) or {}
            st.caption("Contexto: %s" % (selected_row.get("context") or "—"))
            st.caption(
                "Expansión actual en la base: %s"
                % (selected_row.get("expansion") or "sin expansión aprobada")
            )
            safe_acr = re.sub(r"[^A-Za-z0-9_]+", "_", selected_acronym)
            expansion = st.text_input(
                "Expansión (obligatoria si se aprueba)",
                value=str(selected_row.get("expansion") or ""),
                key="epub_fix_acr_exp_%s_%s" % (suffix, safe_acr),
            )
            status_options = ["approved", "ignored"]
            status_default = (
                "ignored" if selected_row.get("status") == "ignored" else "approved"
            )
            acronym_status = st.selectbox(
                "Estado de la sigla",
                options=status_options,
                index=status_options.index(status_default),
                key="epub_fix_acr_status_%s_%s" % (suffix, safe_acr),
            )
            acronym_glossary = st.checkbox(
                "Incluir en glosario",
                value=bool(selected_row.get("glossary")),
                key="epub_fix_acr_glossary_%s_%s" % (suffix, safe_acr),
            )
            if st.button(
                "Guardar sigla del libro",
                key="epub_fix_acr_save_%s" % suffix,
            ):
                try:
                    saved_path = epub_acronyms_fix.save_book_entries(
                        acronym_slug,
                        {
                            selected_acronym: {
                                "status": acronym_status,
                                "expansion": expansion,
                                "glossary": acronym_glossary,
                            }
                        },
                    )
                except Exception as exc:  # noqa: BLE001
                    st.error("No se pudo guardar la sigla: %s" % exc)
                else:
                    st.session_state["epub_fix_acronyms_version"] = (
                        int(
                            st.session_state.get("epub_fix_acronyms_version", 0)
                            or 0
                        )
                        + 1
                    )
                    st.session_state.pop("epub_fix_result", None)
                    st.success("Sigla guardada en %s" % saved_path)
                    st.rerun()

    with st.expander("Plantilla de decisiones (opcional)", expanded=False):
        st.caption(
            "Guarda o carga confirmaciones de metadatos/contenido y los campos "
            "manuales ONIX para reutilizarlos en otros EPUB. No guarda datos "
            "propios de cada libro (título, autores…)."
        )
        template = st.session_state.get("epub_fix_template")
        if template:
            st.caption("Plantilla cargada: %s" % (template.get("name") or "sin nombre"))
        uploaded_template = st.file_uploader(
            "Cargar plantilla (JSON)",
            type=["json"],
            key="epub_fix_template_upload_%s" % suffix,
        )
        if uploaded_template is not None:
            file_token = "%s:%s" % (uploaded_template.name, uploaded_template.size)
            seen_key = "epub_fix_template_seen_%s" % suffix
            if st.session_state.get(seen_key) != file_token:
                st.session_state[seen_key] = file_token
                try:
                    parsed_template = epub_templates.template_from_json(
                        uploaded_template.getvalue().decode("utf-8", errors="replace")
                    )
                except epub_templates.TemplateError as exc:
                    st.error("Plantilla no válida: %s" % exc)
                else:
                    st.session_state["epub_fix_template"] = parsed_template
                    st.session_state["epub_fix_template_version"] = (
                        int(st.session_state.get("epub_fix_template_version", 0) or 0)
                        + 1
                    )
                    st.rerun()
        current_template = _current_template_from_state(report, view, suffix)
        st.download_button(
            "Descargar plantilla actual (JSON)",
            data=epub_templates.template_to_json(current_template).encode("utf-8"),
            file_name="plantilla_decisiones_epub.json",
            mime="application/json",
            key="epub_fix_template_download_%s" % suffix,
        )
        template_acronyms = (template or {}).get("acronyms") or {}
        if template_acronyms and acronym_slug:
            st.caption(
                "La plantilla incluye %d sigla(s) aprobadas. No se importan "
                "automáticamente en el libro actual." % len(template_acronyms)
            )
            if st.button(
                "Importar siglas de la plantilla al libro actual",
                key="epub_fix_template_import_acronyms_%s" % suffix,
            ):
                try:
                    saved_acronyms = epub_acronyms_fix.save_book_entries(
                        acronym_slug, template_acronyms
                    )
                except Exception as exc:  # noqa: BLE001
                    st.error("No se pudieron importar las siglas: %s" % exc)
                else:
                    st.session_state["epub_fix_acronyms_version"] = (
                        int(
                            st.session_state.get("epub_fix_acronyms_version", 0)
                            or 0
                        )
                        + 1
                    )
                    st.session_state.pop("epub_fix_result", None)
                    st.success("Siglas importadas en %s" % saved_acronyms)
                    st.rerun()

    _apply_template_to_fix_form(view, suffix)

    if view["has_form"]:
        with st.form(key="epub_fix_form_%s" % suffix):
            metadata_fields = [
                item
                for item in view["fields"]
                if item.get("category") not in ("content", "existing")
            ]
            existing_fields = [
                item for item in view["fields"] if item.get("category") == "existing"
            ]
            content_fields = [
                item for item in view["fields"] if item.get("category") == "content"
            ]
            for descriptor in metadata_fields:
                _render_fix_field(descriptor, suffix)
            if existing_fields:
                with st.expander(
                    "Metadatos existentes editables (solo cambia los que reemplaces)",
                    expanded=True,
                ):
                    for descriptor in existing_fields:
                        _render_fix_field(descriptor, suffix)
            if content_fields:
                with st.expander(
                    "Correcciones de contenido de bajo riesgo (revisar antes de aplicar)",
                    expanded=False,
                ):
                    for descriptor in content_fields:
                        _render_fix_field(descriptor, suffix)
            if view["optional_fields"]:
                with st.expander(
                    "Metadatos opcionales (solo se añaden si los rellenas)",
                    expanded=False,
                ):
                    for optional in view["optional_fields"]:
                        wkey = _fix_widget_key(suffix, optional["key"])
                        if optional["kind"] == "textarea":
                            st.text_area(
                                optional["label"],
                                key=wkey,
                                help=optional.get("help"),
                                height=80,
                            )
                        else:
                            st.text_input(
                                optional["label"],
                                key=wkey,
                                help=optional.get("help"),
                            )
            submitted = st.form_submit_button(
                "Generar EPUB corregido", type="primary"
            )
        if submitted:
            widget_values = {}
            confirmed_keys = set()
            decorative_keys = set()
            for descriptor in view["fields"]:
                key = descriptor["key"]
                if descriptor["kind"] == "readonly":
                    if descriptor["requires_confirmation"] and st.session_state.get(
                        _fix_widget_key(suffix, key) + "_confirm",
                        _fix_confirm_default(descriptor),
                    ):
                        confirmed_keys.add(key)
                    continue
                wkey = _fix_widget_key(suffix, key)
                widget_values[key] = st.session_state.get(wkey, descriptor["value"])
                if descriptor["kind"] == "image_alt" and st.session_state.get(
                    wkey + "_decorative", False
                ):
                    decorative_keys.add(key)
                if descriptor["requires_confirmation"] and st.session_state.get(
                    wkey + "_confirm", _fix_confirm_default(descriptor)
                ):
                    confirmed_keys.add(key)
            optional_values = {}
            for optional in view["optional_fields"]:
                wkey = _fix_widget_key(suffix, optional["key"])
                value = st.session_state.get(wkey, "")
                if str(value).strip():
                    optional_values[optional["key"]] = value
            payload = build_fix_payload(
                view["fields"],
                widget_values,
                confirmed_keys=confirmed_keys,
                decorative_keys=decorative_keys,
                optional_values=optional_values,
            )
            try:
                with st.spinner("Generando EPUB corregido y verificando…"):
                    result = _run_fix_from_state(
                        uploaded,
                        overrides=payload["overrides"],
                        confirmed=payload["confirmed"],
                        replace_fields=payload.get("replace_fields") or [],
                    )
                st.session_state["epub_fix_result"] = result
                st.session_state.pop("epub_fix_error", None)
            except Exception as exc:  # noqa: BLE001
                st.session_state["epub_fix_error"] = str(exc)
                st.session_state.pop("epub_fix_result", None)
    else:
        st.success(
            "La auditoría no detectó metadatos ausentes o inválidos que corregir."
        )

    error = st.session_state.get("epub_fix_error")
    if error:
        st.error("No se pudo corregir el EPUB: %s" % error)

    result = st.session_state.get("epub_fix_result")
    if not result:
        return
    fix_report = result.get("report") or {}
    fix_view = build_fix_result_view(fix_report)
    if result.get("changed"):
        st.success(fix_view["summary_text"])
        st.caption(fix_view["verification_text"])
        d1, d2, d3, d4 = st.columns(4)
        epub_name = result.get("epub_name") or "libro.corregido.epub"
        report_stem = Path(epub_name).stem
        with d1:
            st.download_button(
                "Descargar EPUB corregido",
                data=result.get("epub_bytes") or b"",
                file_name=epub_name,
                mime="application/epub+zip",
                key="epub_fix_dl_epub_%s" % suffix,
            )
        with d2:
            st.download_button(
                "Descargar informe de corrección (JSON)",
                data=json.dumps(fix_report, ensure_ascii=False, indent=2).encode(
                    "utf-8"
                ),
                file_name="%s_correccion.json" % report_stem,
                mime="application/json",
                key="epub_fix_dl_json_%s" % suffix,
            )
        with d3:
            st.download_button(
                "Descargar informe de corrección (MD)",
                data=fix_report_to_markdown(fix_report).encode("utf-8"),
                file_name="%s_correccion.md" % report_stem,
                mime="text/markdown",
                key="epub_fix_dl_md_%s" % suffix,
            )
        with d4:
            st.download_button(
                "Descargar cambios (CSV)",
                data=fix_report_to_csv(fix_report).encode("utf-8-sig"),
                file_name="%s_correccion.csv" % report_stem,
                mime="text/csv",
                key="epub_fix_dl_csv_%s" % suffix,
            )
        st.markdown("#### Cambios aplicados")
        st.dataframe(fix_view["change_rows"], width="stretch", hide_index=True)
        audit_after = result.get("audit_after")
        if isinstance(audit_after, dict) and audit_after:
            render_onix_accessibility_section(
                audit_after,
                stem=report_stem,
                key_prefix="epub_fix_%s" % suffix,
                caption=(
                    "Perfil ONIX calculado sobre la reauditoría del EPUB corregido."
                ),
            )
        st.markdown("#### Guardar copia en disco (opcional)")
        save_key = "epub_fix_save_path_%s" % suffix
        st.text_input(
            "Ruta local del EPUB corregido",
            key=save_key,
            placeholder=r"C:\ruta\libro.corregido.epub",
        )
        if st.button("Guardar copia corregida", key="epub_fix_save_%s" % suffix):
            raw_path = str(st.session_state.get(save_key, "")).strip()
            if not raw_path:
                st.warning("Indica una ruta local para guardar la copia.")
            else:
                try:
                    saved = epub_fix_service.save_fixed_epub(result, raw_path)
                    st.success("Copia guardada en: %s" % saved)
                except Exception as exc:  # noqa: BLE001
                    st.error("No se pudo guardar la copia: %s" % exc)
    else:
        st.info(fix_view["summary_text"])

    if fix_view["pending_rows"]:
        with st.expander(
            "Decisiones pendientes (%d)" % len(fix_view["pending_rows"]),
            expanded=True,
        ):
            st.dataframe(
                fix_view["pending_rows"], width="stretch", hide_index=True
            )


def render_audit_mode() -> None:
    st.title("Auditar EPUB existente")
    st.caption(
        "Analiza un EPUB ya hecho y muestra qué tiene y qué le falta. "
        "No modifica el archivo original."
    )

    uploaded = st.file_uploader(
        "Sube un EPUB",
        type=["epub"],
        key="audit_epub_file",
    )
    current_name = uploaded.name if uploaded is not None else ""
    if st.session_state.get("audit_seen_name") != current_name:
        st.session_state["audit_seen_name"] = current_name
        st.session_state.pop("epub_audit_report", None)
        st.session_state.pop("epub_audit_error", None)

    st.session_state.setdefault("audit_epub_path", "")
    st.text_input(
        "… o indica la ruta local de un .epub o carpeta EPUB expandida",
        key="audit_epub_path",
    )
    st.session_state.setdefault(
        "audit_epubcheck_jar", str(find_epubcheck_jar() or "")
    )
    st.session_state.setdefault("audit_run_epubcheck", True)
    st.session_state.setdefault(
        "audit_ace_path", str(find_ace_executable() or "")
    )
    st.session_state.setdefault("audit_run_ace", True)
    c1, c2 = st.columns([2, 1])
    with c1:
        st.checkbox(
            "Ejecutar EPUBCheck si está disponible",
            key="audit_run_epubcheck",
        )
    with c2:
        st.text_input(
            "EPUBCheck jar (opcional)",
            key="audit_epubcheck_jar",
        )
    c3, c4 = st.columns([2, 1])
    with c3:
        st.checkbox(
            "Ejecutar Ace by DAISY si está disponible",
            key="audit_run_ace",
        )
    with c4:
        st.text_input(
            "Ace by DAISY: ruta del ejecutable (opcional)",
            key="audit_ace_path",
        )
    t1, t2 = st.columns(2)
    ec_default = resolve_timeout(
        None, "EPUBCHECK_TIMEOUT", DEFAULT_EPUBCHECK_TIMEOUT
    )
    ace_default = resolve_timeout(None, "ACE_TIMEOUT", DEFAULT_ACE_TIMEOUT)
    st.session_state.setdefault("audit_epubcheck_timeout", ec_default)
    st.session_state.setdefault("audit_ace_timeout", ace_default)
    with t1:
        st.number_input(
            "Tiempo límite EPUBCheck (segundos)",
            min_value=1,
            max_value=7200,
            step=10,
            key="audit_epubcheck_timeout",
        )
    with t2:
        st.number_input(
            "Tiempo límite Ace by DAISY (segundos)",
            min_value=1,
            max_value=7200,
            step=10,
            key="audit_ace_timeout",
        )

    if st.button("Auditar EPUB", type="primary", key="audit_epub_run"):
        try:
            with st.spinner("Auditando EPUB…"):
                report = _run_audit_from_state(uploaded)
            st.session_state["epub_audit_report"] = report
            st.session_state.pop("epub_audit_error", None)
        except Exception as exc:  # noqa: BLE001
            st.session_state["epub_audit_error"] = str(exc)
            st.session_state.pop("epub_audit_report", None)

    error = st.session_state.get("epub_audit_error")
    if error:
        st.error("No se pudo auditar el EPUB: %s" % error)

    report = st.session_state.get("epub_audit_report")
    if report:
        render_audit_report(report)
        render_metadata_fix_section(report, uploaded)
    else:
        st.info(
            "Sube un archivo .epub y pulsa «Auditar EPUB», o indica una ruta local."
        )
