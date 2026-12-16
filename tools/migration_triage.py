#!/usr/bin/env python3
"""MIG-0: triage the customer's curriculum PDFs before extracting them. Read-only.

One row per PDF in data/migration/triage.csv (UTF-8 with BOM so Excel shows Thai):
  year folder · file · size · sha256 · the 14-digit curriculum code and the second number from
  the file name (and whether the code also appears in the text) · degree level from the name ·
  pages · pages with a text layer / scanned pages · encrypted · Thai share of the text ·
  private-use characters (fonts whose Thai glyphs extract as U+E000..U+F8FF need mapping) ·
  chapter headings 1–8 found · duplicates by content · a kind: digital / mixed / scanned /
  encrypted.

A page counts as scanned with the reader's own threshold (`pdf_reader.SCANNED_TEXT_THRESHOLD`
characters). Unlike the reader it does not look for vector tables on such a page, so a table
drawn without any text would be called scanned here; the real ingest (MIG-2) decides.

The files are only opened for reading; nothing next to them is written.

  uv run python tools/migration_triage.py                       # default folders
  uv run python tools/migration_triage.py --src <dir> --out <csv>
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import re
import sys
from collections import Counter
from pathlib import Path

import pymupdf

from ocl_api.ingest.pdf_reader import SCANNED_TEXT_THRESHOLD

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "samples" / "migration" / "ไฟล์หลักสูตร"
OUT = ROOT / "data" / "migration" / "triage.csv"

# <14-digit code>_<number>_<curriculum name>.pdf · one file has a space after the first "_"
NAME_RE = re.compile(r"^(\d{14})_\s*(\d+)_\s*(.+?)\s*$")
CHAPTER_RE = re.compile(r"หมวด\s*ที่\s*([1-8])(?!\d)")
THAI_RE = re.compile(f"[{chr(0x0E00)}-{chr(0x0E7F)}]")
# Private use: U+F700..U+F71F are Thai vowels/tone marks in "shifted" positions (TH Sarabun and
# other Thai fonts). Before MIG-3a the reader kept them, so "หน่วยกิต" was never found; it now
# maps them (`glyphs.map_thai_pua`). This count describes the file, not the reader's output.
# U+F000..U+F0FF are symbol-font glyphs (Wingdings), which the reader maps too.
SHIFTED_RE = re.compile(f"[{chr(0xF700)}-{chr(0xF71F)}]")
PUA_RE = re.compile(f"[{chr(0xE000)}-{chr(0xF8FF)}]")
# An ASCII or Latin character wedged between two Thai letters: the font's glyph-to-Unicode
# table is wrong, so a tone mark or vowel comes out as "B", "\\", "É"… ("หน่วยกิต" reads
# "หนBวยกิต"). On the customer's 60 books such books score 1,585-10,222 and the rest 0-3.
_TH = f"{chr(0x0E01)}-{chr(0x0E4E)}"
MIXED_RE = re.compile(f"[{_TH}][A-Za-z\\\\{{}}|~`^\\[\\]{chr(0x00C0)}-{chr(0x024F)}][{_TH}]")
BROKEN_FONT_MIN = 50
THAI_DIGITS = str.maketrans("๐๑๒๓๔๕๖๗๘๙", "0123456789")

COLUMNS = [
    "year", "file", "size_mb", "sha256_12", "code", "ref", "title", "level", "pages",
    "text_pages", "scanned_pages", "scanned_list", "encrypted", "chars", "thai_pct",
    "thai_shifted_pua", "symbol_pua", "broken_font_hits", "chapters", "missing_chapters",
    "code_in_text", "duplicate_of", "kind",
]  # fmt: skip


def name_parts(stem: str) -> tuple[str, str, str]:
    """(code, second number, title) from a file stem; ('', '', stem) when it does not match."""
    m = NAME_RE.match(stem)
    return (m.group(1), m.group(2), m.group(3)) if m else ("", "", stem.strip())


def level_of(title: str) -> str:
    """Degree level from a curriculum name: เอก / โท / ตรี, '' when it does not say."""
    # words on the name without spaces; abbreviations on the name as written, because one
    # customer file says "ศศ.บ ปรัชญา…" (no final dot) and a space is all that ends the ".บ"
    t = title.replace(" ", "")
    abbr = r"\.{}(?:\.|\s|$)"
    if "ดุษฎีบัณฑิต" in t or re.search(abbr.format("ด"), title):
        return "เอก"
    if "มหาบัณฑิต" in t or re.search(abbr.format("ม"), title):
        return "โท"
    if "บัณฑิต" in t or re.search(abbr.format("บ"), title):
        return "ตรี"
    return ""


def ranges(pages: list[int]) -> str:
    """[1, 2, 3, 7] -> '1-3,7' (1-based page numbers)."""
    out: list[str] = []
    for p in sorted(pages):
        if out and "-" in out[-1] and int(out[-1].split("-")[1]) == p - 1:
            out[-1] = f"{out[-1].split('-')[0]}-{p}"
        elif out and "-" not in out[-1] and int(out[-1]) == p - 1:
            out[-1] = f"{out[-1]}-{p}"
        else:
            out.append(str(p))
    return ",".join(out)


def chapters_in(text: str) -> list[int]:
    return sorted({int(n) for n in CHAPTER_RE.findall(text)})


def char_signals(text: str) -> dict[str, int]:
    """Counts that predict whether the reader's text is usable as it is."""
    shifted = len(SHIFTED_RE.findall(text))
    return {
        "thai_shifted_pua": shifted,
        "symbol_pua": len(PUA_RE.findall(text)) - shifted,
        "broken_font_hits": len(MIXED_RE.findall(text)),
    }


