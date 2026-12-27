"""Límites configurables para las herramientas externas de validación."""

from __future__ import annotations

import os

DEFAULT_EPUBCHECK_TIMEOUT = 180
DEFAULT_ACE_TIMEOUT = 600


def resolve_timeout(
    explicit: int | str | None,
    env_name: str,
    default: int,
) -> int:
    """Devuelve un timeout positivo: explícito > variable de entorno > defecto."""
    for candidate in (explicit, os.environ.get(env_name)):
        if candidate is None:
            continue
        text = str(candidate).strip()
        if not text:
            continue
        try:
            value = int(text)
        except (TypeError, ValueError):
            continue
        if value > 0:
            return value
    return default
