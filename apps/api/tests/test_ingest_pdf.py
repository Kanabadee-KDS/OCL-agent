"""PDF ingestion tests on a synthetic PDF built with PyMuPDF (ASCII only: the base-14
fonts have no Thai glyphs; Thai-specific line joining is tested as a pure function)."""

from __future__ import annotations

import base64
from pathlib import Path
from types import SimpleNamespace

import pymupdf
import pytest

from ocl_api.ingest.model import Image, Paragraph, Table
from ocl_api.ingest.pdf_reader import (
    PdfReader,
    _Line,
    _looks_like_text,
    find_tessdata,
    join_lines,
    regroup_ocr_lines,
)
from ocl_api.ingest.pipeline import ingest

PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg=="
)


def _draw_table(page: pymupdf.Page, x0: float, y0: float, rows: list[list[str]], cw=120, rh=22):
    """Ruled grid + cell text so find_tables() can see it."""
    for i, row in enumerate(rows):
        for j, cell in enumerate(row):
            r = pymupdf.Rect(x0 + j * cw, y0 + i * rh, x0 + (j + 1) * cw, y0 + (i + 1) * rh)
            page.draw_rect(r, color=(0, 0, 0), width=0.8)
            page.insert_text((r.x0 + 4, r.y1 - 7), cell, fontsize=9)


def build_pdf(path: Path) -> None:
    doc = pymupdf.open()
    # page 1: heading-like text, body, a table split across pages (same header)
    p1 = doc.new_page(width=595, height=842)
    p1.insert_text((72, 72), "1. Program code and name", fontsize=12, fontname="hebo")
    p1.insert_text((72, 100), "Line one of a paragraph", fontsize=10)
    p1.insert_text((72, 112), "line two continues here", fontsize=10)
    _draw_table(p1, 72, 160, [["Course", "PLO1", "PLO2"], ["ABC101", "x", ""], ["ABC103", "", "x"]])
    p1.insert_text((297, 820), "1", fontsize=9)  # running page number
    # page 2: continuation of the table with repeated header + an image
    p2 = doc.new_page(width=595, height=842)
    _draw_table(p2, 72, 72, [["Course", "PLO1", "PLO2"], ["ABC102", "", "x"]])
    p2.insert_image(pymupdf.Rect(72, 200, 172, 300), stream=PNG)
    p2.insert_text((72, 320), "After the image", fontsize=10)
    # page 3: scanned-like page (no text at all)
    doc.new_page(width=595, height=842)
    doc.save(str(path))
    doc.close()


@pytest.fixture
def pdf_file(tmp_path: Path) -> Path:
    f = tmp_path / "sample.pdf"
    build_pdf(f)
    return f


def test_join_lines_thai_and_latin() -> None:
    assert join_lines(["หลักสูตรวิทยาศาสตร", "บัณฑิต"]) == "หลักสูตรวิทยาศาสตรบัณฑิต"
    assert join_lines(["Bachelor of", "Science"]) == "Bachelor of Science"
    assert join_lines(["ภาษาอังกฤษ:", "Bachelor"]) == "ภาษาอังกฤษ: Bachelor"
    assert join_lines(["self-", "contained"]) == "selfcontained"


def test_pdf_reader_structure(pdf_file: Path, tmp_path: Path) -> None:
    doc = PdfReader(pdf_file, tmp_path / "assets").read()
    assert doc.pages == 3 and doc.source_type == "pdf"
    paras = [b for b in doc.blocks if isinstance(b, Paragraph)]
    texts = [p.text for p in paras]
    assert "Line one of a paragraph line two continues here" in texts
    assert "1" not in texts, "running page number must be dropped"
    heading = next(p for p in paras if p.text.startswith("1. Program"))
    assert heading.level == 2 and heading.bold and heading.page == 1
    tables = [b for b in doc.blocks if isinstance(b, Table)]
    assert len(tables) == 1 and tables[0].merged_from == 2
    assert tables[0].rows[0] == ["Course", "PLO1", "PLO2"]
    # row-major order and cell placement (tab.cells in PyMuPDF 2.x is column-major)
    assert [r[0] for r in tables[0].rows[1:]] == ["ABC101", "ABC103", "ABC102"]
    assert tables[0].rows[1][1] == "x" and tables[0].rows[2][2] == "x"
    assert tables[0].rows[3][2] == "x"
    images = [b for b in doc.blocks if isinstance(b, Image)]
    assert any(i.path == "assets/img-001.png" and i.page == 2 for i in images)
    assert any(i.path == "assets/page-003.png" for i in images), "scanned page rendered"
    assert any("หน้าสแกน 3" in p.text for p in paras)
    assert "scanned pages (no text layer): [3]" in doc.notes


