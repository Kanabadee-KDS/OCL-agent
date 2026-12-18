"""MIG-1b `ocl export`: extract dirs -> one Excel workbook per book, Thai sheets, 2 header rows."""

from __future__ import annotations

import json
from pathlib import Path

from openpyxl import load_workbook

from ocl_api.cli import main
from ocl_api.export import (
    GUIDE,
    LABELS,
    SHEETS,
    SUMMARY,
    export,
    find_extract_dirs,
    load_book,
    workbook_name,
)

META = {
    "confidence": "high",
    "source": {"page": 7, "snippet": "x"},
    "by": "parser",
    "inferred": False,
}


def _write(d: Path, source: str, *, code: str | None, courses: int, llm: bool = False) -> None:
    d.mkdir(parents=True)
    parts = {
        "info": {
            "fields": [
                {"key": "program_code", "label": "รหัส", "group": "ทะเบียน", "kind": "text"},
                {"key": "name_th", "label": "ชื่อ", "group": "ทะเบียน", "kind": "text"},
                {"key": "program_categories", "label": "ประเภท", "group": "x", "kind": "list"},
            ],
            "values": {
                "program_code": code,
                "name_th": "หลักสูตร\nวิทยาศาสตรบัณฑิต   ทดสอบ",
                "program_categories": ["วิชาการ", "เต็มเวลา"],
            },
            "meta": {"name_th": META},
            "majors": [{"name": "เอก ก", "meta": META}],
            "collaborations": [],
            "careers": [{"group": None, "name": "นักวิจัย", "meta": META}],
        },
        "teachers": {
            "teachers": [
                {
                    "order": 1, "responsible": True, "rank": "อาจารย์", "doctor": True,
                    "name": "ทดสอบ ใจดี", "group": None, "highest_level": "เอก",
                    "institutions_text": "มศว",
                    "degrees": [
                        {"degree": "วท.บ.", "field": "เคมี", "year": 2540, "level": "ตรี", "institution": "มศว"},
                        {"degree": "ปร.ด.", "field": "เคมี", "year": 2550, "level": "เอก", "institution": "จุฬา"},
                    ],
                    "meta": META,
                }
            ]
        },
        "plan": {
            "plans": [{"name": None, "years": ["2566", "2567"], "rows": [{"label": "ชั้นปีที่ 1", "values": [40, 40]}],
                       "total": [40, 80], "graduates": None, "meta": META}],
            "teaching_modes": ["On-site", "WIL"],
            "teaching_methods": [{"outcome": "PLO1", "methods": "บรรยาย", "meta": META}],
            "meta": {"teaching_modes": META},
        },
        "plo": {"plos": [{"code": "PLO1", "plan": None, "text": "อธิบายได้",
                          "sub_plos": [{"code": "PLO1.1", "text": "ย่อย", "meta": META}],
                          "meta": {**META, "alternatives": [{"text": "อีกแบบ", "page": 9, "from": "table"}]}}]},
        "ksec": {"plos": [{"code": "PLO1", "plan": None, "group": None, "text": "อธิบายได้",
                           "items": [{"code": "K1-1", "category": "K", "subtype": None, "text": "รู้", "meta": META}]}],
                 "codes": ["K1-1"]},
        "structure": {"total_credits": 120, "tree": [
            {"number": "1", "level": 1, "name": "หมวดศึกษาทั่วไป", "credits": 30, "meta": META, "children": [
                {"number": "1.1", "level": 2, "name": "กลุ่มภาษา", "credits": 12, "children": []}]}]},
        "modules": {"modules": [{"number": "1", "name_th": "ชุด ก", "name_en": None, "credits": 6, "counted": True,
                                 "group": "ก", "major": None, "description_th": "บรรยาย", "description_en": None,
                                 "course_codes": ["มศว101", "มศว102"], "meta": META}]},
        "courses": {"courses": [
            {"code_th": f"มศว{100 + i}", "code_en": f"SWU{100 + i}", "name_th": f"วิชา {i}", "name_en": None,
             "credit_text": "3(3-0-6)", "credits": 3, "hours": {"lecture": 3, "lab": 0, "self": 6},
             "description_th": "คำอธิบาย", "description_en": None, "prerequisite": None, "group": "ก",
             "module": "ชุด ก", "meta": META}
            for i in range(courses)]},
        "mapping": {"rows": [{"course_code": "มศว100", "course_name": "วิชา 0", "group": "ก",
                              "plos": ["PLO1", "PLO2"], "meta": META}],
                    "ksec_rows": [{"course_code": "มศว100", "course_name": "วิชา 0", "group": "ก",
                                   "by_column": {"K1": ["K1-1"], "S1": ["S1-1", "S1-2"]}, "meta": META}]},
        "appr": {"status": "ปรับปรุง", "start_semester": 1, "start_year": 2566, "previous_program": "เดิม",
                 "previous_year": 2561, "missing_levels": ["อว. รับทราบ"],
                 "approvals": [{"level_key": "council", "level": "สภา", "meeting_no": "1/2566",
                                "date": {"text": "1 มกราคม 2566", "iso": "2023-01-01"}, "resolution": "อนุมัติ",
                                "pending": False, "meta": META}]},
    }  # fmt: skip
    for key, data in parts.items():
        j = {"part": key, "data": data, "notes": []}
        if llm and key == "courses":
            j["llm"] = {"provider": "gemini", "model": "gemini-x", "calls": 2, "prompt_tokens": 900,
                        "completion_tokens": 300, "seconds": 9.0}  # fmt: skip
        (d / f"{key}.json").write_text(json.dumps(j, ensure_ascii=False), encoding="utf-8")
    checks = [{"key": "credits_total", "status": "pass", "message": "ok", "part": "structure"},
              {"key": "plo_covered", "status": "warn", "message": "ควร\nตรวจ", "part": "plo"}]  # fmt: skip
    (d / "checks.json").write_text(json.dumps(checks, ensure_ascii=False), encoding="utf-8")
    report = {"source": source, "provider": "gemini" if llm else None, "model": None}
    (d / "report.json").write_text(json.dumps(report, ensure_ascii=False), encoding="utf-8")


