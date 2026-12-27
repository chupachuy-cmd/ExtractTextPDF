# PROJECT-CONTEXT

- **Proyecto:** ExtractTextPDF (`makerhtmlcaps` v0.5.0). Convierte PDF a HTML accesible, HTML a EPUB 3 (incluido el flujo directo PDF → EPUB) y audita EPUB existentes sin modificarlos.
- **Stack:** Python 3.11+, Streamlit, PyMuPDF/PyMuPDF Layout, lxml, Pillow, lingua-language-detector; opcionales spylls/wordfreq; EPUBCheck (Java) y Ace by DAISY (Node) como validadores externos.
- **Fase actual:** auditoría de EPUB (`epub_audit/1`) integrada con UI propia, validadores opcionales y pruebas herméticas; refactor en curso para separar UI y lógica de `app.py`.
- **Restricciones clave:** enfoque de accesibilidad WCAG 2.2 AA, EPUB 3.3 y ONIX List 196; ejecución local en Windows/XAMPP; núcleo grande (`normalizer.py`, `epub_builder.py`, `extractor.py`); los módulos de UI se importan de forma perezosa según el modo; no versionar PDF, EPUB ni salidas generadas.
- **Criterio de “hecho”:** `python -m pytest` en verde (los tests que dependen de herramientas externas se omiten con motivo), `ruff check .` limpio, CI de GitHub Actions en verde, flujos PDF→HTML/EPUB y auditoría sin regresiones, y UI separada de la lógica pura con pruebas sin Streamlit.
