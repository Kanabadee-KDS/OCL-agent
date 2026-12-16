"""tools/migration_triage.py (MIG-0): read-only triage of the customer's curriculum PDFs."""

from __future__ import annotations

import csv
import importlib.util
from pathlib import Path

import pymupdf

ROOT = Path(__file__).resolve().parents[3]
spec = importlib.util.spec_from_file_location(
    "migration_triage", ROOT / "tools" / "migration_triage.py"
)
mt = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mt)


def test_name_parts_reads_code_number_and_title() -> None:
    assert mt.name_parts("25550091103937_41216601_วท.บ. สาขาวิชาวิทยาศาสตร์การกีฬา") == (
        "25550091103937",
        "41216601",
        "วท.บ. สาขาวิชาวิทยาศาสตร์การกีฬา",
    )
    # one customer file has a space after the first underscore
    assert mt.name_parts("25510091107994_ 10216601_ศศ.บ ปรัชญาและศาสนา")[:2] == (
        "25510091107994",
        "10216601",
    )
    assert mt.name_parts("เล่มไม่มีรหัส") == ("", "", "เล่มไม่มีรหัส")


def test_level_from_the_curriculum_name() -> None:
    assert mt.level_of("วท.บ. กายภาพบำบัด") == "ตรี"
    assert mt.level_of("ศศ.วท.บ. ผู้ประกอบการใหม่สร้างสรรค์") == "ตรี"
    assert mt.level_of("ศศ.บ ปรัชญาและศาสนา") == "ตรี"
    assert mt.level_of("เภสัชศาสตรบัณฑิต (โครงการร่วมฯ)") == "ตรี"
    assert mt.level_of("ศศ.ม. เศรษฐศาสตร์ธุรกิจ") == "โท"
    assert mt.level_of("วิทยาศาสตรมหาบัณฑิต") == "โท"
    assert mt.level_of("ปร.ด. เศรษฐศาสตร์") == "เอก"
    assert mt.level_of("ปรัชญาดุษฎีบัณฑิต") == "เอก"
    assert mt.level_of("หลักสูตรทดลอง") == ""


def test_ranges_and_chapters() -> None:
    assert mt.ranges([7, 1, 2, 3, 9, 10]) == "1-3,7,9-10"
    assert mt.ranges([]) == ""
    text = "สารบัญ หมวดที่ 1 ข้อมูลทั่วไป หมวด ที่ 4 โครงสร้าง หมวดที่ 10 ไม่นับ หมวดที่1"
    assert mt.chapters_in(text) == [1, 4]


def test_char_signals_tell_the_three_text_problems_apart() -> None:
    # "หน่วยกิต" with the tone mark in its shifted private-use form (as TH Sarabun PDFs give it)
    shifted = "หน" + chr(0xF70A) + "วยกิต"
    wingdings = chr(0xF0FE)  # a symbol-font tick, which the reader maps already
    # a broken font map turns the tone mark into ASCII or Latin (both seen in customer books)
    garbled = ["หนBวยกิต", "ให\\ผู\\เรียน", "ชื" + chr(0x00C9) + "อหลักสูตร"]
    legit = ["Résumé in an English line", "วิชา ENG101 และ CS", "þ หลักสูตรแบบเต็มเวลา"]
    s = mt.char_signals("\n".join([shifted, wingdings, *garbled, *legit]))
    assert s == {"thai_shifted_pua": 1, "symbol_pua": 1, "broken_font_hits": 4}


def test_code_found_in_thai_digits_or_with_separators() -> None:
    assert mt.code_in("25550091103937", "รหัสหลักสูตร ๒๕๕๕๐๐๙๑๑๐๓๙๓๗")
    assert mt.code_in("25550091103937", "รหัส 2555 0091 1039 37")
    assert not mt.code_in("25550091103937", "รหัสหลักสูตร xxxx")
    assert not mt.code_in("", "25550091103937")


def _pdf(path: Path, pages: list[str]) -> None:
    doc = pymupdf.open()
    for text in pages:
        page = doc.new_page()
        if text:
            page.insert_text((72, 72), text)
    doc.save(path)
    doc.close()


def test_triage_counts_pages_scans_codes_and_duplicates(tmp_path: Path) -> None:
    src = tmp_path / "files"
    year = src / "2566"
    year.mkdir(parents=True)
    body = "Curriculum code 2555 0091 103937 and enough text to count as a text page."
    _pdf(year / "25550091103937_41216601_วท.บ. ทดสอบ.pdf", [body, "", body])
    (year / "25550091103937_41216601_วท.บ. สำเนา.pdf").write_bytes(
        (year / "25550091103937_41216601_วท.บ. ทดสอบ.pdf").read_bytes()
    )
    _pdf(src / "เล่มสแกน.pdf", ["", ""])

    rows = {r["file"]: r for r in mt.triage(src)}
    a = rows["25550091103937_41216601_วท.บ. ทดสอบ.pdf"]
    assert (a["year"], a["pages"], a["text_pages"], a["scanned_pages"]) == ("2566", 3, 2, 1)
    assert (a["scanned_list"], a["kind"], a["level"], a["code_in_text"]) == (
        "2",
        "mixed",
        "ตรี",
        "yes",
    )
    assert a["duplicate_of"] == ""
    copy = rows["25550091103937_41216601_วท.บ. สำเนา.pdf"]
    assert copy["duplicate_of"] == "2566/25550091103937_41216601_วท.บ. ทดสอบ.pdf"
    scan = rows["เล่มสแกน.pdf"]
    assert (scan["year"], scan["kind"], scan["code"], scan["code_in_text"]) == (
        "",
        "scanned",
        "",
        "",
    )

    out = tmp_path / "out" / "triage.csv"
    mt.write_csv(list(rows.values()), out)
    assert out.read_bytes().startswith(b"\xef\xbb\xbf")  # BOM: Excel opens Thai correctly
    with out.open(encoding="utf-8-sig", newline="") as f:
        assert len(list(csv.DictReader(f))) == 3
    # the source files are untouched: nothing is written next to them
    assert sorted(p.name for p in src.rglob("*") if p.is_file()) == sorted(rows)
