"""MIG-3b: ToUnicode repair (glyphs identified by outline) and the TrueType reader under it."""

from __future__ import annotations

import importlib.util
import json
import struct
from pathlib import Path

import pymupdf
import pytest

from ocl_api.ingest import ttf
from ocl_api.ingest.tounicode import (
    OUTLINES_FILE,
    append_entries,
    outline_table,
    parse_cmap,
    repair_tounicode,
)


@pytest.fixture(scope="module")
def font_buf() -> bytes:
    # MuPDF's built-in fallback font is a full TrueType font: no font file needed on the machine
    buf = pymupdf.Font("cjk").buffer
    assert ttf.is_truetype(buf)
    return bytes(buf)


def _gid(buf: bytes, ch: str) -> int:
    return ttf.cmaps(buf)[(3, 1)][ord(ch)]


def test_ttf_reader_finds_glyphs_through_the_unicode_cmap(font_buf: bytes) -> None:
    glyphs = ttf.glyphs(font_buf)
    a, b = _gid(font_buf, "a"), _gid(font_buf, "b")
    assert glyphs[a] and glyphs[b]
    ha, hb = ttf.outline_hash(glyphs[a]), ttf.outline_hash(glyphs[b])
    assert ha and hb and ha != hb and len(ha) == 16
    assert ttf.outline_hash(glyphs[_gid(font_buf, " ")]) is None  # blank glyph


def test_outline_key_ignores_hinting_instructions() -> None:
    def glyph(instructions: bytes) -> bytes:
        head = struct.pack(">hhhhh", 1, 0, 0, 10, 10) + struct.pack(">H", 2)  # 1 contour, 3 points
        flags_coords = bytes([1, 1, 1]) + struct.pack(">hhh", 0, 10, 0) + struct.pack(">hhh", 0, 0, 10)  # fmt: skip
        return head + struct.pack(">H", len(instructions)) + instructions + flags_coords

    assert ttf.outline_key(glyph(b"")) == ttf.outline_key(glyph(b"\xb0\x01\x2c"))
    assert ttf.outline_hash(glyph(b"")) == ttf.outline_hash(glyph(b"\x00\x00\x00\x00"))


def test_parse_cmap_reads_every_form_and_appended_entries_win() -> None:
    cmap = (
        "1 begincodespacerange <0000> <FFFF> endcodespacerange\n"
        "2 beginbfchar <0001> <0E01> <0002> <0041> endbfchar\n"
        "2 beginbfrange <0010> <0012> <0E10> <0020> <0021> [<0E48> <0E49>] endbfrange\n"
        "endcmap\nCMapName currentdict /CMap defineresource pop\n"
    )
    have, width = parse_cmap(cmap)
    assert width == 2
    assert have == {1: "ก", 2: "A", 0x10: "ฐ", 0x11: "ฑ", 0x12: "ฒ", 0x20: "่", 0x21: "้"}
    out = append_entries(cmap, {2: "ข", 0x30: "ค"}, width)
    assert out is not None and out.index("<0002> <0E02>") < out.index("endcmap")
    assert parse_cmap(out)[0] == {**have, 2: "ข", 0x30: "ค"}
    assert append_entries("no end here", {1: "x"}, 1) is None


def _pdf_with_tounicode(buf: bytes, text: str, entries: dict[str, str]) -> bytes:
    """A PDF showing `text` in the font, its ToUnicode cut down to `entries` (char -> text)."""
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_font(fontname="F0", fontbuffer=buf)
    page.insert_text((72, 72), text, fontname="F0", fontsize=20)
    doc = pymupdf.open("pdf", doc.tobytes())
    xref = doc.get_page_fonts(0)[0][0]
    tu = int(doc.xref_get_key(xref, "ToUnicode")[1].split()[0])
    lines = "".join(
        f"<{_gid(buf, ch):04X}> <{v.encode('utf-16-be').hex().upper()}>\n"
        for ch, v in entries.items()
    )
    cmap = (
        "/CIDInit /ProcSet findresource begin\n12 dict begin\nbegincmap\n"
        "/CMapName /T def\n/CMapType 2 def\n1 begincodespacerange\n<0000> <FFFF>\n"
        f"endcodespacerange\n{len(entries)} beginbfchar\n{lines}endbfchar\n"
        "endcmap\nCMapName currentdict /CMap defineresource pop\nend\nend\n"
    )
    doc.update_stream(tu, cmap.encode("latin-1"))
    return doc.tobytes()


