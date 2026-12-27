# Plan: de auditoría EPUB a corrección (remediación)

Plan de trabajo para **corregir un EPUB existente a partir de su auditoría**, sin tocar el original. El alcance principal del MVP es **rellenar metadatos ausentes o incoherentes del OPF** (descubrimiento + accesibilidad); la corrección de contenido XHTML queda como fase posterior.

Complementa a `PLAN_AUDITORIA_EPUB.md` (que solo audita) y reutiliza su modelo `epub_audit/1`, `epub_audit_loader.py`, `epub_audit_inventory.py`, `epub_audit_rules.py` y `epub_audit_service.py`.

> **Estado:** implementadas las fases 0–6: modelo `epub_fix/1`, motor `epub_metadata_fix.py`, correcciones de contenido de bajo riesgo `epub_content_fix.py`, empaquetado `epub_fix_writer.py`, informe `epub_fix_report.py` (JSON/Markdown/CSV), servicio `epub_fix_service.py` con reauditoría, formulario «Corregir metadatos» en `audit_ui.py`/`audit_view.py` (con edición opcional de existentes), exportación ONIX List 196 desde auditoría/corrección (`epub_audit_onix.py`) y flujo aparte de conversión EPUB 2 → EPUB 3 (`epub2_upgrade.py`), con formulario opcional de conformidad/certificación manual en el bloque ONIX, migración de `pageList` del NCX a `page-list`/`pageBreakSource`, checklist CSV, registro editable de revisión manual (incluido en los informes), diff estimado de cambios de contenido, edición opcional de `alt` existentes y pruebas de integración reales con EPUBCheck y Ace by DAISY cuando están disponibles, procesamiento por lotes (`batch_ui.py`/`epub_batch_service.py`), plantillas reutilizables de decisiones/ONIX (`epub_templates.py`) y prueba de rendimiento con EPUB sintético grande (`tests/test_epub_perf.py`), y remediación semántica SSV 1.1 (`epub:type` → roles DPUB-ARIA, retirada de términos no permitidos, reparación de `page-list`). Encabezados y tablas quedan como sugerencias de auditoría sin reescritura automática; las muestras editoriales locales ausentes (`cc448/`, etc.) mantienen sus pruebas omitidas y la revisión manual humana sigue siendo responsabilidad de la persona auditora.

## Principios

1. **El EPUB original nunca se modifica.** Siempre se trabaja sobre una copia temporal y se entrega un archivo nuevo (`<nombre>.corregido.epub`) o se guarda en una ruta elegida sin sobrescribir.
2. **No inventar datos.** Solo se completa lo que se puede derivar con evidencia (inventario, contenido, convenciones de `epub_builder.py`). Lo dudoso se propone en formulario y lo confirma la persona.
3. **Conservar lo que ya existe.** No se reescribe el OPF de cero: se insertan/ajustan nodos y se preservan metadatos ajenos (`calibre:*`, colecciones, identificadores, prefijos y namespaces).
4. **Trazabilidad total.** Cada cambio queda registrado con valor anterior, valor nuevo, hallazgo de origen (`finding.code`), fuente del dato y si fue automático o confirmado.
5. **Verificación obligatoria.** Tras corregir se vuelve a auditar el EPUB generado; si aparecen errores nuevos o no desaparece el hallazgo objetivo, no se entrega.
6. **Idempotencia.** Corregir un EPUB ya corregido no debe añadir ni duplicar metadatos; `dcterms:modified` solo se actualiza si hubo cambios reales.
7. **Límites claros.** Con DRM/cifrado de contenido se bloquea la corrección. EPUB 2 se informa como no corregible en el MVP (o solo vista previa) porque los metadatos de accesibilidad son de EPUB 3.

---

## Fases

### Fase 0 · Modelo de corrección y decisiones previas

Esquema nuevo `epub_fix/1`, separado de `epub_audit/1`:

- `input`: nombre, SHA-256, tamaño, fecha.
- `source_audit`: resumen del informe de auditoría usado (conteo y códigos de hallazgos).
- `changes`: lista de cambios:
  - `field` (`dc:title`, `schema:accessibilityFeature`, …)
  - `action` (`add | replace | remove`)
  - `before`, `after`
  - `finding_code`
  - `origin`: `derived_evidence | derived_content | user_input | convention`
  - `confirmed`: booleano
  - `note`
- `pending`: decisiones que no se aplican solas (p. ej. `conformsTo`, retirar una declaración falsa, `accessibilityHazard` con contenido audiovisual).
- `output`: nombre, SHA-256, tamaño.
- `verification`: auditoría del resultado (`status`, hallazgos corregidos, hallazgos nuevos, limitaciones).
- `limitations`: avisos (DRM, EPUB 2, campo no verificable).

