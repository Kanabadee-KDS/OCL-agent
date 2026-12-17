#!/usr/bin/env python3
# ruff: noqa: E501  (Thai instructions and row labels read better unbroken)
"""MIG-5: the eyeball-check workbook for a random 10% of the migration books.

    uv run python tools/mig5_review.py --run data/migration/run-20261217 \
        --pdfs "samples/migration/ไฟล์หลักสูตร" --out "data/migration/xlsx-20261217/_แบบตรวจ.xlsx"

Books are drawn with a fixed seed (written in the workbook) so the draw can be repeated. Rows
follow the WP5 accuracy test (docs/testing/accuracy-test-guide_ocl.md, rules 8.3 of
test-manual_ocl.md): main fields, responsible teachers, every PLO, structure nodes, the course
count plus a seeded sample of courses (Thai name, credits), approvals. The team writes the
book's value first; the system's value is in a column hidden in the file, opened only to judge.

`--precheck <xlsx>` also writes a separate workbook with a text check: is the system's value
on the cited page (±1, rule 8.3) of the PDF's text? It is not a verdict: scanned pages, counts
and values not found still need eyes, and the team's workbook never shows it.
"""

from __future__ import annotations

import argparse
import json
import random
import re
import sys
from pathlib import Path
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

sys.path.insert(0, str(Path(__file__).resolve().parent))
from accuracy_sheet import INFO, flat_structure, page_of, show  # noqa: E402

SEED = 20261217
RESULTS = ["ตรง", "ไม่ตรง", "ก้ำกึ่ง"]
COURSES_PER_BOOK = 8
COLS = [
    ("TC_ID", 9), ("เล่ม", 26), ("ไฟล์ PDF", 30), ("ส่วน", 14), ("รายการ", 22),
    ("สิ่งที่ต้องตรวจ", 34), ("หน้าโดยประมาณ", 9), ("ค่าในเล่มจริง (กรอกก่อนเปิดคอลัมน์ถัดไป)", 40),
    ("ค่าในระบบ (ซ่อนไว้ เปิดหลังกรอกครบ)", 40), ("ผล", 10), ("ผู้ตรวจ", 14), ("วันที่ตรวจ", 12),
    ("หมายเหตุ", 40),
]  # fmt: skip
SYSTEM_COL = "ค่าในระบบ (ซ่อนไว้ เปิดหลังกรอกครบ)"
RESULT_COL = "ผล"
COURSE_COUNT = "จำนวนรายวิชาทั้งหมดในเล่ม"


def load(d: Path, part: str) -> dict[str, Any]:
    p = d / f"{part}.json"
    return json.loads(p.read_text(encoding="utf-8")).get("data", {}) if p.exists() else {}


def draw(codes: list[str], n: int, seed: int = SEED) -> list[str]:
    """n codes drawn at random; the same seed and list always give the same draw."""
    return sorted(random.Random(seed).sample(sorted(codes), n))