def test_repair_fills_missing_codes_and_replaces_stand_ins_but_keeps_thai(font_buf: bytes) -> None:
    glyphs = ttf.glyphs(font_buf)
    h = {ch: ttf.outline_hash(glyphs[_gid(font_buf, ch)]) for ch in "Bab"}
    # "B" has a Thai entry: kept even though the table says otherwise. "a" has a stand-in
    # letter: replaced (the table's shifted mai ek becomes the standard one). "b" has no
    # entry at all: filled.
    data = _pdf_with_tounicode(font_buf, "Bab", {"B": "ค", "a": "Z"})
    table = {h["B"]: 0x0E02, h["a"]: 0xF70A, h["b"]: ord("b")}

    with pymupdf.open("pdf", data) as doc:
        before = doc[0].get_text().strip()
    assert before.startswith("คZ") and "b" not in before

    with pymupdf.open("pdf", data) as doc:
        assert repair_tounicode(doc, table) == 2
        assert doc[0].get_text().strip() == "ค่b"

    with pymupdf.open("pdf", data) as doc:  # a table that knows nothing changes nothing
        assert repair_tounicode(doc, {}) == 0
        assert doc[0].get_text().strip() == before


def test_repair_gives_a_blank_nikhahit_back_and_the_reader_joins_sara_am(font_buf: bytes) -> None:
    from ocl_api.ingest.glyphs import map_thai_pua

    # MIG-3b-4: Word maps the nikhahit glyph of "ำ" to a space; "a" plays the nikhahit, "b"
    # the sara aa. A blank entry on any other known glyph ("c") stays blank.
    glyphs = ttf.glyphs(font_buf)
    h = {ch: ttf.outline_hash(glyphs[_gid(font_buf, ch)]) for ch in "Tabc"}
    data = _pdf_with_tounicode(font_buf, "Tabc", {"T": "ท", "a": " ", "b": "า", "c": " "})
    table = {h["a"]: 0x0E4D, h["b"]: 0x0E32, h["c"]: 0x0E01, h["T"]: 0x0E17}

    with pymupdf.open("pdf", data) as doc:
        assert map_thai_pua(doc[0].get_text()).startswith("ท า")
    with pymupdf.open("pdf", data) as doc:
        assert repair_tounicode(doc, table) == 1
        assert map_thai_pua(doc[0].get_text()).strip() == "ทำ"


def test_bundled_outline_table_holds_standard_thai(tmp_path: Path) -> None:
    table = outline_table()
    thai = [cp for cp in table.values() if 0x0E00 <= cp <= 0x0E7F]
    assert len(thai) > 300
    assert 0x0E48 in thai and 0x0E49 in thai  # mai ek, mai tho (and their shifted forms)
    assert not [cp for cp in table.values() if 0xF700 <= cp <= 0xF71F]
    # MIG-3b-3: Microsoft's Thai fonts too (their lowered marks come from GSUB)
    fonts = json.loads(OUTLINES_FILE.read_text(encoding="utf-8"))["fonts"]
    assert {"Browallia New Regular", "Browallia New Bold", "AngsanaUPC Regular"} <= set(fonts)


def test_build_tool_keys_outlines_by_hash(font_buf: bytes, tmp_path: Path) -> None:
    tool = Path(__file__).resolve().parents[3] / "tools" / "build_glyph_outlines.py"
    spec = importlib.util.spec_from_file_location("build_glyph_outlines", tool)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    f = tmp_path / "font.ttf"
    f.write_bytes(font_buf)
    data = mod.build([f])
    a = ttf.outline_hash(ttf.glyphs(font_buf)[_gid(font_buf, "A")])
    assert data["outlines"][a] == ord("A")
    assert data["fonts"] == ["Droid Sans Fallback Regular"]
    assert str(tmp_path) not in str(data)  # font names only, never paths


