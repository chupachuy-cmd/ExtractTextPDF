"""Detección de versalitas por glifos ``.sc`` extraída de ``normalizer``."""

from __future__ import annotations

from pdf_page_utils import clear_page_cache, mupdf_quiet


_sc_gid_cache = {}


def clear_sc_cache():
    """Limpia las cachés de página y de GIDs '.sc' de un PDF nuevo."""
    _sc_gid_cache.clear()
    clear_page_cache()


def _read_index(buf, pos):
    """Lee una estructura CFF INDEX y devuelve (nueva_pos, [entradas])."""
    count = int.from_bytes(buf[pos:pos + 2], "big")
    pos += 2
    if count == 0:
        return pos, []
    off_size = buf[pos]
    pos += 1
    raw = buf[pos:pos + (count + 1) * off_size]
    pos += (count + 1) * off_size
    offsets = [int.from_bytes(raw[i * off_size:(i + 1) * off_size], "big") for i in range(count + 1)]
    base = pos
    entries = [buf[base + offsets[i] - 1:base + offsets[i + 1] - 1] for i in range(count)]
    return base + offsets[-1] - 1, entries


def _cff_dict(data):
    """Parsea un DICT CFF (Top DICT) en {operador: [operandos]}."""
    out = {}
    operands = []
    i = 0
    n = len(data)
    while i < n:
        b0 = data[i]
        if b0 == 12:
            op = (12, data[i + 1])
            i += 2
        elif b0 <= 21:
            op = b0
            i += 1
        else:
            if 32 <= b0 <= 246:
                v = b0 - 139
                i += 1
            elif 247 <= b0 <= 250:
                v = (b0 - 247) * 256 + data[i + 1] + 108
                i += 2
            elif 251 <= b0 <= 254:
                v = -(b0 - 251) * 256 - data[i + 1] - 108
                i += 2
            elif b0 == 28:
                v = int.from_bytes(data[i + 1:i + 3], "big", signed=True)
                i += 3
            elif b0 == 29:
                v = int.from_bytes(data[i + 1:i + 5], "big", signed=True)
                i += 5
            elif b0 == 30:
                j = i + 1
                while j < n:
                    b = data[j]
                    if (b & 0x0F) == 0x0F or (b >> 4) == 0x0F:
                        j += 1
                        break
                    j += 1
                v = 0
                i = j
            else:
                raise ValueError("byte DICT inválido: %d" % b0)
            operands.append(v)
            continue
        out[op] = operands
        operands = []
    return out


def _cff_sc_gids(buf):
    """Conjunto de GIDs con nombre de glifo terminado en '.sc' (fuente CFF)."""
    pos = buf[2]  # hdrSize
    pos, _name = _read_index(buf, pos)
    pos, top = _read_index(buf, pos)
    pos, strings = _read_index(buf, pos)
    _pos, _gsubr = _read_index(buf, pos)

    td = _cff_dict(top[0])
    charset_off = td.get(15)
    charstrings_off = td.get(17)
    if charset_off is None or charstrings_off is None:
        return set()

    _pos, charstrings = _read_index(buf, charstrings_off[0])
    n_glyphs = len(charstrings)

    fmt = buf[charset_off[0]]
    pos = charset_off[0] + 1
    sids = []
    if fmt == 0:
        for _ in range(n_glyphs - 1):
            sids.append(int.from_bytes(buf[pos:pos + 2], "big"))
            pos += 2
    elif fmt == 1:
        while len(sids) < n_glyphs - 1:
            first = int.from_bytes(buf[pos:pos + 2], "big")
            pos += 2
            n_left = buf[pos]
            pos += 1
            sids.extend(range(first, first + n_left + 1))
    elif fmt == 2:
        while len(sids) < n_glyphs - 1:
            first = int.from_bytes(buf[pos:pos + 2], "big")
            pos += 2
            n_left = int.from_bytes(buf[pos:pos + 2], "big")
            pos += 2
            sids.extend(range(first, first + n_left + 1))
    else:
        return set()

    sc_gids = set()
    for gid, sid in enumerate(sids, start=1):
        # SIDs 391+ son las cadenas propias del String INDEX.
        if sid >= 391:
            idx = sid - 391
            if idx < len(strings) and strings[idx].endswith(b".sc"):
                sc_gids.add(gid)
    return sc_gids


def _font_sc_gids(doc, xref):
    """GIDs versalita ('.sc') de una fuente CFF, cacheados por (id(doc), xref)."""
    key = (id(doc), xref)
    if key in _sc_gid_cache:
        return _sc_gid_cache[key]
    gids = set()
    try:
        with mupdf_quiet():
            font_data = doc.extract_font(xref)
        gids = _cff_sc_gids(font_data[3])
    except Exception:  # noqa: BLE001
        gids = set()
    _sc_gid_cache[key] = gids
    return gids


def _page_sc_bboxes(page):
    """Bboxes (x0,x1 redondeados) de los glifos '.sc' (versalitas serif) de la página."""
    doc = getattr(page, "parent", None)
    if doc is None:
        return frozenset()

    try:
        font_list = page.get_fonts()
    except Exception:  # noqa: BLE001
        return frozenset()

    fonts = {}
    for xref, ext, _ftype, basefont, _ref, _enc in font_list:
        if ext != "cff":
            continue
        key = basefont.split("+")[-1]
        if key in fonts:
            continue
        gids = _font_sc_gids(doc, xref)
        if gids:
            fonts[key] = gids
    if not fonts:
        return frozenset()

    try:
        with mupdf_quiet():
            text_traces = list(page.get_texttrace())
    except Exception:  # noqa: BLE001
        # La detección de versalitas es una mejora tipográfica: si MuPDF no
        # puede leer la traza por una fuente dañada, se sigue sin ellas.
        return frozenset()

    result = set()
    for t in text_traces:
        gids = fonts.get(t.get("font", ""))
        if not gids:
            continue
        for code, gid, _origin, bbox in t.get("chars", []):
            if chr(code).islower() and gid in gids:
                result.add((round(bbox[0], 1), round(bbox[2], 1)))
    return frozenset(result)


