"""Detección de palabras sueltas en otro idioma mediante diccionarios.

Esta capa no conoce lxml ni el DOM: recibe un texto plano, lo divide en
palabras y devuelve segmentos ``(texto, idioma | None)``. El etiquetador de
``language_tagger.py`` se encarga de insertar los ``<span lang="...">`` o de
poner el atributo en el elemento inline cuando corresponde.

Reglas principales:

* una palabra del diccionario base nunca se etiqueta;
* una palabra suelta solo se etiqueta si aparece en un único idioma candidato
  y supera los umbrales de frecuencia;
* varias palabras contiguas se agrupan y, si su intersección deja un solo
  idioma, se etiqueta el grupo completo («machine learning» → ``en``);
* nombres propios, siglas, URLs, correos, fórmulas y palabras ignoradas se
  descartan.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from functools import lru_cache
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # pragma: no cover
    from dictionary_manager import Lexicon

try:  # Frecuencia de uso: opcional, mejora mucho la precisión de palabras sueltas.
    from wordfreq import available_languages as _wf_languages
    from wordfreq import zipf_frequency as _zipf_frequency

    _WF_LANGUAGES = frozenset(_wf_languages())
except Exception:  # noqa: BLE001
    _zipf_frequency = None  # type: ignore[assignment]
    _WF_LANGUAGES = frozenset()

MAX_FREQUENCY_CACHE = 100_000


# Palabras con apóstrofo o guion interno: "don't", "e-learning".
TOKEN_RE = re.compile(r"[^\W\d_]+(?:[’'\-][^\W\d_]+)*", re.UNICODE)

# URLs, correos y DOI: se enmascaran antes de tokenizar para que no se
# etiqueten trozos como "example" o "paper".
NOISE_RE = re.compile(
    r"(?:https?://|www\.|doi\.org|orcid\.org|10\.\d{4,9}/)\S+"
    r"|\S+@\S+\.\S+",
    re.IGNORECASE,
)

# Separación admitida dentro de un grupo: espacios, comas, punto y coma,
# comillas, paréntesis y guiones. Un punto, signo de cierre de frase o cifra
# corta el grupo.
GAP_RE = re.compile(r"^[\s,;:·•\-–—/&()\[\]{}\"'“”‘’«»]*$")

CLAUSE_END = frozenset(".!?…:;")
OPENERS = frozenset("“”\"'«»([{")


@dataclass(frozen=True)
class WordRules:
    """Umbrales y exclusiones para la pasada léxica."""

    min_len: int = 3
    min_run: int = 1
    tag_capitalized: bool = False
    tag_all_caps: bool = False
    ignore_words: frozenset[str] = frozenset()
    # Cada palabra debe existir en el idioma candidato con una frecuencia
    # mínima y una ventaja sobre el idioma base. Es lo que evita etiquetar
    # términos técnicos raros o palabras solo presentes en otro diccionario.
    use_frequency: bool = True
    min_freq: float = 3.0
    freq_margin: float = 1.0
    capitalized_freq_margin: float = 1.5
    skip_tables: bool = True
    skip_italic_names: bool = True


@dataclass(frozen=True)
class Token:
    text: str
    start: int
    end: int


@dataclass
class LexicalResult:
    segments: list[tuple[str, str | None]] = field(default_factory=list)
    checked: int = 0
    tagged: int = 0

    @property
    def changed(self) -> bool:
        return bool(self.segments)


def tokenize(text: str) -> list[Token]:
    """Tokens con posición, ignorando URLs, correos y DOI."""
    if not text:
        return []
    chars = list(text)
    for match in NOISE_RE.finditer(text):
        for index in range(match.start(), match.end()):
            if not chars[index].isspace():
                chars[index] = " "
    masked = "".join(chars)
    return [
        Token(match.group(0), match.start(), match.end())
        for match in TOKEN_RE.finditer(masked)
    ]


def _sentence_start(text: str, start: int) -> bool:
    index = start - 1
    while index >= 0 and (text[index].isspace() or text[index] in OPENERS):
        index -= 1
    if index < 0:
        return True
    return text[index] in CLAUSE_END


def _next_word_is_capital(text: str, end: int) -> bool:
    index = end
    while index < len(text) and text[index].isspace():
        index += 1
    return index < len(text) and text[index].isupper()


def _looks_like_citation(text: str, start: int, end: int) -> bool:
    tail = text[end:end + 14]
    if re.match(r"\s*\(\s*(?:19|20)\d{2}\s*\)", tail):
        return True
    if re.match(r"\s*,\s*[A-Z]\.", tail):
        return True
    before = text[max(0, start - 2):start].rstrip()
    return bool(
        before.endswith("(")
        and re.match(r"\s*,\s*(?:19|20)\d{2}", tail)
    )


@lru_cache(maxsize=MAX_FREQUENCY_CACHE)
def _word_frequency(word: str, language: str) -> float:
    """Zipf de la palabra; para compuestos usa el componente menos frecuente."""
    value = word.lower()
    score = float(_zipf_frequency(value, language))
    if score == 0.0 and ("-" in value or "’" in value or "'" in value):
        parts = [
            part for part in re.split(r"[-’']", value) if part
        ]
        scores = [
            float(_zipf_frequency(part, language)) for part in parts
        ]
        if scores:
            score = min(scores)
    return score


def clear_frequency_cache() -> None:
    """Vacía la caché de frecuencias (pruebas o cambio de configuración)."""
    _word_frequency.cache_clear()


def _frequency_ok(
    word: str,
    language: str,
    base_lang: str,
    rules: WordRules,
    *,
    required_margin: float | None = None,
) -> bool:
    if not rules.use_frequency or _zipf_frequency is None:
        return True
    code = (language or "").split("-")[0].lower()
    base = (base_lang or "").split("-")[0].lower()
    if code not in _WF_LANGUAGES or base not in _WF_LANGUAGES:
        # Sin datos de frecuencia para algún idioma: no se descarta.
        return True
    candidate = _word_frequency(word, code)
    baseline = _word_frequency(word, base)
    margin = rules.freq_margin if required_margin is None else required_margin
    return (
        candidate >= rules.min_freq
        and (candidate - baseline) >= margin
    )


def _eligible(
    token: Token,
    text: str,
    lexicon: "Lexicon",
    rules: WordRules,
    ignore: frozenset[str],
) -> bool:
    value = token.text
    if len(value) < rules.min_len:
        return False
    lowered = value.lower()
    if lowered in ignore or lexicon.is_ignored(value):
        return False
    if value.isupper() and len(value) > 1 and not rules.tag_all_caps:
        # Siglas: NASA, ONU, ISBN.
        return False
    if not value.isupper() and any(ch.isupper() for ch in value[1:]):
        # Nombres con mayúscula interna: iPhone, McDonald.
        return False
    if value[0].isupper():
        if lexicon.is_proper_noun(value):
            return False
        if _looks_like_citation(text, token.start, token.end):
            # «Porter (1990)», «Porter, M. E.»: autor de una cita.
            return False
        if _next_word_is_capital(text, token.end):
            # «Lise Meitner», «New York»: secuencia de nombres propios.
            return False
        if not rules.tag_capitalized and not _sentence_start(text, token.start):
            # A mitad de frase se supone nombre propio; al inicio de frase sí
            # se comprueba contra los diccionarios.
            return False
    return True


def lexical_segments(
    text: str,
    lexicon: "Lexicon",
    rules: WordRules | None = None,
    *,
    ignore_words: frozenset[str] = frozenset(),
) -> LexicalResult:
    """Devuelve segmentos que cubren ``text`` con el idioma de las palabras.

    Un segmento con idioma es un grupo de palabras extranjeras contiguas. Las
    palabras del idioma base, las ambiguas y las desconocidas quedan sin
    etiqueta y cortan el grupo.
    """
    if not text or not getattr(lexicon, "available", False):
        return LexicalResult()
    rules = rules or WordRules()
    ignore = frozenset(word.lower() for word in rules.ignore_words)
    ignore = ignore | frozenset(word.lower() for word in ignore_words)
    tokens = tokenize(text)
    if not tokens:
        return LexicalResult()

    runs: list[tuple[int, int, str]] = []
    current: list[int] = []
    current_hits: frozenset[str] | None = None
    tagged = 0

    def flush() -> None:
        nonlocal current, current_hits, tagged
        if not current:
            return
        if (
            len(current) >= max(1, rules.min_run)
            and current_hits is not None
            and len(current_hits) == 1
        ):
            language = next(iter(current_hits))
            runs.append((current[0], current[-1], language))
            tagged += len(current)
        current = []
        current_hits = None

    for index, token in enumerate(tokens):
        if not _eligible(token, text, lexicon, rules, ignore):
            flush()
            continue
        hits = lexicon.hits(token.text)
        if not hits:
            flush()
            continue
        if rules.use_frequency:
            required_margin = (
                rules.capitalized_freq_margin
                if token.text[0].isupper()
                else rules.freq_margin
            )
            hits = frozenset(
                language
                for language in hits
                if _frequency_ok(
                    token.text,
                    language,
                    getattr(lexicon, "base_lang", ""),
                    rules,
                    required_margin=required_margin,
                )
            )
            if not hits:
                flush()
                continue
        if current:
            gap = text[tokens[current[-1]].end:token.start]
            if not GAP_RE.match(gap):
                flush()
            else:
                intersection = current_hits & hits if current_hits else frozenset()
                if intersection:
                    current.append(index)
                    current_hits = intersection
                    continue
                flush()
        current = [index]
        current_hits = hits
    flush()

    if not runs:
        return LexicalResult(checked=len(tokens), tagged=0)

    segments: list[tuple[str, str | None]] = []
    cursor = 0
    for first, last, language in runs:
        start = tokens[first].start
        end = tokens[last].end
        if start > cursor:
            segments.append((text[cursor:start], None))
        segments.append((text[start:end], language))
        cursor = end
    if cursor < len(text):
        segments.append((text[cursor:], None))
    return LexicalResult(
        segments=segments,
        checked=len(tokens),
        tagged=tagged,
    )