def book_rows(code: str, d: Path, pdf_rel: str, title: str, scanned: set[int]) -> list[dict]:
    """The rows to check for one book (system values from its extract dir)."""
    rows: list[dict] = []
    rng = random.Random(f"{SEED}-{code}")

    def add(part, item, what, page, value, note=""):
        if page and int(page) in scanned:
            note = "; ".join(x for x in ("หน้าสแกน: อ่านจากภาพ", note) if x)
        elif not page and item != COURSE_COUNT:
            # values the LLM added carry no page: the code or field name finds them
            where = "ค้นด้วยรหัสวิชาในคอลัมน์ E" if part == "รายวิชา" else "ค้นในหมวดที่เกี่ยวข้อง"
            note = "; ".join(x for x in (f"ระบบไม่ได้ระบุหน้า: {where}", note) if x)
        rows.append({"เล่ม": f"{code} {title}", "ไฟล์ PDF": pdf_rel, "ส่วน": part, "รายการ": item,
                     "สิ่งที่ต้องตรวจ": what, "หน้าโดยประมาณ": page or "", SYSTEM_COL: value,
                     "หมายเหตุ": note})  # fmt: skip

    info = load(d, "info")
    for key, what in INFO:
        add("ข้อมูลหลัก", key, what, page_of((info.get("meta") or {}).get(key)),
            show((info.get("values") or {}).get(key)))  # fmt: skip
    for t in load(d, "teachers").get("teachers") or []:
        if t.get("responsible"):
            add("อาจารย์", f"ลำดับ {t.get('order')}", "ชื่อ-สกุล อาจารย์ผู้รับผิดชอบหลักสูตร (ไม่รวมตำแหน่งวิชาการ)",
                page_of(t.get("meta")), show(t.get("name")))  # fmt: skip
    for p in load(d, "plo").get("plos") or []:
        label = p.get("code", "") + (f" · {p['plan']}" if p.get("plan") else "")
        add("PLO", label, "ข้อความ PLO เต็ม (รวมส่วนที่ขึ้นบรรทัดใหม่)", page_of(p.get("meta")),
            show(p.get("text")))  # fmt: skip
    for _, _, n in flat_structure(load(d, "structure").get("tree"))[:15]:
        label = f"{n.get('number', '')} {n.get('name', '')}".strip()
        add("โครงสร้างหลักสูตร", label, "ชื่อหมวด/กลุ่มวิชา และหน่วยกิต (รูปแบบ ชื่อ · หน่วยกิต)",
            page_of(n.get("meta")), f"{show(n.get('name'))} · {show(n.get('credits'))}")  # fmt: skip
    courses = load(d, "courses").get("courses") or []
    add("รายวิชา", COURSE_COUNT, "นับรหัสวิชาทุกตัวในหมวด 4 ข้อ 3 · ใช้ตรวจรายวิชาตกหล่นหรือแต่งเพิ่ม",
        "", str(len(courses)), "จดวิธีนับในหมายเหตุ เช่น นับจากตารางรายวิชา หน้า 26–30")  # fmt: skip
    for c in rng.sample(courses, min(COURSES_PER_BOOK, len(courses))):
        for field, what in (
            ("name_th", "ชื่อวิชาภาษาไทย"),
            ("credit_text", "หน่วยกิต x(a-b-c) ตรงทั้ง 4 ตัว"),
        ):
            add("รายวิชา", c.get("code_th") or "", what, page_of(c.get("meta")), show(c.get(field)))
    appr = load(d, "appr")
    add("การอนุมัติ", "status", "สถานภาพหลักสูตร (ใหม่ / ปรับปรุง)",
        page_of((appr.get("meta") or {}).get("status")), show(appr.get("status")))  # fmt: skip
    for a in appr.get("approvals") or []:
        date = (a.get("date") or {}).get("text") or ""
        add("การอนุมัติ", a.get("level") or "", "หน่วยงานที่อนุมัติ · ครั้งที่ประชุม · วันที่",
            page_of(a.get("meta")), f"{show(a.get('level'))} · {show(a.get('meeting_no'))} · {show(date)}")  # fmt: skip
    return rows


def collect(run: Path, pdfs: Path, n: int, seed: int) -> tuple[list[dict], list[dict]]:
    books = {}
    for d in sorted(run.glob("*/extract")):
        m = json.loads((d.parent / "metrics.json").read_text(encoding="utf-8"))
        books[m["code"]] = (d, m)
    picked = draw(list(books), n, seed)
    rows, chosen = [], []
    for code in picked:
        d, m = books[code]
        pdf = next(pdfs.rglob(f"{code}*.pdf"))
        rel = str(pdf.relative_to(pdfs.parent))
        doc = json.loads((d.parent / "ingest" / "document.json").read_text(encoding="utf-8"))
        title = re.sub(r"^\d{14}_\d+_", "", pdf.stem)
        chosen.append({"code": code, "title": title, "pdf": rel, "pages": doc["pages"],
                       "scanned": len(doc.get("scanned_pages") or [])})  # fmt: skip
        rows += book_rows(code, d, rel, title, set(doc.get("scanned_pages") or []))
    for i, r in enumerate(rows, 1):
        r["TC_ID"] = f"MIG5-{i:03d}"
    return rows, chosen


def _head(ws, cells: list[str]) -> None:
    ws.append(cells)
    for c in ws[ws.max_row]:
        c.font = Font(bold=True)
        c.fill = PatternFill("solid", fgColor="DDE7F3")
        c.alignment = Alignment(wrap_text=True, vertical="top")


