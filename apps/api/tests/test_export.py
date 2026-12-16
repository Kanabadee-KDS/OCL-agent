"""MIG-1 `ocl export`: extract dirs -> one CSV per part, every row keyed by book and code."""

from __future__ import annotations

import csv
import json
from pathlib import Path

from ocl_api.cli import main
from ocl_api.export import FILES, export, find_extract_dirs, load_book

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


def _read(p: Path) -> list[dict[str, str]]:
    with p.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def test_export_writes_one_row_per_item_for_every_part(tmp_path: Path) -> None:
    _write(tmp_path / "run" / "a" / "extract", "25550091103937_41216601_วท.บ. ก.pdf", code=None, courses=3, llm=True)  # fmt: skip
    _write(tmp_path / "run" / "b" / "extract", "เล่ม ข.pdf", code="25490091111963", courses=2)
    # a parser-only copy next to a book is not a second book
    _write(tmp_path / "run" / "b" / "extract-llm", "เล่ม ข.pdf", code="25490091111963", courses=9)

    out = tmp_path / "csv"
    counts = export([tmp_path / "run"], out)

    assert set(counts) == set(FILES)
    expected = {
        "summary.csv": 2, "info.csv": 2, "info_fields.csv": 6, "info_lists.csv": 4,
        "teachers.csv": 2, "teacher_degrees.csv": 4, "plan.csv": 8, "teaching.csv": 6,
        "plo.csv": 4, "ksec.csv": 2, "structure.csv": 4, "modules.csv": 2, "courses.csv": 5,
        "mapping_plo.csv": 4, "mapping_ksec.csv": 6, "approval.csv": 2, "checks.csv": 4,
    }  # fmt: skip
    assert counts == expected
    for name, n in expected.items():
        assert (out / name).read_bytes().startswith(b"\xef\xbb\xbf"), name  # Excel reads Thai
        assert len(_read(out / name)) == n, name

    summary = {r["book"]: r for r in _read(out / "summary.csv")}
    a = summary["25550091103937_41216601_วท.บ. ก.pdf"]
    assert a["program_code"] == "25550091103937"  # no code in the book: taken from the file name
    assert (a["courses"], a["checks_pass"], a["checks_warn"], a["llm_calls"]) == (
        "3",
        "1",
        "1",
        "2",
    )
    assert (a["llm_provider"], a["llm_models"], a["total_credits"]) == ("gemini", "gemini-x", "120")
    assert summary["เล่ม ข.pdf"]["program_code"] == "25490091111963"

    info = _read(out / "info.csv")
    # one program_code column only (the key); where it came from is said next to it
    assert list(info[0]) == ["book", "program_code", "program_code_from", "name_th", "program_categories"]  # fmt: skip
    assert [(r["program_code"], r["program_code_from"]) for r in info] == [
        ("25550091103937", "file name"),
        ("25490091111963", "book"),
    ]
    assert info[0]["name_th"] == "หลักสูตร วิทยาศาสตรบัณฑิต ทดสอบ"  # whitespace collapsed
    assert info[0]["program_categories"] == "วิชาการ | เต็มเวลา"  # lists joined
    fields = {r["field"]: r for r in _read(out / "info_fields.csv") if r["book"] == "เล่ม ข.pdf"}
    assert (fields["name_th"]["confidence"], fields["name_th"]["page"]) == ("high", "7")

    plo = _read(out / "plo.csv")
    assert [(r["code"], r["parent"]) for r in plo[:2]] == [("PLO1", ""), ("PLO1.1", "PLO1")]
    assert plo[0]["other_wording"] == "อีกแบบ"
    structure = _read(out / "structure.csv")
    assert structure[1]["path"] == "หมวดศึกษาทั่วไป > กลุ่มภาษา" and structure[1]["parent"] == "1"
    degrees = _read(out / "teacher_degrees.csv")
    assert [d["seq"] for d in degrees[:2]] == ["1", "2"]
    assert "วท.บ. (เคมี), 2540 – มศว" in _read(out / "teachers.csv")[0]["degrees"]
    assert {r["row"] for r in _read(out / "plan.csv")} == {"ชั้นปีที่ 1", "รวม"}
    assert _read(out / "checks.csv")[1]["message"] == "ควร ตรวจ"
    assert _read(out / "approval.csv")[0]["date"] == "2023-01-01"

    readme = (out / "README.txt").read_text(encoding="utf-8")
    for name, n in expected.items():
        assert f"{name} · {n} แถว" in readme, name


def test_find_extract_dirs_takes_a_dir_as_is_and_skips_copies(tmp_path: Path) -> None:
    _write(tmp_path / "x" / "extract", "x.pdf", code="1" * 14, courses=1)
    _write(tmp_path / "x" / "extract-parser", "x.pdf", code="1" * 14, courses=1)
    assert find_extract_dirs([tmp_path]) == [tmp_path / "x" / "extract"]
    assert find_extract_dirs([tmp_path / "x" / "extract-parser"]) == [
        tmp_path / "x" / "extract-parser"
    ]
    assert find_extract_dirs([tmp_path / "x" / "extract", tmp_path]) == [tmp_path / "x" / "extract"]
    assert load_book(tmp_path / "x" / "extract").source == "x.pdf"


def test_cli_export(tmp_path: Path, capsys) -> None:
    _write(tmp_path / "b" / "extract", "b.pdf", code="2" * 14, courses=4)
    assert main(["export", str(tmp_path / "b" / "extract"), "--out", str(tmp_path / "o")]) == 0
    assert "courses.csv: 4" in capsys.readouterr().out
    assert main(["export", str(tmp_path / "empty"), "--out", str(tmp_path / "o2")]) == 2
