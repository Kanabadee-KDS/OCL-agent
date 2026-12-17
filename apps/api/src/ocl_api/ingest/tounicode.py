"""MIG-3b: give back the Thai characters a PDF's ToUnicode tables lost.

Nine of the customer's 60 books read as "หนBวยกิต" / "ข6อมูล": the vowel and tone marks
drawn in their raised or shifted forms (the glyphs fonts keep at U+F700..F71A) either have
no ToUnicode entry, so the text layer falls back to the raw font code ("B", "6"), or an
entry naming an unrelated character. The glyph itself is intact, so each font code is
taken to its glyph id and the glyph is identified by its outline against a table built
from the full TH SarabunPSK / TH Sarabun New fonts (`tools/build_glyph_outlines.py`).
Entries are added, in memory only (the file on disk is untouched), when:

- a code has no entry and its glyph is known,
- the known glyph is a Thai character (shifted forms count) and the entry is neither Thai
  nor blank: an ASCII or Latin-1 letter standing in for a Thai mark, or
- the known glyph is the nikhahit and the entry is blank (MIG-3b-4).

Word draws "ำ" as a nikhahit glyph and a sara aa glyph and maps the nikhahit to a space. The
sara aa glyph maps to "ำ" in some files (which read right) and to "า" in others (92 fonts in
26 of the 60 books), which read "การท างาน". The nikhahit is drawn, never a space, so it
becomes "ํ" and `glyphs.map_thai_pua` joins "ํ" + "า" / "ํ" + "ำ" into one "ำ" wherever the
reader takes text. Other Thai or blank entries are never touched. New entries are appended to
the font's own CMap, which keeps every entry this module cannot parse; the last mapping
of a code wins. They carry the standard Thai character (shifted forms mapped as in
`glyphs.THAI_PUA`). Fonts whose outlines are not in the table (BrowalliaNew in two books)
are left as they are.
"""

from __future__ import annotations

import functools
import json
import re
import struct
from pathlib import Path

import pymupdf

from ocl_api.ingest import ttf
from ocl_api.ingest.glyphs import map_thai_pua

OUTLINES_FILE = Path(__file__).with_name("glyph_outlines.json")
NIKHAHIT = "\u0e4d"
_SECTION = re.compile(r"begin(bfchar|bfrange)(.*?)end\1", re.S)
_PAIR = re.compile(r"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]*)>")
_RANGE = re.compile(r"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>")
_RANGE_ARRAY = re.compile(r"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>\s*\[([^\]]*)\]")
_HEX = re.compile(r"<([0-9A-Fa-f]*)>")
_CODESPACE = re.compile(r"begincodespacerange\s*<([0-9A-Fa-f]+)>")
_REF = re.compile(r"^\[?\s*(\d+) 0 R")
_ERRORS = (ValueError, IndexError, KeyError, struct.error, RuntimeError, pymupdf.mupdf.FzErrorBase)


@functools.cache
def outline_table() -> dict[str, int]:
    """Outline hash -> code point (see tools/build_glyph_outlines.py)."""
    if not OUTLINES_FILE.is_file():
        return {}
    return json.loads(OUTLINES_FILE.read_text(encoding="utf-8"))["outlines"]


def _utf16(hexstr: str) -> str:
    return bytes.fromhex(hexstr).decode("utf-16-be", "replace")


