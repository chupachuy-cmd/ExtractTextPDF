# Plan: idiomas (`lang` / `xml:lang`) y siglas en EPUB existentes

> **Estado:** implementado en el flujo de auditoría y corrección: matriz de idiomas (`epub_language_fix.py`), coherencia `package`/`html`/`body`, etiquetado opcional de partes con `language_tagger`, inventario de siglas (`epub_acronyms_fix.py`), aprobación/ignorado por libro en `acronyms/books/<id>.json`, marcado `<abbr>` namespaced, glosario EPUB opcional y soporte en plantillas. Pruebas en `tests/test_epub_language_acronyms.py`.

Plan para resolver de forma trazable el etiquetado de idioma y las siglas/abreviaturas de un EPUB ya hecho, integrado en el flujo de auditoría y corrección (`epub_audit/1` + `epub_fix/1`). Toma como caso real `epubs/CI-5.epub`.

## Diagnóstico de `CI-5.epub`

### Idiomas
- `dc:language` del OPF: `es-ES`.
- El `<package>` no declara `xml:lang` (Ace lo marca: `epub-lang`).
- 14 de 15 XHTML tienen `xml:lang="es-ES"` solo en `<body>`, pero **no** en `<html>`; `toc.xhtml` no tiene ningún idioma.
- No hay partes en otro idioma etiquetadas (`lang_parts` vacío).
- Consecuencia: 15 · `ACE_HTML_HAS_LANG`, `LANGUAGE_TAGGING` por documento y `NAV_ACCESSIBLE_NAME`/Ace asociados.

### Siglas
- 0 elementos `<abbr>` en todo el EPUB.
- Candidatos más frecuentes detectados en texto: `OC` (145), `DIF` (94), `CDPZ` (86), `PRI` (35), `DGFM` (29), `PAZA` (28), `OCIJ` (25), `PRD` (20), `ONG` (18), `DPC` (15), `PAN` (12), `PAEZI` (12), `TVA` (11), `CIDE` (10), `INEGI` (10), y muchos de menor frecuencia (incluidos falsos positivos como `II`, `III`, `IV`, `CAMPO`, `DIRECTOR`, `GENERAL`).
- En la base del proyecto: `INEGI` está `approved`; `DIF` está `proposed`; `OC`/`ONG` son `candidate`; la mayoría no están aprobadas. **No se debe inventar ninguna expansión**.

## Lo que ya existe y se reutiliza

- `epub_metadata_fix.py` / `epub_fix_service.py`: alineación de `dc:language`, `xml:lang` del `<package>`, propuestas de idioma si falta evidencia, y `ensure_package_language`.
- `epub_content_fix.py`: propuestas `lang`/`xml:lang` en `<html>` (tomando el idioma del libro) y diffs antes de aplicar; verificación con reauditoría.
- `language_tagger.py`: detección y etiquetado de idioma de partes (`tag_tree`/`tag_folder_html`, `mirror_xml_lang`, exclusiones de bibliografía/neutral/código), con umbrales de confianza.
- `acronyms.py`: carga de entradas `approved` con precedencia `libro > dominio > global`, marcado `<abbr title="…">` con alcance de primera aparición, exclusión de contextos prohibidos (`a`, `code`, `math`, `nav`, bibliografía…), `build_glossary_html`, `abbr_validation_issues`, `find_unapproved_candidates`.
- `scripts/scan_acronyms.py`: escaneo de candidatos y generación de `candidates.csv`; base `acronyms/global.json`, `acronyms/books/<obra>.json`.
- Reglas ya presentes en auditoría: `LANGUAGE_TAGGING`, `ABBREVIATION`, `ACE_HTML_HAS_LANG`, `ACE_EPUB_LANG`, `LANGUAGE_TAGGING` y validación EPUBCheck.

## Parte A · Idiomas (`lang` / `xml:lang`)

### Fase A1 · Coherencia base del libro y de cada documento (MVP)
1. **Idioma efectivo del libro** (orden de prioridad):
   - valor confirmado por la persona en el formulario;
   - `dc:language` válido del OPF;
   - `lang`/`xml:lang` válido de los documentos (el más frecuente);
   - detección sobre texto con `language_tagger` (solo con confianza suficiente);
   - si no hay evidencia → queda pendiente y se pide a la persona (no se inventa).