def write_review(rows: list[dict], chosen: list[dict], out: Path, seed: int, total: int) -> None:
    wb = Workbook()
    guide = wb.active
    guide.title = "วิธีตรวจ"
    steps = [
        "แบบตรวจด้วยตา MIG-5 · สุ่ม 10% ของเล่มที่สกัด (รูปแบบเดียวกับ WP5)",
        f"สุ่ม {len(chosen)} จาก {total} เล่ม ด้วย seed {seed} (สุ่มซ้ำได้ผลเดิม: tools/mig5_review.py)",
        "1. เปิดไฟล์ PDF ตามคอลัมน์ C ไปที่หน้าในคอลัมน์ G หรือค้นด้วย Ctrl/Cmd+F",
        "2. กรอกค่าตามเล่มในคอลัมน์ H ให้ครบทุกแถวก่อน · ห้ามเปิดคอลัมน์ I (ซ่อนไว้) จนกรอกครบ",
        "   เล่มไม่มีค่านั้น ให้กรอก (ว่าง) · ไม่แน่ใจ ให้กรอกค่าที่คิดว่าถูกแล้วเขียน 'ไม่แน่ใจ: เหตุผล' ในหมายเหตุ",
        "3. กรอกครบแล้ว เลือกหัวคอลัมน์ H ถึง J > คลิกขวา > Unhide แล้วเลือกผลในคอลัมน์ J",
        "   ตรง = เหมือนเล่มทุกตัวอักษร (ไม่นับช่องว่างซ้ำ การขึ้นบรรทัด ช่องว่างรอบวงเล็บ · เลขไทย = เลขอารบิก)",
        "   ไม่ตรง = สะกดต่าง สระ/วรรณยุกต์หาย ตัวเลขต่าง ขาดหรือเกินคำ · ระบบว่างแต่เล่มมีค่า · เล่มไม่มีแต่ระบบมีค่า",
        "   ก้ำกึ่ง = ตัดสินไม่ได้ เขียนเหตุผลในหมายเหตุ ให้ PM ตัดสิน",
        "4. กรอกผู้ตรวจและวันที่ทุกแถว · ทุกแถว 'ไม่ตรง' เปิด 1 แถวใน issue-log ประเภท 'ข้อมูลสกัดผิด'",
        "5. sheet สรุป นับผลให้อัตโนมัติ: ความถูกต้อง = ตรง ÷ (ตรง + ไม่ตรง) แยกตามส่วนและตามเล่ม",
        "กฎเต็ม: docs/testing/test-manual_ocl.md ข้อ 8.3 · คู่มือ WP5: docs/testing/accuracy-test-guide_ocl.md",
    ]
    for s in steps:
        guide.append([s])
    guide["A1"].font = Font(bold=True, size=13)
    guide.column_dimensions["A"].width = 120

    books = wb.create_sheet("เล่มที่สุ่ม")
    _head(books, ["รหัส 14 หลัก", "ชื่อเล่ม", "ไฟล์ PDF", "หน้า", "หน้าสแกน", "จำนวนแถวที่ต้องตรวจ"])
    for b in chosen:
        n = sum(1 for r in rows if r["เล่ม"].startswith(b["code"]))
        books.append([b["code"], b["title"], b["pdf"], b["pages"], b["scanned"], n])
    for col, w in zip("ABCDEF", (16, 50, 70, 8, 10, 12), strict=True):
        books.column_dimensions[col].width = w

    ws = wb.create_sheet("ตรวจ")
    _head(ws, [c for c, _ in COLS])
    keys = [c for c, _ in COLS]
    for r in rows:
        ws.append([r.get(k, "") for k in keys])
    for row in ws.iter_rows(min_row=2):
        for c in row:
            c.alignment = Alignment(wrap_text=True, vertical="top")
            if isinstance(c.value, str):
                c.data_type = "s"
    for i, (_, w) in enumerate(COLS, 1):
        ws.column_dimensions[get_column_letter(i)].width = w
    sys_letter = get_column_letter(keys.index(SYSTEM_COL) + 1)
    ws.column_dimensions[sys_letter].hidden = True
    res = get_column_letter(keys.index(RESULT_COL) + 1)
    dv = DataValidation(type="list", formula1='"' + ",".join(RESULTS) + '"', allow_blank=True)
    dv.add(f"{res}2:{res}{ws.max_row}")
    ws.add_data_validation(dv)
    blind = get_column_letter(keys.index(COLS[7][0]) + 1)
    for c in ws[blind][1:]:
        c.fill = PatternFill("solid", fgColor="FFF2CC")
    ws.freeze_panes = "F2"
    ws.auto_filter.ref = f"A1:{get_column_letter(len(keys))}{ws.max_row}"

    sm = wb.create_sheet("สรุป")
    last = ws.max_row
    part_col, book_col = (
        get_column_letter(keys.index("ส่วน") + 1),
        get_column_letter(keys.index("เล่ม") + 1),
    )
    rng = lambda col: f"ตรวจ!${col}$2:${col}${last}"  # noqa: E731
    _head(sm, ["แยกตาม", "ค่า", "แถว", "ตรง", "ไม่ตรง", "ก้ำกึ่ง", "ยังไม่ตรวจ", "ความถูกต้อง"])
    groups = [("ส่วน", p, part_col) for p in dict.fromkeys(r["ส่วน"] for r in rows)]
    groups += [("เล่ม", f"{b['code']} {b['title']}", book_col) for b in chosen]
    for kind, value, col in groups:
        i = sm.max_row + 1
        cond = f"{rng(col)},B{i}"
        sm.append([kind, value, f"=COUNTIFS({cond})",
                   *[f'=COUNTIFS({cond},{rng(res)},"{v}")' for v in RESULTS],
                   f'=COUNTIFS({cond},{rng(res)},"")',
                   f'=IF(D{i}+E{i}=0,"",D{i}/(D{i}+E{i}))'])  # fmt: skip
        sm[f"H{i}"].number_format = "0.0%"
    i = sm.max_row + 1
    sm.append(["รวม", "ทุกแถว", f"=COUNTA({rng(part_col)})",
               *[f'=COUNTIF({rng(res)},"{v}")' for v in RESULTS], f'=COUNTBLANK({rng(res)})',
               f'=IF(D{i}+E{i}=0,"",D{i}/(D{i}+E{i}))'])  # fmt: skip
    sm[f"H{i}"].number_format = "0.0%"
    for c in sm[i]:
        c.font = Font(bold=True)
    for col, w in zip("ABCDEFGH", (10, 60, 8, 8, 8, 8, 11, 12), strict=True):
        sm.column_dimensions[col].width = w
    out.parent.mkdir(parents=True, exist_ok=True)
    wb.save(out)


