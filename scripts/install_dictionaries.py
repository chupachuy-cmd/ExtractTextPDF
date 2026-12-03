"""Instala diccionarios Hunspell locales para la revisión lingüística.

Los diccionarios se usan como lexicones: el etiquetador léxico comprueba si
una palabra pertenece al idioma general y, si no, a qué idioma candidato
pertenece. Nada de esto se descarga en tiempo de ejecución desde Streamlit:
este script se ejecuta una vez y deja los datos en ``dictionaries/``.

Uso típico::

    python scripts/install_dictionaries.py --lang es,en
    python scripts/install_dictionaries.py --list
    python scripts/install_dictionaries.py --check
    python scripts/install_dictionaries.py --zip diccionario.zip

Los archivos se descargan del repositorio oficial de LibreOffice a través de
jsDelivr. Cada archivo se verifica contra ``dictionary_sources.lock.json``;
si el upstream cambia, la instalación falla y hay que revisar el cambio con
``--refresh-lock`` (que vuelve a fijar los hashes).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
import tempfile
import time
import urllib.error
import urllib.request
import uuid
import zipfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = 1
REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DEST = REPO_ROOT / "dictionaries"
LOCK_PATH = Path(__file__).with_name("dictionary_sources.lock.json")
UPSTREAM_REPO = "https://github.com/LibreOffice/dictionaries"
UPSTREAM_REF = "master"
DEFAULT_URL_BASE = (
    "https://cdn.jsdelivr.net/gh/LibreOffice/dictionaries@" + UPSTREAM_REF
)
MANIFEST_NAME = "manifest.json"
USER_AGENT = "makerhtmlcaps-dictionaries/1.0"
CHUNK = 64 * 1024


@dataclass(frozen=True)
class SourceFile:
    role: str          # "aff", "dic" o "license"
    upstream: str      # ruta dentro del repositorio de LibreOffice
    local: str         # nombre dentro de dictionaries/<locale>/
    optional: bool = False


@dataclass(frozen=True)
class CatalogEntry:
    code: str
    locale: str
    name: str
    version: str
    license_name: str
    files: tuple[SourceFile, ...]


CATALOG: dict[str, CatalogEntry] = {
    "es": CatalogEntry(
        code="es",
        locale="es_ES",
        name="Español (España)",
        version="2.9",
        license_name="GPL-3.0+ / LGPL-3.0+ / MPL-1.1+",
        files=(
            SourceFile("aff", "es/es_ES.aff", "es_ES.aff"),
            SourceFile("dic", "es/es_ES.dic", "es_ES.dic"),
            SourceFile("license", "es/LICENSE.md", "LICENSE.md"),
        ),
    ),
    "en": CatalogEntry(
        code="en",
        locale="en_US",
        name="English (US)",
        version="2020.12.07",
        license_name="SCOWL (ver LICENSE.txt)",
        files=(
            SourceFile("aff", "en/en_US.aff", "en_US.aff"),
            SourceFile("dic", "en/en_US.dic", "en_US.dic"),
            SourceFile("license", "en/license.txt", "LICENSE.txt"),
        ),
    ),
    "fr": CatalogEntry(
        code="fr",
        locale="fr_FR",
        name="Français (France)",
        version="7.7",
        license_name="MPL-2.0",
        files=(
            SourceFile("aff", "fr_FR/dictionaries/fr.aff", "fr_FR.aff"),
            SourceFile("dic", "fr_FR/dictionaries/fr.dic", "fr_FR.dic"),
            SourceFile(
                "license",
                "fr_FR/dictionaries/README_dict_fr.txt",
                "LICENSE.txt",
            ),
        ),
    ),
    "it": CatalogEntry(
        code="it",
        locale="it_IT",
        name="Italiano (Italia)",
        version="2.4",
        license_name="GPL-3.0+",
        files=(
            SourceFile("aff", "it_IT/it_IT.aff", "it_IT.aff"),
            SourceFile("dic", "it_IT/it_IT.dic", "it_IT.dic"),
            SourceFile(
                "license",
                "it_IT/legacy/it_IT_license.txt",
                "LICENSE.txt",
            ),
        ),
    ),
    "pt": CatalogEntry(
        code="pt",
        locale="pt_BR",
        name="Português (Brasil)",
        version="VERO (master)",
        license_name="LGPL-3.0 / MPL",
        files=(
            SourceFile("aff", "pt_BR/pt_BR.aff", "pt_BR.aff"),
            SourceFile("dic", "pt_BR/pt_BR.dic", "pt_BR.dic"),
            SourceFile("license", "pt_BR/README_pt_BR.txt", "LICENSE.txt"),
        ),
    ),
    "de": CatalogEntry(
        code="de",
        locale="de_DE",
        name="Deutsch (Deutschland)",
        version="frami (master)",
        license_name="LGPL-2.1",
        files=(
            SourceFile("aff", "de/de_DE_frami.aff", "de_DE.aff"),
            SourceFile("dic", "de/de_DE_frami.dic", "de_DE.dic"),
            SourceFile(
                "license",
                "de/COPYING_LGPL_v2.1.txt",
                "LICENSE.txt",
            ),
        ),
    ),
    "ca": CatalogEntry(
        code="ca",
        locale="ca",
        name="Català",
        version="3.0.8",
        license_name="LGPL-2.1+ / GPL-2.0+",
        files=(
            SourceFile("aff", "ca/dictionaries/ca.aff", "ca.aff"),
            SourceFile("dic", "ca/dictionaries/ca.dic", "ca.dic"),
            SourceFile(
                "license",
                "ca/LLICENCIES-ca.txt",
                "LICENSE.txt",
            ),
        ),
    ),
}


# --------------------------------------------------------------------------- #
# Utilidades de archivos
# --------------------------------------------------------------------------- #


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(".%s.%s.tmp" % (path.name, uuid.uuid4().hex))
    try:
        tmp.write_bytes(data)
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            tmp.unlink(missing_ok=True)


def _read_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return default
    except (OSError, ValueError) as exc:
        raise SystemExit("No se pudo leer %s: %s" % (path, exc)) from exc


def _write_json(path: Path, payload) -> None:
    text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    _atomic_write(path, text.encode("utf-8"))


# --------------------------------------------------------------------------- #
# Lock y manifiesto
# --------------------------------------------------------------------------- #


def load_lock() -> dict:
    lock = _read_json(
        LOCK_PATH,
        {"schema": SCHEMA, "upstream": _upstream_info(), "files": {}},
    )
    lock.setdefault("files", {})
    return lock


def save_lock(lock: dict) -> None:
    lock["schema"] = SCHEMA
    lock["upstream"] = _upstream_info()
    lock["files"] = dict(sorted(lock["files"].items()))
    _write_json(LOCK_PATH, lock)


def _upstream_info() -> dict:
    return {
        "repo": UPSTREAM_REPO,
        "ref": UPSTREAM_REF,
        "url": DEFAULT_URL_BASE,
    }


def load_manifest(dest: Path) -> dict:
    manifest = _read_json(
        dest / MANIFEST_NAME,
        {"schema": SCHEMA, "dictionaries": {}},
    )
    manifest.setdefault("dictionaries", {})
    return manifest


def save_manifest(dest: Path, manifest: dict) -> None:
    manifest["schema"] = SCHEMA
    manifest["updated_at"] = _now()
    manifest["dictionaries"] = dict(
        sorted(manifest["dictionaries"].items())
    )
    _write_json(dest / MANIFEST_NAME, manifest)


# --------------------------------------------------------------------------- #
# Descarga
# --------------------------------------------------------------------------- #


def _download(url: str, *, timeout: int = 60, retries: int = 3) -> bytes:
    last: Exception | None = None
    for attempt in range(1, retries + 1):
        request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                chunks: list[bytes] = []
                while True:
                    block = response.read(CHUNK)
                    if not block:
                        break
                    chunks.append(block)
                return b"".join(chunks)
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            last = exc
            if attempt < retries:
                time.sleep(attempt)
    raise SystemExit("No se pudo descargar %s: %s" % (url, last))


def _fetch_verified(
    url: str,
    upstream_path: str,
    lock: dict,
    *,
    refresh: bool,
) -> bytes:
    data = _download(url)
    digest = _sha256(data)
    expected = lock["files"].get(upstream_path)
    if expected and expected != digest:
        if not refresh:
            raise SystemExit(
                "El archivo %s cambió respecto al lock.\n"
                "  esperado: %s\n  obtenido: %s\n"
                "Revisa el cambio upstream o ejecuta --refresh-lock."
                % (upstream_path, expected, digest)
            )
        print("  lock actualizado: %s" % upstream_path)
    elif not expected:
        print("  nuevo hash fijado: %s" % upstream_path)
    lock["files"][upstream_path] = digest
    return data


def _dic_count(path: Path) -> int | None:
    try:
        with path.open("rb") as handle:
            first = handle.readline()
        text = first.decode("utf-8-sig", errors="replace").strip()
        return int(text) if text.isdigit() else None
    except (OSError, ValueError):
        return None


# --------------------------------------------------------------------------- #
# Instalación desde upstream
# --------------------------------------------------------------------------- #


def _entry_url(entry: SourceFile, url_base: str) -> str:
    return "%s/%s" % (url_base.rstrip("/"), entry.upstream)


def install_entry(
    catalog: CatalogEntry,
    dest: Path,
    *,
    force: bool,
    lock: dict,
    refresh: bool,
    url_base: str,
) -> bool:
    target = dest / catalog.locale
    target.mkdir(parents=True, exist_ok=True)
    changed = False
    hashes: dict[str, str] = {}

    for source in catalog.files:
        local = target / source.local
        expected = lock["files"].get(source.upstream)

        if local.is_file() and not force and expected:
            current = _sha256(local.read_bytes())
            if current == expected:
                hashes[source.local] = current
                print("  = %s" % local.relative_to(dest))
                continue

        print("  -> %s" % source.upstream)
        data = _fetch_verified(
            _entry_url(source, url_base),
            source.upstream,
            lock,
            refresh=refresh,
        )
        _atomic_write(local, data)
        hashes[source.local] = _sha256(data)
        changed = True

    manifest = load_manifest(dest)
    previous = manifest["dictionaries"].get(catalog.code, {})
    count = _dic_count(target / ("%s.dic" % catalog.locale))
    manifest["dictionaries"][catalog.code] = {
        "code": catalog.code,
        "locale": catalog.locale,
        "name": catalog.name,
        "version": catalog.version,
        "license": catalog.license_name,
        "license_file": _relative(
            target
            / next(
                f.local
                for f in catalog.files
                if f.role == "license"
            ),
            dest,
        ),
        "aff": _relative(target / ("%s.aff" % catalog.locale), dest),
        "dic": _relative(target / ("%s.dic" % catalog.locale), dest),
        "sha256": dict(sorted(hashes.items())),
        "source": "%s@%s" % (UPSTREAM_REPO, UPSTREAM_REF),
        "installed_at": _now(),
        "words": count,
    }
    if previous.get("sha256") != manifest["dictionaries"][catalog.code]["sha256"]:
        changed = True
    save_manifest(dest, manifest)
    return changed


def _relative(path: Path, base: Path) -> str:
    return path.relative_to(base).as_posix()


# --------------------------------------------------------------------------- #
# Instalación desde ZIP (offline)
# --------------------------------------------------------------------------- #


def install_zip(zip_path: Path, dest: Path, *, force: bool) -> int:
    if not zip_path.is_file():
        raise SystemExit("No existe el ZIP: %s" % zip_path)
    dest.mkdir(parents=True, exist_ok=True)
    manifest = load_manifest(dest)
    installed = 0

    with tempfile.TemporaryDirectory(prefix="dictzip-") as tmp:
        tmp_dir = Path(tmp)
        with zipfile.ZipFile(zip_path) as archive:
            for info in archive.infolist():
                name = Path(info.filename)
                if info.is_dir() or name.is_absolute() or ".." in name.parts:
                    continue
                if name.suffix.lower() not in {".aff", ".dic", ".txt", ".md"}:
                    continue
                target = tmp_dir / Path(*[p for p in name.parts if p != ""])
                target.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(info) as source, target.open("wb") as out:
                    shutil.copyfileobj(source, out)

        pairs: dict[str, Path] = {}
        for aff in sorted(tmp_dir.rglob("*.aff")):
            dic = aff.with_suffix(".dic")
            if dic.is_file():
                pairs[aff.stem] = aff
        if not pairs:
            raise SystemExit("El ZIP no contiene pares .aff/.dic válidos.")

        for stem, aff in pairs.items():
            language = stem.split("_")[0].lower()
            catalog = CATALOG.get(language)
            locale = catalog.locale if catalog else stem
            if catalog is None:
                print(
                    "  ! %s no está en el catálogo; se instala como %s"
                    % (stem, locale)
                )
            target = dest / locale
            target.mkdir(parents=True, exist_ok=True)
            dic = aff.with_suffix(".dic")

            for source, filename in (
                (aff, "%s.aff" % locale),
                (dic, "%s.dic" % locale),
            ):
                final = target / filename
                if final.is_file() and not force:
                    print("  = %s (ya existe)" % final.relative_to(dest))
                    continue
                _atomic_write(final, source.read_bytes())
                print("  + %s" % final.relative_to(dest))

            license_path = ""
            for candidate in sorted(aff.parent.glob("*")):
                if candidate.stem.lower().startswith("licen") or candidate.name.lower().startswith("copying"):
                    final_license = target / ("LICENSE%s" % candidate.suffix)
                    _atomic_write(final_license, candidate.read_bytes())
                    license_path = _relative(final_license, dest)
                    break
            if not license_path:
                license_path = _relative(
                    target / "LICENSE.txt", dest
                )
                _atomic_write(
                    target / "LICENSE.txt",
                    b"Licencia no incluida en el ZIP. Consulta el proyecto "
                    b"upstream del diccionario.\n",
                )

            hashes = {
                "%s.aff" % locale: _sha256((target / ("%s.aff" % locale)).read_bytes()),
                "%s.dic" % locale: _sha256((target / ("%s.dic" % locale)).read_bytes()),
            }
            manifest["dictionaries"][language] = {
                "code": language,
                "locale": locale,
                "name": catalog.name if catalog else stem,
                "version": "local",
                "license": catalog.license_name if catalog else "ver LICENSE",
                "license_file": license_path,
                "aff": _relative(target / ("%s.aff" % locale), dest),
                "dic": _relative(target / ("%s.dic" % locale), dest),
                "sha256": dict(sorted(hashes.items())),
                "source": "zip:%s" % zip_path.name,
                "installed_at": _now(),
                "words": _dic_count(target / ("%s.dic" % locale)),
            }
            installed += 1
            save_manifest(dest, manifest)

    return installed


# --------------------------------------------------------------------------- #
# Verificación y listado
# --------------------------------------------------------------------------- #


def verify_dest(dest: Path) -> tuple[int, list[str]]:
    manifest = load_manifest(dest)
    problems: list[str] = []
    checked = 0
    for code, item in sorted(manifest["dictionaries"].items()):
        checked += 1
        for key in ("aff", "dic"):
            path = dest / item.get(key, "")
            if not path.is_file():
                problems.append("%s: falta %s" % (code, item.get(key)))
                continue
            expected = item.get("sha256", {}).get(path.name)
            if expected and _sha256(path.read_bytes()) != expected:
                problems.append("%s: hash distinto en %s" % (code, path.name))
        license_path = item.get("license_file")
        if license_path and not (dest / license_path).is_file():
            problems.append("%s: falta %s" % (code, license_path))
    return checked, problems


def print_status(dest: Path) -> None:
    manifest = load_manifest(dest)
    installed = manifest["dictionaries"]
    print("Catálogo disponible:")
    print("  %-4s %-8s %-22s %-12s %s" % ("id", "locale", "nombre", "versión", "estado"))
    for code, entry in CATALOG.items():
        item = installed.get(code)
        if item:
            state = "instalado (%s palabras)" % (item.get("words") or "?")
        else:
            state = "no instalado"
        print(
            "  %-4s %-8s %-22s %-12s %s"
            % (code, entry.locale, entry.name, entry.version, state)
        )
    extra = sorted(set(installed) - set(CATALOG))
    if extra:
        print("Instalados fuera del catálogo: %s" % ", ".join(extra))
    print("Carpeta: %s" % dest)


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #


def _parse_langs(value: str) -> list[str]:
    codes = [part.strip().lower() for part in value.split(",") if part.strip()]
    unknown = [code for code in codes if code not in CATALOG]
    if unknown:
        raise SystemExit(
            "Idiomas desconocidos: %s. Disponibles: %s"
            % (", ".join(unknown), ", ".join(sorted(CATALOG)))
        )
    return list(dict.fromkeys(codes))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Instala diccionarios Hunspell de LibreOffice en dictionaries/.",
    )
    parser.add_argument(
        "--lang",
        help="Idiomas separados por coma: %s." % ", ".join(sorted(CATALOG)),
    )
    parser.add_argument(
        "--all",
        action="store_true",
        help="Instala todos los idiomas del catálogo.",
    )
    parser.add_argument(
        "--dest",
        type=Path,
        default=DEFAULT_DEST,
        help="Carpeta de destino (por defecto: dictionaries/).",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Vuelve a descargar y sobrescribe los archivos existentes.",
    )
    parser.add_argument(
        "--zip",
        type=Path,
        metavar="ZIP",
        help="Instala desde un ZIP local con pares .aff/.dic (modo offline).",
    )
    parser.add_argument(
        "--list",
        action="store_true",
        help="Muestra el catálogo y lo instalado.",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Verifica archivos y hashes de lo instalado.",
    )
    parser.add_argument(
        "--refresh-lock",
        action="store_true",
        help="Acepta y fija los hashes actuales del upstream (revisar antes).",
    )
    parser.add_argument(
        "--url-base",
        default=DEFAULT_URL_BASE,
        help="Base de descarga (por defecto jsDelivr de LibreOffice).",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    dest: Path = args.dest

    if args.list:
        print_status(dest)
        return 0

    if args.check:
        checked, problems = verify_dest(dest)
        if problems:
            print("Se encontraron %d problema(s):" % len(problems))
            for problem in problems:
                print("  - %s" % problem)
            return 1
        print("OK: %d diccionario(s) verificado(s) en %s" % (checked, dest))
        return 0

    if args.zip:
        count = install_zip(args.zip, dest, force=args.force)
        print("Instalados %d diccionario(s) desde %s en %s" % (count, args.zip, dest))
        return 0

    if args.all:
        codes = list(CATALOG)
    elif args.lang:
        codes = _parse_langs(args.lang)
    else:
        raise SystemExit("Indica --lang, --all, --zip, --list o --check.")

    dest.mkdir(parents=True, exist_ok=True)
    lock = load_lock()
    errors: list[str] = []
    for code in codes:
        entry = CATALOG[code]
        print("Instalando %s (%s)..." % (entry.name, entry.locale))
        try:
            install_entry(
                entry,
                dest,
                force=args.force,
                lock=lock,
                refresh=args.refresh_lock,
                url_base=args.url_base,
            )
        except SystemExit as exc:
            errors.append("%s: %s" % (code, exc))
            print("  ERROR: %s" % exc)
        else:
            print("  OK")
    save_lock(lock)
    print()
    print_status(dest)
    if errors:
        print()
        for error in errors:
            print("ERROR %s" % error)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
