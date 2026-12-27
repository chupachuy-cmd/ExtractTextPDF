"""Validaciones propias del EPUB y ejecución opcional de EPUBCheck."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import zipfile
from dataclasses import dataclass
from pathlib import Path

from lxml import etree

from epub_builder import (
    CONTAINER_NS,
    DC_NS,
    EPUB_NS,
    MIMETYPE,
    OPF_NS,
    XHTML_NS,
    Issue,
)
from runtime_config import DEFAULT_EPUBCHECK_TIMEOUT, resolve_timeout

NS = {
    "c": CONTAINER_NS,
    "opf": OPF_NS,
    "dc": DC_NS,
    "x": XHTML_NS,
    "epub": EPUB_NS,
}

_ID_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_.-]*$")


@dataclass
class EpubCheckResult:
    available: bool
    ok: bool
    returncode: int | None
    output: str
    command: str = ""


def find_epubcheck_jar(explicit: str | Path | None = None) -> Path | None:
    """Busca epubcheck.jar en una ruta explícita, variable de entorno o sitios comunes."""
    candidates: list[Path] = []
    if explicit:
        candidates.append(Path(explicit).expanduser())
    env = os.environ.get("EPUBCHECK_JAR")
    if env:
        candidates.append(Path(env).expanduser())

    home = Path.home()
    source_dir = Path(__file__).resolve().parent
    for base in (
        source_dir,
        source_dir.parent,
        home / "Desktop",
        home / "Downloads",
        home / "Escritorio",
        Path("C:/tools"),
    ):
        if base.is_dir():
            candidates.extend(
                sorted(base.glob("epubcheck-*/epubcheck.jar"), reverse=True)
            )
            candidates.append(base / "epubcheck.jar")

    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def find_java_executable() -> Path | None:
    """Busca un ejecutable de Java en PATH, JAVA_HOME y ubicaciones habituales."""
    exe_name = "java.exe" if os.name == "nt" else "java"
    candidates: list[Path] = []

    env = os.environ.get("JAVA_HOME")
    if env:
        candidates.append(Path(env).expanduser() / "bin" / exe_name)
    which = shutil.which("java")
    if which:
        candidates.append(Path(which))

    bases: list[Path] = [
        Path(__file__).resolve().parent,
        Path.home() / ".jdks",
        Path.home() / ".sdkman" / "candidates" / "java",
    ]
    for env_name in ("ProgramFiles", "ProgramFiles(x86)", "ProgramData"):
        value = os.environ.get(env_name)
        if value:
            bases.append(Path(value))

    patterns = [
        "Java/*/bin/" + exe_name,
        "Eclipse Adoptium/*/bin/" + exe_name,
        "Microsoft/*/bin/" + exe_name,
        "Zulu/*/bin/" + exe_name,
        "BellSoft/*/bin/" + exe_name,
        "Amazon Corretto/*/bin/" + exe_name,
        "Semeru/*/bin/" + exe_name,
        "Common Files/Oracle/Java/javapath_target_*/" + exe_name,
        ".jdks/*/bin/" + exe_name,
        ".sdkman/candidates/java/*/bin/" + exe_name,
        ".asdf/installs/java/*/bin/" + exe_name,
        "jre/bin/" + exe_name,
        "java/bin/" + exe_name,
    ]
    for base in bases:
        if not base.is_dir():
            continue
        for pattern in patterns:
            try:
                matches = sorted(base.glob(pattern), reverse=True)
            except OSError:
                continue
            candidates.extend(matches)

    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def _parse(path: Path) -> etree._Element:
    return etree.parse(str(path), etree.XMLParser(resolve_entities=False, no_network=True)).getroot()


def _local_href(href: str) -> bool:
    return bool(href) and not href.startswith("#") and not re.match(r"^[A-Za-z][A-Za-z0-9+.-]*:", href)


def _split_href(href: str) -> tuple[str, str]:
    if "#" in href:
        file_part, frag = href.split("#", 1)
        return file_part, frag
    return href, ""


def validate_folder(
    folder: Path | str,
    *,
    check_accessibility: bool = True,
    check_spec: bool = True,
) -> list[Issue]:
    """Comprueba estructura, XML, manifiesto, spine, enlaces e IDs."""
    folder = Path(folder)
    issues: list[Issue] = []

    if not folder.is_dir():
        return [Issue("error", "No existe la carpeta EPUB: %s" % folder)]

    mimetype = folder / "mimetype"
    if not mimetype.is_file():
        issues.append(Issue("error", "Falta el archivo mimetype.", "mimetype"))
    else:
        content = mimetype.read_bytes()
        if content != MIMETYPE.encode("ascii"):
            issues.append(Issue("error", "El contenido de mimetype no es exactamente application/epub+zip.", "mimetype"))

    container_path = folder / "META-INF" / "container.xml"
    if not container_path.is_file():
        issues.append(Issue("error", "Falta META-INF/container.xml.", "META-INF/container.xml"))
        return issues
    try:
        container = _parse(container_path)
    except Exception as exc:  # noqa: BLE001
        issues.append(Issue("error", "container.xml no es XML válido: %s" % exc, "META-INF/container.xml"))
        return issues

    rootfiles = container.xpath("//c:rootfile", namespaces=NS)
    if not rootfiles:
        issues.append(Issue("error", "container.xml no declara rootfile.", "META-INF/container.xml"))
        return issues
    opf_rel = rootfiles[0].get("full-path") or ""
    opf_path = folder / opf_rel
    if not opf_path.is_file():
        issues.append(Issue("error", "No existe el OPF declarado: %s" % opf_rel, "META-INF/container.xml"))
        return issues

    try:
        opf = _parse(opf_path)
    except Exception as exc:  # noqa: BLE001
        issues.append(Issue("error", "content.opf no es XML válido: %s" % exc, opf_rel))
        return issues

    if opf.tag != "{%s}package" % OPF_NS:
        issues.append(Issue("error", "El OPF no tiene el namespace de EPUB.", opf_rel))
    if not (opf.get("version") or "").startswith("3."):
        issues.append(Issue("warning", "El OPF no declara versión EPUB 3.", opf_rel))

    manifest_items = opf.xpath("//opf:manifest/opf:item", namespaces=NS)
    if not manifest_items:
        issues.append(Issue("error", "El manifiesto está vacío.", opf_rel))
        return issues

    by_id: dict[str, etree._Element] = {}
    hrefs: dict[str, etree._Element] = {}
    for item in manifest_items:
        item_id = item.get("id") or ""
        href = item.get("href") or ""
        media_type = item.get("media-type") or ""
        if not item_id:
            issues.append(Issue("error", "Item del manifiesto sin id.", opf_rel))
            continue
        if item_id in by_id:
            issues.append(Issue("error", "id duplicado en el manifiesto: %s" % item_id, opf_rel))
        by_id[item_id] = item
        if not href:
            issues.append(Issue("error", "Item %s sin href." % item_id, opf_rel))
            continue
        if href in hrefs:
            issues.append(Issue("warning", "href repetido en el manifiesto: %s" % href, opf_rel))
        hrefs[href] = item
        target = opf_path.parent / href
        if not target.is_file():
            issues.append(Issue("error", "Falta el archivo del manifiesto: %s" % href, opf_rel))
        if not media_type:
            issues.append(Issue("warning", "Item %s sin media-type." % item_id, opf_rel))

    nav_items = [
        item for item in manifest_items
        if "nav" in (item.get("properties") or "").split()
    ]
    if not nav_items:
        issues.append(Issue("error", "No hay documento de navegación (properties='nav').", opf_rel))

    modified = opf.xpath("//opf:metadata/opf:meta[@property='dcterms:modified']", namespaces=NS)
    if not modified:
        issues.append(Issue("error", "Falta meta property='dcterms:modified'.", opf_rel))

    spine_refs = opf.xpath("//opf:spine/opf:itemref", namespaces=NS)
    if not spine_refs:
        issues.append(Issue("warning", "El spine está vacío.", opf_rel))
    for ref in spine_refs:
        idref = ref.get("idref") or ""
        if idref not in by_id:
            issues.append(Issue("error", "itemref sin item en el manifiesto: %s" % idref, opf_rel))

    cover_meta = opf.xpath("//opf:metadata/opf:meta[@name='cover']", namespaces=NS)
    if cover_meta:
        cover_id = cover_meta[0].get("content") or ""
        cover_item = by_id.get(cover_id)
        if cover_item is None:
            issues.append(Issue("error", "meta cover apunta a un id inexistente: %s" % cover_id, opf_rel))
        elif "cover-image" not in (cover_item.get("properties") or "").split():
            issues.append(Issue("warning", "El item de portada no tiene properties='cover-image'.", opf_rel))

    # Parsear XHTML y comprobar IDs, enlaces e imágenes.
    xhtml_files = [
        opf_path.parent / item.get("href")
        for item in manifest_items
        if (item.get("media-type") == "application/xhtml+xml")
    ]
    id_cache: dict[Path, set[str]] = {}
    parsed: dict[Path, etree._Element] = {}
    for path in xhtml_files:
        if not path.is_file():
            continue
        try:
            root = _parse(path)
        except Exception as exc:  # noqa: BLE001
            issues.append(Issue("error", "XHTML no válido: %s" % exc, path.name))
            continue
        parsed[path] = root
        if root.tag != "{%s}html" % XHTML_NS:
            issues.append(Issue("error", "El documento no tiene el namespace XHTML.", path.name))
        ids: list[str] = []
        for el in root.xpath("//*[@id]"):
            value = el.get("id") or ""
            ids.append(value)
            if not _ID_RE.match(value):
                issues.append(Issue("error", "id XML inválido: %s" % value, path.name))
        duplicates = sorted({i for i in ids if ids.count(i) > 1})
        for dup in duplicates:
            issues.append(Issue("error", "id duplicado: %s" % dup, path.name))
        id_cache[path] = set(ids)

        for el in root.xpath("//*[@href] | //*[@src]"):
            attr = "href" if el.get("href") is not None else "src"
            value = (el.get(attr) or "").strip()
            if not value or not _local_href(value):
                continue
            file_part, frag = _split_href(value)
            if file_part.lower().endswith(".html"):
                issues.append(Issue("error", "Queda una referencia .html: %s" % value, path.name))
            target = path.parent / file_part if file_part else path
            if not target.is_file():
                issues.append(Issue("error", "Enlace o recurso inexistente: %s" % value, path.name))
                continue
            if frag and target.suffix.lower() in (".xhtml", ".html"):
                if target not in id_cache and target.is_file():
                    try:
                        troot = _parse(target)
                        id_cache[target] = {e.get("id") for e in troot.xpath("//*[@id]")}
                    except Exception:
                        id_cache[target] = set()
                if frag not in id_cache.get(target, set()):
                    issues.append(Issue("error", "Ancla inexistente: %s" % value, path.name))

    # Comprobar el .epub si existe junto a la carpeta.
    epub_path = folder.with_suffix(".epub")
    if epub_path.is_file():
        issues.extend(validate_epub_file(epub_path))

    # Accesibilidad WCAG 2.2 AA de los documentos XHTML.
    if check_accessibility:
        from a11y_validate import validate_accessibility

        issues.extend(validate_accessibility(folder))

    # Invariantes específicas de EPUB 3.3 Core.
    if check_spec:
        from epub_spec_validate import validate_epub_spec

        issues.extend(validate_epub_spec(folder))

    return issues


def validate_epub_file(epub_path: Path | str) -> list[Issue]:
    """Comprueba que mimetype sea la primera entrada y esté sin comprimir."""
    epub_path = Path(epub_path)
    issues: list[Issue] = []
    try:
        with zipfile.ZipFile(epub_path) as zf:
            infos = zf.infolist()
            if not infos:
                return [Issue("error", "El .epub está vacío.", epub_path.name)]
            first = infos[0]
            if first.filename != "mimetype":
                issues.append(Issue("error", "La primera entrada del .epub no es mimetype.", epub_path.name))
            if first.compress_type != zipfile.ZIP_STORED:
                issues.append(Issue("error", "mimetype está comprimido; debe usar ZIP_STORED.", epub_path.name))
            if zf.read("mimetype") != MIMETYPE.encode("ascii"):
                issues.append(Issue("error", "El contenido de mimetype es incorrecto.", epub_path.name))
    except zipfile.BadZipFile as exc:
        issues.append(Issue("error", "El .epub no es un ZIP válido: %s" % exc, epub_path.name))
    return issues


def run_epubcheck(
    target: Path | str,
    jar: Path | str | None = None,
    *,
    timeout: int | str | None = None,
) -> EpubCheckResult:
    """Ejecuta EPUBCheck sobre una carpeta (-m exp) o un .epub."""
    timeout = resolve_timeout(
        timeout, "EPUBCHECK_TIMEOUT", DEFAULT_EPUBCHECK_TIMEOUT
    )
    target = Path(target)
    jar_path = find_epubcheck_jar(jar)
    if jar_path is None:
        return EpubCheckResult(
            available=False,
            ok=False,
            returncode=None,
            output="No se encontró epubcheck.jar. Define EPUBCHECK_JAR o indica la ruta.",
        )
    java = find_java_executable()
    if java is None:
        return EpubCheckResult(
            available=False,
            ok=False,
            returncode=None,
            output=(
                "No se encontró Java. Instala un JRE/JDK 11+ o define JAVA_HOME; "
                "se buscó en PATH, JAVA_HOME y ubicaciones habituales."
            ),
            command="java",
        )
    command = [str(java), "-jar", str(jar_path)]
    if target.is_dir():
        command += ["-m", "exp"]
    command.append(str(target))
    try:
        proc = subprocess.run(
            command,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
        output = (proc.stdout or "") + (proc.stderr or "")
        return EpubCheckResult(
            available=True,
            ok=proc.returncode == 0,
            returncode=proc.returncode,
            output=output.strip(),
            command=" ".join(command),
        )
    except subprocess.TimeoutExpired:
        return EpubCheckResult(
            available=True,
            ok=False,
            returncode=None,
            output="EPUBCheck superó el tiempo límite de %s segundos." % timeout,
            command=" ".join(command),
        )
    except Exception as exc:  # noqa: BLE001
        return EpubCheckResult(
            available=True,
            ok=False,
            returncode=None,
            output="No se pudo ejecutar EPUBCheck: %s" % exc,
            command=" ".join(command),
        )