def test_pdf_pipeline(pdf_file: Path, tmp_path: Path) -> None:
    out = tmp_path / "out"
    report = ingest(pdf_file, out)
    assert report["pages"] == 3 and report["tables"] == 1
    md = (out / "book.md").read_text(encoding="utf-8")
    assert "| Course | PLO1 | PLO2 |" in md
    assert "![image](assets/img-001.png)" in md
    assert (out / "assets" / "page-003.png").exists()


# ---------- OCR of scanned pages ----------

HAS_TESSDATA = find_tessdata("tha+eng") is not None


def build_scanned_pdf(path: Path) -> None:
    """Page 1 is an image of rendered text (no text layer), like a scanned book."""
    src = pymupdf.open()
    p = src.new_page(width=595, height=842)
    p.insert_text((72, 90), "1. Program code and name", fontsize=16, fontname="hebo")
    p.insert_text((72, 130), "Bachelor of Science Program in Food Science", fontsize=14)
    p.insert_text((72, 160), "Total credits not less than 130 credits", fontsize=14)
    pix = p.get_pixmap(dpi=200)
    scan = pymupdf.open()
    sp = scan.new_page(width=595, height=842)
    sp.insert_image(sp.rect, pixmap=pix)
    scan.save(path)


def test_regroup_ocr_lines_joins_thai_fragments_on_one_row() -> None:
    r = pymupdf.Rect
    frags = [
        _Line("ตร25290091100204", r(120, 100, 300, 118), False),  # later piece, listed first
        _Line("รหัสหลักสู", r(72, 102, 118, 116), False),
        _Line("Next line", r(72, 130, 150, 144), False),
    ]
    out = regroup_ocr_lines(frags)
    assert [ln.text for ln in out] == ["รหัสหลักสูตร25290091100204", "Next line"]
    assert out[0].rect.y0 == 100 and out[0].rect.x1 == 300


def test_scanned_page_without_ocr_keeps_placeholder(tmp_path: Path) -> None:
    pdf = tmp_path / "scan.pdf"
    build_scanned_pdf(pdf)
    doc = PdfReader(pdf, tmp_path / "assets", ocr=False).read()
    assert doc.scanned_pages == [1] and doc.ocr_pages == []
    texts = [b.text for b in doc.blocks if b.kind == "paragraph"]
    assert texts == ["[หน้าสแกน 1: ไม่มีข้อความ ต้อง OCR]"]
    assert doc.stats()["scanned_pages"] == 1 and doc.stats()["ocr_pages"] == 0


@pytest.mark.skipif(not HAS_TESSDATA, reason="tesseract tha+eng language data not installed")
def test_scanned_page_is_ocrd(tmp_path: Path) -> None:
    pdf = tmp_path / "scan.pdf"
    build_scanned_pdf(pdf)
    doc = PdfReader(pdf, tmp_path / "assets").read()
    assert doc.ocr_pages == [1]
    paras = [b for b in doc.blocks if b.kind == "paragraph"]
    assert paras and all(p.ocr for p in paras)
    text = " ".join(p.text for p in paras)
    assert "Program code and name" in text and "130 credits" in text
    assert any("OCR (tha+eng) applied to pages: [1]" in n for n in doc.notes)
    # the rendered page image is still there for the reviewer's side-by-side view
    assert any(b.kind == "image" and b.path == "assets/page-001.png" for b in doc.blocks)
    # document.json carries the flag so the web can mark OCR text as lower-trust
    d = doc.to_dict()
    assert d["ocr_pages"] == [1] and d["stats"]["ocr_pages"] == 1
    assert any(b.get("ocr") for s in d["sections"] for b in s["blocks"] if b["kind"] == "paragraph")


def test_find_tessdata_prefers_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "tha.traineddata").write_bytes(b"x")
    (tmp_path / "eng.traineddata").write_bytes(b"x")
    monkeypatch.setenv("TESSDATA_PREFIX", str(tmp_path))
    assert find_tessdata("tha+eng") == str(tmp_path)
    assert find_tessdata("tha+eng+jpn") != str(tmp_path)  # jpn missing there