def _gsub_font(lookups: list[bytes]) -> bytes:
    """A font holding only a GSUB table whose LookupList is `lookups` (each a Lookup table
    with its subtables appended, offsets relative to the Lookup)."""
    lookup_list = struct.pack(">H", len(lookups))
    at = 2 + 2 * len(lookups)
    for lk in lookups:
        lookup_list += struct.pack(">H", at)
        at += len(lk)
    gsub = struct.pack(">HHHHH", 1, 0, 0, 0, 10) + lookup_list + b"".join(lookups)
    header = b"\x00\x01\x00\x00" + struct.pack(">HHHH", 1, 16, 0, 0)
    return header + struct.pack(">4sIII", b"GSUB", 0, 28, len(gsub)) + gsub


def _lookup(kind: int, sub: bytes) -> bytes:
    return struct.pack(">HHHH", kind, 0, 1, 8) + sub


def test_single_substitutions_read_both_formats_and_extensions() -> None:
    cov12 = struct.pack(">HHH", 1, 2, 10) + struct.pack(">H", 12)  # coverage format 1: 10, 12
    # format 1: +190 (Browallia: mai ek 10 -> lowered mai ek 200)
    fmt1 = struct.pack(">HHh", 1, 6, 190) + cov12
    # format 2: explicit outputs; coverage format 2: range 30..31
    cov_range = struct.pack(">HHHHH", 2, 1, 30, 31, 0)
    fmt2 = struct.pack(">HHH", 2, 10, 2) + struct.pack(">HH", 344, 345) + cov_range
    # type 7 extension wrapping a format 1 subtable (-1: 50 -> 49)
    inner = struct.pack(">HHh", 1, 6, -1) + struct.pack(">HHH", 1, 1, 50)
    ext = struct.pack(">HHI", 1, 1, 8) + inner
    ligature = struct.pack(">HH", 1, 6) + struct.pack(">HHH", 1, 1, 77)  # type 4: skipped
    buf = _gsub_font([_lookup(1, fmt1), _lookup(1, fmt2), _lookup(7, ext), _lookup(4, ligature)])

    assert ttf.single_substitutions(buf) == {
        200: {10}, 202: {12}, 344: {30}, 345: {31}, 49: {50},
    }  # fmt: skip
    assert ttf.single_substitutions(_gsub_font([]).replace(b"GSUB", b"XXXX")) == {}


def test_build_tool_names_glyphs_reached_only_through_gsub(monkeypatch, font_buf: bytes) -> None:
    tool = Path(__file__).resolve().parents[3] / "tools" / "build_glyph_outlines.py"
    spec = importlib.util.spec_from_file_location("build_glyph_outlines", tool)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    glyphs = ttf.glyphs(font_buf)
    a, b, c, d, one, am, tail = (_gid(font_buf, ch) for ch in "abcdxyz")
    # glyph a = mai ek (in the cmap); b replaces a, c replaces b (a chain), d replaces both
    # a and the digit glyph: two characters, so it is left out of the table. tail replaces
    # sara am, which fonts never redraw whole elsewhere (TH Sarabun: only its tail part)
    cmap = {0x0E48: a, 0x31: one, 0x0E33: am}
    monkeypatch.setattr(mod.ttf, "cmaps", lambda buf: {(3, 1): cmap})
    subs = {b: {a}, c: {b}, d: {a, one}, tail: {am}}
    monkeypatch.setattr(mod.ttf, "single_substitutions", lambda buf: subs)
    out = mod.outlines_of(font_buf)
    h = {g: ttf.outline_hash(glyphs[g]) for g in (a, b, c, d, tail)}
    assert out[h[a]] == out[h[b]] == out[h[c]] == {"\u0e48"}
    assert out[h[d]] == {"\u0e48", "1"}
    assert h[tail] not in out
