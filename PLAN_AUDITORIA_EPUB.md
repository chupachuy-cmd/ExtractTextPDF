# Plan: auditoría de EPUB ya hechos

Este plan describe cómo añadir a la aplicación una función para **analizar, auditar y diagnosticar EPUB existentes** (propios o de terceros) sin modificarlos, detectando qué tienen y qué les falta en materia de estructura, estándar y accesibilidad.

## Objetivo

Permitir subir un `.epub` existente (o indicar una carpeta expandida) y obtener:

1. **Inventario**: qué contiene (estructura, metadatos, capítulos, recursos).
2. **Auditoría técnica y de accesibilidad**: qué cumple y qué falla.
3. **Análisis de brechas**: qué tiene, qué le falta, qué no se puede verificar automáticamente.
4. **Informe descargable** (JSON + Markdown) con evidencias y prioridades de corrección.

Los validadores actuales (`a11y_validate.py`, `aria_validate.py`, `epub_spec_validate.py`, `epub_validate.py`, `epub_semantics.py`, `accessibility_report.py`, `accessibility_profile.py`) están pensados para EPUBs que genera la app. La auditoría añade una capa nueva que los reutiliza en modo lectura y tolera EPUB 2, DRM, ausencias de metadatos y errores, sin romper el proceso.

---

## Fases

### Fase 0 · Diseño del modelo de auditoría

Crear un esquema nuevo, `epub_audit/1`, separado del informe de conversión actual:

- `input`: nombre, tamaño, hash SHA-256, fecha de auditoría.
- `container`: versión EPUB detectada (2.0/3.x), tipo de layout (reflowable/fixed), cifrado/DRM.
- `inventory`: metadatos, manifiesto por tipo, spine, navegación, documentos, imágenes, tablas, MathML, audio/video, CSS, fuentes.
- `claims`: lo que **declara** el OPF (`schema:accessMode`, `accessibilityFeature`, `accessibilityHazard`, `accessibilitySummary`, `dcterms:conformsTo`, `pageBreakSource`).
- `findings`: lista de hallazgos con:
  - `code` (ej. `IMG_ALT_MISSING`)
  - `severity`: `blocker | error | warning | info | manual`
  - `criterion`: WCAG 2.2 / EPUB Accessibility 1.1 / EPUB 3.3
  - `file`, `location`, `evidence`
  - `fix_hint`
- `checklist`: matriz de capacidades (`presente | parcial | ausente | no_verificable | no_aplica`) por evidencia.
- `summary`: recuento por severidad y prioridades.

### Fase 1 · Importador y lector seguro de EPUB externo

Módulo `epub_audit_loader.py`:

- Validar que sea ZIP válido y comprobar `mimetype` (primera entrada, sin comprimir, contenido correcto) reutilizando `epub_validate.validate_epub_file`.
- Extraer a carpeta temporal con `safe_zip.py`, con límites de tamaño/número de archivos y protección contra path traversal.
- Localizar el OPF vía `META-INF/container.xml`.
- Detectar:
  - versión del paquete (`2.0`, `3.0`, `3.3`...);
  - presencia de `META-INF/encryption.xml`, `rights.xml`, `signatures.xml` (DRM → limitar alcance de la auditoría y avisarlo);
  - recursos remotos, fuentes, scripts, medios;
  - metadatos OPF legibles aunque falten campos.
- Limpiar temporales al terminar.

### Fase 2 · Inventario: “qué tiene”

Módulo `epub_audit_inventory.py`. Recorre OPF + manifiesto + spine + XHTML y extrae:

- **Metadatos**: título, autores/roles, idioma, identificador, editorial, fecha, derechos, `dcterms:modified`, colección, ISBN/DOI.
- **Estructura**: versión, spine y orden lineal/no lineal, número de documentos, navegación (`toc`, `landmarks`, `page-list`, `loi`, `lot`...).
- **Contenido por documento**: encabezados y jerarquía, párrafos, listas, tablas (caption/th), imágenes, MathML, enlaces internos/externos, notas al pie/endnotes, saltos de página (`doc-pagebreak`), `epub:type`, roles ARIA, `lang`/`xml:lang`.
- **Recursos**: imágenes sin/con `alt`, SVG, audio, video, JS, CSS, fuentes, tamaño.
- **Señales de accesibilidad presentes**: portada, `aria-label`, `abbr`/glosario, listas de páginas, marcado MathML, etc.

