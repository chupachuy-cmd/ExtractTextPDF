"""Reglas centrales de captura y normalización.

Toda constante, patrón y umbral que gobierna la conversión PDF → HTML vive
aquí, agrupado por tema y con su explicación. `extractor.py` y `normalizer.py`
importan de este módulo en lugar de definir valores locales.

La editorial de referencia es **Comunicación Científica** (DOI
`10.52501/cc.NNN`), pero las reglas están parametrizadas para adaptarse a
PDFs muy similares (misma editorial con variantes de estructura).
"""

import re
import unicodedata

# --------------------------------------------------------------------------- #
# DOI
# --------------------------------------------------------------------------- #

# DOI con etiqueta explícita: "DOI: https://doi.org/…", "DOI: 10.52501/…",
# "DOI 10.52501/…", etc.
DOI_LABEL_RE = re.compile(
    r"DOI\s*:?\s*(?:https?://(?:dx\.)?doi\.org/)?(10\.\d{4,9}/[^\s]+)",
    re.IGNORECASE,
)

# Fallback: cualquier DOI sin etiqueta (10.XXXXX/…).
DOI_FALLBACK_RE = re.compile(r"10\.\d{4,9}/[^\s]+")

# Prefijo de DOI genérico: "10.52501/cc.401" -> "cc.401".
DOI_PREFIX_RE = re.compile(r"^10\.\d{4,9}/(.+)$")

# Caracteres no admitidos en el nombre de archivo derivado del DOI.
DOI_SANITIZE_RE = re.compile(r"[^A-Za-z0-9._-]+")


def doi_rest(doi):
    """Parte del DOI tras el prefijo ('10.52501/cc.401.01' -> 'cc.401.01')."""
    if not doi:
        return ""
    m = DOI_PREFIX_RE.match(doi)
    return m.group(1) if m else doi


# --------------------------------------------------------------------------- #
# Índice (TOC) / anclas de Word
# --------------------------------------------------------------------------- #

# Marcas de ancla de Word (p. ej. "_Hlk109948617") que no son títulos reales.
HLK_RE = re.compile(r"^_Hlk\d+")

# Índice navegable generado junto con los capítulos.
TOC_FILENAME = "toc.html"

# Archivo de orden de lectura que consume el conversor HTML -> EPUB para el
# <spine> de content.opf.
ORDER_FILENAME = "orden.json"

# Páginas de título (páginas visibles 3 y 5). En PyMuPDF son 0-based.
TITLE_PAGE = 2
TITLE_FILENAME = "title.html"
TITLE_LABEL = "Título"

TITLE2_PAGE = 4
TITLE2_FILENAME = "title-2.html"
TITLE2_LABEL = "Título 2"

# Tamaño mínimo de una línea para considerarla parte del título de la página.
TITLE_PAGE_MIN_SIZE = 13.0

# Diferencia respecto al tamaño máximo para separar título de subtítulo.
TITLE_PAGE_MAIN_TOL = 1.0

# Zona inferior de la página (fracción de la altura) donde se buscan logotipos.
TITLE_PAGE_LOGO_ZONE = 0.55

# Páginas a revisar hacia delante si la 5 no es la segunda página de título
# (p. ej. cc433, donde la 5 es el comité editorial y la 7 es la portada).
TITLE2_SEARCH_LIMIT = 5

TITLE_PAGE_ROLE_RE = re.compile(
    r"^\(?\s*(coordinador|coordinadora|coordinadores|coordinadoras|"
    r"editor|editora|editores|editoras|autor|autora|autores|autoras)"
    r"\s*\)?\.?$",
    re.IGNORECASE,
)

# Documentos que nunca deben aparecer como entradas del índice.
TOC_SKIP_FILES = (
    TOC_FILENAME,
    "indice.html",
    "toc.xhtml",
    "legales.html",
    "disclaimer.html",
    TITLE_FILENAME,
    TITLE2_FILENAME,
)


def _normalized(s):
    """Comparación insensible a espacios y mayúsculas."""
    return re.sub(r"\s+", "", s).lower()


# --------------------------------------------------------------------------- #
# Títulos de capítulo
# --------------------------------------------------------------------------- #

# "1.", "2.", "3." al inicio del título (capítulo numerado).
CHAPTER_NUM_RE = re.compile(r"^\d+[.)\s]")

# "Capítulo 1." / "Capítulo 2." (variante de numeración en otras obras).
CHAPTER_WORD_RE = re.compile(r"^Cap[ií]tulo\s+(\d+)\b", re.IGNORECASE)

# "PARTE I/II/III" (divisor de sección, no es un capítulo).
PART_RE = re.compile(r"^PARTE\s+[IVXLC]+\b", re.IGNORECASE)

# --------------------------------------------------------------------------- #
# Portadillas de sección
# --------------------------------------------------------------------------- #
#
# Las secciones se detectan por la página física, no por el TOC: en varios
# libros (cc432, cc429) el outline no las lista, y en otros (383) apunta a
# páginas equivocadas. La firma es una página casi vacía con una etiqueta
# pequeña centrada ("Segunda Sección", "Sección I", "Parte I", "Eje 1:") y un
# título mayor centrado.
#
# Estas constantes gobiernan el detector de `extractor.detect_section_dividers`.

# Una portadilla no debe superar este número de caracteres ni de líneas.
SECTION_MAX_TEXT = 350
SECTION_MAX_LINES = 5

# Tamaños en puntos. La etiqueta es menor que el título; en las variantes
# "Eje 1: TÍTULO" ambos comparten tamaño, por eso el margen superior.
SECTION_LABEL_MIN_SIZE = 12.5
SECTION_LABEL_MAX_SIZE = 16.5
SECTION_TITLE_MIN_SIZE = 15.0

# Centrado horizontal (fracción del ancho) y zona superior (fracción del alto).
SECTION_CENTER_TOL = 0.12
SECTION_TOP_ZONE = 0.55

# Ordinales escritos con palabra. La clave es el texto sin acentos ni espacios.
SECTION_ORDINALS = {
    "primera": 1,
    "segunda": 2,
    "tercera": 3,
    "cuarta": 4,
    "quinta": 5,
    "sexta": 6,
    "septima": 7,
    "octava": 8,
    "novena": 9,
    "decima": 10,
}