def _sheet(path: Path, name: str) -> tuple[list, list, list[dict]]:
    """(Thai header row, key row, data rows as {key: value}) of one sheet."""
    ws = load_workbook(path)[name]
    rows = list(ws.iter_rows(values_only=True))
    keys = list(rows[1])
    return list(rows[0]), keys, [dict(zip(keys, r, strict=True)) for r in rows[2:]]


A = "25550091103937_41216601_วท.บ. ก.pdf"


def test_one_workbook_per_book_with_one_sheet_per_table(tmp_path: Path) -> None:
    _write(tmp_path / "run" / "a" / "extract", A, code=None, courses=3, llm=True)
    _write(tmp_path / "run" / "b" / "extract", "เล่ม ข.pdf", code="25490091111963", courses=2)
    # a parser-only copy next to a book is not a second book
    _write(tmp_path / "run" / "b" / "extract-llm", "เล่ม ข.pdf", code="25490091111963", courses=9)

    written = export([tmp_path / "run"], tmp_path / "xlsx")

    assert sorted(written) == ["25550091103937_41216601_วท.บ. ก.xlsx", "เล่ม ข.xlsx"]
    assert sorted(p.name for p in (tmp_path / "xlsx").iterdir()) == sorted(written)
    a = tmp_path / "xlsx" / "25550091103937_41216601_วท.บ. ก.xlsx"
    wb = load_workbook(a)
    assert wb.sheetnames == [SUMMARY, GUIDE] + [s.name for s in SHEETS]
    assert all(len(n) <= 31 for n in wb.sheetnames)  # Excel's limit
    expected = {
        "ข้อมูลหลัก": 3, "วิชาเอก ความร่วมมือ อาชีพ": 2, "อาจารย์": 1, "วุฒิอาจารย์": 2,
        "แผนรับนิสิต": 4, "รูปแบบและวิธีสอน": 3, "PLO": 2, "KSEC": 1, "โครงสร้างหลักสูตร": 2,
        "ชุดวิชา": 1, "รายวิชา": 3, "Mapping PLO": 2, "Mapping KSEC": 3, "การอนุมัติ": 1,
        "ผลตรวจ": 2,
    }  # fmt: skip
    for name, n in expected.items():
        assert written[a.name][name] == n, name
        assert len(_sheet(a, name)[2]) == n, name

    # every sheet: Thai header on top, keys below; the foreign key first (customer, 17 ธ.ค.)
    for sheet in SHEETS:
        thai, keys, rows = _sheet(a, sheet.name)
        assert keys == ["curriculum_ref", *sheet.columns] and "book" not in keys
        assert all(r["curriculum_ref"] == "25550091103937" for r in rows), sheet.name
        assert thai == [sheet.labels.get(k) or LABELS[k] for k in keys]
        assert all(any("฀" <= ch <= "๿" for ch in t) or t.isupper() for t in thai), thai
    ws = wb["รายวิชา"]
    assert ws.freeze_panes == "A3" and ws.auto_filter.ref.startswith("A2:")
    assert ws["A1"].font.bold and ws["A2"].value == "curriculum_ref" and ws["B2"].value == "code_th"

    summary = {r["item"]: r["value"] for r in _sheet(a, SUMMARY)[2]}
    assert summary["curriculum_ref"] == "25550091103937" and summary["book"] == A
    # the book has no code: program_code stays blank, the key still comes from the file name
    assert (summary["program_code"], summary["program_code_check"]) == (None, "not in book")
    assert summary["file_name_form"] == "ok"
    assert (summary["courses"], summary["checks_pass"], summary["llm_calls"]) == (3, 1, 2)
    b = {r["item"]: r["value"] for r in _sheet(tmp_path / "xlsx" / "เล่ม ข.xlsx", SUMMARY)[2]}
    assert (b["program_code"], b["curriculum_ref"]) == ("25490091111963", None)
    assert (b["program_code_check"], b["file_name_form"]) == ("differs", "no 14-digit key")

    guide = {r["sheet"]: r["rows"] for r in _sheet(a, GUIDE)[2]}
    assert {k: v for k, v in guide.items() if k in expected} == expected

    info = {r["field"]: r for r in _sheet(a, "ข้อมูลหลัก")[2]}
    assert info["name_th"]["value"] == "หลักสูตร วิทยาศาสตรบัณฑิต ทดสอบ"  # whitespace collapsed
    assert info["program_categories"]["value"] == "วิชาการ | เต็มเวลา"  # lists joined
    assert (info["name_th"]["confidence"], info["name_th"]["page"]) == ("high", 7)
    plo = _sheet(a, "PLO")[2]
    assert [(r["code"], r["parent"]) for r in plo] == [("PLO1", None), ("PLO1.1", "PLO1")]
    assert _sheet(a, "โครงสร้างหลักสูตร")[2][1]["path"] == "หมวดศึกษาทั่วไป > กลุ่มภาษา"
    assert _sheet(a, "ผลตรวจ")[2][1]["message"] == "ควร ตรวจ"


