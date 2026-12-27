"""Ejecución opcional de Ace by DAISY (Accessibility Checker for EPUB).

Ace es una herramienta externa (Node.js) que analiza un ``.epub`` con
Chromium/Axe y EPUBCheck. Este módulo la localiza, la ejecuta sobre una copia
temporal sin tocar el original, lee su ``report.json`` y devuelve las
violaciones normalizadas para integrarlas en la auditoría.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from runtime_config import DEFAULT_ACE_TIMEOUT, resolve_timeout

# Impacto EARL de Ace -> severidad de la auditoría.
_IMPACT_TO_SEVERITY = {
    "critical": "error",
    "serious": "error",
    "moderate": "warning",
    "minor": "info",
}
_IMPACT_ORDER = ("critical", "serious", "moderate", "minor")
_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")


@dataclass
class AceResult:
    available: bool
    ok: bool
    returncode: int | None
    output: str
    command: str = ""
    version: str = ""
    violations: list[dict[str, Any]] = field(default_factory=list)
    counts: dict[str, int] = field(default_factory=dict)
    rules: list[dict[str, Any]] = field(default_factory=list)
    report_found: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {
            "available": self.available,
            "ok": self.ok,
            "returncode": self.returncode,
            "output": self.output,
            "command": self.command,
            "version": self.version,
            "violations": list(self.violations),
            "counts": dict(self.counts),
            "rules": list(self.rules),
            "report_found": self.report_found,
        }


def _empty_counts() -> dict[str, int]:
    counts = {impact: 0 for impact in _IMPACT_ORDER}
    counts["total"] = 0
    return counts


def _candidate_names() -> tuple[str, ...]:
    if os.name == "nt":
        return ("ace.cmd", "ace.exe", "ace.bat", "ace")
    return ("ace",)


def _ace_from_path(value: str | Path | None) -> Path | None:
    if not value:
        return None
    raw = str(value).strip().strip('"').strip("'")
    if not raw:
        return None
    candidate = Path(raw).expanduser()
    if candidate.is_file():
        return candidate
    if candidate.is_dir():
        for name in _candidate_names():
            hit = candidate / name
            if hit.is_file():
                return hit
        return None
    which = shutil.which(raw)
    if which:
        return Path(which)
    return None


def find_ace_executable(explicit: str | Path | None = None) -> Path | None:
    """Busca el ejecutable ``ace`` en ruta explícita, ACE_PATH, PATH y npm."""
    candidates: list[Path] = []

    for value in (explicit, os.environ.get("ACE_PATH"), os.environ.get("ACE_BIN")):
        found = _ace_from_path(value)
        if found is not None:
            return found

    for name in ("ace", "ace.cmd", "ace.exe"):
        which = shutil.which(name)
        if which:
            candidates.append(Path(which))

    home = Path.home()
    source_dir = Path(__file__).resolve().parent
    appdata = os.environ.get("APPDATA")
    if appdata:
        candidates.extend(
            [
                Path(appdata) / "npm" / "ace.cmd",
                Path(appdata) / "npm" / "ace",
                Path(appdata) / "npm" / "node_modules" / "@daisy" / "ace" / "bin" / "ace.js",
            ]
        )
    candidates.extend(
        [
            home / "AppData" / "Roaming" / "npm" / "ace.cmd",
            home / "AppData" / "Roaming" / "npm" / "ace",
            home / ".npm-global" / "bin" / "ace",
            home / ".local" / "bin" / "ace",
            Path("/usr/local/bin/ace"),
            Path("/usr/bin/ace"),
            Path("/opt/homebrew/bin/ace"),
            source_dir / "node_modules" / ".bin" / "ace.cmd",
            source_dir / "node_modules" / ".bin" / "ace",
            source_dir / "node_modules" / "@daisy" / "ace" / "bin" / "ace.js",
            source_dir.parent / "node_modules" / ".bin" / "ace.cmd",
            source_dir.parent / "node_modules" / ".bin" / "ace",
        ]
    )
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def _find_node_executable() -> Path | None:
    which = shutil.which("node")
    if which:
        return Path(which)
    exe = "node.exe" if os.name == "nt" else "node"
    bases: list[Path] = []
    for env_name in ("ProgramFiles", "ProgramFiles(x86)", "ProgramData", "LOCALAPPDATA"):
        value = os.environ.get(env_name)
        if value:
            bases.append(Path(value))
    bases.extend(
        [
            Path.home() / "AppData" / "Roaming" / "nvm" / "current",
            Path.home() / ".nvm" / "current",
        ]
    )
    for base in bases:
        for rel in ("nodejs", "nvm/current", "Volta/tools/image/nodejs/current"):
            candidate = base / rel / exe
            if candidate.is_file():
                return candidate
    return None


def _resolve_ace_js(exe: Path) -> Path | None:
    """Si ``exe`` es el shim de npm, devuelve el JS real de Ace."""
    try:
        resolved = exe.resolve()
    except OSError:
        resolved = exe
    for candidate in (exe, resolved):
        if candidate.suffix.lower() in (".js", ".cjs", ".mjs") and candidate.is_file():
            return candidate
    bases = [exe.parent]
    if exe.parent.name in ("bin", ".bin"):
        bases.append(exe.parent.parent)
    for base in bases:
        for rel in (
            Path("node_modules") / "@daisy" / "ace" / "bin" / "ace.js",
            Path("lib") / "node_modules" / "@daisy" / "ace" / "bin" / "ace.js",
        ):
            candidate = base / rel
            if candidate.is_file():
                return candidate
    return None


def _build_command(exe: Path, args: list[str]) -> tuple[list[str], Path]:
    """Construye el comando; usa Node directamente si encuentra el JS de Ace."""
    js = _resolve_ace_js(exe)
    if js is not None:
        node = _find_node_executable()
        if node is not None:
            return [str(node), str(js), *args], js
    if os.name == "nt" and exe.suffix.lower() in (".cmd", ".bat"):
        comspec = os.environ.get("ComSpec") or "cmd.exe"
        return [comspec, "/c", str(exe), *args], exe
    return [str(exe), *args], exe


def _first_str(value: Any) -> str:
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, (list, tuple)):
        for item in value:
            text = _first_str(item)
            if text:
                return text
    return ""


def _ace_version(report: dict[str, Any]) -> str:
    asserted = report.get("earl:assertedBy")
    items = asserted if isinstance(asserted, list) else [asserted]
    for item in items:
        if not isinstance(item, dict):
            continue
        release = item.get("doap:release")
        releases = release if isinstance(release, list) else [release]
        for rel in releases:
            if isinstance(rel, dict):
                revision = rel.get("doap:revision") or rel.get("doap:version")
                if revision:
                    return str(revision)
    return ""


def parse_ace_report(report: dict[str, Any]) -> list[dict[str, Any]]:
    """Extrae las violaciones del JSON EARL que genera Ace by DAISY."""
    violations: list[dict[str, Any]] = []
    if not isinstance(report, dict):
        return violations
    top_subject = report.get("earl:testSubject")
    default_file = ""
    if isinstance(top_subject, dict):
        default_file = _normalize_path(_first_str(top_subject.get("url")))

    def add_test(test: dict[str, Any], file_name: str) -> None:
        result = test.get("earl:result")
        if not isinstance(result, dict):
            return
        outcome = _first_str(result.get("earl:outcome")).lower()
        if outcome in ("pass", "passed", "inapplicable"):
            return
        info = test.get("earl:test")
        info = info if isinstance(info, dict) else {}
        help_info = info.get("help")
        help_info = help_info if isinstance(help_info, dict) else {}
        pointer = result.get("earl:pointer")
        pointer = pointer if isinstance(pointer, dict) else {}
        test_description = _first_str(info.get("dct:description"))
        result_description = _first_str(result.get("dct:description"))
        rule = _first_str(info.get("dct:title")) or "unknown"
        violations.append(
            {
                "rule": rule,
                "impact": (_first_str(info.get("earl:impact")) or "moderate").lower(),
                "outcome": outcome or "fail",
                "description": result_description or test_description,
                "test_description": test_description,
                "file": file_name,
                "selector": _first_str(pointer.get("css")),
                "cfi": _first_str(pointer.get("cfi")),
                "help_url": _first_str(help_info.get("url")),
                "help_title": _first_str(help_info.get("dct:title")),
                "help_description": _first_str(help_info.get("dct:description")),
            }
        )

    assertions = report.get("assertions")
    if not isinstance(assertions, list):
        return violations
    for document in assertions:
        if not isinstance(document, dict):
            continue
        subject = document.get("earl:testSubject")
        file_name = default_file
        if isinstance(subject, dict):
            file_name = _normalize_path(_first_str(subject.get("url"))) or file_name
        elif isinstance(subject, list):
            for item in subject:
                if isinstance(item, dict) and item.get("url"):
                    file_name = _normalize_path(_first_str(item.get("url")))
                    break
        nested = document.get("assertions")
        if isinstance(nested, list):
            for test in nested:
                if isinstance(test, dict):
                    add_test(test, file_name)
        elif "earl:test" in document:
            add_test(document, file_name)
    return violations


def summarize_violations(violations: list[dict[str, Any]]) -> tuple[dict[str, int], list[dict[str, Any]]]:
    """Devuelve conteos por impacto y resumen por regla."""
    counts = _empty_counts()
    by_rule: dict[tuple[str, str], int] = {}
    for violation in violations:
        impact = str(violation.get("impact") or "moderate").lower()
        if impact not in counts:
            impact = "moderate"
        counts[impact] += 1
        counts["total"] += 1
        key = (str(violation.get("rule") or "unknown"), impact)
        by_rule[key] = by_rule.get(key, 0) + 1
    rules = [
        {"rule": rule, "impact": impact, "count": count}
        for (rule, impact), count in sorted(
            by_rule.items(),
            key=lambda item: (
                _IMPACT_ORDER.index(item[0][1]) if item[0][1] in _IMPACT_ORDER else 99,
                -item[1],
                item[0][0],
            ),
        )
    ]
    return counts, rules


def _prepare_epub(target: Path, workdir: Path) -> Path:
    if target.is_file():
        return target
    if target.is_dir():
        from epub_builder import build_epub_bytes

        epub_path = workdir / "input.epub"
        epub_path.write_bytes(build_epub_bytes(target))
        return epub_path
    raise FileNotFoundError("No existe el EPUB o la carpeta a analizar: %s" % target)


def _ace_environment() -> dict[str, str]:
    env = os.environ.copy()
    java = None
    try:
        from epub_validate import find_java_executable

        java = find_java_executable()
    except Exception:  # noqa: BLE001
        java = None
    if java is not None:
        java_bin = str(java.parent)
        env["PATH"] = java_bin + os.pathsep + env.get("PATH", "")
        env.setdefault("JAVA_HOME", str(java.parent.parent))
    return env


def _strip_ansi(text: str) -> str:
    return _ANSI_RE.sub("", text or "")


def _normalize_path(value: str) -> str:
    return (value or "").replace("\\", "/").strip()


def _truncate(text: str, limit: int = 8000) -> str:
    text = _strip_ansi((text or "").strip())
    if len(text) <= limit:
        return text
    return text[:limit] + "…"


def run_ace(
    target: Path | str,
    ace_path: str | Path | None = None,
    *,
    timeout: int | str | None = None,
) -> AceResult:
    """Ejecuta Ace by DAISY sobre un ``.epub`` o una carpeta EPUB expandida.

    Un ``.epub`` se pasa tal cual (Ace no lo modifica); una carpeta se empaqueta
    en un ZIP temporal. Los informes de Ace se generan en un directorio
    temporal que se borra al terminar.
    """
    timeout = resolve_timeout(timeout, "ACE_TIMEOUT", DEFAULT_ACE_TIMEOUT)
    target = Path(target)
    exe = find_ace_executable(ace_path)
    if exe is None:
        return AceResult(
            available=False,
            ok=False,
            returncode=None,
            output=(
                "No se encontró Ace by DAISY (comando 'ace'). "
                "Instala con: npm install -g @daisy/ace, o define ACE_PATH / indica la ruta."
            ),
            counts=_empty_counts(),
        )

    with tempfile.TemporaryDirectory(prefix="epub_audit_ace_") as tmp:
        workdir = Path(tmp)
        try:
            epub_target = _prepare_epub(target, workdir)
        except Exception as exc:  # noqa: BLE001
            return AceResult(
                available=True,
                ok=False,
                returncode=None,
                output="No se pudo preparar el EPUB para Ace: %s" % exc,
                command=str(exe),
                counts=_empty_counts(),
            )
        outdir = workdir / "ace-report"
        args = ["--outdir", str(outdir), "--force", str(epub_target)]
        command, _resolved = _build_command(exe, args)
        command_text = " ".join(command)
        try:
            proc = subprocess.run(
                command,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                env=_ace_environment(),
            )
        except subprocess.TimeoutExpired:
            return AceResult(
                available=True,
                ok=False,
                returncode=None,
                output="Ace by DAISY superó el tiempo límite de %s segundos." % timeout,
                command=command_text,
                counts=_empty_counts(),
            )
        except Exception as exc:  # noqa: BLE001
            return AceResult(
                available=True,
                ok=False,
                returncode=None,
                output="No se pudo ejecutar Ace by DAISY: %s" % exc,
                command=command_text,
                counts=_empty_counts(),
            )

        output = ((proc.stdout or "") + (proc.stderr or "")).strip()
        report_path = outdir / "report.json"
        if not report_path.is_file():
            message = output or "Ace terminó sin generar report.json."
            if proc.returncode == 0:
                message = "Ace terminó pero no generó report.json. %s" % message
            return AceResult(
                available=True,
                ok=False,
                returncode=proc.returncode,
                output=_truncate(message),
                command=command_text,
                counts=_empty_counts(),
            )
        try:
            report = json.loads(report_path.read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001
            return AceResult(
                available=True,
                ok=False,
                returncode=proc.returncode,
                output=_truncate("No se pudo leer el report.json de Ace: %s\n%s" % (exc, output)),
                command=command_text,
                counts=_empty_counts(),
                report_found=True,
            )
        violations = parse_ace_report(report)
        counts, rules = summarize_violations(violations)
        return AceResult(
            available=True,
            ok=proc.returncode == 0 and not violations,
            returncode=proc.returncode,
            output=_truncate(output),
            command=command_text,
            version=_ace_version(report) if isinstance(report, dict) else "",
            violations=violations,
            counts=counts,
            rules=rules,
            report_found=True,
        )


def ace_finding_code(rule: str) -> str:
    """Convierte el título de una regla Ace en un código de hallazgo."""
    normalized = re.sub(r"[^A-Z0-9]+", "_", (rule or "UNKNOWN").upper()).strip("_")
    return "ACE_%s" % (normalized or "UNKNOWN")


def ace_impact_to_severity(impact: str) -> str:
    return _IMPACT_TO_SEVERITY.get((impact or "").lower(), "warning")