def code_in(code: str, text: str) -> bool:
    """The 14-digit code anywhere in the text, Thai digits and separators ignored."""
    return bool(code) and code in re.sub(r"\D", "", text.translate(THAI_DIGITS))


def triage_file(path: Path, root: Path) -> dict[str, object]:
    data = path.read_bytes()
    code, ref, title = name_parts(path.stem)
    rel = path.relative_to(root)
    row: dict[str, object] = {
        "year": rel.parts[0] if len(rel.parts) > 1 else "",
        "file": path.name,
        "size_mb": round(len(data) / 1e6, 1),
        "sha256_12": hashlib.sha256(data).hexdigest()[:12],
        "code": code,
        "ref": ref,
        "title": title,
        "level": level_of(title),
        "duplicate_of": "",
    }
    with pymupdf.open(stream=io.BytesIO(data), filetype="pdf") as doc:
        row["pages"] = doc.page_count
        if doc.needs_pass:
            row.update(encrypted="yes", kind="encrypted")
            return row
        texts = [page.get_text() for page in doc]
    scanned = [i + 1 for i, t in enumerate(texts) if len(t.strip()) < SCANNED_TEXT_THRESHOLD]
    text = "\n".join(texts)
    visible = re.sub(r"\s+", "", text)
    found = chapters_in(text)
    row.update(
        text_pages=len(texts) - len(scanned),
        scanned_pages=len(scanned),
        scanned_list=ranges(scanned),
        encrypted="no",
        chars=len(visible),
        thai_pct=round(100 * len(THAI_RE.findall(visible)) / len(visible)) if visible else 0,
        **char_signals(text),
        chapters=",".join(map(str, found)),
        missing_chapters=",".join(str(n) for n in range(1, 9) if n not in found),
        code_in_text=("yes" if code_in(code, text) else "no") if code else "",
        kind=("scanned" if len(scanned) == len(texts) else "mixed" if scanned else "digital"),
    )
    return row


def triage(src: Path) -> list[dict[str, object]]:
    files = sorted(p for p in src.rglob("*") if p.is_file() and p.suffix.lower() == ".pdf")
    rows = [triage_file(p, src) for p in files]
    first: dict[str, str] = {}
    for r in rows:
        key = str(r["sha256_12"])
        if key in first:
            r["duplicate_of"] = first[key]
        else:
            first[key] = f"{r['year']}/{r['file']}" if r["year"] else str(r["file"])
    return rows


def write_csv(rows: list[dict[str, object]], out: Path) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=COLUMNS, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


def summary(rows: list[dict[str, object]]) -> str:
    kinds = Counter(str(r.get("kind", "")) for r in rows)
    levels = Counter(str(r.get("level") or "ไม่ระบุ") for r in rows)
    years = Counter(str(r.get("year") or "-") for r in rows)
    pages = sum(int(r.get("pages") or 0) for r in rows)
    scanned = sum(int(r.get("scanned_pages") or 0) for r in rows)
    lines = [
        f"files {len(rows)} · pages {pages} · scanned pages {scanned}",
        "kind  " + " · ".join(f"{k} {v}" for k, v in sorted(kinds.items())),
        "level " + " · ".join(f"{k} {v}" for k, v in sorted(levels.items())),
        "year  " + " · ".join(f"{k} {v}" for k, v in sorted(years.items())),
        "duplicates " + str(sum(1 for r in rows if r.get("duplicate_of"))),
        "code not in text " + str(sum(1 for r in rows if r.get("code_in_text") == "no")),
        "no code in name " + str(sum(1 for r in rows if not r.get("code"))),
        "with Thai shifted marks (U+F700-F71F) "
        + str(sum(1 for r in rows if int(r.get("thai_shifted_pua") or 0))),
        f"with a broken Thai font map (>= {BROKEN_FONT_MIN} hits) "
        + str(sum(1 for r in rows if int(r.get("broken_font_hits") or 0) >= BROKEN_FONT_MIN)),
        "missing some chapter 1-8 " + str(sum(1 for r in rows if r.get("missing_chapters"))),
    ]
    return "\n".join(lines)


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--src", type=Path, default=SRC, help=f"folder of PDFs (default {SRC})")
    ap.add_argument("--out", type=Path, default=OUT, help=f"CSV to write (default {OUT})")
    a = ap.parse_args(argv)
    if not a.src.is_dir():
        print(f"not a folder: {a.src}", file=sys.stderr)
        return 2
    rows = triage(a.src)
    write_csv(rows, a.out)
    print(summary(rows))
    print(f"wrote {a.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