def test_curriculum_ref_is_the_first_14_digits_of_the_file_name(tmp_path: Path) -> None:
    # the customer's files: "<14 digits>_<8 digits>_<name>.pdf"; one lost its first "_"
    cases = {
        "25380091104316_110016901_ทันตแพทยศาสตรบัณฑิต.pdf": ("25380091104316", "ok", "match"),
        "2567009400081650446701_กศ.บ. ไฟฟ้า.pdf": (
            "25670094000816", "no '_' after the 14 digits", "differs"),
    }  # fmt: skip
    for i, (source, (ref, form, check)) in enumerate(cases.items()):
        d = tmp_path / str(i) / "extract"
        _write(d, source, code="25380091104316" if i == 0 else "25600091100221", courses=1)
        b = load_book(d)
        assert (b.curriculum_ref, b.file_name_form, b.program_code_check) == (ref, form, check)


def test_cells_stay_text_and_lose_control_characters(tmp_path: Path) -> None:
    d = tmp_path / "x" / "extract"
    _write(d, "x.pdf", code="1" * 14, courses=1)
    j = json.loads((d / "courses.json").read_text(encoding="utf-8"))
    j["data"]["courses"][0]["name_th"] = '=HYPERLINK("http://x")'
    j["data"]["courses"][0]["description_th"] = "ข้อความ\x08เพี้ยน\x1c"
    (d / "courses.json").write_text(json.dumps(j, ensure_ascii=False), encoding="utf-8")
    export([d], tmp_path / "o")
    ws = load_workbook(tmp_path / "o" / "x.xlsx")["รายวิชา"]
    keys = [c.value for c in ws[2]]
    name = ws.cell(3, keys.index("name_th") + 1)
    assert name.data_type == "s" and name.value == '=HYPERLINK("http://x")'  # not a formula
    assert ws.cell(3, keys.index("description_th") + 1).value == "ข้อความเพี้ยน"


