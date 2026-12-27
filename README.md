# ExtractTextPDF

Aplicación Streamlit para convertir **PDF → HTML accesible** y **HTML → EPUB 3**,
y para **auditar EPUB existentes** sin modificarlos.

## Funciones principales

- **PDF a HTML**: extracción, normalización, tablas, MathML/LaTeX, notas,
  siglas y glosario, etiquetado de idioma y metadatos.
- **HTML a EPUB 3**: empaquetado EPUB 3.3, navegación, metadatos de
  accesibilidad, estilos, portada y exportación ONIX.
- **PDF a EPUB directo**: flujo combinado con preflight y perfiles legales.
- **Auditoría de EPUB**: inventario, reglas de accesibilidad/estructura,
  contraste entre metadatos declarados y evidencia real, matriz de idiomas por
  documento, inventario de siglas candidatas, checklist e informe
  JSON/Markdown/CSV, checklist CSV, registro editable de revisión manual
  (estado y nota por comprobación, exportable e incluido en el informe) y
  perfil ONIX List 196 derivado de la evidencia (con campos manuales opcionales
  de conformidad/certificación). Integra opcionalmente EPUBCheck y Ace by DAISY.
- **Corrección de EPUB**: propone y aplica metadatos de descubrimiento y
  accesibilidad ausentes o inválidos y correcciones de contenido de bajo riesgo
  (`lang`/`xml:lang`, `<title>`, `<main>`, nombre de `nav`, `properties="mathml"`,
  `epub:type` deprecados, ARIA inválida y texto alternativo escrito por la
  persona), con informe de cambios `epub_fix/1`, reauditoría de verificación y
  salida `<nombre>.corregido.epub`; el original nunca se modifica. Integrado en
  la sección «Auditar EPUB existente» con formulario de propuestas, confirmación
  de decisiones pendientes, edición opcional de metadatos existentes (solo se
  reemplaza lo que se cambia), edición opcional de textos alternativos ya
  existentes, coherencia `lang`/`xml:lang` en `package`/`html`/`body`, etiquetado
  opcional de partes en otro idioma, aprobación por libro de siglas y marcado
  `<abbr>` (con glosario EPUB opcional), roles ARIA/DPUB-ARIA equivalentes a
  `epub:type`, retirada de términos SSV no permitidos, reparación del
  `page-list` contra los saltos de página reales, nombres accesibles en enlaces
  numéricos (page-list y notas), jerarquía de encabezados, `<figcaption>`/alt de
  figuras, retirada de `<section>` sin nombre, anclas internas rotas,
  `properties="cover-image"`, tablas accesibles (`caption`, `th`, `.table-scroll`),
  normalización de `DOCTYPE` XHTML a HTML5, limpieza de `dc:*` vacíos y
  `nav landmarks` para documentos no lineales, diff estimado antes de aplicar correcciones de
  contenido, vista previa de `unique-identifier` y descarga
  del EPUB y del informe de cambios (JSON/Markdown/CSV) y ONIX List 196.
- **Lote de EPUB**: auditar, corregir automáticamente o convertir varios EPUB
  (archivos subidos o rutas locales), con resumen CSV y ZIP de resultados; un
  fallo individual no detiene el lote.
- **Plantillas de decisiones**: exportar/importar confirmaciones de
  metadatos/contenido y campos manuales ONIX reutilizables entre libros.
- **EPUB 2 a EPUB 3**: flujo aparte para convertir la estructura (package 3.0,
  `nav.xhtml` con toc desde NCX, landmarks desde guide, `page-list` desde el
  `pageList` del NCX y `pageBreakSource`, portada como `cover-image`, metadatos
  legacy) y después auditar/corregir el resultado; el EPUB 2 original no se
  modifica.

## Requisitos

- Python 3.11+
- Dependencias: `pip install -r requirements.txt`
- Extras de desarrollo: `pip install -e ".[dev]"`
- Opcional para auditoría: `epubcheck-*/epubcheck.jar` y Java 11+; Ace by
  DAISY (`ace` o variable `ACE_PATH`). Si faltan, la auditoría lo indica como
  limitación sin abortar. Los tiempos límite se configuran en la UI o con
  `EPUBCHECK_TIMEOUT` / `ACE_TIMEOUT` (segundos).

## Ejecución

```bash
streamlit run app.py
```

## Pruebas

```bash
python -m pytest -q
ruff check .
```

Las pruebas son herméticas: generan sus propios EPUB/HTML sintéticos y marcan
como omitidas las comprobaciones que requieren herramientas externas
instaladas localmente. Los tests que usan muestras editoriales locales
(`cc448/`, `ccpdfs/`, `math/…`, EPUBCheck/Ace instalados) se omiten
automáticamente cuando esas rutas o herramientas no están disponibles; la CI
ejecuta solo la parte hermética.

## Estructura

| Módulo | Responsabilidad |
| --- | --- |
| `app.py` | Entrada Streamlit (barra lateral, HTML → EPUB, PDF → HTML) |
| `audit_ui.py`, `audit_view.py` | UI de auditoría y lógica pura de su vista |
| `batch_ui.py`, `epub_batch_service.py` | UI y servicio de procesamiento por lotes de EPUB |
| `epub_templates.py` | Plantillas reutilizables de decisiones de corrección y ONIX manual |
| `pdf_epub_ui.py`, `pdf_epub_view.py` | UI del flujo directo PDF → EPUB y lógica pura |
| `epub_ui.py` | Componentes de resultados EPUB |
| `extractor.py`, `normalizer.py` | Extracción de PDF y normalización a HTML |
| `normalizer.py` | Fachada de compatibilidad que reexporta la normalización |
| `normalizer_math.py`, `normalizer_alt.py`, `normalizer_citations.py`, `normalizer_tables.py`, `normalizer_images.py`, `normalizer_frontmatter.py`, `normalizer_document.py`, `normalizer_render.py`, `normalizer_sc.py` | Módulos especializados: matemáticas/escape, texto alternativo, citas, tablas, imágenes, portadillas/legales, páginas/capítulos, pipeline inline/bloques y versalitas |
| `epub_builder.py`, `epub_service.py` | Construcción y empaquetado EPUB 3 |
| `pdf_epub_service.py` | Flujo directo PDF → EPUB |
| `epub_audit_*.py` | Carga, inventario, reglas, informe, ONIX y servicio de auditoría |
| `epub2_upgrade.py` | Conversión estructural EPUB 2.x → EPUB 3 |
| `epub_metadata_fix.py` | Propuesta y aplicación de metadatos sobre el OPF |
| `epub_content_fix.py` | Correcciones mecánicas de bajo riesgo en XHTML y manifiesto |
| `epub_language_fix.py`, `epub_acronyms_fix.py` | Matriz de idiomas y gestión/marcado de siglas aprobadas |
| `epub_fix_writer.py`, `epub_fix_report.py`, `epub_fix_service.py` | Empaquetado, informe `epub_fix/1` y servicio de corrección con verificación |
| `runtime_config.py` | Timeouts configurables de herramientas externas |
| `epub_validate.py`, `a11y_validate.py`, `aria_validate.py`, `epub_spec_validate.py`, `epub_semantics.py` | Validadores estructurales y de accesibilidad |
| `ace_validate.py` | Integración opcional con Ace by DAISY |
| `safe_zip.py` | Extracción segura de ZIP |
| `accessibility_profile.py`, `accessibility_report.py`, `onix_export.py` | Perfil de accesibilidad y exportación ONIX |

El esquema de auditoría es `epub_audit/1` (ver `PLAN_AUDITORIA_EPUB.md`).