# Etiqueta al inicio de una línea:
#   "Segunda Sección" | "Sección I" | "Sección 1"
#   "Parte I" | "Eje 1:" | "Bloque 2" | "Apartado 3" | "Unidad IV"
# El resto de la línea (si lo hay) es el comienzo del título.
SECTION_LABEL_RE = re.compile(
    r"^(?P<label>"
    r"(?:Primera|Segunda|Tercera|Cuarta|Quinta|Sexta|"
    r"Séptima|Septima|Octava|Novena|Décima|Decima)\s+Secci[oó]n"
    r"|Secci[oó]n\s+(?:[IVXLCDM]+|\d+)"
    r"|(?:Parte|Eje|Bloque|Apartado|Unidad)\s+(?:[IVXLCDM]+|\d+)"
    r")\s*[:.]?\s*(?P<rest>.*)$",
    re.IGNORECASE,
)

# Valores romanos para normalizar "Sección IV" -> 4.
ROMAN_VALUES = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100, "D": 500, "M": 1000}


def _section_key(text):
    """Minúsculas sin acentos ni espacios, para comparar etiquetas."""
    t = unicodedata.normalize("NFKD", text or "")
    t = "".join(c for c in t if not unicodedata.combining(c))
    return re.sub(r"\s+", "", t).lower()


def roman_to_int(value):
    """Convierte un numeral romano a entero; None si no es válido."""
    value = (value or "").strip().upper()
    if not value or any(c not in ROMAN_VALUES for c in value):
        return None
    total = 0
    previous = 0
    for char in reversed(value):
        current = ROMAN_VALUES[char]
        total += current if current >= previous else -current
        previous = max(previous, current)
    return total


def parse_section_label(text):
    """Separa una línea de portadilla en etiqueta, título y número.

    Devuelve un dict con ``label`` (texto impreso), ``rest`` (título que
    continúa en la misma línea, si lo hay), ``kind`` ("seccion", "parte",
    "eje"…) y ``number`` (cadena arábiga). Devuelve None si la línea no
    empieza con una etiqueta reconocible.

    Ejemplos:
        "Segunda Sección"                  -> label="Segunda Sección", rest=""
        "Sección IV"                       -> label="Sección IV", rest="", number="4"
        "Parte I PERSPECTIVA GENERAL"      -> label="Parte I", rest="PERSPECTIVA GENERAL"
        "EJE 1: PEDAGOGÍA CRÍTICA"         -> label="EJE 1", rest="PEDAGOGÍA CRÍTICA"
    """
    t = re.sub(r"\s+", " ", text or "").strip()
    if not t:
        return None
    match = SECTION_LABEL_RE.match(t)
    if not match:
        return None

    label = re.sub(r"\s+", " ", match.group("label")).strip()
    rest = re.sub(r"\s+", " ", match.group("rest")).strip()
    key = _section_key(label)
    first_word = _section_key(label.split()[0])

    if first_word == "seccion" or key.endswith("seccion"):
        kind = "seccion"
    else:
        kind = first_word

    number = None
    if first_word in SECTION_ORDINALS:
        number = str(SECTION_ORDINALS[first_word])
    else:
        tail = label.split()[-1]
        if tail.isdigit():
            number = str(int(tail))
        else:
            roman = roman_to_int(tail)
            if roman is not None:
                number = str(roman)

    if not number:
        return None

    return {
        "label": label,
        "rest": rest,
        "kind": kind,
        "number": number,
        "key": key,
    }


# Líneas que delatan una página de contenido, no una portadilla.
SECTION_NOISE_RE = re.compile(
    r"^(?:resumen|palabras\s+clave|doi\b|[íi]ndice|contenido)\b",
    re.IGNORECASE,
)

# --------------------------------------------------------------------------- #
# Materia final (back matter)
# --------------------------------------------------------------------------- #

# Subcadenas que identifican "Sobre los autores" (y variantes) al final del
# documento. Se usan para recortar la materia final no listada en el TOC.
BACKMATTER_KEYS = (
    "sobrelosautores",
    "sobreelautor",
    "sobrelaautora",
    "sobrelasautoras",
)


def is_backmatter_title(title):
    return any(k in _normalized(title) for k in BACKMATTER_KEYS)


# Títulos de materia frontal que pueden aparecer fuera del TOC.
FRONT_MATTER_TITLES = (
    "resumen",
    "abstract",
    "presentacion",
    "prologo",
    "prefacio",
    "introduccion",
    "introduction",
    "foreword",
    "preface",
    "acknowledgements",
    "acknowledgments",
    "agradecimientos",
    "agradecimiento",
    "reconocimientos",
    "reconocimiento",
    "dedicatoria",
    "creditos",
    "comite editorial",
    "directorio",
    "colaboradores",
    "mensaje introductorio",
    "obituario",
    "nota preliminar",
    "nota introductoria",
    "palabras preliminares",
    "estudio introductorio",
)

# Títulos de materia final que pueden aparecer fuera del TOC.
END_MATTER_TITLES = (
    "glosario",
    "glossary",
    "anexo",
    "anexos",
    "apendice",
    "apendices",
    "appendix",
    "appendices",
    "epilogo",
    "epilogue",
    "colofon",
    "colophon",
    "indice",
    "index",
    "indice analitico",
    "indice onomastico",
    "about the author",
    "about the authors",
    "sobre todos los autores",
    "instituciones",
)

# Cierres que pueden ser capítulo o materia final según DOI/posición.
CONCLUSION_TITLES = (
    "conclusion",
    "conclusiones",
    "conclusiones generales",
    "reflexiones finales",
    "consideraciones finales",
    "a manera de conclusion",
    "para terminar",
    "conclusions",
    "concluding remarks",
    "final considerations",
)


def _matter_title(text):
    """Título comparable: sin numeración inicial, acentos ni puntuación final."""
    t = normalize_heading_text(text)
    t = re.sub(r"^\d+[.)\s-]*", "", t).strip()
    return t.rstrip(" .,;:-")