def test_low_confidence_and_failed_checks_are_coloured(tmp_path: Path) -> None:
    d = tmp_path / "x" / "extract"
    _write(d, "x.pdf", code="1" * 14, courses=1)
    j = json.loads((d / "courses.json").read_text(encoding="utf-8"))
    j["data"]["courses"][0]["meta"] = {**META, "confidence": "low"}
    (d / "courses.json").write_text(json.dumps(j, ensure_ascii=False), encoding="utf-8")
    checks = [{"key": "k", "status": "fail", "message": "m", "part": "plo"}]
    (d / "checks.json").write_text(json.dumps(checks), encoding="utf-8")
    export([d], tmp_path / "o")
    wb = load_workbook(tmp_path / "o" / "x.xlsx")
    ws = wb["รายวิชา"]
    conf = ws.cell(3, [c.value for c in ws[2]].index("confidence") + 1)
    assert conf.value == "low" and conf.fill.fgColor.rgb.endswith("FCE4D6")
    ws = wb["ผลตรวจ"]
    status = ws.cell(3, [c.value for c in ws[2]].index("status") + 1)
    assert status.value == "fail" and status.fill.fgColor.rgb.endswith("F8CBAD")


def test_workbook_names_are_safe_and_unique(tmp_path: Path) -> None:
    _write(tmp_path / "r1" / "extract", "ก/ข:ค?.pdf", code="1" * 14, courses=1)
    _write(tmp_path / "r2" / "extract", "ก/ข:ค?.pdf", code="2" * 14, courses=1)
    assert workbook_name(load_book(tmp_path / "r1" / "extract")) == "ข_ค_.xlsx"
    written = export([tmp_path / "r1" / "extract", tmp_path / "r2" / "extract"], tmp_path / "o")
    assert sorted(written) == ["ข_ค_-2.xlsx", "ข_ค_.xlsx"]


def test_find_extract_dirs_takes_a_dir_as_is_and_skips_copies(tmp_path: Path) -> None:
    _write(tmp_path / "x" / "extract", "x.pdf", code="1" * 14, courses=1)
    _write(tmp_path / "x" / "extract-parser", "x.pdf", code="1" * 14, courses=1)
    assert find_extract_dirs([tmp_path]) == [tmp_path / "x" / "extract"]
    assert find_extract_dirs([tmp_path / "x" / "extract-parser"]) == [tmp_path / "x" / "extract-parser"]  # fmt: skip
    assert find_extract_dirs([tmp_path / "x" / "extract", tmp_path]) == [tmp_path / "x" / "extract"]
    assert load_book(tmp_path / "x" / "extract").source == "x.pdf"


