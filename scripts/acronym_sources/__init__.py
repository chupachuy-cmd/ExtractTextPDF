"""Adaptadores de importación de fuentes externas de siglas.

Cada módulo (``nist_csrc``, ``wikipedia_it``) descarga o lee de caché su
fuente, la verifica contra un lock con hash y la normaliza al modelo común de
:mod:`acronym_sources.common`.
"""

from __future__ import annotations

__all__ = ["common", "nist_csrc", "wikipedia_it"]
