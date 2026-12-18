"""Read a PDF into the Document model with PyMuPDF.

Curriculum PDFs are exported from Word, so they have a text layer, ruled tables and
a few embedded images; appendices may contain scanned pages without text. This
reader keeps the same guarantees as the .docx reader: symbol glyphs survive,
tables come out as rows, every block knows its page, and split tables merge.

A page with (almost) no text layer is treated as scanned: it is rendered to PNG
for the reviewer and, when Tesseract language data is available, OCR'd with
MuPDF's built-in Tesseract (``tha+eng``). OCR lines come back fragmented (Thai
vowel/tone marks make Tesseract split one printed line into several), so they
are regrouped by row before the normal paragraph logic runs. OCR paragraphs
carry ``ocr=True`` so downstream consumers can show them as lower-trust.

Thai text needs two special cases. Lines wrap without spaces, so a wrapped line
joins its predecessor without inserting one. And combining marks (vowels above
and below, tone marks) are separate glyphs, so any extraction that re-sorts
characters by position scrambles words; table cell text is therefore taken from
the content-stream lines that fall inside each cell, never from a position sort.

Some exports lose Thai marks in the font's ToUnicode table ("หนBวยกิต"); those tables are
rebuilt in memory before any page is read (`tounicode.repair_tounicode`, MIG-3b).
"""

from __future__ import annotations

import os
import re
from collections.abc import Callable
from pathlib import Path

import pymupdf

from ocl_api.ingest.docx_reader import merge_split_tables
from ocl_api.ingest.glyphs import map_pua_text, map_thai_pua, symbol_table
from ocl_api.ingest.model import Block, Document, Image, Paragraph, Table, heading_level
from ocl_api.ingest.tounicode import repair_tounicode
from ocl_api.ingest.typhoon import (
    TyphoonError,
    TyphoonOcr,
    cross_check,
    markdown_blocks,
    promote_items,
)

_WS = re.compile(r"[ \t ]+")
_PAGE_NO = re.compile(r"^[\d๐-๙]{1,4}$|^[ก-ฮ]$")
# "1. ", "2.1 ", "(ก) ", "- ", "• " at the start of a line begin a new paragraph
_STARTS_ITEM = re.compile(r"^\s*(\d+(\.\d+)*\.?\s|\([ก-ฮa-z\d]+\)\s|[-–•●]\s|หมวดที่\s|ภาคผนวก\s)")
SCANNED_TEXT_THRESHOLD = 30  # chars of text below which a page counts as scanned
# An ASCII or Latin character wedged between two Thai letters: the font's glyph-to-Unicode
# table is wrong, so a tone mark or vowel comes out as "B", "\\", "É"… ("หน่วยกิต" reads
# "หนBวยกิต"). MIG-0 counts it per book; here it is counted per page.
_TH = f"{chr(0x0E01)}-{chr(0x0E4E)}"
BROKEN_FONT_RE = re.compile(f"[{_TH}][A-Za-z\\\\{{}}|~`^\\[\\]{chr(0x00C0)}-{chr(0x024F)}][{_TH}]")
# MIG-3b-2: a page with this many hits left after the ToUnicode repair is read by OCR
# instead. On the customer's 60 books (after repair) healthy pages score 0-2 and the
# BrowalliaNew pages 3-49; the six sample books score 0 on every page.
GARBLED_HITS_MIN = 3
OCR_LANGUAGE = "tha+eng"
# OCR drops vowel/tone marks: "หมวดที่ 1" comes back as "หมวดที1" or "หมวดท 2"
_RE_CHAPTER_LOOSE = re.compile(r"^\s*หมวดท[ี่]*\s*(\d+)\b")
_LETTERS = re.compile(r"[A-Za-zก-๙]")
OCR_DPI = 200  # 200 vs 300 dpi: same accuracy on curriculum pages, 15% faster
_TESSDATA_CANDIDATES = (
    "/usr/share/tesseract-ocr/5/tessdata",  # Debian/Ubuntu tesseract-ocr-* packages
    "/usr/share/tesseract-ocr/4.00/tessdata",
    "/usr/share/tessdata",  # Alpine
    "/opt/homebrew/share/tessdata",  # macOS brew (arm64)
    "/usr/local/share/tessdata",  # macOS brew (x86)
)