def test_cli_export(tmp_path: Path, capsys) -> None:
    _write(tmp_path / "b" / "extract", "b.pdf", code="2" * 14, courses=4)
    assert main(["export", str(tmp_path / "b" / "extract"), "--out", str(tmp_path / "o")]) == 0
    out = capsys.readouterr().out
    assert "1 workbook(s)" in out and "b.xlsx" in out and "รายวิชา 4" in out
    assert (tmp_path / "o" / "b.xlsx").is_file()
    assert main(["export", str(tmp_path / "empty"), "--out", str(tmp_path / "o2")]) == 2


def test_mapping_sheets_carry_notes_for_the_reviewer(tmp_path: Path) -> None:
    """18 ธ.ค. 2569 (customer delivery): a course whose 4.1 marks and 4.2 numbers disagree, a
    course code misprinted in one of the two tables (MIG-3f-3c-7b) and an inferred row each get
    a note in 'หมายเหตุให้ผู้ตรวจ' on both mapping sheets, highlighted; agreeing rows get none."""
    d = tmp_path / "b" / "extract"
    d.mkdir(parents=True)

    def k(code: str, plos: list[str], inferred: bool = False) -> dict:
        meta = {**META, "inferred": inferred}
        return {"course_code": code, "course_name": "", "group": "", "plos": plos, "meta": meta,
                "by_column": {p.replace("PLO", "K"): [p.replace("PLO", "K") + "-1"] for p in plos}}  # fmt: skip

    parts = {
        "courses": {
            "courses": [
                {"code_th": "คม101", "name_th": "เคมี 1", "meta": META},
                {"code_th": "คม102", "name_th": "2.2.3.8 ชุดวิชาเคมี (Chem) เคมี 2", "meta": META},
                {"code_th": "สคศ101", "name_th": "สังคม", "meta": META},
            ]
        },
        "mapping": {
            "rows": [
                k("คม101", ["PLO1"]),
                k("คม102", ["PLO1", "PLO2"]),
                k("สคศ101", ["PLO1"]),
                k("คม103", ["PLO3"], inferred=True),
            ],  # fmt: skip
            "ksec_rows": [
                k("คม101", ["PLO1"]),
                k("คม102", ["PLO1", "PLO3"]),
                k("สคศ111", ["PLO1"]),
                k("คม103", ["PLO3"]),
            ],  # fmt: skip
        },
    }
    for key, data in parts.items():
        (d / f"{key}.json").write_text(json.dumps({"data": data}, ensure_ascii=False), "utf-8")
    (d / "report.json").write_text(json.dumps({"source": "25000000000001_x.pdf"}), "utf-8")
    (d / "checks.json").write_text("[]", "utf-8")
    export([tmp_path], tmp_path / "out")
    wb = load_workbook(next((tmp_path / "out").glob("*.xlsx")))

    def notes(sheet: str) -> dict[str, str]:
        ws = wb[sheet]
        head = [c.value for c in ws[2]]
        i, j = head.index("course_code"), head.index("review")
        return {r[i].value: r[j].value for r in ws.iter_rows(min_row=3)}

    plo, ksec = notes("Mapping PLO"), notes("Mapping KSEC")
    assert plo["คม101"] is None and ksec["คม101"] is None
    assert (
        plo["คม102"]
        == ksec["คม102"]
        == ("4.1 ≠ 4.2: ตาราง 4.1 ให้ PLO1, PLO2 แต่ตาราง 4.2 ให้ PLO1, PLO3 ให้ยืนยันกับเล่ม")
    )
    assert (
        plo["สคศ101"] == ksec["สคศ111"] and "ตาราง 4.1 มี สคศ101 (อยู่ในรายการรายวิชา)" in plo["สคศ101"]
    )
    assert "ตาราง 4.2 มี สคศ111 (ไม่อยู่ในรายการรายวิชา)" in ksec["สคศ111"]
    assert plo["คม103"].startswith("ไม่มีในตาราง 4.1") and ksec["คม103"] is None
    # MIG-3f-3c-12 (ทาง ข): a course name that starts with a module heading is flagged
    ws = wb["รายวิชา"]
    head = [c.value for c in ws[2]]
    names = {r[head.index("code_th")].value: r[head.index("review")].value for r in ws.iter_rows(min_row=3)}  # fmt: skip
    assert names == {"คม101": None, "คม102": "ชื่อวิชาอาจมีหัวข้อชุดวิชาติดมาข้างหน้า ให้ตรวจชื่อกับเล่ม", "สคศ101": None}  # fmt: skip
    ws = wb["Mapping PLO"]
    col = [c.value for c in ws[2]].index("review") + 1
    filled = {
        ws.cell(r, 2).value: ws.cell(r, col).fill.fgColor.rgb for r in range(3, ws.max_row + 1)
    }
    assert filled["คม102"].endswith("FFF2CC") and not filled["คม101"].endswith("FFF2CC")