Decisión de empaquetado:

- `mimetype` como primera entrada, almacenada (`ZIP_STORED`), contenido exacto `application/epub+zip`.
- Resto de entradas en orden estable; conservar nombres y estructura originales.
- OPF serializado en UTF-8 con declaración XML, preservando prefijos/namespace y metadatos desconocidos.
- Si el EPUB de entrada era carpeta expandida, la salida es un `.epub` nuevo (o carpeta copiada aparte); nunca se edita in situ.

### Fase 1 · Motor de metadatos: `epub_metadata_fix.py`

Funciones puras (sin Streamlit, sin E/S de ZIP) que reciben el árbol OPF parseado + inventario + auditoría + valores confirmados por el usuario, y devuelven los cambios propuestos y el OPF modificado.

Orden de trabajo sobre el OPF:

1. Leer `<metadata>` existente y normalizar detección (local-name, sin depender del prefijo `dc`/`opf`).
2. Detectar campos presentes vacíos o duplicados inválidos, no solo ausentes.
3. Proponer valores por campo según la tabla siguiente.
4. Insertar en el lugar correcto, actualizar `unique-identifier` si hace falta y NO duplicar entradas existentes.
5. Serializar preservando el resto del documento.

#### Matriz de campos

| Campo | Cuándo falta | Propuesta | Aplicación |
|---|---|---|---|
| `dc:title` | Ausente o vacío | `dc:title` del OPF; si no, `<title>` del primer documento del spine; si no, primer `h1`; último recurso, nombre del archivo sin extensión | Automático con candidato visible; editable en UI |
| `dc:language` | Ausente o BCP 47 inválido | `lang`/`xml:lang` mayoritario del contenido; si no, `language_tagger`; si no, pregunta obligatoria | Automático si hay evidencia; si no, confirmar |
| `dc:identifier` + `unique-identifier` | Ausente o `unique-identifier` no resuelve a un `dc:identifier` | `urn:uuid:<uuid5(NAMESPACE_URL, sha256_origen)>` determinista | Automático |
| `dcterms:modified` | Ausente o formato inválido | UTC actual `YYYY-MM-DDTHH:MM:SSZ` | Automático |
| `dc:creator`, `dc:contributor` | Ausentes | Solo desde formulario o desde metadatos internos inequívocos (p. ej. `<meta name="author">`); sin heurística agresiva | Solo confirmado |
| `dc:publisher`, `dc:date`, `dc:description`, `dc:rights`, `dc:subject` | Ausentes | Formulario; nunca inventar | Solo confirmado |
| `dc:source`, ISBN/DOI (`identifier-type`) | Ausentes | Formulario; si vienen del contenido o del formulario, seguir el formato de `epub_builder.py` | Solo confirmado |
| `schema:accessMode` | Ausente | `textual` si hay texto; añadir `visual` si hay imágenes/gráficos/MathML o layout fijo | Automático desde evidencia |
| `schema:accessModeSufficient` | Ausente | `textual` si todas las imágenes tienen `alt` y no hay contenido visual esencial; en otro caso `textual,visual`; dudoso → confirmar | Automático / confirmar |
| `schema:accessibilityFeature` | Ausente o incompleta | `readingOrder`, `structuralNavigation`, `tableOfContents`, `displayTransformability` si están probados; `alternativeText` solo si hay imágenes y 0 sin `alt`; `MathML` solo si hay `math`; `ARIA` solo si hay roles; `printPageNumbers`/`pageNavigation` solo si hay `doc-pagebreak`/`page-list` | Automático desde evidencia |
| `schema:accessibilityHazard` | Ausente | `none` solo si no hay vídeo/audio/animación/script potencialmente peligroso; si los hay, confirmar | Automático acotado / confirmar |
| `schema:accessibilitySummary` | Ausente | Texto generado con los features realmente verificados (reutilizar plantilla de `epub_builder.py` y `accessibility_profile._default_summary`), en el idioma del libro | Automático |
| `pageBreakSource` | Ausente y existe `page-list` | `none` | Automático |
| `dcterms:conformsTo` | Ausente | **Nunca automático**: solo tras revisión manual/ACE y confirmación expresa; si no, queda en `pending` | Solo confirmado |
| `rendition:layout` | Ausente | Solo si la UI pide declarar layout fijo/reflowable; por defecto no tocar | Solo confirmado |

#### Coherencia con declaraciones existentes (`CLAIM_*`)