def _matter_matches(text, keys):
    raw = text or ""
    if raw and raw[0].islower():
        return False
    if raw.count(".") >= 3:
        return False
    t = _matter_title(raw)
    if not t or len(t.split()) > 12:
        return False
    numbered = bool(re.match(r"^\d+[.)]\s+", raw))
    for key in keys:
        if (
            t == key
            or t.startswith(key + ":")
            or t.startswith(key + ".")
            or t.startswith(key + " ")
        ):
            # "5. Presentación de resultados" es un apartado de capítulo, no
            # una sección de materia frontal.
            if numbered and not key.startswith(("anexo", "apendice")):
                return False
            return True
    return False


def is_conclusion_title(title):
    """True para Conclusiones, Reflexiones finales, Para terminar…"""
    return _matter_matches(title, CONCLUSION_TITLES)


def is_frontmatter_title(title):
    """True para Agradecimientos, Prólogo, Presentación, Comité editorial…"""
    return _matter_matches(title, FRONT_MATTER_TITLES)


def is_endmatter_title(title):
    """True para Glosario, Anexo, Apéndice, Epílogo, Colofón…"""
    return _matter_matches(title, END_MATTER_TITLES)


def is_known_matter_title(title):
    """True si el título es una sección de materia frontal o final conocida."""
    return (
        is_frontmatter_title(title)
        or is_endmatter_title(title)
        or is_conclusion_title(title)
    )


# --------------------------------------------------------------------------- #
# Página de legales (créditos / front matter)
# --------------------------------------------------------------------------- #

# Índice 0-basado de la página de legales (pág. 6 del PDF). Se extrae como un
# documento HTML propio, envuelto en <section class="legales">.
LEGALES_PAGE = 5
LEGALES_TITLE = "Legales"
LEGALES_FILENAME = "legales.html"

# Subcadenas que confirman que la página candidata es la de legales.
LEGALES_DETECT_KEYS = ("titularidad de los derechos", "dictaminada")

# Typo conocido en la ficha de cc443: 'doi: 1052501/cc.443' (falta el punto).
LEGALES_DOI_TYPO_RE = re.compile(r"1052501/cc\.", re.IGNORECASE)


# --------------------------------------------------------------------------- #
# Página de disclaimer (presentación editorial / front matter)
# --------------------------------------------------------------------------- #

# Índice 0-basado de la página de disclaimer (pág. 4 del PDF). Se extrae como
# un documento HTML propio, envuelto en <section class="disclaimer">.
DISCLAIMER_PAGE = 3
DISCLAIMER_TITLE = "Disclaimer"
DISCLAIMER_FILENAME = "disclaimer.html"

# Subcadenas que confirman que la página candidata es la de disclaimer.
DISCLAIMER_DETECT_KEYS = ("Cada libro de la Colección", "Ediciones Comunicación Científica")

# Zona inferior (fracción de la altura) donde están los logotipos. Se excluye
# el QR, que queda por encima de esta banda.
DISCLAIMER_LOGO_ZONE = 0.65

# Encabezado del comité editorial (solo presente en algunos libros).
COMITE_HEADER_RE = re.compile(r"COMIT[ÉE] EDITORIAL", re.IGNORECASE)

# "DOI.ORG/10.52501/cc.NNN" -> enlace <a> con ruta completa en el href.
DOI_ORG_RE = re.compile(r"(DOI\.ORG/)(10\.\d{4,9}/[^\s<]+)", re.IGNORECASE)


# --------------------------------------------------------------------------- #
# Bandas de maquetación (en puntos)
# --------------------------------------------------------------------------- #

# Todo bloque cuyo borde inferior esté por encima de esto se descarta
# (encabezado / cabecera repetida).
HEADER_BAND = 60.0

# Todo bloque cuyo borde superior esté por debajo de (alto - esto) se descarta
# (pie de página / numeración).
FOOTER_MARGIN = 55.0

# Tamaño mínimo de fuente para considerar "título de capítulo".
TITLE_MIN_SIZE = 14.0

# Tamaño máximo para notas al pie, números de página y etiquetas de figuras.
SMALL_TEXT_SIZE = 9.9

# Por debajo de esta coordenada y se considera "zona de notas al pie".
FOOTNOTE_TOP = 430.0

# --------------------------------------------------------------------------- #
# Fuentes
# --------------------------------------------------------------------------- #

# Fuente del cuerpo de texto.
BODY_FONT = "MinionPro"

# Fuente de notas al pie y referencias.
NOTE_FONT = "MyriadPro"

# Prefijo corto de la fuente de notas (detección por subcadena "Myriad").
NOTE_FONT_SHORT = "Myriad"

# Tokens de nombre de fuente que indican negrita.
BOLD_TOKENS = ("bold", "semibold", "black", "heavy")

# Tokens de nombre de fuente que indican cursiva.
ITALIC_TOKENS = ("italic", "oblique", "it")

# Marca de versalitas (small caps) en el nombre de fuente.
SC_TOKEN = "SC"

# Versalitas (small caps): esta editorial las usa de dos formas, cubiertas en
# normalizer.py:
#  1. Fuente dedicada con sufijo "*SC700" (p. ej. MyriadPro-Regular-SC700),
#     detectada por `_is_sc` con SC_TOKEN.
#  2. Glifos ".sc" dentro de una fuente CFF serif (MinionPro): el nombre de
#     fuente no cambia, el acrónimo se dibuja con glifos "*.sc" decodificados a
#     minúsculas. Se detectan por el GID del glifo (`_page_sc_bboxes`) y se
#     envuelven por carácter (`_render_inline_chars`).

# Fuente en negrita usada para los autores en obras sin versalitas
# (p. ej. GillSans-Bold).
AUTHOR_BOLD_FONT = "GillSans-Bold"

# --------------------------------------------------------------------------- #
# Tamaños por tipo de contenido
# --------------------------------------------------------------------------- #

# Superíndice numérico de nota al pie en el cuerpo.
# (Se usa 6.0 en vez de 5.5 porque algunos PDFs renderizan el superíndice a
# 5.52 pt por redondeo de punto flotante.)
FOOTNOTE_SUPERSCRIPT_MAX = 6.0