def find_tessdata(language: str = OCR_LANGUAGE) -> str | None:
    """Directory holding <lang>.traineddata for every language in `language`, or None.
    `TESSDATA_PREFIX` wins; otherwise the usual package locations are probed."""
    langs = [x for x in language.split("+") if x]
    cands = [os.environ.get("TESSDATA_PREFIX") or ""] + list(_TESSDATA_CANDIDATES)
    for c in cands:
        if c and all(Path(c, f"{lang}.traineddata").exists() for lang in langs):
            return c
    return None


class _Line:
    __slots__ = ("text", "rect", "bold")

    def __init__(self, text: str, rect: pymupdf.Rect, bold: bool):
        self.text = text
        self.rect = rect
        self.bold = bold

    @property
    def center(self) -> pymupdf.Point:
        return pymupdf.Point((self.rect.x0 + self.rect.x1) / 2, (self.rect.y0 + self.rect.y1) / 2)


def _is_thai(ch: str) -> bool:
    return "฀" <= ch <= "๿"


def join_lines(lines: list[str]) -> str:
    """Join wrapped lines when line geometry is unknown. Thai has no inter-word
    spaces, so a line break inside a Thai word must not become a space; Latin text
    keeps the space."""
    out = ""
    for ln in lines:
        ln = ln.strip()
        if not ln:
            continue
        if not out:
            out = ln
        elif _is_thai(out[-1]) and _is_thai(ln[0]):
            out += ln
        elif out.endswith("-") and not out.endswith(" -"):
            out = out[:-1] + ln
        else:
            out += " " + ln
    return out


def _join_geometry(lines: list[_Line], right_edge: float, tolerance: float) -> str:
    """Join lines using their geometry: a line that reaches the right edge wrapped,
    so Thai continues without a space; a short line ended at a word boundary."""
    text = lines[0].text
    for prev, ln in zip(lines, lines[1:], strict=False):
        wrapped = prev.rect.x1 >= right_edge - tolerance
        if wrapped and text and _is_thai(text[-1]) and _is_thai(ln.text[0]):
            text += ln.text
        else:
            text += " " + ln.text
    return _WS.sub(" ", text).strip()


def _span_text(span: dict, unknown: dict[str, int]) -> str:
    font = span.get("font")
    # shifted Thai marks first: they sit at U+F700.., clear of the symbol fonts' U+F000..U+F0FF
    text = map_thai_pua(span.get("text", ""))
    if symbol_table(font) is not None:
        return map_pua_text(font, text, unknown)
    # Some exporters keep Wingdings private-use chars in a non-symbol-named font.
    if any(0xF000 <= ord(c) <= 0xF0FF for c in text):
        return map_pua_text("wingdings", text, unknown)
    return text


def _span_bold(span: dict) -> bool:
    return bool(span.get("flags", 0) & 16) or "bold" in (span.get("font") or "").lower()


