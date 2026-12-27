"""Interfaz Streamlit para procesar varios EPUB en lote."""

from __future__ import annotations

from pathlib import Path

import streamlit as st

import epub_batch_service
from ace_validate import find_ace_executable
from epub_validate import find_epubcheck_jar
from runtime_config import (
    DEFAULT_ACE_TIMEOUT,
    DEFAULT_EPUBCHECK_TIMEOUT,
    resolve_timeout,
)

_ACTION_LABELS = {
    "audit": "Auditar todos",
    "fix": "Corregir automáticamente (sin confirmaciones manuales)",
    "convert": "Convertir EPUB 2 → EPUB 3",
}


def _collect_items(uploaded_files, raw_paths: str) -> list[dict]:
    items: list[dict] = []
    for uploaded in uploaded_files or []:
        items.append({"name": uploaded.name, "data": uploaded.getvalue()})
    for raw_line in str(raw_paths or "").splitlines():
        value = raw_line.strip().strip('"').strip("'")
        if not value:
            continue
        path = Path(value).expanduser()
        items.append(
            {
                "name": path.name or value,
                "path": str(path),
            }
        )
    return items


def render_batch_mode() -> None:
    st.title("Lote de EPUB")
    st.caption(
        "Procesa varios EPUB a la vez: auditar, corregir automáticamente "
        "(metadatos y correcciones de contenido seguras sin confirmaciones) o "
        "convertir EPUB 2 → EPUB 3. Los originales nunca se modifican."
    )
    action = st.selectbox(
        "Acción del lote",
        options=list(_ACTION_LABELS),
        format_func=lambda value: _ACTION_LABELS[value],
        key="batch_action",
    )
    uploaded_files = st.file_uploader(
        "Sube varios EPUB",
        type=["epub"],
        accept_multiple_files=True,
        key="batch_epub_files",
    )
    raw_paths = st.text_area(
        "… o indica rutas locales (una por línea; archivo .epub o carpeta EPUB expandida)",
        key="batch_epub_paths",
        height=90,
    )

    st.session_state.setdefault(
        "batch_epubcheck_jar", str(find_epubcheck_jar() or "")
    )
    st.session_state.setdefault("batch_run_epubcheck", True)
    st.session_state.setdefault(
        "batch_ace_path", str(find_ace_executable() or "")
    )
    st.session_state.setdefault("batch_run_ace", True)
    ec_default = resolve_timeout(
        None, "EPUBCHECK_TIMEOUT", DEFAULT_EPUBCHECK_TIMEOUT
    )
    ace_default = resolve_timeout(None, "ACE_TIMEOUT", DEFAULT_ACE_TIMEOUT)
    st.session_state.setdefault("batch_epubcheck_timeout", ec_default)
    st.session_state.setdefault("batch_ace_timeout", ace_default)

    c1, c2 = st.columns([2, 1])
    with c1:
        st.checkbox(
            "Ejecutar EPUBCheck si está disponible",
            key="batch_run_epubcheck",
        )
    with c2:
        st.text_input("EPUBCheck jar (opcional)", key="batch_epubcheck_jar")
    c3, c4 = st.columns([2, 1])
    with c3:
        st.checkbox(
            "Ejecutar Ace by DAISY si está disponible",
            key="batch_run_ace",
        )
    with c4:
        st.text_input("Ace by DAISY: ruta del ejecutable (opcional)", key="batch_ace_path")
    t1, t2 = st.columns(2)
    with t1:
        st.number_input(
            "Tiempo límite EPUBCheck (segundos)",
            min_value=1,
            max_value=7200,
            step=10,
            key="batch_epubcheck_timeout",
        )
    with t2:
        st.number_input(
            "Tiempo límite Ace by DAISY (segundos)",
            min_value=1,
            max_value=7200,
            step=10,
            key="batch_ace_timeout",
        )

    items = _collect_items(uploaded_files, raw_paths)
    st.caption("Elementos en el lote: %d" % len(items))
    if st.button("Procesar lote", type="primary", key="batch_run_btn"):
        if not items:
            st.warning("Sube algún EPUB o indica al menos una ruta local.")
        else:
            try:
                with st.spinner("Procesando lote de EPUB…"):
                    result = epub_batch_service.run_epub_batch(
                        action,
                        items,
                        run_epubcheck=bool(
                            st.session_state.get("batch_run_epubcheck", True)
                        ),
                        epubcheck_jar=str(
                            st.session_state.get("batch_epubcheck_jar", "")
                        ).strip()
                        or None,
                        run_ace=bool(st.session_state.get("batch_run_ace", True)),
                        ace_path=str(
                            st.session_state.get("batch_ace_path", "")
                        ).strip()
                        or None,
                        epubcheck_timeout=int(
                            st.session_state.get(
                                "batch_epubcheck_timeout",
                                DEFAULT_EPUBCHECK_TIMEOUT,
                            )
                        ),
                        ace_timeout=int(
                            st.session_state.get(
                                "batch_ace_timeout", DEFAULT_ACE_TIMEOUT
                            )
                        ),
                    )
                st.session_state["epub_batch_result"] = result
                st.session_state.pop("epub_batch_error", None)
            except Exception as exc:  # noqa: BLE001
                st.session_state["epub_batch_error"] = str(exc)
                st.session_state.pop("epub_batch_result", None)

    error = st.session_state.get("epub_batch_error")
    if error:
        st.error("No se pudo procesar el lote: %s" % error)

    result = st.session_state.get("epub_batch_result")
    if not result:
        return
    st.subheader("Resultado del lote")
    m1, m2, m3 = st.columns(3)
    m1.metric("Total", result.get("total", 0))
    m2.metric("Correctos", result.get("ok", 0))
    m3.metric("Con error", result.get("failed", 0))
    rows = epub_batch_service.batch_summary_rows(result)
    st.dataframe(rows, width="stretch", hide_index=True)
    for item in result.get("items") or []:
        if not item.get("ok"):
            st.error("%s: %s" % (item.get("name"), item.get("error") or item.get("detail")))
    d1, d2 = st.columns(2)
    with d1:
        st.download_button(
            "Descargar resultados del lote (ZIP)",
            data=epub_batch_service.build_batch_zip(result),
            file_name="lote_%s.zip" % result.get("action", "epub"),
            mime="application/zip",
            key="batch_download_zip",
        )
    with d2:
        st.download_button(
            "Descargar resumen del lote (CSV)",
            data=epub_batch_service.batch_summary_csv(result).encode("utf-8-sig"),
            file_name="lote_%s.csv" % result.get("action", "epub"),
            mime="text/csv",
            key="batch_download_csv",
        )
    with st.expander("Resumen JSON del lote", expanded=False):
        public_items = [
            {
                key: value
                for key, value in item.items()
                if key not in ("artifacts", "result")
            }
            for item in result.get("items") or []
        ]
        st.json(
            {
                "schema": result.get("schema"),
                "action": result.get("action"),
                "total": result.get("total"),
                "ok": result.get("ok"),
                "failed": result.get("failed"),
                "items": public_items,
            }
        )