def test_ocr_noise_filter() -> None:
    assert not _looks_like_text("a y a")
    assert not _looks_like_text("| .")
    assert _looks_like_text("ไม่น้อยกว่า130 หน่วยกิต")
    assert _looks_like_text("B.Sc. (Food Science)")


# ---------- MIG-3a: Thai marks in shifted private-use positions ----------


def test_thai_pua_table_maps_every_shifted_glyph_to_a_thai_mark() -> None:
    from ocl_api.ingest.glyphs import THAI_PUA, map_thai_pua

    assert sorted(THAI_PUA) == list(range(0xF700, 0xF71B))  # U+F700..U+F71A, none missing
    assert all(0x0E00 <= v <= 0x0E7F for v in THAI_PUA.values())
    # the words the parser looks for, as the customer's TH Sarabun PDFs spell them
    assert map_thai_pua("หนวยกิต") == "หน่วยกิต"  # lowered mai ek
    assert map_thai_pua("ผลลัพธการเรียนรู") == "ผลลัพธ์การเรียนรู้"
    assert map_thai_pua("ป") == "ปิ่"  # left-shifted sara i + lowered, left mai ek
    assert map_thai_pua("") == ""
    plain = "หลักสูตร ABC 123 "  # real Thai, Latin and a Wingdings glyph stay as they are
    assert map_thai_pua(plain) == plain


def test_map_thai_pua_joins_nikhahit_and_sara_aa_into_sara_am() -> None:
    from ocl_api.ingest.glyphs import map_thai_pua

    # MIG-3b-4: fonts draw "ำ" as nikhahit + sara aa; PDFs give back either glyph pair
    assert map_thai_pua("การท\u0e4dางาน") == "การทำงาน"
    assert map_thai_pua("ส\u0e4d\u0e33คัญ") == "สำคัญ"  # sara aa glyph mapped to "ำ"
    assert map_thai_pua("น\u0e4d\u0e49า") == "น\u0e49\u0e33"  # tone after the nikhahit
    assert map_thai_pua("น\u0e49\u0e4dา") == "น\u0e49\u0e33"  # tone before it
    assert map_thai_pua("ท\uf711า") == "ทำ"  # shifted nikhahit
    assert map_thai_pua("ทำ น้ำ") == "ทำ น้ำ"  # already right: unchanged
    assert map_thai_pua("ส\u0e4dสกฤต") == "ส\u0e4dสกฤต"  # a nikhahit alone stays


def test_lines_join_sara_am_split_across_spans(tmp_path: Path) -> None:
    from ocl_api.ingest.pdf_reader import PdfReader

    # Tesseract's text page can put the nikhahit and the sara aa in separate spans
    class Page:
        def get_text(self, kind, textpage=None):
            spans = [{"text": t, "font": "GlyphLessFont", "flags": 0} for t in ("อ\u0e4d", "านาจ")]
            return {"blocks": [{"type": 0, "lines": [{"bbox": (0, 0, 10, 10), "spans": spans}]}]}

    reader = PdfReader(Path("x.pdf"), tmp_path, ocr=False)
    assert [ln.text for ln in reader._lines(Page())] == ["อำนาจ"]


def test_span_text_maps_shifted_thai_marks_and_still_maps_wingdings() -> None:
    from ocl_api.ingest.pdf_reader import _span_text

    assert _span_text({"font": "THSarabunNew", "text": "หนวยกิต"}, {}) == "หน่วยกิต"
    assert _span_text({"font": "Wingdings-Regular", "text": ""}, {}) == "●"


def test_garbled_detector_counts_latin_letters_inside_thai_words() -> None:
    def lines(*texts: str) -> list[_Line]:
        return [_Line(t, pymupdf.Rect(0, 20 * i, 100, 20 * i + 10), False) for i, t in enumerate(texts)]  # fmt: skip

    reader = PdfReader("x.pdf", "assets")
    # BrowalliaNew pages after the MIG-3b-1 repair: 3 hits -> read by OCR
    assert reader._garbled(lines("จำนวนหนBวยกิต", "ประกอบได\\หลัง", "สัมพันธUกับ"), 1)
    assert not reader._garbled(lines("จำนวนหนBวยกิต", "ประกอบได\\หลัง"), 1)  # 2: kept
    # healthy text: English inside Thai is spaced, digits and punctuation do not count
    healthy = ("หลักสูตร Bachelor of Science ปี 2566", "PLO1/PLO2 วิชา-เอก", "ชั้นปี(1)ภาค")
    assert not reader._garbled(lines(*healthy * 3), 1)
    # one line break between two Thai words is not a hit either
    assert not reader._garbled(lines("ก", "Bก", "ข", "Cข", "ค", "Dค"), 1)


