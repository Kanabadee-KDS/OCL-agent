r"""MIG-3b: build ocl_api/ingest/glyph_outlines.json from full TrueType font files.

    C=~/Library/Group\ Containers/UBF8T346G9.Office/FontCache/4/CloudFonts
    uv run python tools/build_glyph_outlines.py ~/Library/Fonts/THSarabun*.ttf \
        "$C"/{"Browallia New",BrowalliaUPC,AngsanaUPC,EucrosiaUPC}/*.ttf

(the second set: Microsoft's Thai fonts as Office for Mac downloads them; the fonts are only
read here, never copied into the repo). Every glyph the font's Unicode cmap names, or a GSUB
single substitution reaches from such a glyph, is keyed by the hash of its outline
(`ttf.outline_hash`). An outline that two fonts or two code points share is kept only when
they agree after shifted Thai marks are mapped to the standard character; otherwise it is
dropped, so the repair never has to choose. Only font names (not file paths) are written.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import pymupdf

from ocl_api.ingest import ttf
from ocl_api.ingest.glyphs import map_thai_pua
from ocl_api.ingest.tounicode import OUTLINES_FILE

# what the shifted Thai glyphs (U+F700-F71A) stand for, and the digits Browallia New redraws
SHIFTABLE = frozenset(map_thai_pua(chr(c)) for c in range(0xF700, 0xF71B)) | set("0123456789")


def outlines_of(buf: bytes) -> dict[str, set[str]]:
    tables = ttf.cmaps(buf)
    unicode_map = tables.get((3, 1)) or tables.get((0, 3)) or {}
    glyph_to_cp: dict[int, set[int]] = {}
    for cp, gid in unicode_map.items():
        if cp >= 0x20:
            glyph_to_cp.setdefault(gid, set()).add(cp)
    # a glyph the cmap does not name draws the character of the glyph it replaces in a GSUB
    # single substitution (Browallia New's lowered tone marks); chains of them are followed.
    # Only for characters that fonts redraw in another position (SHIFTABLE): a substitution
    # can also give a piece of a character (TH Sarabun swaps sara am for its tail part)
    subs = ttf.single_substitutions(buf)
    unnamed = {g: srcs for g, srcs in subs.items() if g not in glyph_to_cp}
    changed = True
    while changed:
        changed = False
        for g, srcs in unnamed.items():
            cps = {
                cp
                for s in srcs
                for cp in glyph_to_cp.get(s, set())
                if map_thai_pua(chr(cp)) in SHIFTABLE
            }
            if cps - glyph_to_cp.get(g, set()):
                glyph_to_cp.setdefault(g, set()).update(cps)
                changed = True
    out: dict[str, set[str]] = {}
    for gid, glyph in enumerate(ttf.glyphs(buf)):
        h = ttf.outline_hash(glyph)
        if h and gid in glyph_to_cp:
            out.setdefault(h, set()).update(map_thai_pua(chr(cp)) for cp in glyph_to_cp[gid])
    return out


def build(paths: list[Path]) -> dict:
    merged: dict[str, set[str]] = {}
    fonts = []
    for p in paths:
        buf = p.read_bytes()
        if not ttf.is_truetype(buf):
            print(f"skip (not TrueType): {p.name}", file=sys.stderr)
            continue
        fonts.append(pymupdf.Font(fontbuffer=buf).name)
        for h, chars in outlines_of(buf).items():
            merged.setdefault(h, set()).update(chars)
    outlines = {h: ord(next(iter(c))) for h, c in sorted(merged.items()) if len(c) == 1}
    return {
        "built_by": "tools/build_glyph_outlines.py",
        "fonts": sorted(fonts),
        "dropped_ambiguous": sum(1 for c in merged.values() if len(c) > 1),
        "outlines": outlines,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("fonts", nargs="+", type=Path)
    ap.add_argument("--out", type=Path, default=OUTLINES_FILE)
    args = ap.parse_args(argv)
    data = build(args.fonts)
    args.out.write_text(json.dumps(data, ensure_ascii=False, indent=0) + "\n", encoding="utf-8")
    thai = sum(1 for cp in data["outlines"].values() if 0x0E00 <= cp <= 0x0E7F)
    print(
        f"{args.out}: {len(data['outlines'])} outlines ({thai} Thai) from {len(data['fonts'])} "
        f"fonts, {data['dropped_ambiguous']} ambiguous dropped"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