def parse_cmap(text: str) -> tuple[dict[int, str], int]:
    """ToUnicode CMap -> ({code: text}, bytes per code). Later entries win, as in MuPDF."""
    out: dict[int, str] = {}
    m = _CODESPACE.search(text)
    width = max(1, len(m.group(1)) // 2) if m else 1
    for kind, body in _SECTION.findall(text):
        if kind == "bfchar":
            for src, dst in _PAIR.findall(body):
                out[int(src, 16)] = _utf16(dst)
            continue
        for a, b, items in _RANGE_ARRAY.findall(body):
            codes = range(int(a, 16), int(b, 16) + 1)
            for code, dst in zip(codes, _HEX.findall(items), strict=False):
                out[code] = _utf16(dst)
        for a, b, dst in _RANGE.findall(body):
            first = _utf16(dst)
            for i, code in enumerate(range(int(a, 16), int(b, 16) + 1)):
                out[code] = first[:-1] + chr(ord(first[-1]) + i) if first else ""
    return out, width


def append_entries(cmap: str, entries: dict[int, str], width: int) -> str | None:
    """`cmap` with bfchar blocks for `entries` added before its `endcmap` (None: no endcmap)."""
    at = cmap.rfind("endcmap")
    if at < 0:
        return None
    items = sorted(entries.items())
    blocks = []
    for i in range(0, len(items), 100):  # a bfchar block holds at most 100 entries
        chunk = items[i : i + 100]
        lines = "".join(
            f"<{code:0{2 * width}X}> <{text.encode('utf-16-be').hex().upper()}>\n"
            for code, text in chunk
        )
        blocks.append(f"{len(chunk)} beginbfchar\n{lines}endbfchar\n")
    return cmap[:at] + "".join(blocks) + cmap[at:]


def _ref(value: tuple[str, str]) -> int | None:
    kind, text = value
    if kind not in ("xref", "array"):
        return None
    m = _REF.match(text.strip())
    return int(m.group(1)) if m else None


def _codes_to_glyphs(doc: pymupdf.Document, xref: int, buf: bytes, n_glyphs: int) -> dict[int, int]:
    """Font code -> glyph id: the font's own cmap for simple TrueType fonts, the identity
    for CID fonts with Identity encoding and CIDToGIDMap. Anything else: {} (not repaired)."""
    subtype = doc.xref_get_key(xref, "Subtype")[1]
    if subtype == "/TrueType":
        tables = ttf.cmaps(buf)
        if (1, 0) in tables:
            return tables[(1, 0)]
        # symbol fonts list their codes at U+F000 + code
        return {code & 0xFF: g for code, g in tables.get((3, 0), {}).items()}
    if subtype != "/Type0":
        return {}
    if doc.xref_get_key(xref, "Encoding")[1] not in ("/Identity-H", "/Identity-V"):
        return {}
    descendants = doc.xref_get_key(xref, "DescendantFonts")
    child = _ref(descendants)
    if child is not None:
        kind, value = doc.xref_get_key(child, "CIDToGIDMap")
        identity = kind == "null" or value == "/Identity"
    else:  # descendant written inline
        inline = descendants[1].replace(" ", "")
        identity = "CIDToGIDMap" not in inline or "/CIDToGIDMap/Identity" in inline
    return {g: g for g in range(n_glyphs)} if identity else {}


def _is_thai(ch: str) -> bool:
    return "฀" <= ch <= "๿"


def _stands_in(current: str) -> bool:
    """An entry that cannot be a Thai glyph's own: neither Thai nor blank."""
    return bool(current.strip()) and not any(_is_thai(c) for c in current)


def _repair_font(doc: pymupdf.Document, xref: int, table: dict[str, int]) -> int:
    if doc.xref_get_key(xref, "Type")[1] != "/Font":
        return 0
    if doc.xref_get_key(xref, "Subtype")[1] not in ("/TrueType", "/Type0"):
        return 0
    tu_xref = _ref(doc.xref_get_key(xref, "ToUnicode"))
    if tu_xref is None:
        return 0
    buf = doc.extract_font(xref)[3]
    if not buf or not ttf.is_truetype(buf):
        return 0
    glyphs = ttf.glyphs(buf)
    cmap = doc.xref_stream(tu_xref).decode("latin-1")
    have, width = parse_cmap(cmap)
    fixes: dict[int, str] = {}
    for code, gid in _codes_to_glyphs(doc, xref, buf, len(glyphs)).items():
        if gid >= len(glyphs) or code >= 256**width:
            continue
        h = ttf.outline_hash(glyphs[gid])
        cp = table.get(h) if h else None
        if cp is None:
            continue
        ch = map_thai_pua(chr(cp))
        current = have.get(code)
        if (
            current is None
            or (_is_thai(ch) and _stands_in(current))
            or (ch == NIKHAHIT and not current.strip())
        ):
            fixes[code] = ch
    if not fixes:
        return 0
    text = append_entries(cmap, fixes, width)
    if text is None:
        return 0
    doc.update_stream(tu_xref, text.encode("latin-1"))
    return len(fixes)


def repair_tounicode(doc: pymupdf.Document, table: dict[str, int] | None = None) -> int:
    """Add, in memory, the ToUnicode entries that lost Thai characters. Call it before
    reading any page. Returns the number of font codes fixed (0 for healthy files)."""
    table = outline_table() if table is None else table
    if not table:
        return 0
    fixed = 0
    for xref in range(1, doc.xref_length()):
        try:
            fixed += _repair_font(doc, xref, table)
        except _ERRORS:
            continue  # a malformed font stays as it is: the text reads as it did before
    return fixed