### Fase 3 · Reglas de auditoría

Módulo `epub_audit_rules.py` que reutilice los validadores existentes **adaptándolos a lectura** y añada reglas propias.

#### 3.1 Validación estructural y de estándar

- EPUBCheck si está disponible (`run_epubcheck`), sin abortar si no lo está.
- Ace by DAISY si está disponible (`ace_validate.py`, comando `ace` o `ACE_PATH`), sin abortar si no lo está; sus violaciones se integran como hallazgos `ACE_*` con severidad según impacto (critical/serious → error, moderate → aviso, minor → observación).
- Reglas de `epub_spec_validate.py`, adaptadas:
  - un EPUB 2 debe reportarse como “no es EPUB 3.3”, no como montón de errores derivados;
  - las ausencias de metadatos de accesibilidad son hallazgos de auditoría con severidad, no bloqueos del proceso.
- Nombres de archivo, manifiesto, spine, IDs, enlaces/anclas, recursos no declarados.

#### 3.2 Accesibilidad automática (reutiliza `a11y_validate.py`, `aria_validate.py`, `epub_semantics.py`)

- Idioma del documento y de partes (BCP 47, coherencia `lang`/`xml:lang`).
- Títulos de documento, `h1` único y jerarquía de encabezados.
- Landmarks, `main`, `nav` con nombre.
- Imágenes: `alt` ausente/vacío/duplicado, figuras sin `figcaption`.
- Tablas: `caption`, `th` con `scope`/`headers`, complejidad.
- Enlaces: nombre accesible, enlaces ambiguos, propósito.
- ARIA/DPUB-ARIA: roles válidos, IDREF resolubles, `tabindex`, `aria-hidden` con foco.
- Semántica EPUB: `epub:type` válido/no deprecado, `page-list` con `pageBreakSource`, notas y referencias.
- Abreviaturas/glosario.
- MathML: presencia y `properties="mathml"`.

#### 3.3 Contraste entre lo declarado y lo observado (clave para EPUBs ajenos)

Comparar los metadatos de accesibilidad del OPF con la evidencia real:

- Declara `alternativeText` pero hay imágenes sin `alt` → hallazgo.
- Declara `MathML` pero no hay `math` → hallazgo.
- Declara `pageNavigation`/`page-list` pero no existe → hallazgo.
- Declara `readingOrder`/conformidad sin estructura coherente.
- Declara `accessibilityHazard` ausente o múltiple.
- Declara `dcterms:conformsTo` sin evidencia o con valor no reconocido.
- Reutilizar el vocabulario de `accessibility_profile.py` y, si encaja, un adaptador para reutilizar `derive_evidence()` y la lógica ONIX List 196 en el informe.

#### 3.4 Lo que no se puede verificar automáticamente

Marcar como `manual` (no como “OK”):

- contraste visual real, reflow, zoom, tamaño de objetivo, foco;
- calidad del orden de lectura y de los textos alternativos;
- prueba con lector de pantalla (NVDA/VoiceOver/TalkBack);
- uso del color como único medio;
- calidad de descripciones de MathML/gráficos;
- funcionamiento en lectores reales.

### Fase 4 · Análisis de brechas y priorización

Módulo `epub_audit_report.py`:

- Matriz **“Tiene / Le falta / Parcial / No verificable / No aplica”** por capacidad:
  - metadatos de descubrimiento, navegación, orden de lectura, `alt`, tablas, MathML, numeración de páginas, glosario, ARIA, semántica EPUB, etc.
- Priorización:
  - **Bloqueante**: no abre, DRM, manifiesto/spine roto, sin nav, sin idioma, sin `dc:title`.
  - **Alta**: imágenes sin `alt`, metadatos de accesibilidad ausentes, enlaces sin nombre, saltos de encabezado, sin `page-list` si el libro lo requiere.
  - **Media**: semántica `epub:type` mejorable, figuras sin `figcaption`, tablas complejas, ARIA redundante.
  - **Baja/observación**: estilos, nombres de archivo, avisos de EPUBCheck sin impacto.
  - **Manual**: lista de comprobaciones para el auditor humano.