# Tamaño máximo (puntos) para considerar un dígito del cuerpo como ancla de
# nota, aun sin bandera de superíndice (el cuerpo va a ~12 pt; las anclas a
# 5.2–8.7 pt).
FOOTNOTE_ANCHOR_MAX_SIZE = 9.0

# Rango de tamaño (puntos) del texto de notas al pie.
NOTE_SIZE_MIN = 8.5
NOTE_SIZE_MAX = 9.5

# Tamaño mínimo de un marcador de nota de autor con asteriscos. Puede ser muy
# pequeño (5.25 pt en cc370/cc429/cc444), separado del texto de la nota.
NOTE_MARKER_SIZE_MIN = 5.0

# Tamaño máximo (puntos) de la nota de autor (información biográfica con
# asteriscos). Va un poco más grande que la nota numérica (p. ej. 10 pt en
# cc452 cap. 2, frente a 9 pt en el resto).
AUTHOR_NOTE_SIZE_MAX = 10.5

# --------------------------------------------------------------------------- #
# Subíndice y superíndice (química/matemáticas)
# --------------------------------------------------------------------------- #

# Un sub/superíndice se dibuja con fuente menor y línea base desplazada
# respecto al texto principal de la línea (p. ej. el '4' de 'CH4' baja ~4 pt;
# el '3' de 'sp3' sube ~4 pt). El superíndice de nota al pie, en cambio, se
# maneja aparte (enlazado a la nota).
SUBSUP_MAX_SIZE = 9.0    # tamaño máximo (pt) del sub/superíndice (real ~7 pt)
SUBSUP_MIN_SHIFT = 1.5   # desplazamiento mínimo (pt) de la línea base

# Caracteres Unicode de sub/superíndice -> dígito ASCII (para envolver en
# <sub>/<sup>; p. ej. 'CO₂' -> 'CO<sub>2</sub>', 'sp³' -> 'sp<sup>3</sup>').
SUBSCRIPT_UNICODE = {
    "\u2080": "0", "\u2081": "1", "\u2082": "2", "\u2083": "3", "\u2084": "4",
    "\u2085": "5", "\u2086": "6", "\u2087": "7", "\u2088": "8", "\u2089": "9",
}
SUPERSCRIPT_UNICODE = {
    "\u00b9": "1", "\u00b2": "2", "\u00b3": "3",
    "\u2070": "0", "\u2074": "4", "\u2075": "5", "\u2076": "6",
    "\u2077": "7", "\u2078": "8", "\u2079": "9",
    "\u207a": "+", "\u207b": "-",
}

# --------------------------------------------------------------------------- #
# Enlace triple (≡) dibujado como vector
# --------------------------------------------------------------------------- #

# En algunos PDFs el enlace triple (≡) no es un glifo de texto, sino un dibujo
# vectorial (3 trazos horizontales equiespaciados). Al extraer texto se pierde y
# rompe la lectura ("C C" en vez de "C≡C"). Se detecta por geometría y se
# inyecta como carácter, que al final se emite como entidad HTML.
TRIPLE_BOND_ENTITY = "&#8801;"    # entidad HTML de salida (≡)
TRIPLE_BOND_CHAR = "\u2261"       # carácter interno inyectado antes del reemplazo

TRIPLE_BOND_MIN_GAP = 1.5         # separación mínima entre trazos (pt)
TRIPLE_BOND_MAX_GAP = 6.5         # separación máxima entre trazos (pt)
TRIPLE_BOND_GAP_TOL = 0.5         # tolerancia de equidistancia entre trazos
TRIPLE_BOND_MIN_WIDTH = 4.0       # longitud mínima de un trazo (pt)
TRIPLE_BOND_MAX_WIDTH = 24.0      # ancho máximo del dibujo (pt)
TRIPLE_BOND_MAX_HEIGHT = 14.0     # alto máximo del dibujo (pt)

# Nota de pie con marcador y texto en un solo span ("1\t texto de la nota").
# Algunos PDFs (p. ej. cc324, pág. 179) unen el superíndice y el texto en un
# único span separados por tabulador, en lugar de spans independientes.
FOOTNOTE_COMBINED_RE = re.compile(r"^(\d+)\t\s*(.+)$")
# Marcador numérico y texto en el mismo span, separados por espacios (cc391).
# Se exige texto con mayúscula/inicio de frase para no confundir «10 %…».
FOOTNOTE_MARKER_TEXT_RE = re.compile(
    r"^(\d{1,2})[ ]{1,3}([A-ZÁÉÍÓÚÑÜ¿¡“«(].*)$"
)

# Tamaño mínimo de versalitas que se descarta del cuerpo (siglas/romanos).
SC_BLOCK_MIN_SIZE = 7.5

# Rango (puntos) de tamaño de texto dentro de tablas.
TABLE_SIZE_MIN = 7.0
TABLE_SIZE_MAX = 7.9

# Tamaño (puntos) de la etiqueta de figura ("Figura N…").
FIGURE_CAPTION_SIZE = 9.0
FIGURE_CAPTION_TOL = 0.5

# Tamaño (puntos) de la línea "Fuente: …" de una figura.
FIGURE_SOURCE_SIZE = 8.0
FIGURE_SOURCE_TOL = 0.5

# Tamaño (puntos) del bloque de bibliografía.
REFERENCE_SIZE = 10.0
REFERENCE_SIZE_TOL = 0.3

# Diferencia (puntos) respecto al cuerpo para detectar citas/transcripciones.
TRANSCRIPTION_OFFSET = 1.0

# Regla de agrupación en el HTML de salida:
#   * un párrafo transcripto suelto -> <p class="transcripcion">…</p>
#   * dos o más consecutivos (aunque los separe un salto de página) ->
#     <div class="transcripcion"><p>…</p><p>…</p></div>
# La implementa `normalizer._group_transcription_paragraphs`.

