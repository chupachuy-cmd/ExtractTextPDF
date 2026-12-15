"""Perfiles editoriales para la página de legales.

Cada editorial puede tener una página habitual de legales (por ejemplo,
Ediciones Comunicación Científica usa la página 6). Los perfiles se pueden
ampliar editando ``legal_profiles.json`` en la raíz del proyecto sin tocar
código. Los valores del JSON sobrescriben/añaden perfiles integrados.
"""

from __future__ import annotations

import json
import re
import unicodedata
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent
PROFILES_PATH = PROJECT_ROOT / "legal_profiles.json"

DEFAULT_PROFILES: dict[str, dict] = {
    "comunicacion_cientifica": {
        "label": "Ediciones Comunicación Científica",
        "default_legal_page": 6,
        "match": [
            "ediciones comunicacion cientifica",
            "comunicacion cientifica",
        ],
    },
    "auto": {
        "label": "Otra editorial · detectar automáticamente",
        "default_legal_page": None,
        "match": [],
    },
    "custom": {
        "label": "Personalizada · usar página indicada",
        "default_legal_page": None,
        "match": [],
    },
}


def _fold(text: str) -> str:
    value = unicodedata.normalize("NFKD", text or "")
    value = "".join(ch for ch in value if not unicodedata.combining(ch))
    return re.sub(r"\s+", " ", value).strip().lower()


def _clean_profile(key: str, value: dict) -> dict | None:
    if not isinstance(value, dict):
        return None
    label = str(value.get("label") or key).strip()
    page = value.get("default_legal_page")
    if page is not None:
        try:
            page = int(page)
            if page < 1:
                page = None
        except (TypeError, ValueError):
            page = None
    matches = value.get("match") or []
    if isinstance(matches, str):
        matches = [matches]
    return {
        "key": key,
        "label": label,
        "default_legal_page": page,
        "match": [str(item) for item in matches if str(item).strip()],
    }


def load_profiles(path: Path | str | None = None) -> dict[str, dict]:
    """Carga los perfiles integrados y los de ``legal_profiles.json``."""
    profiles: dict[str, dict] = {}
    for key, value in DEFAULT_PROFILES.items():
        clean = _clean_profile(key, value)
        if clean:
            profiles[key] = clean

    file_path = Path(path) if path is not None else PROFILES_PATH
    if file_path.is_file():
        try:
            payload = json.loads(file_path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            payload = {}
        raw = payload.get("profiles", payload) if isinstance(payload, dict) else {}
        if isinstance(raw, dict):
            for key, value in raw.items():
                clean = _clean_profile(str(key), value)
                if clean:
                    profiles[clean["key"]] = clean
    return profiles


def get_profile(key: str | None, path: Path | str | None = None) -> dict | None:
    if not key:
        return None
    return load_profiles(path).get(str(key))


def default_legal_page(key: str | None, path: Path | str | None = None) -> int | None:
    profile = get_profile(key, path)
    if not profile:
        return None
    return profile.get("default_legal_page")


def profile_keys(path: Path | str | None = None) -> list[str]:
    return list(load_profiles(path).keys())


def profile_label(key: str, path: Path | str | None = None) -> str:
    profile = get_profile(key, path)
    if not profile:
        return str(key)
    label = profile["label"]
    page = profile.get("default_legal_page")
    if page:
        return "%s · pág. %d" % (label, page)
    return label


def match_publisher(publisher: str | None, path: Path | str | None = None) -> str:
    """Devuelve la clave del perfil que coincide con el nombre de editorial."""
    folded = _fold(publisher or "")
    if not folded:
        return "auto"
    for key, profile in load_profiles(path).items():
        if key in ("auto", "custom"):
            continue
        for term in profile.get("match") or []:
            term_folded = _fold(term)
            if term_folded and term_folded in folded:
                return key
    return "auto"