- Salidas:
  - JSON completo (`epub_audit_report.json`),
  - Markdown legible (`epub_audit_report.md`) con resumen ejecutivo, inventario, hallazgos agrupados y checklist final,
  - opcional CSV de hallazgos.

### Fase 5 · Interfaz en Streamlit

Nueva sección o pestaña **“Auditar EPUB existente”** en `app.py`:

1. Subir `.epub` o indicar ruta de carpeta expandida.
2. Opciones: ejecutar EPUBCheck (sí/no), ruta del jar; ejecutar Ace by DAISY (sí/no), ruta del ejecutable `ace`.
3. Ejecutar auditoría en carpeta temporal.
4. Mostrar:
   - resumen (versión, tipo, nº capítulos, imágenes, metadatos clave, estado);
   - tarjetas de conteo por severidad;
   - checklist “tiene / falta / no verificable”;
   - hallazgos filtrables por severidad y archivo;
   - avisos de DRM/cifrado o de limitaciones.
5. Botones de descarga: JSON y Markdown.
6. No modificar nunca el EPUB original; dejarlo claro en la UI.

### Fase 6 · Pruebas

- Unitarias con EPUBs sintéticos generados con `epub_builder`:
  - EPUB accesible completo → sin errores.
  - EPUB sin metadatos de accesibilidad → hallazgos correctos.
  - EPUB con imagen sin `alt`, tabla sin `caption`, enlace ambiguo, salto de encabezados.
  - EPUB 2.0 → se audita sin romper y se reporta versión.
  - EPUB con `accessibilityFeature` que no coincide con el contenido.
  - EPUB cifrado/DRM → aviso y alcance limitado.
  - ZIP corrupto, mimetype incorrecto, trayectoria maliciosa.
- Integración con EPUBCheck cuando esté disponible (marcar skip si no).
- Integración con Ace by DAISY: parseo de `report.json` (EARL), mapeo de impacto a severidad y skip si `ace` no está instalado.
- Pruebas de humo en `tests/test_app_smoke.py` para el nuevo flujo de UI.
- No romper los tests existentes.

---

## Módulos nuevos propuestos

| Archivo | Responsabilidad |
|---|---|
| `epub_audit_loader.py` | Abrir/extraer EPUB de forma segura y localizar OPF. |
| `epub_audit_inventory.py` | Extraer inventario completo y metadatos declarados. |
| `epub_audit_rules.py` | Reglas de auditoría y adaptadores a validadores existentes. |
| `epub_audit_report.py` | Construir JSON/Markdown, checklist y prioridades. |
| `epub_audit_service.py` | Orquestar sin Streamlit: entrada → informe. |
| `ace_validate.py` | Localizar y ejecutar Ace by DAISY en carpeta temporal; parsear `report.json`. |
| Integración en `app.py` | Nueva pestaña “Auditar EPUB existente”. |
| `tests/test_epub_audit*.py` | Cobertura de casos anteriores. |

## Orden de entrega recomendado (MVP → completo)

1. **MVP**: loader + inventario + validadores existentes + informe JSON/Markdown + UI mínima con resumen y descargas.
2. **Completo**: contraste declarado/observado, matriz de brechas, priorización, casos EPUB 2/DRM, CSV y checklist manual.
3. **Opcional**: integración con ACE/DAISY si se quiere añadir validación externa, y generación de ONIX List 196 a partir de la auditoría.

## Criterios de aceptación

- Un `.epub` válido y accesible produce un informe sin errores y con checklist completa.
- Un `.epub` con problemas produce hallazgos con archivo, evidencia y criterio.
- Un `.epub` con DRM o EPUB 2 no rompe la auditoría y explica sus limitaciones.
- El informe distingue claramente entre “comprobado automáticamente” y “requiere revisión manual”.
- El EPUB original nunca se modifica.