# Cita al final de una transcripción en lista/12pt: "(Apellido, Año…)" o
# "(Apellido, Año, p. N)". El paréntesis debe arrancar con mayúscula (autor) y
# contener un año de 4 dígitos, para no marcar falsos positivos.
TRANSCRIPTION_CITE_RE = re.compile(r"\([A-ZÁÉÍÓÚÑ][^)]*\d{4}[^)]*\)[\s.,;:]*$")

# Sangría mínima (puntos) desde el margen izquierdo para considerar que un
# ítem de lista es una transcripción. El cuerpo va en x0≈68.6 y las
# transcripciones en x0≈87, así que 78 separa ambos.
TRANSCRIPTION_INDENT = 78.0

# --------------------------------------------------------------------------- #
# Regex de contenido
# --------------------------------------------------------------------------- #

CONTROL_RE = re.compile(r"[\x00-\x1f]")

# Línea "DOI: …" al inicio de un bloque (se omite del HTML).
DOI_LINE_RE = re.compile(r"^DOI\s*:", re.IGNORECASE)

# Número inicial "1." en un título (se quita para el <title> del HTML).
LEADING_NUM_RE = re.compile(r"^\d+\.\s*")

# "Nombre del autor***" -> (nombre, marcador de asteriscos).
AUTHOR_MARKER_RE = re.compile(r"^(.*?)(\*+)$")

# Marcador de nota de autor al inicio de una nota ("** texto"). El espacio
# tras el asterisco es opcional: algunos PDFs (p. ej. cc458 caps. 2-4) pegan el
# marcador al texto ("*Doctora...") en lugar de separarlo ("* Doctora...").
NOTE_ASTERISK_RE = re.compile(r"^\s*(\*+)\s*(.*)$", re.DOTALL)

# "Tabla 1. …" / "Table 1…" (caption de tabla).
TABLE_CAPTION_RE = re.compile(r"^(Tabla|Table)\s+\d+(\.\d+)*\.?", re.IGNORECASE)

# "siglo xx" / "siglos xviii" / "Siglo xxi" (romano en versalitas). Solo
# minúsculas para no tocar "Siglo XXI Editores" ni "siglo XX" de referencias.
SIGLO_ROMAN_RE = re.compile(r"(\b[sS]iglos?\b[\s\u00a0]+)([ivxlcdm]+)\b")

# URL. Se reconstruye a través de los espacios que introduce el salto de línea.
URL_RE = re.compile(
    r"(?P<url>(?:https?://|www\.|doi\.org|orcid\.org)"
    r"(?:[A-Za-z0-9._~:/?#\[\]@!$&'()*+,;=%\-]| [a-z0-9_~:/?#\[\]@$&'()*+=%\-])*)"
)

# Correo electrónico (permite espacios por salto de línea).
EMAIL_RE = re.compile(
    r"(?P<email>[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]*(?:[ \u00a0][A-Za-z0-9.\-]+)*)"
)

# Guion de corte de palabra (excepto dentro de <a>, rangos numéricos o
# compuestos que continúan con mayúscula).
HYPHEN_BREAK_RE = re.compile(r"(?<![0-9])-(?![A-ZÁÉÍÓÚÑÜ])")

# Prefijos de encabezado que marcan el inicio de la bibliografía.
# "fuentes" NO es un prefijo genérico: se acepta solo con las formas
# inequívocas de BIBLIOGRAPHY_FUENTES_TITLES.
BIBLIOGRAPHY_PREFIXES = (
    "referencias",
    "bibliografia",
    "references",
    "bibliography",
    "obras citadas",
    "works cited",
)

# Encabezados de bibliografía que empiezan por "fuentes". Se comparan
# completos (sin puntuación final) para no confundirlos con apartados del
# cuerpo como "Fuentes de datos", "Fuentes de variación genética" o
# "Fuentes (2004) define…".
BIBLIOGRAPHY_FUENTES_TITLES = (
    "fuentes",
    "fuentes consultadas",
    "fuentes de consulta",
    "fuentes de informacion",
    "fuentes documentales",
    "fuentes utilizadas",
    "fuentes citadas",
    "fuentes bibliograficas",
    "fuentes hemerograficas",
)

# Cualificadores admitidos después de "referencias". Evita que un apartado
# del cuerpo como "Referencias científicas en pro de las alianzas" se tome
# como bibliografía.
BIBLIOGRAPHY_REFERENCIAS_QUALIFIERS = (
    "bibliograficas",
    "bibliografia",
    "adicionales",
    "clave",
    "claves",
    "consultadas",
    "citadas",
    "documentales",
    "normativas",
    "legislativas",
    "jurisprudenciales",
    "juridicas",
    "electronicas",
    "hemerograficas",
    "complementarias",
    "generales",
    "de consulta",
    "de la obra",
    "y bibliografia",
    "y fuentes",
    "y notas",
)

# Línea de índice: "Referencias . . . . . . 499".
_BIBLIO_DOT_LEADER_RE = re.compile(r"\.\s*\.\s*\.")
_BIBLIO_TRAILING_PAGE_RE = re.compile(r"\.{2,}\s*\d{1,4}\s*$")
# Máximo de palabras de un encabezado real (evita frases del cuerpo).
_BIBLIO_HEADING_MAX_WORDS = 8


