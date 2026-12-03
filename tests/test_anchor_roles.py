"""Pruebas de migración de roles ARIA en anclas de notas."""

from __future__ import annotations

import unittest

from anchor_roles import migrate_html_text


LEGACY = """<!DOCTYPE html>
<html lang="es"><head><meta charset="utf-8"><title>Prueba</title></head>
<body><article><h1>Capítulo</h1>
<p class="versalitas">Beatriz Quintero Hernández<a class="header-notes" id="nota-1-back" href="#nota-1" epub:type="noteref"><sup>*</sup></a></p>
<p>Texto con nota<a class="header-notes" id="nota-2-back" href="#nota-2" epub:type="noteref"><sup>1</sup></a>.</p>
<p>Un enlace <a href="https://ejemplo.org">normal</a>.</p>
<aside class="notas">
<p id="nota-1" epub:type="footnote"><sup><a href="#nota-1-back" epub:type="backlink">*</a></sup> Doctora.</p>
<p id="nota-2" epub:type="footnote"><sup><a href="#nota-2-back" epub:type="backlink">1</a></sup> Nota.</p>
</aside>
</article></body></html>
"""


class TestAnchorRoleMigration(unittest.TestCase):
    def test_forward_and_backlink_roles_and_labels(self):
        migrated, changed = migrate_html_text(LEGACY)
        self.assertEqual(changed, 4)
        self.assertIn(
            'role="doc-noteref" aria-label="Ir a la nota del autor: Beatriz Quintero Hernández"',
            migrated,
        )
        self.assertIn(
            'role="doc-noteref" aria-label="Ir a la nota 1"',
            migrated,
        )
        self.assertIn(
            'role="doc-backlink" aria-label="Volver a la referencia de la nota del autor: Beatriz Quintero Hernández"',
            migrated,
        )
        self.assertIn(
            'role="doc-backlink" aria-label="Volver a la referencia de la nota 1"',
            migrated,
        )

    def test_ordinary_link_has_no_role(self):
        migrated, _changed = migrate_html_text(LEGACY)
        self.assertIn('<a href="https://ejemplo.org">normal</a>', migrated)
        self.assertNotIn(
            '<a href="https://ejemplo.org" role=',
            migrated,
        )

    def test_epub_type_is_converted_to_data_attribute(self):
        migrated, _changed = migrate_html_text(LEGACY)
        self.assertNotIn("epub:type", migrated)
        self.assertIn('data-epub-type="noteref"', migrated)
        self.assertIn('data-epub-type="backlink"', migrated)

    def test_migration_is_idempotent(self):
        once, _changed = migrate_html_text(LEGACY)
        _twice, changed = migrate_html_text(once)
        self.assertEqual(changed, 0)


if __name__ == "__main__":
    unittest.main()