class PdfReader:
    def __init__(
        self,
        path: str | Path,
        assets_dir: str | Path,
        *,
        render_scanned: bool = True,
        ocr: bool = True,
        ocr_language: str = OCR_LANGUAGE,
        ocr_dpi: int = OCR_DPI,
        typhoon: TyphoonOcr | None = None,
        progress: Callable[[str], None] | None = None,
    ):
        """`typhoon` set: scanned pages are read by Typhoon OCR (OCR-1), Tesseract when a
        page fails; unset: Tesseract only."""
        self.path = Path(path)
        self.assets_dir = Path(assets_dir)
        self.render_scanned = render_scanned
        self.ocr = ocr
        self.ocr_language = ocr_language
        self.ocr_dpi = ocr_dpi
        self.typhoon = typhoon
        self.progress = progress  # OCR-2: "อ่านหน้าสแกน N/M" for the job page (slow pages)
        self._n_pages = 0
        self.typhoon_pages: list[int] = []
        self.ocr_checks: dict[int, dict] = {}
        self.unknown_symbols: dict[str, int] = {}
        self.notes: list[str] = []
        self._asset_by_xref: dict[int, str] = {}
        self.scanned_pages: list[int] = []
        self.garbled_pages: list[int] = []  # MIG-3b-2: text layer unreadable, read by OCR
        self.garbled_kept: list[int] = []  # ... but OCR off or found nothing: text layer kept
        self.ocr_pages: list[int] = []
        self._tessdata: str | None | bool = False  # False = not probed yet
        # MIG-3f-3b-2: PyMuPDF's layout model segfaults on some pages (25530091102091 p.126);
        # tools/geo_backfill.py retries such a book with {"use_layout": False}
        self.find_tables_kwargs: dict = {}

    def read(self) -> Document:
        blocks: list[Block] = []
        with pymupdf.open(self.path) as doc:
            # before any page is loaded: MuPDF reads a font's ToUnicode when it first meets it
            repaired = repair_tounicode(doc)
            if repaired:
                self.notes.append(f"ToUnicode repaired for {repaired} font codes (Thai marks)")
            self._n_pages = doc.page_count
            for pno, page in enumerate(doc, start=1):
                blocks.extend(self._page_blocks(doc, page, pno))
            n_pages = doc.page_count
        blocks = merge_split_tables(blocks)
        if self.typhoon_pages:
            promote_items(blocks, set(self.typhoon_pages))
        out = Document(
            source_name=self.path.name,
            source_type="pdf",
            blocks=blocks,
            pages=n_pages,
            pages_declared=n_pages,
        )
        out.scanned_pages = list(self.scanned_pages)
        out.ocr_pages = list(self.ocr_pages)
        out.garbled_pages = list(self.garbled_pages)
        out.ocr_checks = dict(self.ocr_checks)
        if self.unknown_symbols:
            out.notes.append(f"unknown symbol glyphs: {self.unknown_symbols}")
        if self.scanned_pages:
            out.notes.append(f"scanned pages (no text layer): {self.scanned_pages}")
        if self.garbled_pages:
            out.notes.append(f"garbled text layer (broken font) read by OCR: {self.garbled_pages}")
        if self.garbled_kept:
            out.notes.append(f"garbled text layer kept, OCR off or empty: {self.garbled_kept}")
        if self.typhoon_pages:
            out.notes.append(
                f"OCR (Typhoon {self.typhoon.model}) applied to pages: {self.typhoon_pages}"  # type: ignore[union-attr]
            )
        tess = [p for p in self.ocr_pages if p not in self.typhoon_pages]
        if tess:
            out.notes.append(f"OCR ({self.ocr_language}) applied to pages: {tess}")
        out.notes.extend(self.notes)
        return out

    # ---------- per page ----------

    def _page_blocks(self, doc: pymupdf.Document, page: pymupdf.Page, pno: int) -> list[Block]:
        items: list[tuple[float, int, Block]] = []  # (y0, order, block)
        order = 0
        if page.rotation and upright_text(page):
            # MIG-3f-3c-5: a landscape table page turned by /Rotate (25630094000248 pp.75-94).
            # Text and words come in unrotated coordinates but find_tables works in rotated
            # ones, so every cell took the text of another place. Read it unrotated (in memory
            # only), where the text runs left to right and the table stands as drawn.
            page.set_rotation(0)
            self.notes.append(f"page {pno}: /Rotate ignored, text upright without it")
        lines = self._lines(page)

        tables = self._tables(page, pno, lines)
        table_rects = [r for r, _ in tables]
        for rect, tbl in tables:
            items.append((rect.y0, order, tbl))
            order += 1

        text_len = 0
        for y0, para in self._paragraphs(page, pno, lines, table_rects):
            text_len += len(para.text)
            items.append((y0, order, para))
            order += 1

        page_images = self._images(doc, page, pno)
        scanned = text_len < SCANNED_TEXT_THRESHOLD and not tables
        if not scanned and self._garbled(lines, pno):
            # MIG-3b-2: the text layer is unreadable, so OCR stands in for it (tables included)
            rel, ocr_blocks = self._ocr_page(page, pno, "หน้าที่ฟอนต์เพี้ยน") if self.ocr else (None, [])
            if ocr_blocks:
                self.garbled_pages.append(pno)
                items, order = [], 0
                if rel:
                    alt = f"page {pno} (text layer garbled, read by OCR)"
                    items.append((0.0, order, Image(path=rel, page=pno, alt=alt)))
                    order += 1
                for y0, blk in ocr_blocks:
                    items.append((0.1 + y0, order, blk))
                    order += 1
            else:
                self.garbled_kept.append(pno)
        for y0, img, rect in page_images:
            if scanned and self.render_scanned and rect.get_area() >= 0.8 * page.rect.get_area():
                continue  # the scan itself; the rendered page PNG below stands in for it
            items.append((y0, order, img))
            order += 1

        if scanned:
            self.scanned_pages.append(pno)
            rel, ocr_blocks = self._ocr_page(page, pno, "หน้าสแกน")
            if rel:
                items.append((0.0, order, Image(path=rel, page=pno, alt=f"scanned page {pno}")))
                order += 1
            if ocr_blocks:
                for y0, blk in ocr_blocks:
                    items.append((0.1 + y0, order, blk))
                    order += 1
            else:
                items.append(
                    (0.1, order, Paragraph(text=f"[หน้าสแกน {pno}: ไม่มีข้อความ ต้อง OCR]", page=pno))
                )

        items.sort(key=lambda t: (t[0], t[1]))
        return [b for _, _, b in items]

    def _garbled(self, lines: list[_Line], pno: int) -> bool:
        """MIG-3b-2: the text layer still reads "หนBวยกิต" after the ToUnicode repair."""
        hits = len(BROKEN_FONT_RE.findall("\n".join(line.text for line in lines)))
        return hits >= GARBLED_HITS_MIN

    def _ocr_page(
        self, page: pymupdf.Page, pno: int, what: str
    ) -> tuple[str | None, list[tuple[float, Block]]]:
        """Render the page for the reviewer (when rendering is on) and OCR it (when OCR is
        on): Typhoon first, Tesseract when Typhoon is off or fails. `what` names the page
        in the progress line."""
        rel = self._render_page(page, pno) if self.render_scanned else None
        if not self.ocr:
            return rel, []
        if self.progress is not None:
            engine = "Typhoon OCR" if self.typhoon is not None else "OCR"
            self.progress(f"อ่าน{what}ด้วย {engine} หน้า {pno}/{self._n_pages}")
        blocks = self._typhoon_blocks(page, pno, rel) or self._ocr_paragraphs(page, pno)
        if blocks:
            self.ocr_pages.append(pno)
        return rel, blocks

    # ---------- OCR of scanned and garbled pages ----------

    def _typhoon_blocks(
        self, page: pymupdf.Page, pno: int, image_path: str | None
    ) -> list[tuple[float, Block]]:
        """Typhoon OCR in reading order; [] (-> Tesseract) when it is off or the page fails."""
        if self.typhoon is None:
            return []
        try:
            md = self.typhoon.read_page(page)
        except TyphoonError as e:
            self.notes.append(f"page {pno}: Typhoon OCR failed ({e}), used Tesseract")
            return []
        blocks = markdown_blocks(map_thai_pua(md), pno, image_path)
        if not any(isinstance(b, Paragraph | Table) for b in blocks):
            self.notes.append(f"page {pno}: Typhoon OCR found no text, used Tesseract")
            return []
        self.typhoon_pages.append(pno)
        other = self._tesseract_text(page, pno)
        if other is not None:  # OCR-2a1: what Tesseract did not see is flagged for review
            self.ocr_checks[pno] = cross_check(blocks, other)
        return [(i / 1000, b) for i, b in enumerate(blocks)]

    def tessdata(self) -> str | None:
        if self._tessdata is False:
            self._tessdata = find_tessdata(self.ocr_language)
            if self._tessdata is None:
                self.notes.append(
                    f"OCR unavailable: no tessdata for {self.ocr_language} "
                    "(install tesseract language packs or set TESSDATA_PREFIX)"
                )
        return self._tessdata  # type: ignore[return-value]

    def _tesseract_text(self, page: pymupdf.Page, pno: int) -> str | None:
        """Tesseract's plain text of a page (for the cross-check), None when unavailable."""
        tessdata = self.tessdata()
        if tessdata is None:
            return None
        try:
            tp = page.get_textpage_ocr(
                language=self.ocr_language, dpi=self.ocr_dpi, full=True, tessdata=tessdata
            )
            return page.get_text(textpage=tp)
        except Exception as e:  # pragma: no cover - tesseract runtime failure
            self.notes.append(f"page {pno}: Tesseract cross-check failed: {e}")
            return None

    def _ocr_paragraphs(self, page: pymupdf.Page, pno: int) -> list[tuple[float, Paragraph]]:
        tessdata = self.tessdata()
        if tessdata is None:
            return []
        try:
            tp = page.get_textpage_ocr(
                language=self.ocr_language, dpi=self.ocr_dpi, full=True, tessdata=tessdata
            )
            lines = self._lines(page, textpage=tp)
        except Exception as e:  # pragma: no cover - tesseract runtime failure
            self.notes.append(f"page {pno}: OCR failed: {e}")
            return []
        lines = regroup_ocr_lines(lines)
        out = []
        for y0, para in self._paragraphs(page, pno, lines, []):
            if not _looks_like_text(para.text):
                continue  # stray marks Tesseract read as letters ("a y a")
            para.ocr = True
            m = _RE_CHAPTER_LOOSE.match(para.text)
            if m:
                # a real chapter heading is centred on its own line; a table-of-contents
                # entry is left-aligned with (garbled) leader dots after it
                if para.align == "center" and para.level == 0:
                    para.text = f"หมวดที่ {m.group(1)} {para.text[m.end() :].strip()}".strip()
                    para.level = 1
                elif para.align != "center":
                    para.level = 0
            out.append((y0, para))
        return out

    def _lines(self, page: pymupdf.Page, textpage: pymupdf.TextPage | None = None) -> list[_Line]:
        """Text lines in content-stream order (keeps Thai combining marks intact)."""
        out: list[_Line] = []
        for block in page.get_text("dict", textpage=textpage).get("blocks", []):
            if block.get("type") != 0:
                continue
            for line in block.get("lines", []):
                spans = [s for s in line.get("spans", []) if s.get("text")]
                # joined again: OCR puts a nikhahit and its sara aa in separate spans
                txt = "".join(_span_text(s, self.unknown_symbols) for s in spans)
                txt = _WS.sub(" ", map_thai_pua(txt))
                if not txt.strip():
                    continue
                bold = all(_span_bold(s) for s in spans if s["text"].strip())
                out.append(_Line(txt.strip(), pymupdf.Rect(line["bbox"]), bold))
        return out

    def _tables(
        self, page: pymupdf.Page, pno: int, lines: list[_Line]
    ) -> list[tuple[pymupdf.Rect, Table]]:
        out: list[tuple[pymupdf.Rect, Table]] = []
        words: list[tuple] | None = None
        try:
            found = page.find_tables(**self.find_tables_kwargs)
            if (
                not found.tables
                and self.find_tables_kwargs.get("use_layout", True)
                and rule_count(page) >= MIN_RULES
            ):
                # MIG-3f-3c-3: PyMuPDF 2.x lets its layout model pick the table areas first and
                # it can miss a fully ruled table (25510091108027 pp.74-81, 26 columns, same
                # rules as p.73 which it finds); the ruling alone then still finds it
                found = page.find_tables(**{**self.find_tables_kwargs, "use_layout": False})
                if found.tables:
                    self.notes.append(f"page {pno}: tables found without the layout model")
        except Exception as e:  # pragma: no cover - defensive, PyMuPDF internals
            self.notes.append(f"page {pno}: find_tables failed: {e}")
            return out
        for tab in found.tables:
            # tab.rows[i].cells gives per-row cell boxes (None = merged away). tab.cells
            # is NOT row-major in PyMuPDF 2.x, so it is not used here.
            try:
                row_cells = [list(r.cells) for r in tab.rows]
            except Exception:  # pragma: no cover - older PyMuPDF
                row_cells = []
            if row_cells:
                rows = [
                    ["" if c is None else self._cell_text(pymupdf.Rect(c), lines) for c in rc]
                    for rc in row_cells
                ]
            else:
                rows = self._rows_from_extract(tab)
            if not rows or all(not any(r) for r in rows):
                continue
            width = max(len(r) for r in rows)
            for r in rows:
                r.extend([""] * (width - len(r)))
            geo = None
            if row_cells:
                if words is None:
                    words = page.get_text("words")
                geo = table_geo(pno, pymupdf.Rect(tab.bbox), row_cells, words)
            out.append((pymupdf.Rect(tab.bbox), Table(rows=rows, page=pno, geo=geo)))
        return out

    def _cell_text(self, cell: pymupdf.Rect, lines: list[_Line]) -> str:
        inside = [ln for ln in lines if cell.contains(ln.center)]
        if not inside:
            return ""
        inside.sort(key=lambda ln: (round(ln.rect.y0 / 2), ln.rect.x0))
        return _join_geometry(inside, cell.x1, max(6.0, 0.12 * cell.width))

    def _rows_from_extract(self, tab) -> list[list[str]]:
        """Fallback when the cell grid is unavailable (position-sorted; may scramble Thai)."""
        rows: list[list[str]] = []
        for row in tab.extract():
            cells = []
            for cell in row:
                txt = "" if cell is None else str(cell)
                txt = map_pua_text("wingdings", map_thai_pua(txt), self.unknown_symbols)
                cells.append(_WS.sub(" ", txt.replace("\n", " ")).strip())
            rows.append(cells)
        return rows

    def _paragraphs(
        self, page: pymupdf.Page, pno: int, lines: list[_Line], table_rects: list[pymupdf.Rect]
    ) -> list[tuple[float, Paragraph]]:
        """Rebuild paragraphs from lines.

        PyMuPDF blocks often span a whole page, so paragraph boundaries are decided per
        line: a line starts a new paragraph when it looks like a heading or list item,
        when the vertical gap is large, when boldness changes, or when the previous
        line stopped short of the right margin.
        """
        out: list[tuple[float, Paragraph]] = []
        pw = page.rect.width
        ph = page.rect.height
        body: list[_Line] = []
        for ln in lines:
            if any(self._mostly_inside(ln.rect, tr) for tr in table_rects):
                continue
            if _PAGE_NO.match(ln.text) and (ln.rect.y0 > ph * 0.9 or ln.rect.y1 < ph * 0.08):
                continue  # running page number in header/footer
            body.append(ln)
        if not body:
            return out
        body.sort(key=lambda ln: (round(ln.rect.y0 / 3), ln.rect.x0))
        right_edge = max(ln.rect.x1 for ln in body)

        cur: list[_Line] = []

        def flush() -> None:
            if not cur:
                return
            text = _join_geometry(cur, right_edge, 0.03 * pw)
            x0 = min(ln.rect.x0 for ln in cur)
            x1 = max(ln.rect.x1 for ln in cur)
            bold = all(ln.bold for ln in cur)
            centered = abs((x0 + x1) / 2 - pw / 2) < pw * 0.08 and (x1 - x0) < pw * 0.7
            align = "center" if centered else None
            level = heading_level(text, bold, align)
            out.append(
                (
                    cur[0].rect.y0,
                    Paragraph(text=text, page=pno, level=level, bold=bold, align=align),
                )
            )
            cur.clear()

        for ln in body:
            if cur:
                prev = cur[-1]
                gap = ln.rect.y0 - prev.rect.y1
                line_h = max(prev.rect.height, 1.0)
                prev_short = prev.rect.x1 < right_edge - 0.12 * pw
                new_para = (
                    gap > 0.6 * line_h
                    or prev_short
                    or _STARTS_ITEM.match(ln.text) is not None
                    or ln.bold != prev.bold
                    or heading_level(ln.text, ln.bold, None) > 0
                )
                if new_para:
                    flush()
            cur.append(ln)
        flush()
        return out

    @staticmethod
    def _mostly_inside(inner: pymupdf.Rect, outer: pymupdf.Rect) -> bool:
        if inner.is_empty or outer.is_empty:
            return False
        overlap = inner & outer
        return (not overlap.is_empty) and overlap.get_area() >= 0.5 * inner.get_area()

    def _images(
        self, doc: pymupdf.Document, page: pymupdf.Page, pno: int
    ) -> list[tuple[float, Image, pymupdf.Rect]]:
        out: list[tuple[float, Image, pymupdf.Rect]] = []
        for info in page.get_image_info(xrefs=True):
            xref = info.get("xref", 0)
            if not xref:
                continue
            rect = pymupdf.Rect(info["bbox"])
            if rect.width < 20 or rect.height < 20:
                continue  # decorative specks / rules
            rel = self._asset_by_xref.get(xref)
            if rel is None:
                try:
                    img = doc.extract_image(xref)
                except Exception as e:  # pragma: no cover
                    self.notes.append(f"page {pno}: cannot extract image xref {xref}: {e}")
                    continue
                if not img or not img.get("image"):
                    continue
                n = len(self._asset_by_xref) + 1
                ext = img.get("ext", "png")
                rel = f"assets/img-{n:03d}.{ext}"
                self.assets_dir.mkdir(parents=True, exist_ok=True)
                (self.assets_dir / f"img-{n:03d}.{ext}").write_bytes(img["image"])
                self._asset_by_xref[xref] = rel
            out.append((rect.y0, Image(path=rel, page=pno), rect))
        return out

    def _render_page(self, page: pymupdf.Page, pno: int) -> str:
        self.assets_dir.mkdir(parents=True, exist_ok=True)
        name = f"page-{pno:03d}.png"
        page.get_pixmap(dpi=150).save(str(self.assets_dir / name))
        return f"assets/{name}"