def test_unknown_ksec_code_and_carried_module_are_flagged(tmp_path: Path) -> None:
    """MIG-3f-3c-7e: a 4.2 code the KSEC table does not have gets a note on its own row.
    MIG-3f-3c-13: a course whose module disagrees with the one module listing it takes that
    module, the parser's value kept in the note; a course no module lists stays as it is."""
    d = tmp_path / "b" / "extract"
    d.mkdir(parents=True)
    km = {**META}
    parts = {
        "ksec": {"codes": ["K1-1"], "plos": []},
        "modules": {"modules": [{"name_th": "วิทยาศาสตร์พื้นฐาน 1", "course_codes": ["คณ115"]}]},
        "courses": {
            "courses": [
                {"code_th": "คณ115", "module": "ชุดวิชาวิถีชีวิตที่ชาญฉลาด (Smart Life)", "meta": km},
                {"code_th": "มศว291", "module": "ชุดวิชาวิถีชีวิตที่ชาญฉลาด (Smart Life)", "meta": km},
            ]
        },
        "mapping": {
            "rows": [],
            "ksec_rows": [
                {
                    "course_code": "คณ115",
                    "plos": ["PLO1"],
                    "meta": km,
                    "by_column": {"K1": ["K1-1", "K1-7"]},
                },  # fmt: skip
            ],
        },
    }
    for key, data in parts.items():
        (d / f"{key}.json").write_text(json.dumps({"data": data}, ensure_ascii=False), "utf-8")
    (d / "report.json").write_text(json.dumps({"source": "25000000000002_x.pdf"}), "utf-8")
    (d / "checks.json").write_text("[]", "utf-8")
    export([tmp_path], tmp_path / "out")
    wb = load_workbook(next((tmp_path / "out").glob("*.xlsx")))

    def table(sheet: str) -> list[dict]:
        ws = wb[sheet]
        head = [c.value for c in ws[2]]
        return [dict(zip(head, (c.value for c in r), strict=True)) for r in ws.iter_rows(min_row=3)]

    ks = {r["ksec_code"]: r["review"] for r in table("Mapping KSEC")}
    assert ks == {
        "K1-1": None,
        "K1-7": "รหัส K1-7 ไม่มีในตาราง KSEC หมวดที่ 3 (sheet KSEC) ให้ตรวจกับเล่ม",
    }
    cs = {r["code_th"]: (r["module"], r["review"]) for r in table("รายวิชา")}
    assert cs["คณ115"] == (
        "วิทยาศาสตร์พื้นฐาน 1",
        "ชุดวิชาแก้ตาม sheet ชุดวิชา (หมวดรายวิชาอ่านได้ 'ชุดวิชาวิถีชีวิตที่ชาญฉลาด (Smart Life)') ให้ยืนยันกับเล่ม",
    )
    assert cs["มศว291"] == ("ชุดวิชาวิถีชีวิตที่ชาญฉลาด (Smart Life)", None)