# ---------------------------------------------------------------- pre-check (not for the team)

_THAI_DIGITS = str.maketrans("๐๑๒๓๔๕๖๗๘๙", "0123456789")


_DATE_WORDS = re.compile(r"พ\.\s*ศ\.|เดือน")
# the PDF text layer itself can be wrong, so a match proves nothing for these: a zero-width
# nikhahit mapped to a space turns คำ into "ค า" in book and system alike (MIG-5, 17 ธ.ค. 2569)
SPLIT_AM = re.compile(r"[ก-ฮ] า")
# shapes that are wrong whatever the page says (each seen in the MIG-5 sample)
SURE_WRONG = [
    ("PLO", re.compile(r"PLO\s*\d+\s*:"), "PLO นี้กลืนข้อความ PLO ถัดไป: ไม่ตรงแน่นอน"),
    ("PLO", re.compile(r"^(ผลลัพธ์การเรียนรู้|เป็นผลลัพธ์)"), "ได้หัวข้อแทนข้อความ PLO: ไม่ตรงแน่นอน"),
    ("รายวิชา", re.compile(r"^\d+(\.\d+){2,}\s"), "หัวข้อชุดวิชาติดมากับชื่อวิชา: ไม่ตรงแน่นอน"),
]


def norm83(s: Any) -> str:
    """Rule 8.3: ignore whitespace and case; Thai digits equal Arabic digits. Approval dates are
    stored without 'พ.ศ.'/'เดือน', so those words are dropped on both sides."""
    s = _DATE_WORDS.sub("", str(s or ""))
    return re.sub(r"\s+", "", s).lower().translate(_THAI_DIGITS)