# what a value can be placed by: numbers / lists / ranges, K S E C L headers, PLO headers,
# marks (no letter or digit, or a typed x) and unmapped symbol placeholders
RE_GEO_WORD = re.compile(
    r"^(?:[\d.,\-–()]+"
    r"|[KSECL]\d*(?:[.\-]\d+)*\*?"
    r"|(?:Sub)?PLOs?\d*(?:\.\d+)*\*?"
    r"|⟨sym [^⟩]+⟩|[^\w]{1,3}|x)$",
    re.I,
)


def upright_text(page: pymupdf.Page) -> bool:
    """The page's text runs left to right in its unrotated coordinates (its /Rotate only turns
    it for display), and there is text at all: a rotated scan has none and stays as it is."""
    dirs = [
        line["dir"]
        for b in page.get_text("dict")["blocks"]
        for line in b.get("lines", [])
        if "".join(s["text"] for s in line["spans"]).strip()
    ]
    return len(dirs) >= 5 and sum(1 for d in dirs if d[0] > 0.99) >= 0.8 * len(dirs)


# a page with this many rule segments is ruled like a table (MIG-3f-3c-3: in the 60 migration
# books the layout model missed 16 such pages, 6 of them 4.2 tables)
MIN_RULES = 40


def rule_count(page: pymupdf.Page) -> int:
    """Line segments and hairline rectangles (< 2 pt thick) drawn on the page: what a ruled
    table is drawn with (Word writes each rule as a thin filled rectangle)."""
    n = 0
    for d in page.get_drawings():
        for item in d["items"]:
            if item[0] == "l" or (item[0] == "re" and min(item[1].width, item[1].height) < 2):
                n += 1
    return n