def test_garbled_page_is_read_by_ocr_instead_of_its_text_layer(
    pdf_file: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ocr_calls: list[int] = []

    def fake_ocr(self, page, pno):
        ocr_calls.append(pno)
        return [(0.0, Paragraph(text=f"OCR text of page {pno}", page=pno, ocr=True))]

    monkeypatch.setattr(PdfReader, "_garbled", lambda self, lines, pno: pno == 1)
    monkeypatch.setattr(PdfReader, "_ocr_paragraphs", fake_ocr)
    doc = PdfReader(pdf_file, tmp_path / "assets").read()

    assert ocr_calls == [1, 3]  # the garbled page and the scanned page
    assert doc.garbled_pages == [1] and doc.scanned_pages == [3] and doc.ocr_pages == [1, 3]
    page1 = [b for b in doc.blocks if b.page == 1]
    assert [b.text for b in page1 if isinstance(b, Paragraph)] == ["OCR text of page 1"]
    assert any(isinstance(b, Image) and b.path == "assets/page-001.png" for b in page1)
    # the page-1 half of the split table came from the garbled text layer: gone
    tables = [b for b in doc.blocks if isinstance(b, Table)]
    assert [r[0] for r in tables[0].rows[1:]] == ["ABC102"]
    assert "garbled text layer (broken font) read by OCR: [1]" in doc.notes
    assert doc.stats()["garbled_pages"] == 1 and doc.to_dict()["garbled_pages"] == [1]


def test_garbled_page_keeps_its_text_layer_when_ocr_is_off(
    pdf_file: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(PdfReader, "_garbled", lambda self, lines, pno: pno == 1)
    doc = PdfReader(pdf_file, tmp_path / "assets", ocr=False).read()
    assert doc.garbled_pages == [] and doc.ocr_pages == []
    texts = [b.text for b in doc.blocks if isinstance(b, Paragraph)]
    assert "Line one of a paragraph line two continues here" in texts
    assert "garbled text layer kept, OCR off or empty: [1]" in doc.notes
    assert not (tmp_path / "assets" / "page-001.png").exists()  # nothing rendered for nothing


def test_pdf_table_geo_rows_and_words_follow_the_merged_rows(
    pdf_file: Path, tmp_path: Path
) -> None:
    """MIG-3f-3b-1: one row band per row (the repeated header of page 2 dropped with its row)
    and every non-Thai word with its x, so a later reader can place a value by position."""
    table = next(
        b for b in PdfReader(pdf_file, tmp_path / "assets").read().blocks if isinstance(b, Table)
    )
    geo = table.geo
    assert geo is not None and len(geo["rows"]) == len(table.rows) == 4
    assert [r[0] for r in geo["rows"]] == [1, 1, 1, 2]
    p, y0, y1 = geo["rows"][1]
    assert (p, y0, y1) == (1, 182, 204), "ABC101 row band from its cell boxes"
    words = {(w[0], w[4]): w for w in geo["words"]}
    plo2 = words[(1, "PLO2")]
    assert 312 <= (plo2[1] + plo2[2]) / 2 <= 432, "PLO2 sits in the third column (x 312–432)"
    assert (2, "PLO1") in words, "page-2 words are kept"
    assert (2, "ABC102") not in words, "names are read from rows, not kept as words"
    xs = [w for w in geo["words"] if w[4] == "x"]
    assert len(xs) == 3 and all(len(w) == 5 for w in xs)


def test_pdf_table_geo_skips_thai_words_and_maps_wingdings(tmp_path: Path) -> None:
    from ocl_api.ingest.pdf_reader import table_geo

    bbox = pymupdf.Rect(0, 0, 300, 100)
    rows = [[(0, 0, 100, 50), (100, 0, 300, 50)], [None, None]]
    words = [
        (5, 10, 40, 20, "ศษ111", 0, 0, 0),
        (45, 10, 60, 20, "Ethics", 0, 0, 0),
        (110, 10, 130, 20, "1,2", 0, 0, 0),
        (150, 10, 160, 20, "", 0, 0, 0),
        (400, 10, 420, 20, "K1", 0, 0, 0),  # outside the table
    ]
    geo = table_geo(7, bbox, rows, words)
    assert geo["rows"] == [[7, 0, 50], [7, 0, 50]], "an all-merged row keeps the band above"
    assert [w[4] for w in geo["words"]] == ["1,2", "●"]
    assert geo["words"][0] == [7, 110, 130, 15, "1,2"]


def test_ruled_table_missed_by_layout_model(tmp_path: Path, monkeypatch) -> None:
    """MIG-3f-3c-3: PyMuPDF's layout model can miss a fully ruled table (25510091108027
    pp.74-81); a page with that many rules is read again without it. A page with few rules
    is not, and a reader already set to use_layout=False is left as it is."""
    from ocl_api.ingest import pdf_reader

    f = tmp_path / "ruled.pdf"
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    rows = [["Course", "PLO1", "PLO2", "PLO3"], ["ABC101", "1", "", "2"], ["ABC102", "", "3", ""]]
    for i, row in enumerate(rows):
        for j, cell in enumerate(row):
            r = pymupdf.Rect(72 + j * 100, 100 + i * 22, 172 + j * 100, 122 + i * 22)
            for a, b in ((r.tl, r.tr), (r.bl, r.br), (r.tl, r.bl), (r.tr, r.br)):
                page.draw_line(a, b, color=(0, 0, 0), width=0.5)
            page.insert_text((r.x0 + 4, r.y1 - 7), cell, fontsize=9)
    doc.save(str(f))
    doc.close()

    calls: list[dict] = []
    real = pymupdf.Page.find_tables

    def layout_blind(self, *args, **kw):
        calls.append(kw)
        if kw.get("use_layout", True):
            return SimpleNamespace(tables=[])  # nothing, as the model does on such pages
        return real(self, *args, **kw)

    monkeypatch.setattr(pymupdf.Page, "find_tables", layout_blind)
    read = PdfReader(f, tmp_path / "assets", ocr=False).read()
    assert [t.rows for t in read.blocks if isinstance(t, Table)] == [rows]
    assert any("without the layout model" in n for n in read.notes)

    calls.clear()
    monkeypatch.setattr(pdf_reader, "MIN_RULES", 10_000)
    assert not [
        b for b in PdfReader(f, tmp_path / "a2", ocr=False).read().blocks if isinstance(b, Table)
    ]
    assert calls == [{}]

    calls.clear()
    monkeypatch.setattr(pdf_reader, "MIN_RULES", 40)
    off = PdfReader(f, tmp_path / "a3", ocr=False)
    off.find_tables_kwargs = {"use_layout": False}
    assert [b.rows for b in off.read().blocks if isinstance(b, Table)] == [rows]
    assert calls == [{"use_layout": False}]


def test_rotated_landscape_table_page(tmp_path: Path) -> None:
    """MIG-3f-3c-5: a landscape table page turned for display by /Rotate 270 (25630094000248
    pp.75-94). Text came in unrotated coordinates and table cells in rotated ones, so each
    cell took another cell's text. The page is now read unrotated; a rotated page without
    text (a scan) keeps its rotation."""
    f = tmp_path / "rotated.pdf"
    doc = pymupdf.open()
    page = doc.new_page(width=792, height=612)
    rows = [["Course", "PLO1", "PLO2", "PLO3"], ["ABC101", "1", "", "2"], ["ABC102", "", "3", ""]]
    _draw_table(page, 72, 100, rows)
    for k in range(4):
        page.insert_text((72, 300 + 14 * k), f"Line {k} of the notes under the table", fontsize=9)
    page.set_rotation(270)
    scan = doc.new_page(width=792, height=612)
    scan.insert_image(pymupdf.Rect(72, 72, 172, 172), stream=PNG)
    scan.set_rotation(270)
    doc.save(str(f))
    doc.close()

    read = PdfReader(f, tmp_path / "assets", ocr=False).read()
    assert [t.rows for t in read.blocks if isinstance(t, Table)] == [rows]
    assert [n for n in read.notes if "/Rotate" in n] == [
        "page 1: /Rotate ignored, text upright without it"
    ]