def precheck(rows: list[dict], pdfs: Path, out: Path) -> dict[str, int]:
    import pymupdf

    from ocl_api.ingest.glyphs import map_thai_pua
    from ocl_api.ingest.tounicode import repair_tounicode

    texts: dict[str, list[str]] = {}
    tally: dict[str, int] = {}
    for r in rows:
        pdf = pdfs.parent / r["ไฟล์ PDF"]
        if r["ไฟล์ PDF"] not in texts:
            with pymupdf.open(pdf) as doc:
                repair_tounicode(doc)
                texts[r["ไฟล์ PDF"]] = [norm83(map_thai_pua(p.get_text())) for p in doc]
        pages = texts[r["ไฟล์ PDF"]]
        value, page = r[SYSTEM_COL], r["หน้าโดยประมาณ"]
        if r["รายการ"] == COURSE_COUNT:
            verdict = "ต้องนับด้วยคน"
        elif value == "(ว่าง)":
            verdict = "ระบบว่าง: ต้องดูด้วยตาว่าเล่มมีค่าหรือไม่"
        elif "หน้าสแกน" in r["หมายเหตุ"]:
            verdict = "หน้าสแกน: ต้องดูภาพ"
        elif SPLIT_AM.search(str(value)):
            verdict = "สระอำหาย (ค า): ไม่ตรงแน่นอน"
        elif wrong := next(
            (m for part, rx, m in SURE_WRONG if r["ส่วน"] == part and rx.search(str(value))), None
        ):
            verdict = wrong
        else:
            parts = [norm83(x) for x in str(value).split(" · ") if x not in ("(ว่าง)",)]
            near = range(int(page) - 2, int(page) + 1) if page else range(len(pages))
            hay = "".join(pages[i] for i in near if 0 <= i < len(pages))
            found = all(p and p in hay for p in parts)
            anywhere = all(p and any(p in t for t in pages) for p in parts)
            if found:
                verdict = "พบตรงในหน้าที่อ้าง (±1)" if page else "พบในเล่ม (ระบบไม่ได้ระบุหน้า)"
            else:
                verdict = "พบในเล่มแต่คนละหน้า" if anywhere else "ไม่พบข้อความนี้ในเล่ม: ต้องดูด้วยตา"
        r["ผลตรวจข้อความ"] = verdict
        tally[verdict] = tally.get(verdict, 0) + 1
    wb = Workbook()
    ws = wb.active
    ws.title = "ตรวจข้อความ"
    keys = [
        "TC_ID",
        "เล่ม",
        "ส่วน",
        "รายการ",
        "สิ่งที่ต้องตรวจ",
        "หน้าโดยประมาณ",
        SYSTEM_COL,
        "ผลตรวจข้อความ",
    ]
    _head(ws, keys)
    for r in rows:
        ws.append([r.get(k, "") for k in keys])
    for i, w in enumerate((10, 26, 14, 22, 30, 9, 50, 34), 1):
        ws.column_dimensions[get_column_letter(i)].width = w
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = f"A1:H{ws.max_row}"
    out.parent.mkdir(parents=True, exist_ok=True)
    wb.save(out)
    return tally


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument(
        "--run", type=Path, required=True, help="batch dir: <code>/extract, metrics.json"
    )
    ap.add_argument("--pdfs", type=Path, required=True, help="folder of the source PDFs")
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--n", type=int, default=0, help="books to draw (default: 10%%, at least 1)")
    ap.add_argument("--seed", type=int, default=SEED)
    ap.add_argument("--precheck", type=Path, help="also write the text pre-check workbook here")
    args = ap.parse_args(argv)
    total = len(list(args.run.glob("*/extract")))
    n = args.n or max(1, round(total * 0.1))
    rows, chosen = collect(args.run, args.pdfs, n, args.seed)
    write_review(rows, chosen, args.out, args.seed, total)
    print(f"{args.out}: {len(rows)} rows from {len(chosen)} of {total} books (seed {args.seed})")
    for b in chosen:
        print(f"  {b['code']} {b['title']} · {b['pages']} pages · {b['scanned']} scanned")
    if args.precheck:
        for k, v in precheck(rows, args.pdfs, args.precheck).items():
            print(f"  precheck {k}: {v}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