def normalize_heading_text(text):
    """Minúsculas, sin acentos y con espacios colapsados."""
    t = unicodedata.normalize("NFKD", text or "")
    t = "".join(c for c in t if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", t).strip().lower()


def is_bibliography_heading_text(text):
    """True solo si el texto es un encabezado de bibliografía homologado.

    Regla única para todos los libros:
    * "referencias", "bibliografia", "references", "bibliography",
      "obras citadas" y "works cited" funcionan como prefijo;
    * "fuentes" solo se acepta en las formas de BIBLIOGRAPHY_FUENTES_TITLES;
    * se rechazan líneas de índice con puntos conductores o número de página;
    * se rechazan frases del cuerpo (más de 8 palabras, con ":", ";", "!",
      "?", año entre paréntesis o inicio en minúscula).
    """
    raw = (text or "").strip()
    if not raw:
        return False
    if _BIBLIO_DOT_LEADER_RE.search(raw) or _BIBLIO_TRAILING_PAGE_RE.search(raw):
        return False
    if raw[0].islower():
        return False

    t = normalize_heading_text(raw)
    if len(t.split()) > _BIBLIO_HEADING_MAX_WORDS:
        return False
    if re.search(r"[;!?]", t):
        return False
    if re.search(r"\(\s*(?:19|20)\d{2}", t):
        return False

    core = t.rstrip(" .,;:-")

    # "Referencias" exige un cualificador conocido o va sola. Así se evita
    # aceptar apartados como "Referencias científicas en pro de las alianzas".
    if core.startswith("referencias"):
        if core == "referencias" or core.startswith("referencias:"):
            return True
        if core.startswith("referencias "):
            rest = core[len("referencias "):]
            return any(
                rest == q or rest.startswith(q + " ")
                for q in BIBLIOGRAPHY_REFERENCIAS_QUALIFIERS
            )
        return False

    if any(core.startswith(p) for p in BIBLIOGRAPHY_PREFIXES):
        return True
    return core in BIBLIOGRAPHY_FUENTES_TITLES

# "Palabra" de un apellido: admite guion con mayúscula interna
# (p. ej. "Breach-Velducea", "Sánchez-Colón"), apóstrofo ("D'Este", escapado
# como "D&#39;Este" en el HTML) y acentos.
_REF_SEP = r"(?:\-|\u2010|&#39;|'|\u00b4|\u2019|\u02bc)"
REFERENCE_AUTHOR_WORD = (
    r"[A-ZÁÉÍÓÚÑÜ][a-záéíóúñüö']*"
    r"(?:" + _REF_SEP + r"[A-ZÁÉÍÓÚÑÜ][a-záéíóúñüö']*)*"
)

# Autor institucional en versalitas: "ACRÓNIMO. (año)." (p. ej. "AUTM. (2018).",
# "OIE. (2022)."). En el HTML sale envuelto en <span class="versalitas">…</span>.
REFERENCE_INSTITUTIONAL = (
    r"(?:<span[^>]*>)?[A-ZÁÉÍÓÚÑÜ][A-ZÁÉÍÓÚÑÜ&.\-]+"
    r"(?:</span>)?\.\s*\(\d{4}[a-z]?\)\."
)

# Autor institucional en mayúscula inicial (no versalitas): "Banco Mundial. (2020).",
# "Cámara de Diputados del H. Congreso de la Unión. (2015).",
# "Instituto Politécnico Nacional. (2018).", "Asociación ... [ASEM]. (2023).",
# "Dirección ... (16 de 03 de 2022)." (fecha en vez de año).
_REF_INST_WORD = r"[A-ZÁÉÍÓÚÑÜ][a-záéíóúñüö']+"
_REF_INST_CONN = r"(?:de|del|la|las|los|el|y|e|o|u|para|por|al|a|en|con)"
_REF_INST_ABBR = r"[A-ZÁÉÍÓÚÑÜ]\."
_REF_INST_CAPS = r"[A-ZÁÉÍÓÚÑÜ]{2,}"
_REF_INST_TOKEN = (
    r"(?:" + _REF_INST_WORD + r"|" + _REF_INST_CONN
    + r"|" + _REF_INST_ABBR + r"|" + _REF_INST_CAPS + r")"
)
_REF_INST_YEAR = r"\(\d{4}[a-z]?\)"
_REF_INST_DATE = r"\(\d{1,2}\s+de\s+(?:\d{1,2}|[A-Za-zÁÉÍÓÚÑÜáéíóúñü]+)\s+de\s+\d{4}\)"
REFERENCE_INSTITUTIONAL_TITLE = (
    _REF_INST_TOKEN
    + r"(?:[\s,]+" + _REF_INST_TOKEN + r")*"
    + r"(?:\s*\[[A-ZÁÉÍÓÚÑÜ&]+\])?"
    + r"(?:\s*\([A-ZÁÉÍÓÚÑÜ&]+\))?"
    + r"\.\s*(?:" + _REF_INST_YEAR + r"|" + _REF_INST_DATE + r")\."
)

# Autor persona: "Apellido, A." (apellidos compuestos e iniciales incluidas).
# Se excluye "En" como primer apellido para no partir citas del tipo
# "En García, J. (Ed./Comp.), Título del libro...".
_REF_AUTHOR_PERSON = (
    r"(?!En\s)"
    + REFERENCE_AUTHOR_WORD
    + r"(?:\s+(?:[a-záéíóúñüö]+\s+)?" + REFERENCE_AUTHOR_WORD + r")*"
    + r",\s+(?:[A-ZÁÉÍÓÚÑÜ]|Ph)\."
)

# Inicio de una referencia: autor persona, institucional en versalitas o en
# mayúscula inicial. Compartido por los dos detectores de límite.
_REF_START = (
    r"(?=" + _REF_AUTHOR_PERSON + r"|"
    + REFERENCE_INSTITUTIONAL + r"|"
    + REFERENCE_INSTITUTIONAL_TITLE + r")"
)

# Límite entre referencias consecutivas tras un cierre normal
# ("texto." o cierre de etiqueta ">").
REF_BOUNDARY_RE = re.compile(
    r"(?<=[a-záéíóúñü0-9\]\)>][.>]\s)" + _REF_START
)

# Límite tras una sigla/abreviatura al final de la referencia
# ("UAM.", "IPN.", "A.C."): mayúsculas+mayúsculas+punto o punto+mayúscula+punto.
REF_ACRONYM_BOUNDARY_RE = re.compile(
    r"(?<=[A-ZÁÉÍÓÚÑÜ][A-ZÁÉÍÓÚÑÜ][.>]\s|[.][A-ZÁÉÍÓÚÑÜ][.>]\s)" + _REF_START
)

# --------------------------------------------------------------------------- #
# Separación ampliada de referencias
# --------------------------------------------------------------------------- #

# Año entre paréntesis, con sufijo de letra, fecha completa o "sin fecha".
_REF_YEAR = (
    r"\((?:[12]\d{3}[a-z]?(?:\s*[/\-–]\s*[12]\d{3}[a-z]?)?|"
    r"s\.?\s*f\.?|s/f|n\.?\s*d\.?|sin fecha|"
    r"\d{1,2}\s+de\s+[A-Za-zÁÉÍÓÚÑÜáéíóúñü]+\s+(?:de|del)\s+[12]\d{3}|"
    r"[12]\d{3},\s*\d{1,2}\s+de\s+[A-Za-zÁÉÍÓÚÑÜáéíóúñü]+)\)"
)
REF_YEAR_TOKEN_RE = re.compile(_REF_YEAR, re.IGNORECASE)

# Inicios que NO son una referencia nueva (continuaciones de la anterior).
REF_START_NEG_RE = re.compile(
    r"^(?:En\b|In\b|Edited\b|Editado\b|Editada\b|Editados\b|Editadas\b|"
    r"Coords?\b|Comps?\b|pp?\.|Vol\.|Núm\.|No\.|DOI\b|https?://|"
    r"Inc\b\.?|Ltd\b\.?|Co\b\.?|Corp\b\.?|S\.\s*A\.|S\.\s*L\.)",
    re.IGNORECASE,
)

_REF_ARTICLE_NEG = (
    r"(?!(?:The|A|An|El|La|Los|Las|Un|Una|Este|Esta|Estos|Estas|"
    r"This|These|That|Those)\b)"
)
_REF_TITLE_NEG = (
    r"(?!(?:Modelos?|Dirección|Plan|Programa|Informe|Guía|Manual|Memoria|"
    r"Documento|Lineamientos|Propuesta|Proyecto|Resultados|Estudio|Análisis|"
    r"Evaluación|Política)\b)"
)

# Inicio de firma personal (sin exigir que el año venga inmediatamente):
# "Ferreiro, E. y Gómez Palacios, M. (Comp.). (2004)".
REF_AUTHOR_START_RE = re.compile(
    r"^" + _REF_ARTICLE_NEG
    + r"[A-ZÁÉÍÓÚÑÜ][\w'’\-áéíóúñüö]+"
    + r"(?:\s+(?:[A-ZÁÉÍÓÚÑÜ][\w'’\-áéíóúñüö]+|[A-ZÁÉÍÓÚÑÜ]\.|"
    + r"de|del|la|las|los|y|e|and|&)){0,5}"
    + r"\s*[.,]+\s*"
    + r"(?:[A-ZÁÉÍÓÚÑÜ]\.|"
    + r"[A-ZÁÉÍÓÚÑÜ][a-záéíóúñüö]+(?=\s*(?:\(|\.\s*\(|$)))"
)

# Autor institucional seguido de su año:
# "Gobierno de México (2024)", "United Nations, Department … (2014)".
REF_INST_YEAR_RE = re.compile(
    r"^" + _REF_ARTICLE_NEG + _REF_TITLE_NEG
    + r"(?![A-ZÁÉÍÓÚÑÜ]\.)"
    + r"[A-ZÁÉÍÓÚÑÜ][\w&.'’\-áéíóúñüö \[\] ,]{2,140}"
    + r"(?:\s*\([A-ZÁÉÍÓÚÑÜ&]{2,}\))?\s*\.?\s*" + _REF_YEAR
)

# Acrónimo seguido de su año: "CONEVAL. (2021)", "UNESCO [UNESCO]. (2023)".
REF_ACRONYM_YEAR_RE = re.compile(
    r"^[A-ZÁÉÍÓÚÑÜ&.]{2,}(?:\s*\[[^\]]+\])?\s*\.?\s*" + _REF_YEAR
)

# Autor repetido con raya: "—. (1978).".
REF_DASH_YEAR_RE = re.compile(
    r"^(?:—+|–+|-{2,}|\ufffd+)\s*\.?\s*" + _REF_YEAR
)

# La referencia anterior terminó en URL, DOI/arXiv o rango de páginas sin punto.
REF_END_URL_RE = re.compile(
    r"(?:(?:https?://|www\.|doi:\s*|arXiv:)\S+|10\.\d{4,9}/\S+)$",
    re.IGNORECASE,
)
REF_END_PAGES_RE = re.compile(r"\bpp?\.\s*\d+(?:\s*[-–]\s*\d+)?$", re.IGNORECASE)

# "... y." / "... e." al final: la referencia continúa con el siguiente autor.
REF_CONJ_END_RE = re.compile(r"(?:^|\s)(?:y|e|and|&)\.?$", re.IGNORECASE)

# Termina en iniciales ("M.M.", "J."): no es fin de referencia.
REF_INITIALS_END_RE = re.compile(r"(?:^|\s)(?:[A-ZÁÉÍÓÚÑÜ]\.\s*)+$")

# Fragmento de URL (para detectar continuidad de bloques).
URL_FRAG_RE = re.compile(r"(?:https?://|www\.|doi\.org|orcid\.org)", re.IGNORECASE)

# Etiqueta de "palabras clave" al final del resumen (párrafo aparte).
KEYWORDS_LABEL_RE = re.compile(
    r"^(?:palabras\s+clave|palabras-clave|keywords?|key\s*words)\s*:",
    re.IGNORECASE,
)

# --------------------------------------------------------------------------- #
# Figuras
# --------------------------------------------------------------------------- #

FIGURE_CAPTION_RE = re.compile(
    r"^(?:Figura|Imagen|Gráfica|Gráfico|Cuadro|Mapa|Figure|Image|Graphic|Fotografía|Esquema|Diagrama)\s+\d+",
    re.IGNORECASE,
)

FIGURE_NUM_RE = re.compile(
    r"^(?:Figura|Imagen|Gráfica|Gráfico|Cuadro|Mapa|Figure|Image|Graphic|Fotografía|Esquema|Diagrama)\s+(\d+)",
    re.IGNORECASE,
)

# --------------------------------------------------------------------------- #
# Imágenes rasterizadas
# --------------------------------------------------------------------------- #

IMAGE_DPI = 300
COVER_WIDTH = 1500
SHARPEN_RADIUS = 2
SHARPEN_PERCENT = 40
SHARPEN_THRESHOLD = 2

# Páginas-lámina: páginas dominadas por una imagen (foto, escaneo, mapa,
# cuadro sinóptico) que hoy se perderían porque no tienen pie de figura
# "Figura N". La regla es conservadora: la imagen debe cubrir al menos el 30 %
# de la página y el texto restante debe ser breve y pequeño (un pie o una
# fuente), no prosa ni un encabezado.
IMAGE_PAGE_MIN_COVERAGE = 0.30
IMAGE_PAGE_MIN_IMAGE_AREA = 0.05
IMAGE_PAGE_MIN_WIDTH = 0.30
IMAGE_PAGE_MIN_HEIGHT = 0.25
IMAGE_PAGE_MAX_TEXT = 260
IMAGE_PAGE_MAX_BLOCKS = 3
IMAGE_PAGE_MAX_LINES = 3
IMAGE_PAGE_MAX_FONT_SIZE = 10.5

# Texto ALT de imágenes.
#   "always": todas las imágenes informativas llevan ALT no vacío.
#   "accessible": ALT vacío cuando el figcaption ya describe la imagen.
ALT_POLICY = "always"
ALT_MAX_CHARS = 160
ALT_MIN_WORDS = 2
ALT_DETAILS_MAX_CHARS = 800

# --------------------------------------------------------------------------- #
# Listas
# --------------------------------------------------------------------------- #

ROMAN_VALUES = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100, "D": 500, "M": 1000}