- Si el OPF declara algo que la evidencia contradice (p. ej. `alternativeText` con imágenes sin `alt`, `MathML` sin `math`, `pageNavigation` sin saltos):
  - no se retira en silencio;
  - se ofrece en `pending`: «retirar declaración» o «corregir contenido» (lo segundo, fuera del MVP de metadatos);
  - en el informe de corrección aparece como decisión manual.
- Si el contenido respalda un feature no declarado (`ALT_NOT_DECLARED`, `MATHML_NOT_DECLARED`), se añade como cambio automático propuesto.

#### Reglas de validación antes de escribir

- BCP 47 válido para `dc:language` (reutilizar la validación de `language_tagger.py`/`epub_spec_validate.py`).
- Valores de `schema:*` dentro del vocabulario admitido (`accessibility_profile.py` / codelist ONIX 196 del proyecto).
- Un único `dc:title` principal; sin duplicar propiedades `schema:*` ya presentes.
- `unique-identifier` apunta a un `dc:identifier` con `id` existente.
- Referencias `refines` no huérfanas.

### Fase 2 · Escritura del EPUB corregido: `epub_fix_writer.py` + servicio

- `epub_fix_service.py` (paralelo a `epub_audit_service.py`):
  - `fix_epub_bytes(data, name, *, report, decisions)` → dict con `fix_report`, `epub_bytes`, `epub_name`.
  - `fix_epub_path(path, ...)`, `fix_epub_folder(folder, ...)`.
  - Flujo interno: carga con `load_epub_*` → inventario/auditoría → propuestas → aplicar `epub_metadata_fix` → escribir OPF en la copia temporal → empaquetar con `safe_zip` como base → verificar con `audit_epub_bytes` → comparar antes/después → devolver bytes + informe `epub_fix/1`.
- Bloqueos: DRM/cifrado no soportado, OPF inválido/no cargable, EPUB vacío.
- Guardado opcional a disco: ruta explícita, extensión `.epub`, nunca sobrescribir (sufijo incremental).
- Si la verificación empeora (nuevos `blocker`/`error` no presentes antes), se descarta la salida y se devuelve error explicativo.

### Fase 3 · Informe de corrección: `epub_fix_report.py`

- JSON `epub_fix/1` (secciones de Fase 0).
- Markdown legible con:
  - resumen (metadatos añadidos/corregidos, pendientes, verificación);
  - tabla de cambios antes → después y su justificación;
  - decisiones pendientes;
  - auditoría antes/después (códigos que desaparecen y los que quedan).
- Diff exclusivamente de `<metadata>` del OPF; no volcar el EPUB completo.

### Fase 4 · Interfaz en Streamlit (`audit_ui.py` / `audit_view.py`)

Tras mostrar el informe de auditoría, nueva sección **«Corregir metadatos»**:

1. Solo visible si hay hallazgos de metadatos y el EPUB no está bloqueado (sin DRM, no EPUB 2…).
2. Formulario con dos bloques, precargado con las propuestas:
   - **Descubrimiento**: título (selector de candidato), idioma, identificador generado (visible), autor/editorial/fecha/derechos/descripción (opcionales).
   - **Accesibilidad**: checkboxes de `accessibilityFeature` propuestos y justificación; `accessMode`/`accessModeSufficient`; `accessibilityHazard` (si no es automático, selector); resumen editable; `dcterms:conformsTo` desmarcado por defecto con aviso de revisión manual.
3. Los campos ya presentes se muestran como «Conservar (ya existe)», salvo que la persona active «Permitir editar metadatos que ya existen»: entonces se muestran precargados y solo se reemplazan los que se modifiquen. Los campos opcionales del panel aparte solo aparecen cuando el metadato aún no existe.
4. Botón **«Generar EPUB corregido»** → muestra cambios aplicados, resultado de la verificación y botones de descarga (`<nombre>.corregido.epub`, informe de cambios JSON/Markdown).
5. Botón opcional «Guardar en ruta local» con confirmación.
6. Aviso permanente: «El EPUB original no se modifica; se descarga una copia corregida».
7. Lógica de vista y serialización de decisiones en `audit_view.py` (probable sin Streamlit), con claves de `session_state` propias y limpieza al subir otro archivo.

### Fase 5 · Pruebas: `tests/test_epub_fix.py` + `tests/test_ui_logic.py`

Sintéticos generados con `epub_builder.py` o un builder mínimo en el test:

- EPUB sin metadatos → se añaden `dc:title`, `dc:language`, `dc:identifier`, `dcterms:modified` y metadatos de accesibilidad; la reauditoría elimina `MISSING_*`.
- Metadatos existentes completos → no hay cambios; bytes de salida idempotentes.
- Preservación de metadatos ajenos (`calibre:series`, `belongs-to-collection`, identificadores extra) y de prefijos/namespaces.
- Derivación de features: imágenes con/sin `alt`; MathML presente/ausente; `page-list`; ARIA; vídeo/audio → hazard no automático.
- `alternativeText` declarado con imágenes sin `alt` → queda en `pending`, no se borra solo.
- `dcterms:conformsTo` nunca se añade sin confirmación.
- Idioma inválido o ausente sin evidencia → exige confirmación; nunca se inventa.
- UUID determinista (mismo origen → mismo identificador) y `dcterms:modified` solo cambia si hay cambios.
- Empaquetado: `mimetype` primero y sin comprimir; el resultado vuelve a pasar la auditoría (y EPUBCheck si está, con skip si no).
- DRM → error controlado; EPUB 2 → bloqueo/vista previa explicada; ZIP/OPF corrupto → error de carga.
- Original intacto: SHA-256 antes y después del archivo de entrada; no se sobrescribe una salida existente.
- UI pura: propuestas generadas desde un informe de auditoría de ejemplo, decisiones aplicadas, campos bloqueados.

### Fase 6 · Después del MVP: corrección de contenido (incremental)

Solo correcciones mecánicas y de bajo riesgo, con vista previa y confirmación; nunca generación automática de texto alternativo ni reestructuración semántica agresiva:

1. `lang`/`xml:lang` en `<html>` y `<title>` no vacío por documento.
2. Landmark `<main>` y nombre accesible de `nav`.
3. Propiedad `properties="mathml"` en el manifiesto si hay MathML.
4. Normalización de `epub:type` deprecados y ARIA inválida (reutilizando `epub_semantics.py`/`aria_validate.py`).
5. Imágenes sin `alt`: formulario por imagen para que la persona lo escriba (no automático).
6. Encabezados/tablas: solo informe y sugerencias, no reescritura automática.
7. EPUB 2 → conversión a EPUB 3 como flujo aparte, no dentro de la corrección de metadatos.

---

## Módulos nuevos propuestos

| Archivo | Responsabilidad |
|---|---|
| `epub_metadata_fix.py` | Detectar huecos/conflictos y construir el OPF corregido con cambios trazables. |
| `epub_fix_writer.py` | Reempaquetar EPUB (mimetype, orden, OPF) sin tocar el original. |
| `epub_fix_report.py` | Informe `epub_fix/1` en JSON/Markdown y diff de metadatos. |
| `epub_fix_service.py` | Orquestar carga → auditoría → propuesta → corrección → verificación → salida. |
| Integración en `audit_ui.py`, `audit_view.py` | Formulario de propuestas, descarga y aviso de no modificación. |
| `tests/test_epub_fix.py` | Cobertura de metadatos, empaquetado, bloqueos e idempotencia. |

Reutilizaciones concretas: `epub_audit_loader` (carga/limpieza), `epub_audit_inventory` (evidencia y claims), `epub_audit_service.audit_epub_bytes` (verificación), convenciones de `epub_builder._build_opf_metadata` (formato de metadatos), `accessibility_profile.derive_evidence`/`_default_summary`, `language_tagger.py` (idioma y BCP 47), `safe_zip.py` (escritura/lectura segura).

## Orden de entrega

1. **MVP metadatos**: `epub_metadata_fix` + `epub_fix_writer` + `epub_fix_service` + verificación reauditando + tests.
2. **Informe y UI**: `epub_fix_report`, formulario en auditoría, descarga del `.corregido.epub` e informe de cambios.
3. **Casos límite**: DRM, EPUB 2, conflictos `CLAIM_*`, guardado local sin sobrescritura, idempotencia.
4. **Opcional**: correcciones de contenido de bajo riesgo (Fase 6).

## Criterios de aceptación

- Un EPUB al que le faltan metadatos de descubrimiento y/o accesibilidad produce una copia corregida que, al reauditarse, ya no muestra esos `MISSING_*` y no introduce errores nuevos.
- Los valores propuestos son explicables por evidencia o confirmados por la persona; lo no verificable queda en `pending` (especialmente `dcterms:conformsTo` y hazards dudosos).
- El EPUB original conserva el mismo SHA-256 y nunca se sobrescribe.
- Corregir dos veces el mismo EPUB no produce cambios nuevos.
- El informe de cambios permite reconstruir qué se modificó, por qué y con qué resultado.
- `python -m pytest` y `ruff check .` en verde sin romper la auditoría actual (`epub_audit/1`).
