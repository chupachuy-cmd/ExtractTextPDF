"""Prueba de humo del panel Streamlit sin navegador."""

from __future__ import annotations

import io
import tempfile
import unittest
import zipfile
from pathlib import Path

try:
    from streamlit.testing.v1 import AppTest
except Exception:  # pragma: no cover
    AppTest = None

ROOT = Path(__file__).resolve().parents[1]


def _write_book(folder: Path) -> None:
    (folder / "cap.html").write_text(
        '<!DOCTYPE html><html lang="es"><head><meta charset="utf-8">'
        "<title>Prueba</title></head><body><main><article><h1>Capítulo</h1>"
        "<p>Texto de prueba.</p></article></main></body></html>",
        encoding="utf-8",
    )


@unittest.skipUnless(AppTest is not None, "Streamlit AppTest no disponible")
class TestAppSmoke(unittest.TestCase):
    def test_html_to_epub_panel_analyzes_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "libro"
            folder.mkdir()
            _write_book(folder)
            app = AppTest.from_file(str(ROOT / "app.py"), default_timeout=120)
            app.run()
            app.selectbox[0].set_value("html_to_epub").run()
            app.text_input[0].set_value(str(folder)).run()
            next(
                button
                for button in app.button
                if button.label == "Analizar carpeta"
            ).click().run()
            self.assertEqual(list(app.exception), [])
            self.assertIn("epub_book", app.session_state)
            self.assertIn("epub_detected_language", app.session_state)
            self.assertTrue(app.session_state["epub_detected_language"])

    def test_pdf_to_epub_direct_panel_renders(self):
        app = AppTest.from_file(str(ROOT / "app.py"), default_timeout=120)
        app.run()
        self.assertEqual(app.selectbox[0].value, "pdf_to_epub")
        app.selectbox[0].set_value("pdf_to_epub").run()
        self.assertEqual(list(app.exception), [])
        self.assertTrue(any("PDF a EPUB accesible" in title.value for title in app.title))
        self.assertIn("pdf_language", app.session_state)
        self.assertIn("direct_tag_acronyms", app.session_state)

    def test_audit_epub_panel_audits_file(self):
        from epub_builder import analyze_folder, build_book

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "source"
            source.mkdir()
            (source / "index.html").write_text(
                '<!DOCTYPE html><html lang="es"><head><meta charset="utf-8">'
                "<title>Capítulo</title></head><body><main><article>"
                "<h1>Capítulo</h1><p>Texto de prueba.</p></article></main></body></html>",
                encoding="utf-8",
            )
            (source / "toc.html").write_text(
                '<!DOCTYPE html><html lang="es"><head><title>Índice</title></head>'
                '<body><main><h1>Índice</h1><nav aria-label="Índice"><ol>'
                '<li><a href="index.html">Capítulo</a></li></ol></nav></main></body></html>',
                encoding="utf-8",
            )
            book = analyze_folder(source)
            _folder, epub_path, _issues = build_book(
                book,
                root / "out_epub",
                root / "out.epub",
                overwrite=True,
            )
            app = AppTest.from_file(str(ROOT / "app.py"), default_timeout=120)
            app.run()
            app.selectbox[0].set_value("audit_epub").run()
            self.assertEqual(list(app.exception), [])
            app.text_input[0].set_value(str(epub_path)).run()
            self.assertTrue(
                any("Ace by DAISY" in checkbox.label for checkbox in app.checkbox)
            )
            for checkbox in app.checkbox:
                if (
                    "EPUBCheck" in checkbox.label
                    or "Ace by DAISY" in checkbox.label
                ) and checkbox.value:
                    checkbox.uncheck().run()
            next(
                button
                for button in app.button
                if button.label == "Auditar EPUB"
            ).click().run()
            self.assertEqual(list(app.exception), [])
            self.assertIn("epub_audit_report", app.session_state)
            report = app.session_state["epub_audit_report"]
            self.assertEqual(report["schema"], "epub_audit/1")
            self.assertEqual(report["input"]["name"], "out.epub")
            self.assertTrue(any("Auditar EPUB existente" in t.value for t in app.title))

    def test_audit_epub_panel_fixes_metadata(self):
        from epub_builder import analyze_folder, build_book

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "source"
            source.mkdir()
            (source / "index.html").write_text(
                '<!DOCTYPE html><html lang="es"><head><meta charset="utf-8">'
                "<title>Capítulo</title></head><body><main><article>"
                "<h1>Capítulo</h1><p>Texto de prueba.</p></article></main></body></html>",
                encoding="utf-8",
            )
            (source / "toc.html").write_text(
                '<!DOCTYPE html><html lang="es"><head><title>Índice</title></head>'
                '<body><main><h1>Índice</h1><nav aria-label="Índice"><ol>'
                '<li><a href="index.html">Capítulo</a></li></ol></nav></main></body></html>',
                encoding="utf-8",
            )
            book = analyze_folder(source)
            _folder, epub_path, _issues = build_book(
                book,
                root / "out_epub",
                root / "out.epub",
                overwrite=True,
            )
            app = AppTest.from_file(str(ROOT / "app.py"), default_timeout=120)
            app.run()
            app.selectbox[0].set_value("audit_epub").run()
            app.text_input[0].set_value(str(epub_path)).run()
            for checkbox in app.checkbox:
                if (
                    "EPUBCheck" in checkbox.label
                    or "Ace by DAISY" in checkbox.label
                ) and checkbox.value:
                    checkbox.uncheck().run()
            next(
                button
                for button in app.button
                if button.label == "Auditar EPUB"
            ).click().run()
            self.assertEqual(list(app.exception), [])

            # La sección de corrección propone confirmar dcterms:conformsTo.
            confirm = next(
                checkbox
                for checkbox in app.checkbox
                if checkbox.label.startswith("Confirmar este valor")
            )
            # Dentro de st.form la casilla se envía junto al botón de envío.
            confirm.check()
            next(
                button
                for button in app.button
                if button.label == "Generar EPUB corregido"
            ).click().run()
            self.assertEqual(list(app.exception), [])
            self.assertIn("epub_fix_result", app.session_state)
            result = app.session_state["epub_fix_result"]
            self.assertTrue(result["changed"])
            self.assertEqual(result["report"]["schema"], "epub_fix/1")
            self.assertEqual(result["epub_name"], "out.corregido.epub")
            self.assertTrue(result["epub_bytes"].startswith(b"PK"))
            fields = {change["field"] for change in result["report"]["changes"]}
            self.assertIn("dcterms:conformsTo", fields)
            self.assertEqual(result["report"]["verification"]["new_error_findings"], [])

            # Activar edición de metadatos existentes y cambiar el título.
            edit_toggle = next(
                checkbox
                for checkbox in app.checkbox
                if checkbox.label == "Permitir editar metadatos que ya existen"
            )
            edit_toggle.check().run()
            self.assertEqual(list(app.exception), [])
            title_input = next(
                field
                for field in app.text_input
                if field.label == "Título (dc:title)"
            )
            title_input.set_value("Título editado")
            confirm = next(
                checkbox
                for checkbox in app.checkbox
                if checkbox.label.startswith("Confirmar este valor")
            )
            confirm.check()
            next(
                button
                for button in app.button
                if button.label == "Generar EPUB corregido"
            ).click().run()
            self.assertEqual(list(app.exception), [])
            edited_result = app.session_state["epub_fix_result"]
            edited_fields = {
                change["field"]: change for change in edited_result["report"]["changes"]
            }
            self.assertEqual(edited_fields["dc:title"]["after"], "Título editado")
            self.assertEqual(edited_fields["dc:title"]["action"], "replace")

    def test_batch_epub_panel_audits_paths(self):
        import zipfile as _zipfile

        container = """<?xml version="1.0" encoding="UTF-8"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
  <rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles>
</container>"""
        opf = """<?xml version="1.0" encoding="UTF-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="uid">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
    <dc:identifier id="uid">urn:uuid:66666666-6666-6666-6666-666666666666</dc:identifier>
    <dc:title>Libro lote</dc:title>
    <dc:language>es</dc:language>
    <meta property="dcterms:modified">2026-01-01T00:00:00Z</meta>
  </metadata>
  <manifest><item id="chap" href="chap.xhtml" media-type="application/xhtml+xml"/></manifest>
  <spine><itemref idref="chap"/></spine>
</package>"""
        chapter = """<?xml version="1.0" encoding="UTF-8"?>
<html xmlns="http://www.w3.org/1999/xhtml" lang="es" xml:lang="es">
<head><title>Capítulo</title></head><body><main><h1>Capítulo</h1>
<p>Texto de prueba.</p></main></body></html>"""
        zip_buffer = io.BytesIO()
        with _zipfile.ZipFile(zip_buffer, "w", _zipfile.ZIP_DEFLATED) as zf:
            info = _zipfile.ZipInfo("mimetype")
            info.compress_type = _zipfile.ZIP_STORED
            zf.writestr(info, "application/epub+zip")
            zf.writestr("META-INF/container.xml", container)
            zf.writestr("OEBPS/content.opf", opf)
            zf.writestr("OEBPS/chap.xhtml", chapter)
        with tempfile.TemporaryDirectory() as tmp:
            first = Path(tmp) / "uno.epub"
            second = Path(tmp) / "dos.epub"
            first.write_bytes(zip_buffer.getvalue())
            second.write_bytes(zip_buffer.getvalue())
            app = AppTest.from_file(str(ROOT / "app.py"), default_timeout=120)
            app.run()
            app.selectbox[0].set_value("batch_epub").run()
            self.assertEqual(list(app.exception), [])
            self.assertTrue(any("Lote de EPUB" in title.value for title in app.title))
            for checkbox in app.checkbox:
                if (
                    "EPUBCheck" in checkbox.label
                    or "Ace by DAISY" in checkbox.label
                ) and checkbox.value:
                    checkbox.uncheck().run()
            next(
                area for area in app.text_area if "rutas locales" in area.label
            ).set_value("%s\n%s" % (first, second)).run()
            next(
                button
                for button in app.button
                if button.label == "Procesar lote"
            ).click().run()
            self.assertEqual(list(app.exception), [])
            self.assertIn("epub_batch_result", app.session_state)
            result = app.session_state["epub_batch_result"]
            self.assertEqual(result["schema"], "epub_batch/1")
            self.assertEqual(result["total"], 2)
            self.assertEqual(result["ok"], 2)

    def test_audit_epub2_panel_converts_to_epub3(self):
        container = """<?xml version="1.0" encoding="UTF-8"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
  <rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles>
</container>"""
        opf = """<?xml version="1.0" encoding="UTF-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="2.0" unique-identifier="uid">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
    <dc:identifier id="uid">urn:uuid:55555555-5555-5555-5555-555555555555</dc:identifier>
    <dc:title>Libro EPUB 2</dc:title>
    <dc:language>es</dc:language>
  </metadata>
  <manifest>
    <item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>
    <item id="chap" href="chap.xhtml" media-type="application/xhtml+xml"/>
  </manifest>
  <spine toc="ncx"><itemref idref="chap"/></spine>
</package>"""
        ncx = """<?xml version="1.0" encoding="UTF-8"?>
<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1">
  <head><meta name="dtb:uid" content="urn:uuid:55555555-5555-5555-5555-555555555555"/></head>
  <docTitle><text>Libro EPUB 2</text></docTitle>
  <navMap><navPoint id="n1" playOrder="1"><navLabel><text>Capítulo</text></navLabel>
  <content src="chap.xhtml"/></navPoint></navMap>
</ncx>"""
        chapter = """<?xml version="1.0" encoding="UTF-8"?>
<html xmlns="http://www.w3.org/1999/xhtml" lang="es" xml:lang="es">
<head><title>Capítulo</title></head><body><h1>Capítulo</h1>
<p>Texto de prueba.</p></body></html>"""
        zip_buffer = io.BytesIO()
        with zipfile.ZipFile(zip_buffer, "w", zipfile.ZIP_DEFLATED) as zf:
            info = zipfile.ZipInfo("mimetype")
            info.compress_type = zipfile.ZIP_STORED
            zf.writestr(info, "application/epub+zip")
            zf.writestr("META-INF/container.xml", container)
            zf.writestr("OEBPS/content.opf", opf)
            zf.writestr("OEBPS/toc.ncx", ncx)
            zf.writestr("OEBPS/chap.xhtml", chapter)
        with tempfile.TemporaryDirectory() as tmp:
            epub_path = Path(tmp) / "viejo.epub"
            epub_path.write_bytes(zip_buffer.getvalue())
            app = AppTest.from_file(str(ROOT / "app.py"), default_timeout=120)
            app.run()
            app.selectbox[0].set_value("audit_epub").run()
            app.text_input[0].set_value(str(epub_path)).run()
            for checkbox in app.checkbox:
                if (
                    "EPUBCheck" in checkbox.label
                    or "Ace by DAISY" in checkbox.label
                ) and checkbox.value:
                    checkbox.uncheck().run()
            next(
                button
                for button in app.button
                if button.label == "Auditar EPUB"
            ).click().run()
            self.assertEqual(list(app.exception), [])
            next(
                button
                for button in app.button
                if button.label == "Convertir a EPUB 3"
            ).click().run()
            self.assertEqual(list(app.exception), [])
            self.assertIn("epub2_upgrade_result", app.session_state)
            result = app.session_state["epub2_upgrade_result"]
            self.assertTrue(result["changed"])
            self.assertEqual(result["report"]["schema"], "epub2_upgrade/1")
            self.assertEqual(result["epub_name"], "viejo.epub3.epub")
            self.assertTrue(result["epub_bytes"].startswith(b"PK"))
            fields = {c["field"] for c in result["report"]["changes"]}
            self.assertIn("package version", fields)

    def test_audit_epub_panel_applies_content_fixes_and_image_alt(self):
        container = """<?xml version="1.0" encoding="UTF-8"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
  <rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles>
</container>"""
        opf = """<?xml version="1.0" encoding="UTF-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="uid">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
    <dc:identifier id="uid">urn:uuid:44444444-4444-4444-4444-444444444444</dc:identifier>
  </metadata>
  <manifest>
    <item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>
    <item id="chap" href="chap.xhtml" media-type="application/xhtml+xml"/>
    <item id="img" href="img.png" media-type="image/png"/>
  </manifest>
  <spine><itemref idref="chap"/></spine>
</package>"""
        chapter = """<?xml version="1.0" encoding="UTF-8"?>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" lang="es" xml:lang="es">
<head></head><body><h1>Capítulo</h1><p>Texto de prueba.</p><img src="img.png"/></body></html>"""
        nav = """<?xml version="1.0" encoding="UTF-8"?>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops">
<head><title>Índice</title></head><body><nav epub:type="toc"><ol>
<li><a href="chap.xhtml">Capítulo</a></li></ol></nav></body></html>"""
        zip_buffer = io.BytesIO()
        with zipfile.ZipFile(zip_buffer, "w", zipfile.ZIP_DEFLATED) as zf:
            info = zipfile.ZipInfo("mimetype")
            info.compress_type = zipfile.ZIP_STORED
            zf.writestr(info, "application/epub+zip")
            zf.writestr("META-INF/container.xml", container)
            zf.writestr("OEBPS/content.opf", opf)
            zf.writestr("OEBPS/nav.xhtml", nav)
            zf.writestr("OEBPS/chap.xhtml", chapter)
            zf.writestr(
                "OEBPS/img.png",
                b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
                b"\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\nIDATx\x9cc\x00\x01"
                b"\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82",
            )
        with tempfile.TemporaryDirectory() as tmp:
            epub_path = Path(tmp) / "contenido.epub"
            epub_path.write_bytes(zip_buffer.getvalue())
            app = AppTest.from_file(str(ROOT / "app.py"), default_timeout=120)
            app.run()
            app.selectbox[0].set_value("audit_epub").run()
            app.text_input[0].set_value(str(epub_path)).run()
            for checkbox in app.checkbox:
                if (
                    "EPUBCheck" in checkbox.label
                    or "Ace by DAISY" in checkbox.label
                ) and checkbox.value:
                    checkbox.uncheck().run()
            next(
                button
                for button in app.button
                if button.label == "Auditar EPUB"
            ).click().run()
            self.assertEqual(list(app.exception), [])

            content_checks = [
                checkbox
                for checkbox in app.checkbox
                if checkbox.label.startswith("Aplicar esta corrección")
            ]
            self.assertTrue(content_checks)
            # Las correcciones de contenido vienen confirmadas por defecto.
            self.assertTrue(all(checkbox.value for checkbox in content_checks))
            metadata_confirms = [
                checkbox
                for checkbox in app.checkbox
                if checkbox.label.startswith("Confirmar este valor")
            ]
            self.assertTrue(metadata_confirms)
            self.assertTrue(all(not checkbox.value for checkbox in metadata_confirms))
            alt_input = next(
                field
                for field in app.text_input
                if field.label.startswith("Texto alternativo de")
            )
            alt_input.set_value("Figura de prueba")
            next(
                button
                for button in app.button
                if button.label == "Generar EPUB corregido"
            ).click().run()
            self.assertEqual(list(app.exception), [])
            result = app.session_state["epub_fix_result"]
            self.assertTrue(result["changed"])
            with zipfile.ZipFile(io.BytesIO(result["epub_bytes"])) as archive:
                chapter_out = archive.read("OEBPS/chap.xhtml").decode("utf-8")
                nav_out = archive.read("OEBPS/nav.xhtml").decode("utf-8")
            self.assertIn("<main>", chapter_out)
            self.assertIn('alt="Figura de prueba"', chapter_out)
            self.assertIn('title="Índice"', nav_out)
            kinds = {
                change["field"] for change in result["report"]["changes"]
            }
            self.assertIn("img alt (chap.xhtml)", kinds)
            self.assertTrue(
                any(field.startswith("landmark main") for field in kinds)
            )


if __name__ == "__main__":
    unittest.main()