LIST_MARKERS = [
    ("decimal", re.compile(r"^\s*(\d+)[.)]\s+")),
    ("upper-alpha", re.compile(r"^\s*([A-Z])[.)]\s+")),
    ("lower-alpha", re.compile(r"^\s*([a-z])[.)]\s+")),
    ("upper-roman", re.compile(r"^\s*([IVXLCDM]+)[.)]\s+")),
    ("lower-roman", re.compile(r"^\s*([ivxlcdm]+)[.)]\s+")),
    ("bullet", re.compile(r"^\s*[•·∙▪◦‣⁃]\s*")),
]

LIST_CLASS = {
    "decimal": None,
    "upper-alpha": "upper-alpha",
    "lower-alpha": "incisos",
    "upper-roman": "upper-roman",
    "lower-roman": "lower-roman",
    "bullet": None,
}

# --------------------------------------------------------------------------- #
# Utilidades compartidas
# --------------------------------------------------------------------------- #


def slugify(text):
    """Convierte un título en un nombre de archivo seguro en minúsculas."""
    t = unicodedata.normalize("NFKD", text)
    t = "".join(c for c in t if not unicodedata.combining(c))
    t = re.sub(r"[^A-Za-z0-9]+", "-", t).strip("-").lower()
    return t or "capitulo"


