"""Acceso a los diccionarios Hunspell instalados en ``dictionaries/``.

El resto del pipeline no habla con ``spylls`` ni con el manifiesto: pide un
idioma (``es``, ``en-US``, ``fr``…) y recibe la información del diccionario o
un objeto de consulta ya cargado. Así el etiquetador léxico puede preguntar
«¿esta palabra existe en el idioma general?» sin conocer los detalles.

Los diccionarios se instalan aparte con::

    python scripts/install_dictionaries.py --lang es,en,fr

Si ``spylls`` no está instalado, ``available()`` y ``resolve()`` siguen
funcionando (solo leen el manifiesto); ``load()`` devuelve ``None`` y el
etiquetador debe degradar al modo de frases.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import uuid
from collections import OrderedDict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

MANIFEST_NAME = "manifest.json"
CUSTOM_DIR = "custom"
ENV_DIR = "MAKERHTMLCAPS_DICTIONARIES"
DEFAULT_DIR = Path(__file__).resolve().parent / "dictionaries"

_CODE_RE = re.compile(r"^[a-z]{2,3}(?:[-_][a-z0-9]{2,8})*$", re.IGNORECASE)

_load_lock = threading.RLock()
# Los diccionarios spylls ocupan bastante memoria; se conservan solo los
# últimos idiomas usados. Una obra suele necesitar base + 3 candidatos.
MAX_LOADED_DICTIONARIES = 4
_loaded: OrderedDict[tuple[str, int, int], Any] = OrderedDict()
_custom_cache: dict[tuple[str, int, int], frozenset[str]] = {}
_manifest_cache: dict[tuple[str, int, int], dict] = {}


class DictionaryError(RuntimeError):
    """Error al cargar o verificar un diccionario instalado."""


@dataclass(frozen=True)
class DictionaryInfo:
    code: str
    locale: str
    name: str
    version: str
    license: str
    license_file: Path | None
    aff: Path
    dic: Path
    sha256: dict[str, str] = field(default_factory=dict)
    source: str = ""
    installed_at: str = ""
    words: int | None = None

    @property
    def installed(self) -> bool:
        return self.aff.is_file() and self.dic.is_file()

    def verify(self) -> list[str]:
        """Devuelve una lista de problemas; vacía si todo está bien."""
        problems: list[str] = []
        for path in (self.aff, self.dic):
            if not path.is_file():
                problems.append("falta %s" % path)
                continue
            expected = self.sha256.get(path.name)
            if expected:
                try:
                    digest = hashlib.sha256(path.read_bytes()).hexdigest()
                except OSError as exc:
                    problems.append("no se pudo leer %s: %s" % (path, exc))
                    continue
                if digest != expected:
                    problems.append("hash distinto en %s" % path.name)
        if self.license_file is not None and not self.license_file.is_file():
            problems.append("falta %s" % self.license_file)
        return problems


# --------------------------------------------------------------------------- #
# Rutas y manifiesto
# --------------------------------------------------------------------------- #


def dictionary_dir(dest: Path | str | None = None) -> Path:
    if dest is not None:
        return Path(dest)
    env = os.environ.get(ENV_DIR)
    if env:
        return Path(env)
    return DEFAULT_DIR


def _manifest_path(dest: Path) -> Path:
    return dest / MANIFEST_NAME


def _read_manifest(dest: Path) -> dict:
    path = _manifest_path(dest)
    try:
        stat = path.stat()
    except OSError:
        return {}
    key = (str(path), stat.st_mtime_ns, stat.st_size)
    cached = _manifest_cache.get(key)
    if cached is not None:
        return cached
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(payload, dict):
        return {}
    _manifest_cache.clear()
    _manifest_cache[key] = payload
    return payload


def _safe_join(base: Path, relative: str) -> Path:
    path = (base / relative).resolve()
    try:
        path.relative_to(base.resolve())
    except ValueError as exc:
        raise DictionaryError(
            "Ruta de diccionario fuera de la carpeta: %s" % relative
        ) from exc
    return path


def _info_from_item(dest: Path, code: str, item: dict) -> DictionaryInfo | None:
    try:
        aff = _safe_join(dest, str(item["aff"]))
        dic = _safe_join(dest, str(item["dic"]))
    except (KeyError, DictionaryError):
        return None
    license_path = item.get("license_file")
    return DictionaryInfo(
        code=str(item.get("code") or code),
        locale=str(item.get("locale") or code),
        name=str(item.get("name") or code),
        version=str(item.get("version") or ""),
        license=str(item.get("license") or ""),
        license_file=(
            _safe_join(dest, str(license_path)) if license_path else None
        ),
        aff=aff,
        dic=dic,
        sha256={
            str(name): str(digest)
            for name, digest in (item.get("sha256") or {}).items()
        },
        source=str(item.get("source") or ""),
        installed_at=str(item.get("installed_at") or ""),
        words=item.get("words") if isinstance(item.get("words"), int) else None,
    )


def _scan_directory(dest: Path) -> dict[str, DictionaryInfo]:
    """Fallback para diccionarios copiados a mano, sin manifiesto."""
    found: dict[str, DictionaryInfo] = {}
    if not dest.is_dir():
        return found
    for aff in sorted(dest.glob("*/*.aff")):
        dic = aff.with_suffix(".dic")
        if not dic.is_file():
            continue
        locale = aff.stem
        code = locale.split("_")[0].split("-")[0].lower()
        license_file = next(
            (
                candidate
                for candidate in (
                    aff.with_name("LICENSE.txt"),
                    aff.with_name("LICENSE.md"),
                )
                if candidate.is_file()
            ),
            None,
        )
        found[code] = DictionaryInfo(
            code=code,
            locale=locale,
            name=locale,
            version="local",
            license="ver LICENSE",
            license_file=license_file,
            aff=aff,
            dic=dic,
            words=_dic_count(dic),
        )
    return found


def available(dest: Path | str | None = None) -> dict[str, DictionaryInfo]:
    """Diccionarios instalados, indexados por código de idioma base."""
    base = dictionary_dir(dest)
    manifest = _read_manifest(base)
    items = manifest.get("dictionaries")
    if not isinstance(items, dict) or not items:
        return _scan_directory(base)
    result: dict[str, DictionaryInfo] = {}
    for code, item in items.items():
        if not isinstance(item, dict):
            continue
        info = _info_from_item(base, str(code), item)
        if info is not None and info.installed:
            result[info.code] = info
    return result


def manifest(dest: Path | str | None = None) -> dict:
    return _read_manifest(dictionary_dir(dest))


# --------------------------------------------------------------------------- #
# Resolución de códigos BCP 47
# --------------------------------------------------------------------------- #


def _normalize_code(code: str) -> str:
    value = (code or "").strip().replace("_", "-").lower()
    return re.sub(r"-+", "-", value)


def _base_code(code: str) -> str:
    return _normalize_code(code).split("-")[0]


def resolve(
    code: str,
    dest: Path | str | None = None,
) -> DictionaryInfo | None:
    """Resuelve ``es``, ``es-MX``, ``en-GB``… al diccionario más cercano.

    Orden: coincidencia exacta de locale, coincidencia de idioma base y, por
    último, un diccionario cuyo idioma base coincida. ``None`` si no hay nada.
    """
    normalized = _normalize_code(code)
    if not normalized or not _CODE_RE.match(normalized):
        return None
    installed = available(dest)
    if not installed:
        return None

    # 1. Coincidencia exacta: "es-ES" == "es_ES", "ca" == "ca".
    for info in installed.values():
        if _normalize_code(info.locale) == normalized:
            return info
    for info in installed.values():
        if _normalize_code(info.code) == normalized:
            return info

    # 2. Mismo idioma base: "es-MX" -> es_ES, "en-GB" -> en_US.
    base = _base_code(normalized)
    for info in installed.values():
        if _normalize_code(info.code) == base:
            return info
    for info in installed.values():
        if _base_code(info.locale) == base:
            return info
    return None


def is_installed(code: str, dest: Path | str | None = None) -> bool:
    return resolve(code, dest) is not None


def status(dest: Path | str | None = None) -> list[dict[str, Any]]:
    """Resumen plano para el panel (una fila por diccionario instalado)."""
    rows: list[dict[str, Any]] = []
    for code, info in sorted(available(dest).items()):
        rows.append(
            {
                "code": code,
                "locale": info.locale,
                "name": info.name,
                "version": info.version,
                "license": info.license,
                "words": info.words,
                "installed": info.installed,
                "path": str(info.aff.parent),
            }
        )
    return rows


# --------------------------------------------------------------------------- #
# Carga con spylls
# --------------------------------------------------------------------------- #

try:  # pragma: no cover - depende del entorno
    from spylls.hunspell import Dictionary as _SpyllsDictionary

    SPYLLS_AVAILABLE = True
except Exception:  # noqa: BLE001
    _SpyllsDictionary = None  # type: ignore[assignment]
    SPYLLS_AVAILABLE = False


def spylls_available() -> bool:
    return SPYLLS_AVAILABLE


def _cache_key(info: DictionaryInfo) -> tuple[str, int, int]:
    try:
        aff_mtime = info.aff.stat().st_mtime_ns
        dic_mtime = info.dic.stat().st_mtime_ns
    except OSError:
        aff_mtime = dic_mtime = 0
    return (str(info.aff), aff_mtime, dic_mtime)


def _load_info(info: DictionaryInfo | None) -> Any | None:
    if not SPYLLS_AVAILABLE or info is None:
        return None
    key = _cache_key(info)
    with _load_lock:
        cached = _loaded.get(key)
        if cached is not None:
            _loaded.move_to_end(key)
            return cached
        try:
            dictionary = _SpyllsDictionary.from_files(str(info.aff.with_suffix("")))
        except Exception as exc:  # noqa: BLE001
            raise DictionaryError(
                "No se pudo cargar el diccionario %s: %s" % (info.locale, exc)
            ) from exc
        _loaded[key] = dictionary
        _loaded.move_to_end(key)
        while len(_loaded) > MAX_LOADED_DICTIONARIES:
            _loaded.popitem(last=False)
        return dictionary


def load(
    code: str,
    dest: Path | str | None = None,
) -> Any | None:
    """Carga (y cachea) el diccionario de ``code``; ``None`` si no existe."""
    return _load_info(resolve(code, dest))


def clear_cache() -> None:
    """Olvida diccionarios y palabras personalizadas ya cargados."""
    with _load_lock:
        _loaded.clear()
        _custom_cache.clear()
        _manifest_cache.clear()


def _dic_count(path: Path) -> int | None:
    try:
        with path.open("rb") as handle:
            first = handle.readline()
        text = first.decode("utf-8-sig", errors="replace").strip()
        return int(text) if text.isdigit() else None
    except (OSError, ValueError):
        return None


# --------------------------------------------------------------------------- #
# Palabras personalizadas
# --------------------------------------------------------------------------- #


def custom_path(code: str, dest: Path | str | None = None) -> Path:
    return dictionary_dir(dest) / CUSTOM_DIR / ("%s.txt" % _base_code(code))


def ignore_path(code: str, dest: Path | str | None = None) -> Path:
    return dictionary_dir(dest) / CUSTOM_DIR / (
        "ignore-%s.txt" % _base_code(code)
    )


def _read_word_file(path: Path) -> frozenset[str]:
    try:
        stat = path.stat()
    except OSError:
        return frozenset()
    key = (str(path), stat.st_mtime_ns, stat.st_size)
    cached = _custom_cache.get(key)
    if cached is not None:
        return cached
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return frozenset()
    words = frozenset(
        line.strip().lower()
        for line in lines
        if line.strip() and not line.lstrip().startswith("#")
    )
    _custom_cache[key] = words
    return words


def custom_words(
    code: str,
    dest: Path | str | None = None,
) -> frozenset[str]:
    return _read_word_file(custom_path(code, dest))


def ignore_words(
    code: str,
    dest: Path | str | None = None,
) -> frozenset[str]:
    """Palabras que el usuario no quiere etiquetar en esta obra."""
    return _read_word_file(ignore_path(code, dest))


def _append_word(path: Path, word: str, existing: frozenset[str]) -> bool:
    value = re.sub(r"\s+", " ", (word or "").strip())
    if not value or value.lower() in existing:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    current = ""
    if path.is_file():
        current = path.read_text(encoding="utf-8", errors="replace")
        if current and not current.endswith("\n"):
            current += "\n"
    tmp = path.with_name(".%s.%s.tmp" % (path.name, uuid.uuid4().hex))
    try:
        tmp.write_text(current + value + "\n", encoding="utf-8")
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            tmp.unlink(missing_ok=True)
    _custom_cache.clear()
    return True


def add_custom_word(
    code: str,
    word: str,
    dest: Path | str | None = None,
) -> bool:
    """Añade ``word`` al diccionario personalizado. True si era nueva."""
    return _append_word(
        custom_path(code, dest), word, custom_words(code, dest)
    )


def add_ignore_word(
    code: str,
    word: str,
    dest: Path | str | None = None,
) -> bool:
    """Añade ``word`` a la lista de palabras que no se etiquetan."""
    return _append_word(
        ignore_path(code, dest), word, ignore_words(code, dest)
    )


# --------------------------------------------------------------------------- #
# Consulta de palabras
# --------------------------------------------------------------------------- #


def _variants(word: str) -> tuple[str, ...]:
    value = (word or "").strip()
    if not value:
        return ()
    return tuple(dict.fromkeys((value, value.lower(), value.capitalize())))


def _known_in(dictionary: Any | None, custom: frozenset[str], word: str) -> bool:
    variants = _variants(word)
    if not variants:
        return False
    if dictionary is not None:
        for variant in variants:
            try:
                if dictionary.lookup(variant):
                    return True
            except Exception:  # noqa: BLE001
                continue
    return any(variant.lower() in custom for variant in variants)


def _known_exact(
    dictionary: Any | None,
    custom: frozenset[str],
    word: str,
) -> bool:
    """Consulta sin variantes de mayúsculas (para detectar nombres propios)."""
    if not word:
        return False
    if dictionary is not None:
        try:
            if dictionary.lookup(word):
                return True
        except Exception:  # noqa: BLE001
            pass
    return word.lower() in custom


def known_word(
    code: str,
    word: str,
    dest: Path | str | None = None,
) -> bool:
    """True si ``word`` está en el diccionario (o en el personalizado).

    Se prueban la forma original, minúsculas y mayúscula inicial para que las
    palabras al comienzo de frase no se traten como extranjeras.
    """
    value = (word or "").strip()
    if not value:
        return False
    info = resolve(code, dest)
    dictionary = _load_info(info)
    custom = custom_words(info.code if info else code, dest)
    return _known_in(dictionary, custom, value)


def classify_word(
    word: str,
    base_lang: str,
    candidates: Iterable[str],
    dest: Path | str | None = None,
) -> str | None:
    """Idioma de una palabra extranjera, o ``None`` si no es concluyente.

    * si está en el diccionario base, no es extranjera;
    * si está en exactamente un candidato, ese es su idioma;
    * si está en varios o en ninguno, no se etiqueta.
    """
    value = (word or "").strip()
    if len(value) < 1:
        return None
    if known_word(base_lang, value, dest):
        return None
    hits: list[str] = []
    seen: set[str] = set()
    base = _base_code(base_lang)
    for candidate in candidates:
        info = resolve(candidate, dest)
        if info is None or info.code == base or info.code in seen:
            continue
        seen.add(info.code)
        if known_word(info.code, value, dest):
            hits.append(info.code)
    if len(hits) == 1:
        return hits[0]
    return None


class Lexicon:
    """Diccionarios ya cargados para clasificar muchas palabras de una obra.

    ``classify_word`` resuelve y carga diccionarios en cada llamada; para una
    pasada léxica completa conviene crear un ``Lexicon`` una vez y reutilizarlo.
    """

    def __init__(
        self,
        base_lang: str,
        candidates: Iterable[str] = (),
        dest: Path | str | None = None,
    ) -> None:
        self.base_info = resolve(base_lang, dest)
        self.base_lang = (
            self.base_info.code
            if self.base_info is not None
            else _base_code(base_lang)
        )
        self.base_dictionary = _load_info(self.base_info)
        self.base_custom = custom_words(self.base_lang, dest)
        self.candidates: dict[str, tuple[Any, frozenset[str]]] = {}
        seen: set[str] = {self.base_lang}
        for candidate in candidates:
            info = resolve(candidate, dest)
            if info is None or info.code in seen:
                continue
            dictionary = _load_info(info)
            if dictionary is None:
                continue
            seen.add(info.code)
            self.candidates[info.code] = (
                dictionary,
                custom_words(info.code, dest),
            )
        self.ignore = ignore_words(self.base_lang, dest)
        self._cache: dict[str, frozenset[str]] = {}
        self._proper_cache: dict[str, bool] = {}

    @property
    def available(self) -> bool:
        return self.base_dictionary is not None and bool(self.candidates)

    @property
    def languages(self) -> tuple[str, ...]:
        return tuple(sorted(self.candidates))

    def is_base(self, word: str) -> bool:
        return _known_in(self.base_dictionary, self.base_custom, word)

    def hits(self, word: str) -> frozenset[str]:
        """Idiomas candidatos que contienen ``word`` (excluye el base)."""
        value = (word or "").strip()
        if not value:
            return frozenset()
        cached = self._cache.get(value)
        if cached is not None:
            return cached
        if self.is_base(value):
            result: frozenset[str] = frozenset()
        else:
            result = frozenset(
                code
                for code, (dictionary, custom) in self.candidates.items()
                if _known_in(dictionary, custom, value)
            )
        self._cache[value] = result
        return result

    def classify(self, word: str) -> str | None:
        found = self.hits(word)
        return next(iter(found)) if len(found) == 1 else None

    def is_proper_noun(self, word: str) -> bool:
        """True si la forma capitalizada parece un nombre propio.

        Se considera nombre propio cuando la forma con mayúscula está en algún
        diccionario pero la forma en minúsculas no. Así se descartan «Delius»
        o «Frédéric» sin perder «Paper» al inicio de una frase, porque «paper»
        sí es una palabra común.
        """
        value = (word or "").strip()
        if not value or not value[0].isupper():
            return False
        cached = self._proper_cache.get(value)
        if cached is not None:
            return cached
        lower = value.lower()

        def any_exact(candidate: str) -> bool:
            if _known_exact(self.base_dictionary, self.base_custom, candidate):
                return True
            return any(
                _known_exact(dictionary, custom, candidate)
                for dictionary, custom in self.candidates.values()
            )

        # Si la minúscula es palabra común, la mayúscula es solo inicio de
        # frase o un uso normal; si solo existe la forma capitalizada, es un
        # nombre propio y no debe etiquetarse como parte idiomática.
        result = (not any_exact(lower)) and any_exact(value)
        self._proper_cache[value] = result
        return result

    def is_ignored(self, word: str) -> bool:
        return (word or "").strip().lower() in self.ignore


def verify(code: str | None = None, dest: Path | str | None = None) -> list[str]:
    """Comprueba archivos y hashes. Sin ``code``, verifica todo."""
    installed = available(dest)
    if code:
        info = resolve(code, dest)
        if info is None:
            return ["no hay diccionario instalado para %s" % code]
        return ["%s: %s" % (info.code, problem) for problem in info.verify()]
    problems: list[str] = []
    for info in installed.values():
        problems.extend(
            "%s: %s" % (info.code, problem) for problem in info.verify()
        )
    return problems


def describe(dest: Path | str | None = None) -> str:
    """Texto breve para diagnóstico o para un expander del panel."""
    base = dictionary_dir(dest)
    installed = available(base)
    if not installed:
        return "Sin diccionarios instalados en %s" % base
    lines = ["Diccionarios en %s:" % base]
    for info in sorted(installed.values(), key=lambda item: item.code):
        words = "?" if info.words is None else str(info.words)
        lines.append(
            "  %s (%s) v%s · %s palabras · %s"
            % (info.code, info.locale, info.version, words, info.license)
        )
    return "\n".join(lines)