2. **OPF**:
   - `dc:language` normalizado a BCP 47 (aceptar `es-ES`; no convertirlo a `es` sin motivo).
   - `<package xml:lang="es-ES">` alineado con `dc:language` (ya implementado; mostrar propuesta y cambio).
3. **Cada documento XHTML**:
   - `<html lang="X" xml:lang="X">` con el idioma efectivo.
   - Si solo existe `xml:lang` en `<body>` (caso CI-5), usar ese valor como idioma del documento y subirlo/copiarlo a `<html>`; conservar el del `<body>` si coincide.
   - Si `lang` y `xml:lang` difieren o no son BCP 47 válidos: proponer corrección con valor único coherente y registrarlo; si hay duda, pendiente.
   - No tocar `lang` de partes internas que ya sean válidas y distintas.
4. **Informe de idiomas** en la auditoría/corrección:
   - matriz por documento: `dc:language`, `package xml:lang`, `html@lang`, `html@xml:lang`, idioma de `<body>`, partes detectadas;
   - estado por documento (`coherente`, `falta`, `incoherente`, `no verificable`).

### Fase A2 · Etiquetado de partes en otro idioma
1. Adaptador XHTML (namespace-safe) sobre `language_tagger` para detectar citas/títulos/fragmentos en otro idioma dentro de los XHTML del EPUB.
2. Propuesta revisable (no automática silenciosa):
   - añadir `lang` + `xml:lang` en `<span>`/elemento bloque alrededor del fragmento;
   - respetar exclusiones: bibliografía, código, MathML, enlaces, navegación, textos neutros/cortos;
   - umbrales de confianza configurables (idioma base = idioma efectivo del libro, candidatos habituales);
   - las detecciones dudosas van a pendientes manuales con fragmento y contexto.
3. Aplicar solo con confirmación (como el resto de correcciones de contenido) y mostrar diff.

### Fase A3 · Verificación
- Reauditoría sin `LANGUAGE_TAGGING`, `ACE_HTML_HAS_LANG`, `ACE_EPUB_LANG`.
- Coherencia `lang`/`xml:lang` en todos los elementos con idioma.
- Sin errores nuevos de EPUBCheck/Ace; `package xml:lang` presente.
- Idempotencia: una segunda corrección no añade ni cambia atributos de idioma.

## Parte B · Siglas y abreviaturas

### Fase B1 · Inventario de candidatos del EPUB
1. Recorrer los XHTML en orden de spine (excluyendo nav/portadas si se configura).
2. Extraer candidatos con la lógica de `acronyms` (`_CANDIDATE_RE` y filtros de `_COMMON_UPPER`, romanos, URLs, código, MathML, bibliografía).
3. Para cada candidato: frecuencia total, documentos y contextos (frase corta alrededor de la primera aparición), estado en la base:
   - `approved` (global/libro/dominio),
   - `proposed`,
   - `candidate`/desconocido,
   - `ignorado` (ruido: romanos, palabras en mayúsculas…).
4. Ordenar por frecuencia y mostrar tabla filtrable. En CI-5 priorizar `OC`, `DIF`, `CDPZ`, `PRI`, `DGFM`, `PAZA`, `OCIJ`, `PRD`, `ONG`, `DPC`, `PAEZI`, `TVA`, `CIDE`…
5. **Nada se marca como `<abbr>` en esta fase**; es solo inventario.

### Fase B2 · Aprobación humana y base por libro
1. Formulario por sigla: expansión, estado (`approved` / `ignored`), `glossary` sí/no, nota/contexto.
2. Guardar en `acronyms/books/<id>.json` (precedencia libro > dominio > global) con el mismo esquema que `acronyms.py` espera (`entries`, `expansion`, `status`).
3. Nunca inventar expansión:
   - sin expansión aprobada → no se envuelve en `<abbr>`;
   - `proposed` de la base global no cuenta como aprobado hasta que la persona lo confirme;
   - siglas ambiguas (`PAN`, `PRI`, `OC`…) se muestran con contexto para decidir.
