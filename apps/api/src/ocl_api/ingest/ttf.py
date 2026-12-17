"""Just enough of a TrueType reader (stdlib only) to identify glyphs embedded in a PDF.

MIG-3b uses it to tell which glyph a PDF font code draws when the PDF's ToUnicode table
lost or garbled that glyph's character: the code is mapped to a glyph id through the
font's own cmap (or the identity for CID fonts), and the glyph is identified by its
outline. Hinting instructions are left out of the outline, because subsetters may drop
or rewrite them while copying the outline itself unchanged.
"""

from __future__ import annotations

import hashlib
import struct

TRUETYPE_SIGNATURES = (b"\x00\x01\x00\x00", b"true")


def is_truetype(buf: bytes) -> bool:
    return buf[:4] in TRUETYPE_SIGNATURES


def tables(buf: bytes) -> dict[str, tuple[int, int]]:
    """Table tag -> (offset, length)."""
    n = struct.unpack(">H", buf[4:6])[0]
    out = {}
    for i in range(n):
        tag, _checksum, off, length = struct.unpack(">4sIII", buf[12 + 16 * i : 28 + 16 * i])
        out[tag.decode("latin-1")] = (off, length)
    return out


def cmaps(buf: bytes) -> dict[tuple[int, int], dict[int, int]]:
    """(platform, encoding) -> {character code: glyph id}, for cmap formats 0, 4 and 6
    (the ones Word and macOS write into embedded subsets)."""
    t = tables(buf)
    if "cmap" not in t:
        return {}
    off = t["cmap"][0]
    n = struct.unpack(">H", buf[off + 2 : off + 4])[0]
    out: dict[tuple[int, int], dict[int, int]] = {}
    for i in range(n):
        pid, eid, sub = struct.unpack(">HHI", buf[off + 4 + 8 * i : off + 12 + 8 * i])
        s = off + sub
        fmt = struct.unpack(">H", buf[s : s + 2])[0]
        if fmt == 0:
            out[(pid, eid)] = {c: g for c, g in enumerate(buf[s + 6 : s + 262]) if g}
        elif fmt == 4:
            out[(pid, eid)] = _cmap4(buf, s)
        elif fmt == 6:
            first, count = struct.unpack(">HH", buf[s + 6 : s + 10])
            gids = struct.unpack(f">{count}H", buf[s + 10 : s + 10 + 2 * count])
            out[(pid, eid)] = {first + i: g for i, g in enumerate(gids) if g}
    return out


def _cmap4(buf: bytes, s: int) -> dict[int, int]:
    segx2 = struct.unpack(">H", buf[s + 6 : s + 8])[0]
    seg = segx2 // 2
    ends = struct.unpack(f">{seg}H", buf[s + 14 : s + 14 + segx2])
    starts = struct.unpack(f">{seg}H", buf[s + 16 + segx2 : s + 16 + 2 * segx2])
    deltas = struct.unpack(f">{seg}h", buf[s + 16 + 2 * segx2 : s + 16 + 3 * segx2])
    ro_at = s + 16 + 3 * segx2
    range_offsets = struct.unpack(f">{seg}H", buf[ro_at : ro_at + segx2])
    out = {}
    for k in range(seg):
        for c in range(starts[k], ends[k] + 1):
            if c == 0xFFFF:
                continue
            if range_offsets[k] == 0:
                g = (c + deltas[k]) & 0xFFFF
            else:
                at = ro_at + 2 * k + range_offsets[k] + 2 * (c - starts[k])
                g = struct.unpack(">H", buf[at : at + 2])[0]
                g = (g + deltas[k]) & 0xFFFF if g else 0
            if g:
                out[c] = g
    return out


def glyphs(buf: bytes) -> list[bytes]:
    """Raw `glyf` data per glyph id (empty bytes for blank glyphs such as the space)."""
    t = tables(buf)
    head = t["head"][0]
    long_loca = struct.unpack(">h", buf[head + 50 : head + 52])[0] == 1
    maxp = t["maxp"][0]
    n = struct.unpack(">H", buf[maxp + 4 : maxp + 6])[0]
    lo = t["loca"][0]
    if long_loca:
        offs = list(struct.unpack(f">{n + 1}I", buf[lo : lo + 4 * (n + 1)]))
    else:
        offs = [2 * x for x in struct.unpack(f">{n + 1}H", buf[lo : lo + 2 * (n + 1)])]
    g = t["glyf"][0]
    return [buf[g + offs[i] : g + offs[i + 1]] for i in range(n)]


def outline_key(glyph: bytes) -> bytes | None:
    """The glyph's outline without its hinting instructions; None for blank glyphs.
    Composite glyphs name their parts by glyph id, which a subset renumbers, so only
    their header (bounding box) is kept and they rarely match: Thai marks are simple glyphs."""
    if len(glyph) < 10:
        return None
    contours = struct.unpack(">h", glyph[0:2])[0]
    if contours < 0:
        return b"composite:" + glyph[2:10]
    at = 10 + 2 * contours
    n_instructions = struct.unpack(">H", glyph[at : at + 2])[0]
    return glyph[:at] + glyph[at + 2 + n_instructions :].rstrip(b"\0")


def outline_hash(glyph: bytes) -> str | None:
    key = outline_key(glyph)
    if key is None or key.startswith(b"composite:"):
        return None
    return hashlib.sha1(key).hexdigest()[:16]


def single_substitutions(buf: bytes) -> dict[int, set[int]]:
    """GSUB single substitutions (lookup type 1, also inside type 7 extensions): output glyph
    id -> the glyph ids it replaces. Fonts such as Browallia New reach their shifted Thai
    marks (and alternate digits) only this way: those glyphs have no cmap entry, so this is
    the only place that says which character they draw. Other lookup types are skipped."""
    t = tables(buf)
    if "GSUB" not in t:
        return {}
    gsub = t["GSUB"][0]
    u16 = lambda o: struct.unpack(">H", buf[o : o + 2])[0]  # noqa: E731
    lookups = gsub + u16(gsub + 8)
    out: dict[int, set[int]] = {}
    for li in range(u16(lookups)):
        lookup = lookups + u16(lookups + 2 + 2 * li)
        kind = u16(lookup)
        for si in range(u16(lookup + 4)):
            sub = lookup + u16(lookup + 6 + 2 * si)
            if kind == 7:  # extension: the real type and a 32-bit offset
                if u16(sub + 2) != 1:
                    continue
                sub += struct.unpack(">I", buf[sub + 4 : sub + 8])[0]
            elif kind != 1:
                continue
            fmt, covered = u16(sub), _coverage(buf, sub + u16(sub + 2))
            if fmt == 1:
                delta = struct.unpack(">h", buf[sub + 4 : sub + 6])[0]
                pairs = [(g, (g + delta) & 0xFFFF) for g in covered]
            elif fmt == 2:
                pairs = [(g, u16(sub + 6 + 2 * i)) for i, g in enumerate(covered)]
            else:
                continue
            for src, dst in pairs:
                out.setdefault(dst, set()).add(src)
    return out


def _coverage(buf: bytes, o: int) -> list[int]:
    fmt, n = struct.unpack(">HH", buf[o : o + 4])
    if fmt == 1:
        return list(struct.unpack(f">{n}H", buf[o + 4 : o + 4 + 2 * n]))
    out: list[int] = []
    for i in range(n):
        start, end, _ = struct.unpack(">3H", buf[o + 4 + 6 * i : o + 10 + 6 * i])
        out += range(start, end + 1)
    return out