def table_geo(pno: int, bbox: pymupdf.Rect, row_cells: list[list], words: list[tuple]) -> dict:
    """MIG-3f-3b-1: where each row and each placing word of a table sits (whole points).

    Row bands come from the cell boxes `find_tables` gives (an all-merged row keeps the band of
    the row above so `rows` and `geo["rows"]` stay the same length). Words are PyMuPDF words
    whose centre is inside the table, with the same private-use mapping the text gets
    (Wingdings ● …), kept only when a value can be placed by them (`RE_GEO_WORD`); names and
    other text are read from `rows`."""
    geo_rows: list[list[int]] = []
    for rc in row_cells:
        boxes = [pymupdf.Rect(c) for c in rc if c is not None]
        if boxes:
            band = [pno, round(min(b.y0 for b in boxes)), round(max(b.y1 for b in boxes))]
        else:
            band = list(geo_rows[-1]) if geo_rows else [pno, round(bbox.y0), round(bbox.y0)]
        geo_rows.append(band)
    scratch: dict[str, int] = {}
    geo_words: list[list] = []
    for w in words:
        x0, y0, x1, y1, raw = w[:5]
        if not bbox.contains(pymupdf.Point((x0 + x1) / 2, (y0 + y1) / 2)):
            continue
        txt = map_thai_pua(raw)
        if any(0xF000 <= ord(c) <= 0xF0FF for c in txt):
            txt = map_pua_text("wingdings", txt, scratch)
        txt = txt.strip()
        if not txt or not RE_GEO_WORD.match(txt):
            continue
        geo_words.append([pno, round(x0), round(x1), round((y0 + y1) / 2), txt])
    return {"rows": geo_rows, "words": geo_words}