4. Exportar/importar la lista de siglas aprobadas como plantilla del libro (reutiliza el mecanismo de plantillas).

### Fase B3 · Marcado `<abbr>` en el EPUB
1. Nueva propuesta de corrección de contenido (`content:abbr:*`) por documento o global:
   - usar entradas `approved` del libro;
   - `<abbr title="expansión">SIGLA</abbr>` en primera aparición por libro (opción: todas las apariciones);
   - no entrar en enlaces, código, `pre`, MathML, `script/style`, nav, bibliografía, atributos, `<abbr>` existentes ni texto ya marcado;
   - conservar namespaces XHTML y atributos del elemento original;
   - excluir romanos/números y falsos positivos.
2. Antes de aplicar: preview de diff y recuento por sigla/documento; confirmación explícita.
3. Opción de **glosario EPUB** (`glosario.xhtml`):
   - generar con `build_glossary_html` a partir de las siglas aprobadas usadas;
   - añadir a manifiesto/spine/nav con `title`, `lang/xml:lang`, `<h1>`, `<main>`, tabla/lista accesible;
   - solo si la persona lo activa.
4. No marcar siglas en contenido con idioma distinto sin revisar (la expansión debe corresponder al idioma del fragmento).

### Fase B4 · Verificación
- Auditoría `ABBREVIATION` sin incidencias (`abbr` con `title` no vacío, sin anidamientos).
- Reauditoría y EPUBCheck/Ace sin errores nuevos.
- Idempotencia: no duplicar `<abbr>` ni marcar dos veces la misma aparición.
- Informe de cambios: sigla, expansión, documento, nº de apariciones, origen (`aprobada por libro/global`).
- Pruebas con EPUB sintético y con `CI-5.epub`.

## Parte C · Integración en la aplicación

1. **Auditoría**: bloque «Idiomas y siglas»:
   - matriz de idiomas por documento;
   - tabla de candidatos de siglas con frecuencia/contexto/estado;
   - enlace/descarga CSV de ambos inventarios.
2. **Corrección**: dos subsecciones dentro de «Correcciones de contenido»:
   - **Idiomas**: confirmar idioma del libro, aplicar coherencia `html`/`package`, marcar partes opcionales;
   - **Siglas**: aprobar/ignorar candidatos del libro, marcar `<abbr>` (primera aparición/todas), generar glosario opcional.
3. **Plantillas**: incluir en la plantilla del libro las siglas aprobadas y preferencias de glosario; no meter expansiones de un libro en otro sin confirmación.
4. **Informes**: añadir al informe JSON/Markdown y CSV los cambios de idioma y siglas, con evidencias y decisiones pendientes.
5. **Lote**: aplicar coherencia de idioma automática; las siglas requieren aprobación por libro (no se aprueban en lote sin plantilla).

## Orden recomendado y pruebas

1. **A1 + informe de idiomas + pruebas** (la mayor parte de A1 ya está; falta matriz de informe y casos `body`-only/mismatch).
2. **B1 inventario de siglas en el EPUB + UI de revisión + guardado por libro**.
3. **B3 marcado `<abbr>` con confirmación + verificación + tests**.
4. **A2 partes en otro idioma** (opcional/revisable).
5. **B3 glosario EPUB opcional**.
6. Pruebas de integración con `CI-5.epub`, EPUBCheck y Ace.

### Criterios de aceptación para `CI-5.epub`
- `dc:language` = `es-ES`, `<package xml:lang="es-ES">`, y los 15 XHTML con `html lang="es-ES" xml:lang="es-ES"`; `body xml:lang` coherente.
- Desaparecen `LANGUAGE_TAGGING`, `ACE_HTML_HAS_LANG` y `ACE_EPUB_LANG`; sin errores nuevos de EPUBCheck/Ace.
- No se crea ningún `<abbr>` sin expansión aprobada explícitamente; las expansiones quedan en `acronyms/books/CI-5.json`.
- Las siglas aprobadas se marcan una vez (o según opción), sin romper enlaces/bibliografía/MathML; auditoría `ABBREVIATION` limpia; segunda ejecución sin cambios.
- El informe distingue claramente cambios aplicados, decisiones pendientes y partes no verificables.