# Cursivas redundantes: los spans consecutivos de un PDF producen
# </em><em>, </em> <em>, </em>, <em> o </em> ,<em> cuando la misma cursiva
# se parte en varios trozos. Se fusionan en una sola <em> conservando el
# separador (espacio y/o puntuación) que había entre ellos.
ADJACENT_EM_RE = re.compile(
    r"</em>(\s*[,.;:!?…\-–—]*\s*)<em>",
    re.IGNORECASE,
)

# <em></em> o <em> </em>: etiqueta sin contenido (o solo espacios).
EMPTY_EM_RE = re.compile(r"<em>(\s*)</em>", re.IGNORECASE)


def merge_adjacent_em(html):
    """Une etiquetas <em> consecutivas que solo difieren en el corte del PDF.

    ``<em>et </em> <em>al.</em>`` -> ``<em>et  al.</em>`` (el doble espacio es
    inocuo en HTML) y ``<em>hash</em><em>tags</em>`` -> ``<em>hashtags</em>``.
    Los espacios entre etiquetas se reducen a uno para no arrastrar saltos de
    línea del PDF.
    """
    previous = None
    while html != previous:
        previous = html
        html = ADJACENT_EM_RE.sub(
            lambda m: re.sub(r"\s+", " ", m.group(1)), html
        )
    return EMPTY_EM_RE.sub(lambda m: m.group(1), html)



# --------------------------------------------------------------------------- #
# Enlaces externos
# --------------------------------------------------------------------------- #

_EXTERNAL_A_RE = re.compile(r"<a\b[^>]*>", re.IGNORECASE)
_HTTPS_HREF_RE = re.compile(r"""href\s*=\s*["']https://""", re.IGNORECASE)
_TARGET_ATTR_RE = re.compile(
    r"""\btarget\s*=\s*(["'])[^"']*\1""", re.IGNORECASE
)
_REL_ATTR_RE = re.compile(r"""\brel\s*=\s*(["'])([^"']*)\1""", re.IGNORECASE)


def external_links_new_tab(html):
    """Añade target="_blank" y rel="noopener noreferrer" a los <a> https.

    Solo actúa sobre enlaces con ``href="https://…"``. No toca enlaces
    internos (``#…``), correos (``mailto:``) ni recursos CSS/imagen.
    """
    def _repl(match):
        tag = match.group(0)

        def _close(new_attrs):
            body = tag[:-1].rstrip()
            if body.endswith("/"):
                body = body[:-1].rstrip()
            return "%s %s>" % (body, new_attrs)

        if not _HTTPS_HREF_RE.search(tag):
            return tag

        if _TARGET_ATTR_RE.search(tag):
            tag = _TARGET_ATTR_RE.sub('target="_blank"', tag)
        else:
            tag = _close('target="_blank"')

        rel = _REL_ATTR_RE.search(tag)
        if rel:
            tokens = rel.group(2).split()
            missing = [t for t in ("noopener", "noreferrer") if t not in tokens]
            if missing:
                new_rel = " ".join(tokens + missing)
                tag = (
                    tag[: rel.start(2)] + new_rel + tag[rel.end(2):]
                )
        else:
            tag = _close('rel="noopener noreferrer"')

        return tag

    return _EXTERNAL_A_RE.sub(_repl, html)


def filename_from_doi(doi):
    """Convierte '10.52501/cc.401.01' en 'cc.401.01.html'."""
    stem = doi_rest(doi)
    stem = stem.replace("/", "-")
    stem = DOI_SANITIZE_RE.sub("-", stem).strip("-")
    return stem + ".html"