def _looks_like_text(text: str) -> bool:
    """False for OCR noise: fewer than 3 letters, or only 1–2-letter tokens with no number."""
    letters = len(_LETTERS.findall(text))
    if letters < 3:
        return False
    tokens = text.split()
    if (
        len(tokens) >= 2
        and all(len(t) <= 2 for t in tokens)
        and not any(t.isdigit() for t in tokens)
    ):
        return False
    return True


def regroup_ocr_lines(lines: list[_Line]) -> list[_Line]:
    """Merge OCR fragments that sit on the same printed row.

    Tesseract splits a Thai line wherever the glyph height changes (vowels above,
    tone marks), giving pieces like "หลักสู" + "ตร25290091100204" with overlapping
    vertical extents. Pieces whose vertical centres fall inside each other's box
    are one row; they are sorted by x and joined (Thai→Thai without a space, a
    space otherwise)."""
    rows: list[list[_Line]] = []
    for ln in sorted(lines, key=lambda x: (x.rect.y0, x.rect.x0)):
        cy = (ln.rect.y0 + ln.rect.y1) / 2
        for row in rows:
            r0 = min(x.rect.y0 for x in row)
            r1 = max(x.rect.y1 for x in row)
            rc = (r0 + r1) / 2
            if r0 <= cy <= r1 and ln.rect.y0 <= rc <= ln.rect.y1:
                row.append(ln)
                break
        else:
            rows.append([ln])
    out: list[_Line] = []
    for row in rows:
        row.sort(key=lambda x: x.rect.x0)
        text = row[0].text
        for prev, ln in zip(row, row[1:], strict=False):
            gap = ln.rect.x0 - prev.rect.x1
            glue = (
                gap < 0.6 * max(prev.rect.height, 1.0)
                and _is_thai(text[-1])
                and _is_thai(ln.text[0])
            )
            text += ln.text if glue else " " + ln.text
        rect = pymupdf.Rect(
            min(x.rect.x0 for x in row), min(x.rect.y0 for x in row),
            max(x.rect.x1 for x in row), max(x.rect.y1 for x in row),
        )  # fmt: skip
        out.append(_Line(_WS.sub(" ", text).strip(), rect, all(x.bold for x in row)))
    out.sort(key=lambda x: (x.rect.y0, x.rect.x0))
    return out
