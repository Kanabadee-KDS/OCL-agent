"""Extraction plugin tests on a synthetic Document shaped like the มศว books."""

from __future__ import annotations

import json
from pathlib import Path

from ocl_api.extract.base import chapter, load_document, subsection
from ocl_api.extract.courses import extract_courses, merge_llm, parse_courses
from ocl_api.extract.pipeline import extract
from ocl_api.extract.plo import extract_plo
from ocl_api.extract.render import render_courses, render_structure
from ocl_api.extract.structure import build_tree, extract_structure
from ocl_api.extract.validators import run_checks
from ocl_api.ingest.model import Document, Paragraph, Table


def H(text: str, level: int, page: int = 1) -> Paragraph:
    return Paragraph(text=text, level=level, bold=True, page=page)


def P(text: str, page: int = 1) -> Paragraph:
    return Paragraph(text=text, page=page)


def sample_doc() -> Document:
    blocks = [
        H("หมวดที่ 1 ข้อมูลทั่วไป", 1, 5),
        H("4. จำนวนหน่วยกิตที่เรียนตลอดหลักสูตร", 2, 5),
        P("ไม่น้อยกว่า 127 หน่วยกิต", 5),
        H("หมวดที่ 3 รายละเอียดของผลลัพธ์การเรียนรู้", 1, 15),
        H("1. รายละเอียดผลลัพธ์การเรียนรู้ของหลักสูตร", 2, 15),
        P("PLO1: พัฒนาตนเองอย่างต่อเนื่อง", 15),
        P("PLO2 วิเคราะห์และประเมินการปล่อยก๊าซเรือนกระจก", 15),
        P("PLO2.1 ประเมินคาร์บอนฟุตพริ้นท์", 15),
        Table(rows=[["PLO", "K"], ["PLO1: พัฒนาตนเองอย่างต่อเนื่อง (ตาราง)", "K1"]], page=16),
        H("หมวดที่ 4 โครงสร้างหลักสูตร รายวิชา และหน่วยกิต", 1, 25),
        H("1. จำนวนหน่วยกิตตลอดหลักสูตรและโครงสร้างหลักสูตร", 2, 25),
        P("1.1 จำนวนหน่วยกิตตลอดหลักสูตร รวม 127 หน่วยกิต", 25),
        Table(
            rows=[
                ["หมวดวิชา", "หน่วยกิต"],
                ["1. หมวดวิชาศึกษาทั่วไป", "24"],
                ["2. หมวดวิชาเฉพาะ", "91"],
                ["2.1 วิชาบังคับ", "67"],
                ["2.2 วิชาเลือก", "24"],
                ["3. หมวดวิชาเลือกเสรี", "12"],
                ["รวมไม่น้อยกว่า", "127"],
            ],
            page=25,
        ),
        H("2. รายละเอียดของหมวดวิชาและหน่วยกิต", 2, 26),
        P("2.1 หมวดวิชาศึกษาทั่วไป กำหนดให้เรียน ไม่น้อยกว่า 24 หน่วยกิต ประกอบด้วย", 26),
        P("2.1.1 วิชาบังคับ กำหนดให้เรียน จำนวน 12 หน่วยกิต ดังนี้", 26),
        P("ศท111 ศิลปะการใช้ชีวิต 3(3-0-6)", 26),
        P("ศท112 พลังการสื่อสาร 3 (3-0-6)", 26),
        H("3. คำอธิบายชุดวิชา/รายวิชา", 2, 30),
        P("3.1.1 วิชาบังคับ", 30),
        P("ศท111 ศิลปะการใช้ชีวิต 3(3-0-6)", 30),
        P("GEN111 The Art of Living", 30),
        P("พัฒนาผู้เรียนให้มีทักษะการเรียนรู้ตลอดชีวิต", 30),
        P("ผ่านการเรียนรู้ด้วยตนเอง", 30),
        P("ศท112 พลังการสื่อสาร 3(3-0-6)", 31),
        P("GEN112 Power of Communication", 31),
        P("บุรพวิชา: ศท111", 31),
        P("พัฒนาทักษะด้านการสื่อสาร", 31),
        P("Develop communication skills.", 31),
    ]
    return Document(source_name="sample.docx", source_type="docx", blocks=blocks, pages=40)


def test_subsection_slicing() -> None:
    doc = sample_doc()
    ch4 = chapter(doc, "4")
    assert ch4 is not None
    s1 = subsection(ch4.blocks, "1")
    assert any(isinstance(b, Table) for b in s1) and len(s1) == 2
    assert len(subsection(ch4.blocks, "3")) == 10


def test_structure_from_table() -> None:
    r = extract_structure(sample_doc())
    assert r.data["total_credits"] == 127
    tree = r.data["tree"]
    assert [n["name"] for n in tree] == ["หมวดวิชาศึกษาทั่วไป", "หมวดวิชาเฉพาะ", "หมวดวิชาเลือกเสรี"]
    assert [n["credits"] for n in tree] == [24, 91, 12]
    assert [c["name"] for c in tree[1]["children"]] == ["วิชาบังคับ", "วิชาเลือก"]
    assert tree[0]["meta"]["confidence"] == "high" and tree[0]["meta"]["source"]["page"] == 25


def test_build_tree_levels() -> None:
    flat = [
        {"number": "1", "level": 1, "children": []},
        {"number": "1.1", "level": 2, "children": []},
        {"number": "1.1.1", "level": 3, "children": []},
        {"number": "2", "level": 1, "children": []},
    ]
    roots = build_tree(flat)
    assert [r["number"] for r in roots] == ["1", "2"]
    assert roots[0]["children"][0]["children"][0]["number"] == "1.1.1"


def test_plo_regex_and_dedupe() -> None:
    r = extract_plo(sample_doc())
    plos = r.data["plos"]
    assert [p["code"] for p in plos] == ["PLO1", "PLO2"]
    assert plos[0]["text"].startswith("พัฒนาตนเองอย่างต่อเนื่อง")
    assert plos[0]["meta"]["confidence"] == "high"
    assert plos[1]["sub_plos"][0]["code"] == "PLO2.1"


def test_plo_sub_written_with_a_space_and_lines_joined_by_ingest() -> None:
    """MIG-3f-3c-9: 'Sub PLO 4.1' (space, in a list or a table cell) was not a Sub-PLO, and was
    glued onto the PLO text above it; 25600091100221's ingest joined 'PLO4: … PLO5: …' and
    'PLO5.2 … PLO5.3 …' into one paragraph. Either way the PLO sheet lacked codes that Mapping
    and KSEC use. A PLO cited inside a sentence is not split off."""
    doc = Document(
        source_name="s.pdf",
        source_type="pdf",
        blocks=[
            H("หมวดที่ 3 ผลลัพธ์การเรียนรู้", 1, 20),
            P("PLO1: ใช้ภาษาและเทคโนโลยีดิจิทัล สอดคล้องกับ PLO2 ของมหาวิทยาลัย", 20),
            P("PLO2: พัฒนากรอบแนวคิดผู้ประกอบการ", 20),
            P("Sub PLO2.1: อธิบายพื้นฐานผลิตภัณฑ์", 20),
            P("Sub PLO 2.2 นำเสนอความสำคัญ", 20),
            P("PLO3: ปฏิบัติงานร่วมกับชุมชนได้ PLO4: ทำงานเป็นทีมได้", 21),
            P("PLO5: ผลลัพธ์ของวิชาเอก ดังนี้ ต่อยอด PLO7: ไม่ใช่ข้อถัดไป", 21),
            P("PLO5.1 วิชาเอกปฐมวัย ; บูรณาการศาสตร์ได้ PLO5.2 วิชาเอกตลอดชีวิต ; สร้างระบบได้", 21),
            P("PLO5.1-5.11 เป็นผลลัพธ์การเรียนรู้ของหลักสูตร ในหมวดวิชาเอก", 21),
            Table(rows=[["PLO6: ถ่ายทอดความรู้", ""], ["Sub PLO 6.1: วิเคราะห์ข้อมูล", ""]], page=22),
        ],
    )
    r = extract_plo(doc)
    plos = {p["code"]: p for p in r.data["plos"]}
    assert list(plos) == ["PLO1", "PLO2", "PLO3", "PLO4", "PLO5", "PLO6"]
    assert plos["PLO1"]["text"].endswith("สอดคล้องกับ PLO2 ของมหาวิทยาลัย")
    assert plos["PLO2"]["text"] == "พัฒนากรอบแนวคิดผู้ประกอบการ", "Sub PLO line is not a wrap"
    assert [s["code"] for s in plos["PLO2"]["sub_plos"]] == ["PLO2.1", "PLO2.2"]
    assert plos["PLO2"]["sub_plos"][1]["text"] == "นำเสนอความสำคัญ"
    assert plos["PLO3"]["text"] == "ปฏิบัติงานร่วมกับชุมชนได้"
    assert plos["PLO4"]["text"] == "ทำงานเป็นทีมได้"
    assert plos["PLO5"]["text"] == "ผลลัพธ์ของวิชาเอก ดังนี้ ต่อยอด PLO7: ไม่ใช่ข้อถัดไป", "5 -> 7"
    subs = {s["code"]: s["text"] for s in plos["PLO5"]["sub_plos"]}
    assert subs == {"PLO5.1": "วิชาเอกปฐมวัย ; บูรณาการศาสตร์ได้", "PLO5.2": "วิชาเอกตลอดชีวิต ; สร้างระบบได้"}  # fmt: skip
    assert [s["code"] for s in plos["PLO6"]["sub_plos"]] == ["PLO6.1"]
    # a bare code with its text in the next paragraph, which ends in the next code; a Sub-PLO
    # and a note joined on (25470091104081 · 25680094001774 · 25510091108027)
    bare = Document(
        source_name="s.pdf",
        source_type="pdf",
        blocks=[
            H("หมวดที่ 3 ผลลัพธ์การเรียนรู้", 1, 20),
            P("PLO1:", 20),
            P("ใช้ภาษาและเทคโนโลยีได้ PLO2:", 20),
            P("จัดการเรียนรู้ได้ Sub PLO 2.1 อธิบายพื้นฐาน", 20),
            P("PLO3: พัฒนานวัตกรรมได้หมายเหตุ: PLO1 เป็นผลลัพธ์ของหมวดศึกษาทั่วไป", 20),
            Table(
                rows=[["PLO1: สามารถใช้ภาษา และเทคโนโลยีได้", ""], ["PLO3: พัฒนานวัตกรรมได้ดี", ""]],
                page=21,
            ),  # fmt: skip
        ],
    )
    got = {p["code"]: p for p in extract_plo(bare).data["plos"]}
    assert {c: p["text"] for c, p in got.items()} == {
        "PLO1": "ใช้ภาษาและเทคโนโลยีได้",
        "PLO2": "จัดการเรียนรู้ได้",
        "PLO3": "พัฒนานวัตกรรมได้ดี",
    }, "a table copy finishes a list text cut short, but no longer for an extra 'สามารถ'"
    assert [(s["code"], s["text"]) for s in got["PLO2"]["sub_plos"]] == [("PLO2.1", "อธิบายพื้นฐาน")]
    lone = Document(source_name="s.pdf", source_type="pdf",
                    blocks=[H("หมวดที่ 3 ผลลัพธ์", 1, 20), P("PLO1: ก", 20), P("PLO7.1 ข", 20)])  # fmt: skip
    assert "Sub-PLO ที่ไม่พบ PLO หลัก: PLO7.1" in extract_plo(lone).notes


def test_parse_courses_header_en_description_prereq() -> None:
    doc = sample_doc()
    ch4 = chapter(doc, "4")
    courses = parse_courses(subsection(ch4.blocks, "2") + subsection(ch4.blocks, "3"))
    assert set(courses) == {"ศท111", "ศท112"}
    c = courses["ศท111"]
    assert c["name_th"] == "ศิลปะการใช้ชีวิต" and c["credit_text"] == "3(3-0-6)" and c["credits"] == 3
    assert c["hours"] == {"lecture": 3, "lab": 0, "self": 6}
    assert c["code_en"] == "GEN111" and c["name_en"] == "The Art of Living"
    assert c["description_th"] == "พัฒนาผู้เรียนให้มีทักษะการเรียนรู้ตลอดชีวิต ผ่านการเรียนรู้ด้วยตนเอง"
    assert c["group"] == "วิชาบังคับ"
    d = courses["ศท112"]
    assert d["credit_text"] == "3(3-0-6)" and d["prerequisite"] == "ศท111"
    assert d["description_th"] == "พัฒนาทักษะด้านการสื่อสาร"
    assert d["description_en"] == "Develop communication skills."
    assert d["meta"]["source"]["page"] == 26


def test_parse_courses_footnote_under_a_table_is_no_description() -> None:
    """ปร.ด. (R2 V-28): the course-list table ends with ศฐน712*, a footnote explains the mark,
    and the description comes later; the footnote must not lead that description."""
    courses = parse_courses([
        Table(rows=[["ศฐน711*", "เศรษฐศาสตร์จุลภาคขั้นสูง", "ไม่นับหน่วยกิต"],
                    ["ศฐน712*", "เศรษฐศาสตร์มหภาคขั้นสูง", "ไม่นับหน่วยกิต"]], page=20),
        P("หมายเหตุ * รายวิชาสำหรับนิสิตที่คณะกรรมการบริหารหลักสูตรพิจารณาแล้ว", 20),
        Table(rows=[["ศฐน712", "เศรษฐศาสตร์มหภาคขั้นสูง", "ไม่นับหน่วยกิต"],
                    ["วิเคราะห์ปรากฏการณ์ทางเศรษฐกิจมหภาค"]], page=28),
        P("ศท111 ศิลปะการใช้ชีวิต 3(3-0-6)", 29),
        P("พัฒนาผู้เรียน", 29),
        P("*หมายเหตุ: เลือกเรียนชุดวิชา 3.2.3.1 หรือ 3.2.3.2", 29),
    ])  # fmt: skip
    assert courses["ศฐน712"]["description_th"] == "วิเคราะห์ปรากฏการณ์ทางเศรษฐกิจมหภาค"
    assert courses["ศท111"]["description_th"] == "พัฒนาผู้เรียน"


def test_merge_llm_fills_and_flags() -> None:
    doc = sample_doc()
    ch4 = chapter(doc, "4")
    courses = parse_courses(subsection(ch4.blocks, "3"))
    notes = merge_llm(
        courses,
        [
            {"code_th": "ศท111", "name_th": "ศิลปะการใช้ชีวิต", "credit_text": "3(3-0-6)"},
            {"code_th": "ศท112", "name_th": "พลังการสื่อสาร", "credit_text": "2(2-0-4)"},
            {
                "code_th": "ศท113",
                "name_th": "ถอดรหัสยุคดิจิทัล",
                "credit_text": "3(3-0-6)",
                "code_en": "GEN113",
            },
        ],
    )
    assert (
        courses["ศท111"]["meta"]["confidence"] == "high"
        and courses["ศท111"]["meta"]["by"] == "merged"
    )
    assert (
        courses["ศท112"]["meta"]["confidence"] == "low"
        and "credit" in courses["ศท112"]["meta"]["note"]
    )
    assert courses["ศท113"]["meta"] == {
        "confidence": "medium",
        "source": {"page": None, "snippet": "ถอดรหัสยุคดิจิทัล"},
        "by": "llm",
        "inferred": False,
    }
    assert courses["ศท113"]["credits"] == 3
    assert len(notes) == 1


class FakeGateway:
    provider = "fake"
    model = "fake"

    def __init__(self, data):
        self.data = data
        self.calls = 0

    def chat_json(self, system, user, *, schema=None, max_tokens=4096, retries=1):
        from ocl_api.llm.gateway import LLMResult, LLMUsage

        self.calls += 1
        return LLMResult(
            data=self.data, raw=json.dumps(self.data), usage=LLMUsage("fake", "fake", 10, 5, 0.1, 1)
        )


def test_extract_courses_with_fake_llm() -> None:
    gw = FakeGateway(
        {"courses": [{"code_th": "ศท 111", "name_th": "ศิลปะการใช้ชีวิต", "credit_text": "3(3-0-6)"}]}
    )
    r = extract_courses(sample_doc(), gw, llm_chunk_chars=100)
    assert gw.calls >= 2, "text longer than the chunk size must be sent in several chunks"
    assert r.data["count"] == 2 and r.llm_usage["calls"] == gw.calls
    assert r.data["parser_count"] == 2


def test_validators_and_render() -> None:
    doc = sample_doc()
    st = extract_structure(doc).data
    plo = extract_plo(doc).data
    crs = extract_courses(doc).data
    checks = {c.key: c for c in run_checks({"structure": st, "plo": plo, "courses": crs})}
    assert checks["credits_total"].status == "pass"
    assert checks["credits_sub"].status == "pass"
    assert checks["plo_present"].status == "pass"
    assert checks["course_code_unique"].status == "pass"
    md = render_structure(st)
    assert "| 1 หมวดวิชาศึกษาทั่วไป | 24 |" in md and "**127**" in md
    md = render_courses(crs)
    assert "| ศท111 | ศิลปะการใช้ชีวิต | GEN111 The Art of Living | 3(3-0-6) |" in md
    assert render_structure({"tree": []}).startswith("# โครงสร้างหลักสูตร\n\n> AI สกัดไม่ได้")


def test_pipeline_roundtrip(tmp_path: Path) -> None:
    doc = sample_doc()
    (tmp_path / "document.json").write_text(
        json.dumps(doc.to_dict(), ensure_ascii=False), encoding="utf-8"
    )
    loaded = load_document(tmp_path)
    assert [s.number for s in loaded.sections() if s.kind == "chapter"] == ["1", "3", "4"]
    report = extract(tmp_path, gateway=None)
    assert report["parts"]["courses"]["count"] == 2
    fails = [c["key"] for c in report["checks"]["items"] if c["status"] == "fail"]
    assert set(fails) == {
        "ksec_present",
        "approval_present",
        "teachers_present",
        "plan_present",
        "modules_present",
    }, "sample_doc has no KSEC table, item 13 or teacher table"
    assert (tmp_path / "extract" / "courses.json").exists()
    assert (tmp_path / "extract" / "md" / "3-courses_list.md").exists()
    assert (tmp_path / "extract" / "checks.json").exists()


class TruncatingGateway(FakeGateway):
    """Pretends replies longer than `limit` chars of input get cut off."""

    def __init__(self, data, limit: int):
        super().__init__(data)
        self.limit = limit
        self.sizes: list[int] = []

    def chat_json(self, system, user, *, schema=None, max_tokens=4096, retries=1):
        from ocl_api.llm.gateway import LLMTruncated, LLMUsage

        size = len(user)
        self.sizes.append(size)
        if size > self.limit:
            raise LLMTruncated("cut", LLMUsage("fake", "fake", 1, max_tokens, 0.1, 1))
        return super().chat_json(system, user, schema=schema, max_tokens=max_tokens)


def test_truncated_chunks_are_split_and_retried(monkeypatch) -> None:
    import ocl_api.extract.courses as courses_mod

    monkeypatch.setattr(courses_mod, "MIN_CHUNK_CHARS", 50)
    doc = sample_doc()
    gw = TruncatingGateway(
        {"courses": [{"code_th": "ศท111", "name_th": "ศิลปะการใช้ชีวิต"}]}, limit=400
    )
    r = extract_courses(doc, gw, llm_chunk_chars=100000)
    assert any(s > 400 for s in gw.sizes) and all(s <= 400 for s in gw.sizes[-2:])
    assert any("truncated; split" in n for n in r.notes)
    assert r.llm_usage["calls"] == len(gw.sizes)
    assert r.data["count"] == 2


def test_graduate_plan_table_and_unnumbered_rows() -> None:
    blocks = [
        H("หมวดที่ 4 โครงสร้างหลักสูตร รายวิชา และหน่วยกิต", 1, 24),
        H("1. จำนวนหน่วยกิตตลอดหลักสูตรและโครงสร้างหลักสูตร", 2, 24),
        P("1.1 จำนวนหน่วยกิตตลอดหลักสูตร รวมไม่น้อยกว่า 48 หน่วยกิต", 24),
        Table(
            rows=[
                ["หมวดวิชา", "แผน 1.1 เน้นการทำวิจัย", "แผน 2.1 เน้นการทำวิจัยและเรียน"],
                ["หมวดวิชา", "หน่วยกิต", "หน่วยกิต"],
                ["หมวดวิชาบังคับ", "-", "8 หน่วยกิต"],
                ["หมวดวิชาเลือก ไม่น้อยกว่า", "-", "4 หน่วยกิต"],
                ["หมวดวิชาปริญญานิพนธ์", "48 หน่วยกิต", "36 หน่วยกิต"],
                ["รวมไม่น้อยกว่า", "48 หน่วยกิต", "48 หน่วยกิต"],
            ],
            page=24,
        ),
    ]
    doc = Document(source_name="phd.docx", source_type="docx", blocks=blocks)
    st = extract_structure(doc).data
    assert st["total_credits"] == 48
    plans = st["tree"]
    assert [
        n["name"].startswith(x) for n, x in zip(plans, ["แผน 1.1", "แผน 2.1"], strict=True)
    ] == [True, True]
    assert [n["credits"] for n in plans] == [48, 48]
    assert [c["name"] for c in plans[0]["children"]] == ["หมวดวิชาปริญญานิพนธ์"]
    assert [c["credits"] for c in plans[1]["children"]] == [8, 4, 36]
    checks = {c.key: c for c in run_checks({"structure": st, "plo": {}, "courses": {}})}
    assert checks["credits_total"].status == "pass"


def test_course_table_rows_with_th_en_cells() -> None:
    blocks = [
        H("หมวดที่ 4 โครงสร้างหลักสูตร รายวิชา และหน่วยกิต", 1, 24),
        H("2. รายละเอียดของหมวดวิชาและหน่วยกิต", 2, 24),
        P("2.2.1 ชุดวิชาทฤษฎีเศรษฐศาสตร์ธุรกิจและการจัดการ", 24),
        Table(
            rows=[
                ["ศฐ510*\nEC510*", "เศรษฐศาสตร์พื้นฐาน\nFundamental Economics", "2(2-0-4)"],
                ["ศฐ511\nEC511", "การวิเคราะห์เชิงปริมาณ\nQuantitative Analysis", "3(3-0-6)"],
            ],
            page=24,
        ),
        H("3. คำอธิบายชุดวิชา/รายวิชา", 2, 30),
        P("ศฐ511 การวิเคราะห์เชิงปริมาณ 3(3-0-6)", 30),
        P("EC511 Quantitative Analysis", 30),
        P("ศึกษาเครื่องมือเชิงปริมาณ", 30),
    ]
    doc = Document(source_name="ma.docx", source_type="docx", blocks=blocks)
    cs = extract_courses(doc).data["courses"]
    by = {c["code_th"]: c for c in cs}
    assert set(by) == {"ศฐ510", "ศฐ511"}
    assert by["ศฐ510"]["code_en"] == "EC510" and by["ศฐ510"]["name_en"] == "Fundamental Economics"
    assert by["ศฐ510"]["credit_text"] == "2(2-0-4)" and by["ศฐ510"]["name_th"] == "เศรษฐศาสตร์พื้นฐาน"
    assert by["ศฐ511"]["module"] == "ชุดวิชาทฤษฎีเศรษฐศาสตร์ธุรกิจและการจัดการ"
    assert by["ศฐ511"]["description_th"] == "ศึกษาเครื่องมือเชิงปริมาณ"


def test_mistyped_course_code_is_merged_and_flagged() -> None:
    # ปร.ด. (R1 accuracy test ACC-190): the list says ศฐน821, the description section prints
    # ฐน821 with the same English code; the book has one course, not two
    blocks = [
        H("หมวดที่ 4 โครงสร้างหลักสูตร รายวิชา และหน่วยกิต", 1, 29),
        H("2. รายละเอียดของหมวดวิชาและหน่วยกิต", 2, 29),
        Table(
            rows=[
                ["ศฐน821\nECI821", "การเงินอย่างยั่งยืนและการพัฒนา\nSustainable Finance and Development", "2(1-2-3)"],
                ["ศฐน822\nECI822", "การเงินสีเขียว\nGreen Finance", "2(1-2-3)"],
            ],
            page=29,
        ),
        H("3. คำอธิบายชุดวิชา/รายวิชา", 2, 40),
        Table(
            rows=[
                ["ฐน821\nECI821", "การเงินอย่างยั่งยืนและการพัฒนา\nSustainable Finance and Development", "2 (1-2-3)"],
                ["ศฐน822\nECI822", "การเงินสีเขียว\nGreen Finance", "2 (1-2-3)"],
            ],
            page=40,
        ),
        P("ศึกษาบทบาทของระบบการเงิน", 40),
    ]  # fmt: skip
    r = extract_courses(Document(source_name="phd.docx", source_type="docx", blocks=blocks))
    by = {c["code_th"]: c for c in r.data["courses"]}
    assert set(by) == {"ศฐน821", "ศฐน822"} and r.data["count"] == 2
    assert r.data["code_typos"] == [{"kept": "ศฐน821", "dropped": "ฐน821", "page": 40}]
    m = by["ศฐน821"]["meta"]
    assert m["confidence"] == "low" and m["code_typo"] == "ฐน821"
    assert "เล่มพิมพ์รหัสวิชานี้เป็น ฐน821 (หน้า 40)" in m["note"]
    checks = {c.key: c for c in run_checks({"courses": r.data})}
    assert checks["course_code_typo"].status == "warn"
    assert "ฐน821 → ศฐน821 (หน้า 40)" in checks["course_code_typo"].message
    assert "course_conflicts" not in checks, "a merged typo is not a parser/LLM disagreement"
    # the module table still lists the typo; it must count as the merged course
    module = {"name_th": "การเงินเพื่อความยั่งยืน", "credits": 4, "description_th": "-",
              "course_codes": ["ฐน821", "ศฐน822"]}  # fmt: skip
    checks = {c.key: c for c in run_checks({"courses": r.data, "modules": {"modules": [module]}})}
    assert checks["modules_vs_courses"].status == "pass"
    assert checks["modules_credits"].status == "pass"


def test_same_course_name_in_two_majors_is_not_a_typo() -> None:
    # ศศ.บ.: each major has its own "เตรียมสหกิจศึกษา" (กจส413 GSM413 / กจว413 GCM413)
    blocks = [
        H("หมวดที่ 4 โครงสร้างหลักสูตร รายวิชา และหน่วยกิต", 1, 35),
        H("2. รายละเอียดของหมวดวิชาและหน่วยกิต", 2, 35),
        Table(
            rows=[
                ["กจส413\nGSM413", "เตรียมสหกิจศึกษา\nPre Cooperative Education", "1(0-2-1)"],
                ["กจว413\nGCM413", "เตรียมสหกิจศึกษา\nPre Cooperative Education", "1(0-2-1)"],
            ],
            page=35,
        ),
    ]  # fmt: skip
    r = extract_courses(Document(source_name="ba.docx", source_type="docx", blocks=blocks))
    assert {c["code_th"] for c in r.data["courses"]} == {"กจส413", "กจว413"}
    assert "code_typos" not in r.data


def test_pdf_split_header_layout() -> None:
    blocks = [
        H("หมวดที่ 4 โครงสร้างหลักสูตร รายวิชา และหน่วยกิต", 1, 30),
        H("3. คำอธิบายชุดวิชา/รายวิชา", 2, 30),
        P("3.1.1 วิชาบังคับ กำหนดให้เรียน จำนวน 24 หน่วยกิต ดังนี้", 30),
        P("ศท111 ศิลปะการใช้ชีวิต", 30),
        P("3(3-0-6) GEN111 The Art of Living", 30),
        P("พัฒนาผู้เรียนให้มีทักษะการเรียนรู้ตลอดชีวิต", 30),
        P("ศท112 พลังการสื่อสาร", 31),
        P("3(3-0-6) GEN112 Power of Communication", 31),
        P("พัฒนาทักษะด้านการสื่อสาร", 31),
        P("ศท999 บรรทัดที่อ้างถึงรายวิชาอื่นเฉย ๆ", 31),
        P("ไม่ใช่หัวข้อรายวิชาเพราะบรรทัดถัดไปไม่มีหน่วยกิต", 31),
    ]
    doc = Document(source_name="food.pdf", source_type="pdf", blocks=blocks)
    cs = {c["code_th"]: c for c in extract_courses(doc).data["courses"]}
    assert set(cs) == {"ศท111", "ศท112"}, (
        "a code line without a following credit line is not a course"
    )
    c = cs["ศท111"]
    assert c["credit_text"] == "3(3-0-6)" and c["code_en"] == "GEN111"
    assert c["name_en"] == "The Art of Living" and c["name_th"] == "ศิลปะการใช้ชีวิต"
    assert c["description_th"] == "พัฒนาผู้เรียนให้มีทักษะการเรียนรู้ตลอดชีวิต"
    assert cs["ศท112"]["description_th"].startswith("พัฒนาทักษะด้านการสื่อสาร ศท999")


def test_phd_multirow_table_and_word_credits() -> None:
    blocks = [
        H("หมวดที่ 4 โครงสร้างหลักสูตร รายวิชา และหน่วยกิต", 1, 30),
        H("3. คำอธิบายชุดวิชา/รายวิชา", 2, 30),
        P("3.2.1.1 ชุดวิชาเศรษฐศาสตร์เชิงปริมาณ", 30),
        Table(
            rows=[
                ["ศฐน721", "เศรษฐมิติประยุกต์ขั้นสูง", "3 (2-2-5)"],
                ["ECI721", "Advanced Applied Econometrics", ""],
                ["ศึกษาวิธีเชิงปริมาณขั้นสูง", "", ""],
                ["Study of advanced quantitative methods", "", ""],
                ["", "", ""],
                ["ศฐน711", "เศรษฐศาสตร์จุลภาคขั้นสูง", "ไม่นับหน่วยกิต"],
                ["ECI711", "Advanced Microeconomics", ""],
                ["ประยุกต์เชิงนโยบาย", "", ""],
            ],
            page=31,
        ),
        P("ปพอ892 ปริญญานิพนธ์ระดับปริญญาเอก 36 หน่วยกิต", 40),
        P("GRD892 Doctoral Dissertation", 40),
        P("วิจัยเชิงลึกในหัวข้อที่ได้รับอนุมัติ", 40),
    ]
    doc = Document(source_name="phd.docx", source_type="docx", blocks=blocks)
    cs = {c["code_th"]: c for c in extract_courses(doc).data["courses"]}
    assert set(cs) == {"ศฐน721", "ศฐน711", "ปพอ892"}
    a = cs["ศฐน721"]
    assert a["credit_text"] == "3(2-2-5)" and a["credits"] == 3
    assert a["code_en"] == "ECI721" and a["name_en"] == "Advanced Applied Econometrics"
    assert a["description_th"] == "ศึกษาวิธีเชิงปริมาณขั้นสูง"
    assert a["description_en"] == "Study of advanced quantitative methods"
    assert a["module"] == "ชุดวิชาเศรษฐศาสตร์เชิงปริมาณ"
    b = cs["ศฐน711"]
    assert b["credit_text"] == "ไม่นับหน่วยกิต" and b["credits"] == 0
    assert b["description_th"] == "ประยุกต์เชิงนโยบาย"
    d = cs["ปพอ892"]
    assert d["credit_text"] == "36 หน่วยกิต" and d["credits"] == 36 and d["hours"] is None
    assert d["code_en"] == "GRD892" and d["description_th"] == "วิจัยเชิงลึกในหัวข้อที่ได้รับอนุมัติ"


def test_golden_sheet(tmp_path: Path) -> None:
    from ocl_api.cli import main

    doc = sample_doc()
    (tmp_path / "document.json").write_text(
        json.dumps(doc.to_dict(), ensure_ascii=False), encoding="utf-8"
    )
    extract(tmp_path, gateway=None)
    out = tmp_path / "golden.md"
    assert main(["golden", str(tmp_path), "--out", str(out), "--reviewer", "ทดสอบ"]) == 0
    md = out.read_text(encoding="utf-8")
    assert "ผู้ตรวจ: ทดสอบ" in md and "| 1 | ศท111 |" in md and "| PLO1 |" in md
    assert "| 1 | หมวดวิชาศึกษาทั่วไป | 24 | 25 | สูง |" in md
    assert "| รายวิชา (แถว × 4 ช่อง) | 8 |" in md


def test_in_book_conflict_is_flagged_low() -> None:
    blocks = [
        H("หมวดที่ 4 โครงสร้างหลักสูตร รายวิชา และหน่วยกิต", 1, 24),
        H("2. รายละเอียดของหมวดวิชาและหน่วยกิต", 2, 24),
        P("ศฐน722 การวิจัยทางเศรษฐศาสตร์ 3(2-2-5)", 24),
        H("3. คำอธิบายชุดวิชา/รายวิชา", 2, 33),
        P("ศฐน722 สัมมนาทางเศรษฐศาสตร์ 2(1-2-3)", 33),
        P("ECI722 Seminar in Economics", 33),
        P("พัฒนาทักษะการนำเสนอ", 33),
    ]
    doc = Document(source_name="phd.docx", source_type="docx", blocks=blocks)
    c = extract_courses(doc).data["courses"][0]
    assert c["meta"]["confidence"] == "low"
    assert "ชื่อต่างกันในเล่ม" in c["meta"]["note"] and "หน่วยกิตต่างกันในเล่ม" in c["meta"]["note"]


def test_llm_items_must_be_literal_in_text() -> None:
    from ocl_api.extract.courses import _verify_against_text

    chunk = "ศท111 ศิลปะการใช้ชีวิต 3(3-0-6)\nGEN111 The Art of Living\nรายละเอียด"
    ok = _verify_against_text(
        {"code_th": "ศท 111", "name_th": "ศิลปะการใช้ชีวิต", "credit_text": "3 (3-0-6)"}, chunk
    )
    assert ok == {"code_th": "ศท111", "name_th": "ศิลปะการใช้ชีวิต", "credit_text": "3 (3-0-6)"}
    renamed = _verify_against_text({"code_th": "ศท111", "name_th": "ศิลปะแห่งการใช้ชีวิต"}, chunk)
    assert renamed["name_th"] is None, "a paraphrased name is evidence of nothing"
    assert _verify_against_text({"code_th": "ศท999", "name_th": "x"}, chunk) is None
    assert _verify_against_text({"code_th": "GCM413", "name_th": "x"}, chunk) is None


def test_subsection_without_bold_headings() -> None:
    blocks = [
        H("หมวดที่ 4 โครงสร้างหลักสูตร รายวิชา และหน่วยกิต", 1, 24),
        P("1. จำนวนหน่วยกิตตลอดหลักสูตรและโครงสร้างหลักสูตร", 24),
        P("เนื้อหาข้อ 1", 24),
        P("2. รายละเอียดของหมวดวิชาและหน่วยกิต", 25),
        P("เนื้อหาข้อ 2", 25),
        P("3. คำอธิบายชุดวิชา/รายวิชา", 30),
        P("เนื้อหาข้อ 3", 30),
    ]
    doc = Document(source_name="x.docx", source_type="docx", blocks=blocks)
    ch4 = chapter(doc, "4")
    assert [b.text for b in subsection(ch4.blocks, "3")] == ["เนื้อหาข้อ 3"]
    assert [b.text for b in subsection(ch4.blocks, "1")] == ["เนื้อหาข้อ 1"]


def test_mapping_table() -> None:
    from ocl_api.extract.mapping import extract_mapping

    blocks = [
        H("หมวดที่ 4 โครงสร้างหลักสูตร รายวิชา และหน่วยกิต", 1, 40),
        H("4. แผนที่กระจายความรับผิดชอบ", 2, 48),
        Table(
            rows=[
                ["ชุดวิชา/รายวิชา", "ผลลัพธ์การเรียนรู้ของหลักสูตร", "", ""],
                ["ชุดวิชา/รายวิชา", "PLO1", "PLO2", "PLO3"],
                ["1. หมวดวิชาศึกษาทั่วไป", "", "", ""],
                ["ศท111 ศิลปะการใช้ชีวิต", "●", "", ""],
                ["ศท112 พลังการสื่อสาร", "●", "", "●"],
                ["2. หมวดวิชาเฉพาะ", "", "", ""],
                ["วป101 ภูมิอากาศเบื้องต้น", "", "●", ""],
                ["วป999 ไม่มีจุด", "", "", ""],
            ],
            page=48,
        ),
    ]
    doc = Document(source_name="x.docx", source_type="docx", blocks=blocks)
    r = extract_mapping(doc)
    assert r.data["plo_codes"] == ["PLO1", "PLO2", "PLO3"]
    rows = {x["course_code"]: x for x in r.data["rows"]}
    assert (
        rows["ศท112"]["plos"] == ["PLO1", "PLO3"] and rows["ศท112"]["group"] == "1. หมวดวิชาศึกษาทั่วไป"
    )
    assert rows["วป101"]["plos"] == ["PLO2"] and rows["วป101"]["meta"]["source"]["page"] == 48
    assert r.data["unmapped_courses"] == ["วป999"]
    checks = {
        c.key: c
        for c in run_checks(
            {
                "mapping": r.data,
                "courses": {"courses": [{"code_th": "ศท111"}, {"code_th": "ศท113"}]},
            }
        )
    }
    assert checks["plo_covered"].status == "pass"
    assert (
        checks["courses_unmapped"].status == "warn"
        and "วป999" in checks["courses_unmapped"].message
    )
    assert (
        checks["mapping_vs_courses"].status == "warn"
        and "ศท113" in checks["mapping_vs_courses"].message
    )
    from ocl_api.extract.render import render_mapping

    md = render_mapping(r.data)
    assert "| ศท112 พลังการสื่อสาร | ● |  | ● | 48 |" in md


def test_mapping_missing_plo_column_is_flagged() -> None:
    data = {
        "plo_codes": ["PLO1", "PLO2"],
        "rows": [{"course_code": "ศท111", "plos": ["PLO1", "PLO2"]}],
        "unmapped_courses": [],
    }
    plo = {"plos": [{"code": "PLO1"}, {"code": "PLO2"}, {"code": "PLO3"}]}
    checks = {c.key: c for c in run_checks({"mapping": data, "plo": plo, "courses": {}})}
    assert (
        checks["mapping_has_all_plos"].status == "warn"
        and "PLO3" in checks["mapping_has_all_plos"].message
    )
    assert checks["plo_covered"].status == "pass"


def _ingest_dir(tmp_path: Path, doc: Document) -> Path:
    (tmp_path / "document.json").write_text(
        json.dumps(doc.to_dict(), ensure_ascii=False), encoding="utf-8"
    )
    return tmp_path


def info_doc() -> Document:
    blocks = [
        H("คู่มือ", 0, 1),
        H("หลักสูตรวิทยาศาสตรบัณฑิต สาขาวิชาทดสอบ (หลักสูตรปรับปรุง พ.ศ. 2569)", 0, 1),
        H("คณะทดสอบ มหาวิทยาลัยศรีนครินทรวิโรฒ", 0, 1),
        H("หมวดที่ 1 ข้อมูลทั่วไป", 1, 5),
        H("1. รหัสและชื่อหลักสูตร", 2, 5),
        P("รหัสหลักสูตร 25290091100204", 5),
        P(
            "ภาษาไทย: หลักสูตรวิทยาศาสตรบัณฑิต สาขาวิชาทดสอบ "
            "ภาษาอังกฤษ: Bachelor of Science Program in Testing",
            5,
        ),
        H("2. ชื่อปริญญาและสาขาวิชา", 2, 5),
        P("ภาษาไทย ชื่อเต็ม: วิทยาศาสตรบัณฑิต (ทดสอบ) ชื่อย่อ: วท.บ. (ทดสอบ)", 5),
        P("ภาษาอังกฤษ ชื่อเต็ม: Bachelor of Science (Testing)", 5),
        P("ชื่อย่อ: B.Sc. (Testing)", 5),
        H("3. วิชาเอก/แขนงวิชา (ถ้ามี)", 2, 5),
        P("1) วิชาเอกก", 5),
        P("2) วิชาเอกข", 5),
        H("4. จำนวนหน่วยกิตที่เรียนตลอดหลักสูตร", 2, 5),
        P("ไม่น้อยกว่า 127 หน่วยกิต", 5),
        H("5. รูปแบบของหลักสูตร", 2, 5),
        H("5.1 รูปแบบ", 3, 5),
        P("☑ หลักสูตรปริญญาตรีทางวิชาการ", 5),
        P("□ หลักสูตรปริญญาตรีทางวิชาชีพหรือปฏิบัติการ", 5),
        H("5.2 ระยะเวลาการศึกษา", 3, 5),
        P("☑ หลักสูตรแบบเต็มเวลา", 5),
        P("□ 2 ปี ☑ 4 ปี □ 5 ปี □ 6 ปี", 5),
        P("☒ หลักสูตรแบบการศึกษาตลอดชีวิต (Lifelong Learning) ไม่กำหนดระยะเวลาการศึกษา", 5),
        H("5.3 ภาษาที่ใช้ในการจัดการเรียนการสอน", 3, 6),
        P("ภาษาไทย เอกสารและตำราเป็นภาษาไทยและภาษาอังกฤษ", 6),
        H("5.4 การรับเข้าศึกษา", 3, 6),
        P("รับผู้เข้าศึกษาชาวไทยและชาวต่างประเทศ", 6),
        H("5.5 ความร่วมมือกับสถาบันอื่น", 3, 6),
        P("เป็นหลักสูตรความร่วมมือกับสถาบันอื่นได้แก่ 5.6 การให้ปริญญาแก่ผู้สำเร็จการศึกษา", 6),
        P("ให้ปริญญาเพียงสาขาวิชาเดียว", 6),
        H("6. ระบบการจัดการศึกษา", 2, 6),
        H("6.1 ระบบ", 3, 6),
        P("ระบบการศึกษาเป็นแบบทวิภาค", 6),
        H("7. การดำเนินการเรียนการสอน", 2, 6),
        P("ภาคต้น เดือนสิงหาคม – ธันวาคม", 6),
        P("ภาคปลาย เดือนมกราคม – พฤษภาคม", 6),
        H("10. อาชีพที่ประกอบได้หลังสำเร็จการศึกษา", 2, 7),
        P("วิชาเอกก", 7),
        P("10.1 นักวิชาการ", 7),
        P("10.2 นักวิจัย", 7),
        H("13. สถานภาพของหลักสูตรและการพิจารณาอนุมัติ/เห็นชอบหลักสูตร", 2, 11),
        P(
            "เป็นหลักสูตรปรับปรุง จากหลักสูตรวิทยาศาสตรบัณฑิต สาขาวิชาทดสอบ (หลักสูตรปรับปรุง พ.ศ. 2564) "
            "โดยจะเริ่มใช้หลักสูตรนี้ในภาคการศึกษา 1 ของปีการศึกษา 2569",
            11,
        ),
        P("ได้รับอนุมัติ/เห็นชอบหลักสูตรจากสภาวิชาการ ในการประชุมครั้งที่ 4/2568", 11),
        H("หมวดที่ 4 โครงสร้างหลักสูตร รายวิชา และหน่วยกิต", 1, 25),
        P("2.2.3 วิชาสหกิจศึกษา 6 หน่วยกิต", 26),
    ]
    return Document(source_name="info.docx", source_type="docx", blocks=blocks, pages=40)


def test_info_fields_from_chapter_1() -> None:
    from ocl_api.extract.info import extract_info

    r = extract_info(info_doc())
    v = r.data["values"]
    assert v["program_code"] == "25290091100204" and v["faculty"] == "คณะทดสอบ"
    assert v["name_th"] == "หลักสูตรวิทยาศาสตรบัณฑิต สาขาวิชาทดสอบ"
    assert v["name_en"] == "Bachelor of Science Program in Testing"
    assert (
        v["degree_full_th"] == "วิทยาศาสตรบัณฑิต (ทดสอบ)" and v["degree_abbr_en"] == "B.Sc. (Testing)"
    )
    assert v["field_of_study"] == "ทดสอบ" and v["level"] == "ป.ตรี"
    assert v["total_credits"] == 127 and v["duration_years"] == 4
    assert v["program_type"] == "ปริญญาตรีทางวิชาการ" and v["study_mode"] == "เต็มเวลา"
    assert v["lifelong"] is True, "☒ counts as a ticked box (Wingdings 2 letter R)"
    assert v["language"] == "ไทย" and v["education_system"] == "ทวิภาค"
    assert v["semesters_counted"] == "(1,2)" and r.data["meta"]["semesters_counted"]["inferred"]
    assert v["revision_type"] == "ปรับปรุง" and v["edition_year"] == 2569
    assert v["previous_program"] == "วิทยาศาสตรบัณฑิต สาขาวิชาทดสอบ" and v["previous_year"] == 2564
    assert v["start_semester"] == 1 and v["start_year"] == 2569
    assert v["cwie"] is True and r.data["meta"]["cwie"]["source"]["page"] == 26
    assert v["standard_criteria"] == "ประกาศ อว. 2565 (ตรี)"
    assert [m["name"] for m in r.data["majors"]] == ["วิชาเอกก", "วิชาเอกข"]
    assert [(c["group"], c["name"]) for c in r.data["careers"]] == [
        ("วิชาเอกก", "นักวิชาการ"),
        ("วิชาเอกก", "นักวิจัย"),
    ]
    assert (
        v["collaboration_text"].startswith("เป็นหลักสูตรความร่วมมือ")
        and "5.6" not in v["collaboration_text"]
    )
    assert r.data["missing_required"] == []
    assert r.data["meta"]["name_th"]["source"]["page"] == 5


def test_degree_names_when_the_language_label_has_a_colon() -> None:
    """R2 H-03: the scanned book through Typhoon OCR wrote 'ภาษาอังกฤษ :' before the English
    pair, and the Thai abbreviation came out as 'วท.บ. (…) ภาษาอังกฤษ'."""
    from ocl_api.extract.info import parse_item2

    th = "ภาษาไทย ชื่อเต็ม: วิทยาศาสตรบัณฑิต (อาหาร) ชื่อย่อ: วท.บ. (อาหาร)"
    en = "ชื่อเต็ม: Bachelor of Science (Food) ชื่อย่อ: B.Sc. (Food)"
    for label in ("ภาษาอังกฤษ", "ภาษาอังกฤษ :", "ภาษาอังกฤษ:", "**ภาษาอังกฤษ**"):
        got = {k: v[0] for k, v in parse_item2([P(th, 5), P(label, 5), P(en, 5)]).items()}
        assert got == {
            "degree_full_th": "วิทยาศาสตรบัณฑิต (อาหาร)",
            "degree_abbr_th": "วท.บ. (อาหาร)",
            "degree_full_en": "Bachelor of Science (Food)",
            "degree_abbr_en": "B.Sc. (Food)",
        }, label


def test_info_llm_fills_only_literal_values() -> None:
    from ocl_api.extract.info import extract_info

    doc = info_doc()
    # drop item 2 so the degree names are missing for the LLM to fill
    doc.blocks = [b for b in doc.blocks if "ชื่อเต็ม" not in b.text and "ชื่อย่อ" not in b.text]

    class FakeGateway:
        provider, model = "fake", "fake"

        def chat_json(self, system, user, schema=None, max_tokens=None):
            class R:
                data = {
                    "degree_full_th": "วิทยาศาสตรบัณฑิต (แต่งขึ้น)",  # not in text -> rejected
                    "degree_full_en": "Bachelor of Science Program in Testing",  # literal -> kept
                    "degree_abbr_th": None,
                    "degree_abbr_en": None,
                }

                class usage:
                    @staticmethod
                    def to_dict():
                        return {"calls": 1}

            return R()

    r = extract_info(doc, FakeGateway())
    v = r.data["values"]
    assert v["degree_full_th"] is None and any("แต่งขึ้น" in n for n in r.notes)
    assert v["degree_full_en"] == "Bachelor of Science Program in Testing"
    assert r.data["meta"]["degree_full_en"]["by"] == "llm"


def test_info_checks_and_render(tmp_path: Path) -> None:
    from ocl_api.extract.golden import render_golden
    from ocl_api.extract.info import extract_info
    from ocl_api.extract.render import render_info

    r = extract_info(info_doc())
    checks = {
        c.key: c
        for c in run_checks({"info": r.data, "structure": {"total_credits": 130, "tree": []}})
    }
    assert checks["info_required"].status == "pass"
    assert checks["program_code_format"].status == "pass"
    assert (
        checks["info_credits_match"].status == "fail"
        and "127" in checks["info_credits_match"].message
    )
    assert checks["name_consistent"].status == "pass"
    assert "2574" in checks["next_revision"].message
    assert "กลุ่มการศึกษา" in checks["info_inferred"].message
    md = render_info(r.data)
    assert "# ข้อมูลหลักสูตร" in md and "| รหัสหลักสูตร สกอ. (14 หลัก) | 25290091100204 |" in md
    assert "| วิชาเอกก | นักวิชาการ | 7 |" in md
    assert "AI สกัดไม่ได้" in render_info({"values": {}, "fields": []})

    out = extract(_ingest_dir(tmp_path, info_doc()), parts=["info", "structure", "plo", "courses"])
    assert out["parts"]["info"]["count"] >= 25
    sheet = render_golden(Path(out["out_dir"]), book="info")
    assert (
        "## 1. ข้อมูลหลัก + หมวดที่ 1" in sheet
        and "| ชื่อหลักสูตร (ไทย) | หลักสูตรวิทยาศาสตรบัณฑิต สาขาวิชาทดสอบ | 5 |" in sheet
    )


def test_ksec_table_codes_and_subtypes() -> None:
    from ocl_api.extract.ksec import extract_ksec

    blocks = [
        H("หมวดที่ 3 รายละเอียดของผลลัพธ์การเรียนรู้", 1, 19),
        P("1.1 เมื่อนิสิตจบการศึกษาแผน 1 แบบวิชาการ จะสามารถ", 19),
        Table(
            rows=[
                ["ผลลัพธ์การเรียนรู้ของหลักสูตร", "รายละเอียดผลลัพธ์การเรียนรู้", "", "", ""],
                ["", "ด้านความรู้ (K)", "ด้านทักษะ (S)", "ด้านจริยธรรม (E)", "ด้านคุณลักษณะ (C)"],
                [
                    "PLO1: พัฒนาตนเอง",
                    "K1-1: อธิบายแนวคิด\nK1.2 : ออกแบบ วางแผน",
                    "S1-1: ทักษะการเรียนรู้ S1-2: ทักษะการวางแผน",
                    "E1-1: มีความรับผิดชอบ",
                    "C1-1: รักการเรียนรู้\n(ใฝ่รู้ใฝ่เรียน)\nคุณลักษณะเฉพาะ\nC1-2: แสดงภาวะผู้นำ",
                ],
                ["", "ด้านความรู้ (K)", "ด้านทักษะ (S)", "ด้านจริยธรรม (E)", "ด้านคุณลักษณะ (C)"],
                ["", "K1-3: ต่อจากหน้าก่อน", "", "", ""],
                ["เอกการจัดการภูมิสังคม", "", "", "", ""],
                ["PLO6.1: วิชาเอก", "K6.1.1: วิเคราะห์ชุมชน", "S1-7: ทักษะเดิม", "", "C6.1.1 ทักษะดิจิทัล"],
            ],
            page=19,
        ),
    ]
    doc = Document(source_name="k.docx", source_type="docx", blocks=blocks)
    r = extract_ksec(doc)
    plos = {p["code"]: p for p in r.data["plos"]}
    assert set(plos) == {"PLO1", "PLO6.1"} and plos["PLO1"]["plan"] == "แผน 1 แบบวิชาการ"
    items = {it["code"]: it for it in plos["PLO1"]["items"]}
    assert set(items) == {"K1-1", "K1-2", "K1-3", "S1-1", "S1-2", "E1-1", "C1-1", "C1-2"}
    assert items["K1-2"]["text"] == "ออกแบบ วางแผน" and items["S1-2"]["text"] == "ทักษะการวางแผน"
    assert items["C1-1"]["text"] == "รักการเรียนรู้ (ใฝ่รู้ใฝ่เรียน)" and items["C1-1"]["subtype"] is None
    assert items["C1-2"]["subtype"] == "ลักษณะเฉพาะ"
    assert plos["PLO6.1"]["group"] == "เอกการจัดการภูมิสังคม"
    codes6 = [it["code"] for it in plos["PLO6.1"]["items"]]
    assert codes6 == ["K6-1-1", "S1-7", "C6-1-1"]
    assert r.data["count"] == 11 and "K6-1-1" in r.data["codes"]


def test_ksec_table_deep_header_and_values_left_of_it() -> None:
    """MIG-3e-1: PDF tables (25540091103396) put 4 title/empty rows above the ด้าน row and
    the values one ghost column left of each header; both were read as no KSEC at all."""
    from ocl_api.extract.ksec import extract_ksec

    head = ["", "", "", "", "ด้านความรู้ (K)", "", "", "ด้านทักษะ (S)", "", "", "ด้านจริยธรรม (E)"]
    blank = [""] * len(head)
    rows = [
        ["", "", "", "", "มาตรฐานผลลัพธ์การเรียนรู้ 5 ด้าน", "", "", "", "", "", ""],
        ["", "ผลลัพธ์การเรียนรู้ของ", *blank[2:]],
        blank,
        ["", "หลักสูตร", *blank[2:]],
        head,
        blank,
        [
            "PLO1: ใช้ภาษา",
            "",
            "",
            "K1-1: จดจำ",
            "",
            "",
            "S1-1: ทักษะดิจิทัล S1-2: สื่อสาร",
            "",
            "",
            "E1-1: รับผิดชอบ",
            "",
        ],
        ["", "", "", "", "", "", "", "", "", "", ""],
        head,
        ["PLO2: จัดการเรียนรู้", "", "", "K2-1 วิเคราะห์", "", "", "E2-1 ผิดคอลัมน์", "", "", "", ""],
    ]
    doc = Document(
        source_name="k.pdf",
        source_type="pdf",
        blocks=[H("หมวดที่ 3 ผลลัพธ์การเรียนรู้", 1, 24), Table(rows=rows, page=24)],
    )
    r = extract_ksec(doc)
    plos = {p["code"]: {it["code"]: it for it in p["items"]} for p in r.data["plos"]}
    assert list(plos) == ["PLO1", "PLO2"]
    assert list(plos["PLO1"]) == ["K1-1", "S1-1", "S1-2", "E1-1"]
    assert plos["PLO1"]["S1-2"]["text"] == "สื่อสาร"
    assert all(it["meta"]["confidence"] == "high" for it in plos["PLO1"].values())
    e21 = plos["PLO2"]["E2-1"]
    assert e21["category"] == "E" and e21["meta"]["confidence"] == "medium", "under the S header"


def test_ksec_sub_plos_and_cited_codes() -> None:
    """MIG-3e-3 (25500091109354): a parent PLO sits in column 2 over 'Sub PLO 4.1' rows, and
    items cite another standard in brackets ('(K8.1, K22.1)'): those are not items."""
    from ocl_api.extract.ksec import extract_ksec

    rows = [
        ["ผลลัพธ์การเรียนรู้ของหลักสูตร", "", "ด้านความรู้ (K)", "ด้านทักษะ (S)", "ด้านจริยธรรม (E)"],
        ["", "PLO4: อภิปรายภาพรวมของธุรกิจ", "", "", ""],
        ["Sub PLO 4.1: เข้าใจหลักการออกแบบ", "", "K4.1-1 ออกแบบเครื่องประดับ (K8.1, K22.1)",
         "S4.1-1 ทักษะการวาดแบบ (S15.1,\n15.2)", "E4.1-1 จริยธรรมการออกแบบ (E3.1) E4.1-2 ซื่อสัตย์"],
        ["Sub-PLO4.2 อธิบายกระบวนการผลิต", "", "K4.2-1 เข้าใจเทคโนโลยี (K", "",
         "E2-1 ปฏิบัติตน (ต่อตนเอง และต่อสังคม E3-1 เคารพความแตกต่าง"],
    ]  # fmt: skip
    doc = Document(
        source_name="k.pdf",
        source_type="pdf",
        blocks=[H("หมวดที่ 3 ผลลัพธ์การเรียนรู้", 1, 26), Table(rows=rows, page=26)],
    )
    plos = {p["code"]: p for p in extract_ksec(doc).data["plos"]}
    assert list(plos) == ["PLO4", "PLO4.1", "PLO4.2"] and plos["PLO4"]["items"] == []
    assert plos["PLO4"]["text"] == "อภิปรายภาพรวมของธุรกิจ"
    items = {it["code"]: it["text"] for it in plos["PLO4.1"]["items"]}
    assert items == {
        "K4-1-1": "ออกแบบเครื่องประดับ (K8.1, K22.1)",
        "S4-1-1": "ทักษะการวาดแบบ (S15.1, 15.2)",
        "E4-1-1": "จริยธรรมการออกแบบ (E3.1)",
        "E4-1-2": "ซื่อสัตย์",
    }
    assert [it["code"] for it in plos["PLO4.2"]["items"]] == ["K4-2-1", "E2-1", "E3-1"], "open '('"


def test_ksec_rows_continue_across_pages() -> None:
    """MIG-3e-4: a page's table starts with the rest of the last PLO of the page before
    (25510091108027 'K2-6 … K2-9'), or has no ด้าน header at all (25520091104024 pages
    22–26); only a page number lies between. A heading in between ends the chain."""
    from ocl_api.extract.ksec import extract_ksec

    head = ["ผลลัพธ์การเรียนรู้", "ด้านความรู้ (K)", "ด้านทักษะ (S)", "ด้านจริยธรรม (E)", "ด้านคุณลักษณะ (C)"]
    blocks = [
        H("หมวดที่ 3 ผลลัพธ์การเรียนรู้", 1, 21),
        P("1.1 แผน 1 แบบวิชาการ", 21),
        Table(rows=[head, ["PLO1: ใช้ภาษา", "K1-1: จดจำ", "S1-1: ดิจิทัล", "", ""]], page=21),
        P("หลักสูตรการศึกษาบัณฑิต สาขาวิชาศิลปศึกษา หน้าที่ 18", 21),
        P("18", 21),
        Table(rows=[head, ["ในฐานะพลเมือง", "K1-2: ใช้ภาษาไทย", "", "E1-1: รับผิดชอบ", ""],
                    ["PLO2: จัดการเรียนรู้", "K2-1 วิเคราะห์", "", "", ""]], page=22),
        P("หลักสูตรการศึกษาบัณฑิต สาขาวิชาศิลปศึกษา หน้าที่ 19", 22),
        P("หน้า | 19", 22),
        Table(rows=[["", "K2-2 ออกแบบ", "S2-1 นำเสนอ", "", "C2-1 ใฝ่รู้"],
                    ["วิชาเอกภาษาไทย", "", "", "", ""],
                    ["PLO3: เสริมสร้าง", "K3-1 สังเกต", "", "", ""]], page=23),
        H("2. กลยุทธ์การสอน", 2, 24),
        Table(rows=[["", "K9-9 ไม่ใช่ของ PLO3", "", "", ""]], page=24),
    ]  # fmt: skip
    doc = Document(source_name="k.pdf", source_type="pdf", blocks=blocks)
    r = extract_ksec(doc)
    plos = {p["code"]: p for p in r.data["plos"]}
    assert list(plos) == ["PLO1", "PLO2", "PLO3"]
    assert [it["code"] for it in plos["PLO1"]["items"]] == ["K1-1", "S1-1", "K1-2", "E1-1"]
    assert [it["code"] for it in plos["PLO2"]["items"]] == ["K2-1", "K2-2", "S2-1", "C2-1"]
    assert [it["code"] for it in plos["PLO3"]["items"]] == ["K3-1"], "the heading ends the chain"
    assert {p["plan"] for p in plos.values()} == {"แผน 1 แบบวิชาการ"}
    assert [p["group"] for p in plos.values()] == [None, None, "วิชาเอกภาษาไทย"]

    # 'แผน 1 …' and 'แผน 2 …' look alike once digits are masked: a new แผน still ends the chain
    plan2 = [
        H("หมวดที่ 3 ผลลัพธ์การเรียนรู้", 1, 21),
        P("1.1 แผน 1 แบบวิชาการ", 21),
        Table(rows=[head, ["PLO1: ใช้ภาษา", "K1-1: จดจำ", "", "", ""]], page=21),
        P("1.2 แผน 2 แบบวิชาการ", 22),
        Table(rows=[head, ["", "K9-1: ไม่ใช่ของ PLO1", "", "", ""],
                    ["PLO1: ใช้ภาษา", "K1-2: ใช้", "", "", ""]], page=22),
    ]  # fmt: skip
    r2 = extract_ksec(Document(source_name="k.pdf", source_type="pdf", blocks=plan2))
    got = {(p["plan"], i["code"]) for p in r2.data["plos"] for i in p["items"]}
    assert got == {("แผน 1 แบบวิชาการ", "K1-1"), ("แผน 2 แบบวิชาการ", "K1-2")}


def test_ksec_and_mapping_42_read_the_l_domain() -> None:
    """MIG-3e-2: education books have a 5th ด้าน, วิทยาการการจัดการเรียนรู้ (L): its items
    belong in the KSEC sheet, and an L2 column of 4.2 no longer inherits C2 (L2-1 → C2-1)."""
    from ocl_api.extract.ksec import category_th, extract_ksec
    from ocl_api.extract.mapping import extract_mapping
    from ocl_api.extract.render import render_ksec

    head = ["", "ด้านความรู้ (K)", "ด้านทักษะ (S)", "ด้านจริยธรรม (E)", "ด้านคุณลักษณะ (C)",
            "ด้านวิทยาการการจัดการเรียนรู้ (L)"]  # fmt: skip
    row = ["PLO2: จัดการเรียนรู้", "K2-1: วิเคราะห์", "", "", "C2-1: รับรู้",
           "L2-1: มีความเชี่ยวชาญ\nL2-2: ออกแบบการเรียนรู้"]  # fmt: skip
    doc = Document(
        source_name="k.pdf",
        source_type="pdf",
        blocks=[H("หมวดที่ 3 ผลลัพธ์การเรียนรู้", 1, 24), Table(rows=[head, row], page=24)],
    )
    r = extract_ksec(doc)
    (plo,) = r.data["plos"]
    items = {it["code"]: it for it in plo["items"]}
    assert list(items) == ["K2-1", "C2-1", "L2-1", "L2-2"]
    assert items["L2-2"]["category"] == "L" and items["L2-2"]["meta"]["confidence"] == "high"
    assert r.data["codes"] == ["K2-1", "C2-1", "L2-1", "L2-2"] and category_th("L").startswith(
        "วิทยา"
    )
    assert "| L2-1 | วิทยาการการจัดการเรียนรู้ (L) |" in render_ksec(r.data)

    t = Table(
        rows=[
            ["ชุดวิชา/รายวิชา", "ผลลัพธ์การเรียนรู้ของหลักสูตร", *[""] * 9],
            ["", "PLO1", "", "", "", "", "PLO2", "", "", "", ""],
            ["", "K1", "S1", "E1", "C1", "L1", "K2", "S2", "E2", "C2", "L2"],
            ["คม485 การจัดการเรียนรู้เคมี", "", "", "", "", "", "1", "", "", "2", "1,2"],
        ],
        page=60,
    )
    (krow,) = extract_mapping(_map_doc(t)).data["ksec_rows"]
    assert krow["by_column"] == {"K2": ["K2-1"], "C2": ["C2-2"], "L2": ["L2-1", "L2-2"]}


def test_mapping_42_codes_and_checks() -> None:
    from ocl_api.extract.mapping import cell_codes, extract_mapping

    assert cell_codes("1,2", "K", "1") == ["K1-1", "K1-2"]
    assert cell_codes("1-7", "S", "2") == ["S1-7"]
    assert cell_codes("6.1.2", "K", "6") == ["K6-1-2"]
    assert cell_codes("2-3 2-4", "K", "2") == ["K2-3", "K2-4"]
    assert cell_codes("", "K", "1") == []

    blocks = [
        H("หมวดที่ 4 โครงสร้างหลักสูตร รายวิชา และหน่วยกิต", 1, 40),
        H("4. แผนที่กระจายความรับผิดชอบ", 2, 48),
        Table(
            rows=[
                ["ชุดวิชา/รายวิชา", "ผลลัพธ์การเรียนรู้ของหลักสูตร", ""],
                ["ชุดวิชา/รายวิชา", "PLO1", "PLO2"],
                ["ศท111 ศิลปะการใช้ชีวิต", "●", ""],
                ["ศท112 พลังการสื่อสาร", "●", "●"],
            ],
            page=48,
        ),
        Table(
            rows=[
                ["ชุดวิชา/รายวิชา", "ผลลัพธ์การเรียนรู้ของหลักสูตร", "", "", "", "", "", "", ""],
                ["ชุดวิชา/รายวิชา", "PLO1", "", "", "", "PLO2", "", "", ""],
                ["ชุดวิชา/รายวิชา", "K1", "S1", "E1", "C1", "K2", "S2", "E2", "C2"],
                ["1. หมวดวิชาศึกษาทั่วไป", "", "", "", "", "", "", "", ""],
                ["ศท111 ศิลปะการใช้ชีวิต", "1,2", "1,2", "", "1", "", "", "", ""],
                ["ศท112 พลังการสื่อสาร", "3", "", "1", "", "", "1-7", "2-1", "9"],
                ["", "", "", "", "", "2", "", "", ""],
            ],
            page=51,
        ),
    ]
    doc = Document(source_name="m.docx", source_type="docx", blocks=blocks)
    r = extract_mapping(doc)
    assert r.data["ksec_columns"] == ["K1", "S1", "E1", "C1", "K2", "S2", "E2", "C2"]
    rows = {x["course_code"]: x for x in r.data["ksec_rows"]}
    assert rows["ศท111"]["ksec_codes"] == ["K1-1", "K1-2", "S1-1", "S1-2", "C1-1"]
    assert rows["ศท111"]["group"] == "1. หมวดวิชาศึกษาทั่วไป" and rows["ศท111"]["plos"] == ["PLO1"]
    # a book of full codes ('2-1' cannot be a range): '1-7' under S2 is S1-7 (MIG-3f-3d)
    assert rows["ศท112"]["ksec_codes"] == ["K1-3", "E1-1", "K2-2", "S1-7", "E2-1", "C2-9"], (
        "empty course row continues"
    )
    assert rows["ศท112"]["plos"] == ["PLO1", "PLO2"]

    ksec = {
        "codes": ["K1-1", "K1-2", "K1-3", "S1-1", "C1-1", "E1-1", "S1-7", "K2-2"],
        "count": 8,
        "plos": [],
    }
    checks = {
        c.key: c for c in run_checks({"mapping": r.data, "ksec": ksec, "plo": {}, "courses": {}})
    }
    assert (
        checks["mapping_ksec_unknown"].status == "warn"
        and "C2-9" in checks["mapping_ksec_unknown"].message
    )
    assert checks["ksec_unmapped"].status == "pass"
    assert checks["mapping_42_vs_41"].status == "pass"
    from ocl_api.extract.render import render_mapping

    md = render_mapping(r.data)
    assert (
        "## 4.2 รายวิชา × KSEC" in md
        and "| ศท111 ศิลปะการใช้ชีวิต | K1-1, K1-2 | S1-1, S1-2 |  | C1-1 |" in md
    )


def test_mapping_42_pdf_phantom_column_is_deduped() -> None:
    from ocl_api.extract.mapping import extract_mapping

    blocks = [
        H("หมวดที่ 4 โครงสร้างหลักสูตร รายวิชา และหน่วยกิต", 1, 40),
        H("4. แผนที่กระจายความรับผิดชอบ", 2, 60),
        Table(
            rows=[
                ["ชุดวิชา/รายวิชา", "ผลลัพธ์การเรียนรู้ของหลักสูตร", "", "", "", "", "", "", "", ""],
                ["", "PLO1", "", "", "", "", "PLO2", "", "", ""],
                ["", "K1", "S1", "E1", "C1", "", "K2", "S2", "E2", "C2"],
                ["วอภ112 ปฏิบัติการเคมี", "", "", "", "", "2-1", "2-1", "", "1-7", ""],
            ],
            page=63,
        ),
    ]
    doc = Document(source_name="m.pdf", source_type="pdf", blocks=blocks)
    r = extract_mapping(doc)
    row = r.data["ksec_rows"][0]
    assert row["by_column"] == {"K2": ["K2-1"], "E2": ["E1-7"]}, "phantom column 5 duplicates K2"


def _map_doc(*tables_: Table) -> Document:
    blocks = [
        H("หมวดที่ 4 โครงสร้างหลักสูตร รายวิชา และหน่วยกิต", 1, 40),
        H("4. แผนที่กระจายความรับผิดชอบ", 2, 60),
        *tables_,
    ]
    return Document(source_name="m.pdf", source_type="pdf", blocks=blocks)


def _plos(doc: Document) -> dict[str, list[str]]:
    from ocl_api.extract.mapping import extract_mapping

    return {r["course_code"]: r["plos"] for r in extract_mapping(doc).data["rows"]}


def test_mapping_marks_drawn_by_other_glyphs() -> None:
    """MIG-3f-1: ⚫ (Word bullet), '!' (symbol bullet without a symbol font name) and an
    unmapped Wingdings B7 placeholder are all the ● of the page (13 books had 0 rows)."""
    t = Table(
        rows=[
            ["ชุดวิชา/รายวิชา", "ผลลัพธ์การเรียนรู้ของหลักสูตร", "", ""],
            ["", "PLO1", "PLO2", "PLO3"],
            ["มศว191 การเรียนรู้", "⚫", "", ""],
            ["มศว192 ภาษาไทย", "!", "", "!"],
            ["มศว193 การฟัง", "", "⟨sym wingdings:B7⟩", ""],
            ["มศว194 การอ่าน", "", "1,2", ""],
        ],
        page=60,
    )
    assert _plos(_map_doc(t)) == {
        "มศว191": ["PLO1"],
        "มศว192": ["PLO1", "PLO3"],
        "มศว193": ["PLO2"],
        "มศว194": [],
    }


def test_mapping_sub_plo_header_row_names_the_columns() -> None:
    t = Table(
        rows=[
            ["ชุดวิชา/รายวิชา", "ผลลัพธ์การเรียนรู้ของหลักสูตร", "", "", "", ""],
            ["", "PLO1", "PLO2", "", "PLO3", "PLO4"],
            ["", "", "Sub PLO2.1", "Sub PLO2.2", "", ""],
            ["2.2 วิชาพื้นฐานสาขา", "", "", "", "", ""],
            ["ผส201 แรงบันดาลใจ", "", "●", "●", "", "●"],
            ["ผส202 ธุรกิจ", "●", "", "●", "●", ""],
        ],
        page=82,
    )
    from ocl_api.extract.mapping import extract_mapping

    r = extract_mapping(_map_doc(t))
    rows = {x["course_code"]: x for x in r.data["rows"]}
    assert rows["ผส201"]["plos"] == ["PLO2.1", "PLO2.2", "PLO4"]
    assert rows["ผส202"]["plos"] == ["PLO1", "PLO2.2", "PLO3"]
    assert rows["ผส201"]["group"] == "2.2 วิชาพื้นฐานสาขา"
    checks = {c.key: c for c in run_checks({"mapping": r.data, "courses": {}})}
    assert checks["plo_covered"].status == "pass", "PLO2 is covered through its Sub-PLOs"


def test_mapping_marks_one_column_left_of_their_header() -> None:
    """PDF column detection puts the header text in the middle of a 3-column span and the
    marks in its first column (header at 2, 5, 8 · marks at 1, 4, 7)."""
    t = Table(
        rows=[
            ["ชุดวิชา/รายวิชา", "", "ผลลัพธ์การเรียนรู้ของหลักสูตร", "", "", "", "", "", "", ""],
            ["", "", "PLO1", "", "", "PLO2", "", "", "PLO3", ""],
            ["ศษ111 การศึกษา", "●", "", "", "", "", "", "●", "", ""],
            ["ศษ121 ฝึกประสบการณ์", "●", "", "", "●", "", "", "●", "", ""],
        ],
        page=72,
    )
    assert _plos(_map_doc(t)) == {"ศษ111": ["PLO1", "PLO3"], "ศษ121": ["PLO1", "PLO2", "PLO3"]}


def test_mapping_header_with_footnote_mark_and_unreadable_header() -> None:
    t = Table(
        rows=[
            ["ชุดวิชา/รายวิชา", "ผลลัพธ์การเรียนรู้ของหลักสูตร", "", "", "", ""],
            ["", "PLO1", "PLO2", "PLO3", "PLO4*", "ผลลัพธ์อื่น"],
            ["สธ101 สาธารณสุข", "", "", "●", "●", "●"],
        ],
        page=67,
    )
    assert _plos(_map_doc(t)) == {"สธ101": ["PLO3", "PLO4"]}, (
        "PLO4* is PLO4; a header we cannot read is not inherited from PLO4"
    )


def test_mapping_table_split_by_columns_across_pages() -> None:
    """PLO1–2 on one page and PLO3–4 on the next: both halves join (they used to be dropped
    as a 'different PLO set')."""
    left = Table(
        rows=[
            ["ชุดวิชา/รายวิชา", "ผลลัพธ์การเรียนรู้ของหลักสูตร", ""],
            ["", "PLO1", "PLO2"],
            ["อป111 พื้นฐาน", "●", ""],
            ["อป112 การผลิต", "", "●"],
        ],
        page=79,
    )
    right = Table(
        rows=[
            ["ชุดวิชา/รายวิชา", "ผลลัพธ์การเรียนรู้ของหลักสูตร", "", ""],
            ["", "PLO3", "PLO4", "PLO5"],
            ["อป111 พื้นฐาน", "●", "", ""],
            ["อป112 การผลิต", "", "", "●"],
            ["อป211 วัสดุ", "●", "●", "●"],
        ],
        page=80,
    )
    from ocl_api.extract.mapping import extract_mapping

    r = extract_mapping(_map_doc(left, right))
    assert {x["course_code"]: x["plos"] for x in r.data["rows"]} == {
        "อป111": ["PLO1", "PLO3"],
        "อป112": ["PLO2", "PLO5"],
        "อป211": ["PLO3", "PLO4", "PLO5"],
    }
    assert r.data["plo_codes"] == ["PLO1", "PLO2", "PLO3", "PLO4", "PLO5"]


def test_mapping_major_tables_with_their_own_sub_plo() -> None:
    """MIG-3f-3c-6: 25600091100221 maps each of its 11 majors in its own table, PLO1–4 plus the
    major's Sub-PLO ('PLO5.1' · 'PLO5.2' …). The Sub-PLO header was not a PLO column, so its
    marks were dropped; read as one, each table had its own PLO set and only the biggest stayed."""
    from ocl_api.extract.mapping import extract_mapping

    def major(page: int, sub: str, body: list[list[str]]) -> Table:
        head = [["ชุดวิชา/รายวิชา", "ผลลัพธ์การเรียนรู้", "", ""], ["", "PLO1", "PLO2", sub]]
        return Table(rows=[*head, *body], page=page)

    r = extract_mapping(
        _map_doc(
            major(
                255,
                "PLO5.1",
                [["ปฐว111 พัฒนาการเด็ก", "●", "", "●"], ["ศษ391 ปฏิบัติการสอน", "●", "●", "●"]],
            ),  # fmt: skip
            major(
                259,
                "PLO5.2",
                [["กตช111 การศึกษาตลอดชีวิต", "●", "●", "●"], ["ศษ391 ปฏิบัติการสอน", "●", "●", "●"]],
            ),  # fmt: skip
            major(263, "PLO5.3", [["กปถ111 ประถมศึกษา", "", "●", ""]]),
        )
    )
    assert {x["course_code"]: x["plos"] for x in r.data["rows"]} == {
        "ปฐว111": ["PLO1", "PLO5.1"],
        "ศษ391": ["PLO1", "PLO2", "PLO5.1", "PLO5.2"],
        "กตช111": ["PLO1", "PLO2", "PLO5.2"],
        "กปถ111": ["PLO2"],
    }
    assert r.data["plo_codes"] == ["PLO1", "PLO2", "PLO5.1", "PLO5.2", "PLO5.3"]
    # MIG-3f-3c-9: the PLO sheet now holds PLO5 (over PLO5.1 …); its Sub-PLO columns count
    plo = {"plos": [{"code": c} for c in ("PLO1", "PLO2", "PLO5")]}
    checks = {c.key: c for c in run_checks({"mapping": r.data, "plo": plo, "courses": {}})}
    assert checks["mapping_has_all_plos"].status == "pass"
    plo["plos"].append({"code": "PLO6"})
    checks = {c.key: c for c in run_checks({"mapping": r.data, "plo": plo, "courses": {}})}
    assert checks["mapping_has_all_plos"].message.endswith(": PLO6")


def test_mapping_41_course_cell_off_column_one_and_year_plan_skipped() -> None:
    """MIG-3f-3c-7a: 4.1 pages whose course cell sits in column 2 (25540091101664 p.53), or
    starts 'รายวิชาที่ 3' (25580091101376 p.48), were never read; a group heading indented into
    column 2 was missed too. The year plan beside it (ภาค 1 | ภาค 2 under a repeated PLO set)
    is not the map; a single repeated header is a phantom column and stays."""
    from ocl_api.extract.mapping import extract_mapping

    head = [["ชุดวิชา/รายวิชา", "", "ผลลัพธ์การเรียนรู้", ""], ["", "", "PLO1", "PLO2"]]
    p52 = Table(rows=[*head, ["ทชว361 ชีววิทยา", "", "●", ""]], page=52)
    p53 = Table(
        rows=[
            *head,
            ["", "ชุดวิชาที่ 4 โครงงาน", "", ""],
            ["", "ทชว362 โครงงานวิจัย", "", "●"],
            ["รายวิชาที่ 3 บธบ161 ธุรกิจ", "", "●", "●"],
        ],
        page=53,
    )
    plan = Table(
        rows=[
            [
                "รหัสวิชา",
                "ชุดวิชา/รายวิชา",
                "PLO1",
                "PLO2",
                "รหัสวิชา",
                "ชุดวิชา/รายวิชา",
                "PLO1",
                "PLO2",
            ],  # fmt: skip
            ["ทชว361", "ชีววิทยา", "●", "", "ทชว362", "โครงงานวิจัย", "●", "●"],
        ],
        page=60,
    )
    rows = {r["course_code"]: r for r in extract_mapping(_map_doc(p52, p53, plan)).data["rows"]}
    assert {c: r["plos"] for c, r in rows.items()} == {
        "ทชว361": ["PLO1"],
        "ทชว362": ["PLO2"],
        "บธบ161": ["PLO1", "PLO2"],
    }, "the year plan adds no PLO"
    assert rows["ทชว362"]["group"] == "ชุดวิชาที่ 4 โครงงาน"
    phantom = Table(
        rows=[
            ["ชุดวิชา/รายวิชา", "", "", ""],
            ["", "PLO1", "PLO2", "PLO2"],
            ["อสส103 แฟชั่น", "●", "", ""],
        ],  # fmt: skip
        page=61,
    )
    assert [r["course_code"] for r in extract_mapping(_map_doc(phantom)).data["rows"]] == ["อสส103"]


def test_mapping_42_only_course_inferred_unless_its_code_has_a_41_twin() -> None:
    """MIG-3f-3c-7b: a course listed in 4.2 but not 4.1 gets a flagged row inferred from 4.2.
    When 4.1 has a twin code only it has (สคศ101 | สคศ111 · ศษ261 | กศบ261), one table
    misprints the code: no row is inferred, a note names the pair."""
    from ocl_api.extract.base import PartResult
    from ocl_api.extract.mapping import _code_twins, _ksec_only_rows

    assert _code_twins("สคศ101", "สคศ111") and _code_twins("ศษ261", "กศบ261")
    assert not _code_twins("ศษ362", "ศษ261") and not _code_twins("ออส120", "ออส1201")
    meta = {"source": {"page": 59}, "confidence": "high"}

    def k(code: str, plos: list[str]) -> dict:
        return {"course_code": code, "course_name": "", "group": None, "plos": plos, "meta": meta}

    res = PartResult(
        key="mapping",
        data={
            "rows": [k("ออส101", ["PLO1"]), k("สคศ101", ["PLO1"])],
            "ksec_rows": [
                k("ออส101", ["PLO1"]),
                k("ออส120", ["PLO3"]),
                k("สคศ111", ["PLO1"]),
                k("คณค242", []),
            ],
        },
    )
    _ksec_only_rows(res)
    rows = {r["course_code"]: r for r in res.data["rows"]}
    assert list(rows) == ["ออส101", "สคศ101", "ออส120"] and res.data["count"] == 3
    assert rows["ออส120"]["plos"] == ["PLO3"]
    assert rows["ออส120"]["meta"]["inferred"] and rows["ออส120"]["meta"]["confidence"] == "medium"
    assert not rows["ออส101"]["meta"].get("inferred")
    assert any("สคศ111 (4.2) | สคศ101 (4.1)" in n for n in res.notes)


def test_mapping_merged_header_cell_naming_several_plos() -> None:
    """MIG-3f-3c-7c: 25580091101376 p.47-49 prints 'PLO6 PLO7 PLO8' in one merged header cell
    over three mark columns; those marks were dropped. A run of blank cells of another width
    is not guessed."""
    from ocl_api.extract.mapping import _plo_columns, extract_mapping

    t = Table(
        rows=[
            ["ชุดวิชา/รายวิชา", "ผลลัพธ์", "", "", "", ""],
            ["", "PLO1", "PLO2", "", "PLO3 PLO4 PLO5", ""],
            ["บธส342 การออกแบบ", "", "●", "●", "", ""],
            ["บธส343 การวิจัย", "●", "", "", "", "●"],
        ],
        page=49,
    )
    rows = {r["course_code"]: r["plos"] for r in extract_mapping(_map_doc(t)).data["rows"]}
    assert rows == {"บธส342": ["PLO2", "PLO3"], "บธส343": ["PLO1", "PLO5"]}
    two = Table(rows=[["", "PLO1", "PLO2", "", "PLO3 PLO4 PLO5"]], page=1)
    assert _plo_columns(two) == (0, {1: "PLO1", 2: "PLO2"})


def test_mapping_merged_plo_header_read_by_mark_positions() -> None:
    """MIG-3f-3c-7f: 25540091103407 p.60 has 'PLO1 … PLO6' in one cell over 9 blank cells and
    marks in 4 of them, so the width rule cannot spread it and the page was never read. The
    mark columns are named by where their marks sit under the PLO words; PLO5-6, with no mark,
    take the 2 columns left after. Mark positions that do not pair with the mark columns one to
    one leave the page unread."""
    from ocl_api.extract.mapping import _plo_columns, extract_mapping

    head = ["", "", "", "", "", "", "", "PLO1 PLO2 PLO3 PLO4 PLO5 PLO6", "", ""]
    rows = [
        ["ชุดวิชา/รายวิชา", "", "", "", "ผลลัพธ์", "", "", "", "", ""],
        head,
        ["ศษ111 ปรัชญา", "", "", "", "●", "●", "", "●", "", ""],
        ["ศษ113 พื้นฐาน", "", "", "", "●", "●", "●", "", "", ""],
    ]
    plo_words = [[60, 355 + 28 * i, 374 + 28 * i, 141, f"PLO{i + 1}"] for i in range(6)]
    marks = [[60, x, x + 6, y, "●"] for y, xs in ((190, (361, 389, 445)), (210, (361, 389, 417))) for x in xs]  # fmt: skip
    t = Table(rows=rows, page=60, geo={"rows": [], "words": plo_words + marks})
    assert _plo_columns(t) == (
        1,
        {4: "PLO1", 5: "PLO2", 6: "PLO3", 7: "PLO4", 8: "PLO5", 9: "PLO6"},
    )
    got = {r["course_code"]: r["plos"] for r in extract_mapping(_map_doc(t)).data["rows"]}
    assert got == {"ศษ111": ["PLO1", "PLO2", "PLO4"], "ศษ113": ["PLO1", "PLO2", "PLO3"]}
    off = [[60, 600, 606, 190, "●"], *plo_words]
    assert _plo_columns(Table(rows=rows, page=60, geo={"rows": [], "words": off + marks})) is None


def test_mapping_course_code_with_a_space_inside_the_number() -> None:
    """MIG-3f-3c-7b: 25520091104024 p.59 prints 'ศษ12 2ภาษาอังกฤษ…'; the row was not a course."""
    from ocl_api.extract.mapping import extract_mapping

    t = Table(
        rows=[["ชุดวิชา/รายวิชา", "", ""], ["", "PLO1", "PLO2"], ["ศษ12 2ภาษาอังกฤษ", "●", ""]],
        page=59,
    )
    rows = extract_mapping(_map_doc(t)).data["rows"]
    assert [(r["course_code"], r["course_name"], r["plos"]) for r in rows] == [
        ("ศษ122", "ภาษาอังกฤษ", ["PLO1"])
    ]


def test_mapping_plo_rows_inferred_from_42_when_no_41_table() -> None:
    t = Table(
        rows=[
            ["ชุดวิชา/รายวิชา", "ผลลัพธ์การเรียนรู้ของหลักสูตร", "", "", "", "", "", "", ""],
            ["", "PLO1", "", "", "", "PLO2", "", "", ""],
            ["", "K1", "S1", "E1", "C1", "K2", "S2", "E2", "C2"],
            ["นจท102 ความรู้", "", "", "", "", "1,2", "1", "1", "3,4"],
            ["นจท201 จรรยาบรรณ", "1", "", "", "", "4", "", "", ""],
        ],
        page=58,
    )
    from ocl_api.extract.mapping import extract_mapping

    r = extract_mapping(_map_doc(t))
    rows = {x["course_code"]: x for x in r.data["rows"]}
    assert rows["นจท102"]["plos"] == ["PLO2"] and rows["นจท201"]["plos"] == ["PLO1", "PLO2"]
    assert rows["นจท102"]["meta"]["inferred"] is True
    assert rows["นจท102"]["meta"]["confidence"] == "medium"
    assert r.data["plo_codes"] == ["PLO1", "PLO2"]


def test_mapping_42_value_only_in_phantom_column_goes_right() -> None:
    """MIG-3f-2 (25550091102194 p.58): the values sit in a header-less column left of K2;
    the table shows it is K2's phantom twin (equal text where both are filled), so a value
    found only there is K2's, not C1's."""
    from ocl_api.extract.mapping import extract_mapping

    t = Table(
        rows=[
            ["ชุดวิชา/รายวิชา", "ผลลัพธ์การเรียนรู้ของหลักสูตร", "", "", "", "", "", "", "", ""],
            ["", "PLO1", "", "", "", "", "PLO2", "", "", ""],
            ["", "K1", "S1", "E1", "C1", "", "K2", "S2", "E2", "C2"],
            ["นจท102 ความรู้", "", "", "", "", "1,2", "1,2", "1", "1", "3,4"],
            ["นจท103 ประวัติ", "", "", "", "", "3,6", "", "1", "1", "4"],
            ["นจท201 จรรยา", "", "", "", "1", "", "", "", "", ""],
        ],
        page=58,
    )
    r = extract_mapping(_map_doc(t))
    rows = {x["course_code"]: x for x in r.data["ksec_rows"]}
    assert rows["นจท103"]["by_column"]["K2"] == ["K2-3", "K2-6"]
    assert "C1" not in rows["นจท103"]["by_column"]
    assert rows["นจท201"]["by_column"] == {"C1": ["C1-1"]}, "the real C1 column is untouched"
    assert {x["course_code"]: x["plos"] for x in r.data["rows"]}["นจท103"] == ["PLO2"]


def test_mapping_42_two_cells_merged_into_one() -> None:
    """MIG-3f-2 (25380091104316 ทพท611 p.115): '1,2,3,4 1,2,3,6' under K2 with S2 empty is
    K2 = 1,2,3,4 and S2 = 1,2,3,6. Not split when two headers are empty (which one?), when
    the next header has a value, or for a wrapped list."""
    from ocl_api.extract.mapping import extract_mapping

    t = Table(
        rows=[
            ["ชุดวิชา/รายวิชา", "ผลลัพธ์การเรียนรู้ของหลักสูตร", "", "", "", "", "", "", "", ""],
            ["", "PLO1", "", "", "", "PLO2", "", "", ""],
            ["", "K1", "S1", "E1", "C1", "K2", "S2", "E2", "C2"],
            ["ทพท611 สัมมนา", "", "", "", "", "1,2,3,4 1,2,3,6", "", "1,2", ""],
            ["ทพท612 คลินิก", "", "", "", "", "1 1,2", "", "", ""],
            ["ทพท613 คลินิก", "", "", "", "", "1,2 3", "4", "", ""],
            ["ทพท614 คลินิก", "", "", "", "", "1,2,3, 4", "", "1", ""],
            ["ทพท615 คลินิก", "", "", "", "", "", "", "1 1,2", ""],
        ],
        page=115,
    )
    rows = {
        x["course_code"]: x["by_column"] for x in extract_mapping(_map_doc(t)).data["ksec_rows"]
    }
    assert rows["ทพท611"] == {
        "K2": ["K2-1", "K2-2", "K2-3", "K2-4"],
        "S2": ["S2-1", "S2-2", "S2-3", "S2-6"],
        "E2": ["E2-1", "E2-2"],
    }
    assert set(rows["ทพท612"]) == {"K2"}, "S2 and E2 both empty: ambiguous"
    assert rows["ทพท613"]["S2"] == ["S2-4"] and "3" not in str(rows["ทพท613"]["S2"])
    assert set(rows["ทพท614"]) == {"K2", "E2"}, "a wrapped list stays in its cell"
    assert rows["ทพท615"] == {"E2": ["E2-1"], "C2": ["C2-1", "C2-2"]}, "last empty header"


def test_mapping_42_merged_cell_in_phantom_column_spans_both_headers() -> None:
    """The real ทพท611 layout: K2 | phantom | phantom | S2. The phantom next to S2 repeats S2
    in other rows, so it is moved to S2; in ทพท611 it holds K2's and S2's values together."""
    from ocl_api.extract.mapping import extract_mapping

    t = Table(
        rows=[
            ["ชุดวิชา/รายวิชา", "ผลลัพธ์การเรียนรู้ของหลักสูตร"] + [""] * 9,
            ["", "PLO1", "", "", "", "PLO2", "", "", "", "", ""],
            ["", "K1", "S1", "E1", "C1", "K2", "", "", "S2", "E2", "C2"],
            ["ทพท611 สัมมนา", "", "", "", "", "", "", "1,2,3,4 1,2,3,6", "", "1,2", ""],
            ["ทพท612 คลินิก", "", "", "", "", "1,2", "", "1,2,3", "1,2,3", "", ""],
            ["ทพท613 คลินิก", "", "", "", "", "", "", "4,6", "4,6", "2", ""],
        ],
        page=115,
    )
    rows = {
        x["course_code"]: x["by_column"] for x in extract_mapping(_map_doc(t)).data["ksec_rows"]
    }
    assert rows["ทพท611"] == {
        "K2": ["K2-1", "K2-2", "K2-3", "K2-4"],
        "S2": ["S2-1", "S2-2", "S2-3", "S2-6"],
        "E2": ["E2-1", "E2-2"],
    }
    assert rows["ทพท612"] == {"K2": ["K2-1", "K2-2"], "S2": ["S2-1", "S2-2", "S2-3"]}


def test_mapping_continuation_page_without_header_keeps_its_courses() -> None:
    """MIG-3f-3a: the table runs on to the next page with no header there (25480091109069
    p.60/p.62 · 25690094023601 p.53 after a table ingest merged over p.51–52). Its courses
    were dropped; now the previous header is carried over. A table with another column count
    or two pages away is not a continuation."""
    from ocl_api.extract.mapping import extract_mapping

    head41 = [["ชุดวิชา/รายวิชา", "ผลลัพธ์การเรียนรู้ของหลักสูตร", ""], ["", "PLO1", "PLO2"]]
    p51 = Table(rows=[*head41, ["บทย101 การจัดการ", "●", ""]], page=51, merged_from=2)
    p53 = Table(rows=[["บทย217 ท่องเที่ยว", "", "●"], ["บทย218 อนุรักษ์", "●", "●"]], page=53)
    far = Table(rows=[["บทย301 ไกล", "●", "●"]], page=56)
    head42 = [
        ["ชุดวิชา/รายวิชา", "ผลลัพธ์การเรียนรู้ของหลักสูตร", "", "", "", "", "", "", ""],
        ["", "PLO1", "", "", "", "PLO2", "", "", ""],
        ["", "K1", "S1", "E1", "C1", "K2", "S2", "E2", "C2"],
    ]
    p61 = Table(rows=[*head42, ["บทย101 การจัดการ", "2,3", "", "", "", "", "", "", ""]], page=61)
    p62 = Table(
        rows=[
            ["ชุดวิชา/รายวิชา", "", "", "", "", "", "", "", ""],
            ["2.2 วิชาบังคับ", "", "", "", "", "", "", "", ""],
            ["บทย102 อุตสาหกรรม", "", "2", "", "", "1", "1", "", ""],
        ],
        page=62,
    )
    r = extract_mapping(_map_doc(p51, p53, far, p61, p62))
    plos = {x["course_code"]: x["plos"] for x in r.data["rows"] if not x["meta"].get("inferred")}
    assert plos == {"บทย101": ["PLO1"], "บทย217": ["PLO2"], "บทย218": ["PLO1", "PLO2"]}
    # MIG-3f-3c-7b: บทย102 is in 4.2 only, so its 4.1 row is inferred from 4.2 and flagged
    inferred = {x["course_code"]: x for x in r.data["rows"] if x["meta"].get("inferred")}
    assert list(inferred) == ["บทย102"] and inferred["บทย102"]["plos"] == ["PLO1", "PLO2"]
    assert inferred["บทย102"]["meta"]["confidence"] == "medium"
    ksec = {x["course_code"]: x for x in r.data["ksec_rows"]}
    assert ksec["บทย102"]["by_column"] == {"S1": ["S1-2"], "K2": ["K2-1"], "S2": ["S2-1"]}
    assert ksec["บทย102"]["group"] == "2.2 วิชาบังคับ"
    assert ksec["บทย102"]["meta"]["source"]["page"] == 62


def test_approval_rows_blank_and_wrapped() -> None:
    from ocl_api.extract.approval import extract_approval, parse_date
    from ocl_api.extract.render import render_approval

    assert parse_date("เมื่อวันที่ 28 เดือน เมษายน พ.ศ. 2569")["iso"] == "2026-04-28"
    assert parse_date("เมื่อวันที่ 2 ธ.ค. 2568") == {
        "day": 2,
        "month": 12,
        "year_be": 2568,
        "text": "2 ธ.ค. 2568",
        "iso": "2025-12-02",
    }
    assert parse_date("เมื่อวันที่ ......... เดือน ....... พ.ศ. ....") is None

    blocks = [
        H("หมวดที่ 1 ข้อมูลทั่วไป", 1, 5),
        H("13. สถานภาพของหลักสูตรและการพิจารณาอนุมัติ/เห็นชอบหลักสูตร", 2, 10),
        P(
            "เป็นหลักสูตรปรับปรุง จากหลักสูตรวิทยาศาสตรบัณฑิต สาขาวิชาทดสอบ (หลักสูตรปรับปรุง พ.ศ. 2565) "
            "โดยจะเริ่มใช้หลักสูตรนี้ในภาคการศึกษา 1 ของปีการศึกษา 2570",
            10,
        ),
        P("ได้รับอนุมัติ/เห็นชอบหลักสูตรจากคณะกรรมการการศึกษาระดับปริญญาตรี ในการประชุมครั้งที่ 6 เมื่อวันที่", 10),
        P("11 เดือน สิงหาคม พ.ศ. 2569", 10),
        P(
            "ได้รับอนุมัติ/เห็นชอบหลักสูตรจากสภาวิชาการ ในการประชุมครั้งที่ ........ "
            "เมื่อวันที่ ......... เดือน ...... พ.ศ. ....",
            10,
        ),
        P(
            "ได้รับอนุมัติ/เห็นชอบหลักสูตรจากสภามหาวิทยาลัย ในการประชุมครั้งที่ 7/2569 "
            "เมื่อวันที่ 7 เดือน กรกฎาคม พ.ศ. 2569",
            10,
        ),
        P("ได้รับอนุมัติ/เห็นชอบหลักสูตรจากสภาวิชาชีพ (ถ้ามี) เมื่อวันที่ ......... เดือน ...... พ.ศ. ......", 10),
    ]
    doc = Document(source_name="a.docx", source_type="docx", blocks=blocks)
    r = extract_approval(doc)
    d = r.data
    assert d["status"] == "ปรับปรุง" and d["previous_year"] == 2565 and d["start_year"] == 2570
    rows = {a["level_key"]: a for a in d["approvals"]}
    assert rows["committee_ug"]["meeting_no"] == "6"
    assert rows["committee_ug"]["date"]["iso"] == "2026-08-11", "wrapped date line is joined"
    assert rows["academic_council"]["pending"] is True and rows["academic_council"]["date"] is None
    assert rows["university_council"]["resolution"] == "อนุมัติ"
    assert rows["university_council"]["meeting_no"] == "7/2569"
    assert rows["professional_council"]["pending"] is True
    assert d["missing_levels"] == ["สภาวิชาการ", "อว. รับทราบความเห็นชอบหลักสูตร"]
    assert d["count"] == 2

    checks = {c.key: c for c in run_checks({"appr": d, "info": {"values": {"start_year": 2569}}})}
    assert checks["approval_present"].status == "pass"
    assert checks["approval_complete"].status == "warn"
    assert "สภาวิชาการ" in checks["approval_complete"].message
    assert checks["approval_order"].status == "warn", (
        "university council (Jul) before committee (Aug)"
    )
    assert checks["approval_vs_start"].status == "pass"
    assert checks["approval_vs_info"].status == "warn"
    md = render_approval(d)
    assert "| สภามหาวิทยาลัย | 7/2569 | 7 กรกฎาคม 2569 | อนุมัติ | 10 |" in md and "ยังไม่มีมติ" in md


def test_teachers_degrees_institutions_and_checks() -> None:
    from ocl_api.extract.render import render_teachers
    from ocl_api.extract.teachers import (
        extract_teachers,
        split_degrees,
        split_institutions,
        split_name,
    )

    assert split_name("ผู้ช่วยศาสตราจารย์\nดร.ภัทรพงษ์ เกริกสกุล") == {
        "rank": "ผศ.",
        "doctor": True,
        "name": "ภัทรพงษ์ เกริกสกุล",
    }
    assert split_name("อาจารย์ ดร.ศุภิกา วานิชชัง")["rank"] == "อาจารย์"
    assert split_name("รศ.ดร.พรทิพย์ศิริสุนทราลักษณ์")["name"] == "พรทิพย์ศิริสุนทราลักษณ์"
    degs = split_degrees(
        "วท.บ. (จิตวิทยา), 2538\nPDSC, Economics, 2545\nM.A. (Economics of\nDevelopment), 2546\nศ.ด., 2558"
    )
    assert [(d["degree"], d["field"], d["year"], d["level"]) for d in degs] == [
        ("วท.บ.", "จิตวิทยา", 2538, "ตรี"),
        ("PDSC", "Economics", 2545, "โท"),
        ("M.A.", "Economics of Development", 2546, "โท"),
        ("ศ.ด.", None, 2558, "เอก"),
    ]
    # PDF: one line, Thai → Latin → country boundaries
    assert split_institutions(
        "มหาวิทยาลัยศรีนครินทรวิโรฒ Ecole Nationale (ENSIA), France University of Wisconsin-Madison, USA",
        3,
    ) == [
        "มหาวิทยาลัยศรีนครินทรวิโรฒ",
        "Ecole Nationale (ENSIA), France",
        "University of Wisconsin-Madison, USA",
    ]
    # docx: a Latin name wrapped over three lines
    assert split_institutions(
        "ม.เกษตรศาสตร์\nม.เกษตรศาสตร์\nThe United Graduate School of\nAgricultural Sciences, Tottori\nUniversity, Japan",
        3,
    )[2] == ("The United Graduate School of Agricultural Sciences, Tottori University, Japan")
    assert split_institutions("ก\nข\nค\nง", 2) is None, "Thai lines never merge"
    assert split_institutions("จุฬาลงกรณ์มหาวิทยาลัยมหาวิทยาลัยธรรมศาสตร์", 2) == [
        "จุฬาลงกรณ์มหาวิทยาลัย",
        "มหาวิทยาลัยธรรมศาสตร์",
    ]

    hdr = ["ลำดับที่", "รายชื่อคณาจารย์", "คุณวุฒิการศึกษา ตรี-โท-เอก (สาขาวิชา) ปีที่จบ", "สถาบันที่สำเร็จการศึกษา"]
    blocks = [
        H("หมวดที่ 1 ข้อมูลทั่วไป", 1, 5),
        H("11. อาจารย์ผู้รับผิดชอบหลักสูตรและคุณสมบัติ", 2, 8),
        Table(
            rows=[
                hdr,
                ["1", "รศ.ดร.สมชาย ใจดี", "วท.บ. (เคมี), 2540\nปร.ด. (เคมี), 2548", "ม.ก\nม.ข"],
            ],
            page=8,
        ),
        H("12. อาจารย์ประจำหลักสูตรและคุณสมบัติ", 2, 9),
        Table(
            rows=[
                hdr,
                ["วิชาเอกก", "", "", ""],
                ["1*", "รศ.ดร.สมชาย ใจดี", "วท.บ. (เคมี), 2540\nปร.ด. (เคมี), 2548", "ม.ก\nม.ข"],
                ["2", "อาจารย์สมหญิง ดีมาก", "ศศ.บ. (ไทย), 2550", "ม.ค"],
            ],
            page=9,
        ),
        P("* อาจารย์ผู้รับผิดชอบหลักสูตร", 9),
    ]
    doc = Document(source_name="t.docx", source_type="docx", blocks=blocks)
    r = extract_teachers(doc)
    ts = r.data["teachers"]
    assert [t["name"] for t in ts] == ["สมชาย ใจดี", "สมหญิง ดีมาก"] and r.data[
        "responsible_count"
    ] == 1
    assert ts[0]["responsible"] and ts[0]["group"] == "วิชาเอกก" and ts[0]["highest_level"] == "เอก"
    assert ts[0]["degrees"][1]["institution"] == "ม.ข" and ts[0]["meta"]["source"]["page"] == 9
    assert ts[1]["rank"] == "อาจารย์" and ts[1]["doctor"] is False and ts[1]["highest_level"] == "ตรี"
    checks = {
        c.key: c for c in run_checks({"teachers": r.data, "info": {"values": {"level": "ป.ตรี"}}})
    }
    assert checks["teachers_present"].status == "pass"
    assert (
        checks["teacher_count"].status == "warn" and "วิชาเอกก 1" in checks["teacher_count"].message
    )
    assert checks["teacher_qualification"].status == "pass"
    assert "teacher_spelling" not in checks
    # OCR-2a2: the same person spelled two ways in items 11 and 12 (an OCR "correction")
    blocks[2].rows[1][1] = "รศ.ดร.สมชาย ใจดีย์"
    r2 = extract_teachers(Document(source_name="t.pdf", source_type="pdf", blocks=blocks))
    assert (
        r2.data["spelling"] == [["สมชาย ใจดีย์", "สมชาย ใจดี"]] and r2.data["responsible_count"] == 1
    )
    assert r2.data["responsible_only_in_11"] == []
    c2 = {
        c.key: c for c in run_checks({"teachers": r2.data, "info": {"values": {"level": "ป.ตรี"}}})
    }
    assert (
        c2["teacher_spelling"].status == "warn"
        and "สมชาย ใจดีย์ / สมชาย ใจดี" in c2["teacher_spelling"].message
    )
    blocks[2].rows[1][1] = "รศ.ดร.สมชาย ใจดี"
    md = render_teachers(r.data)
    assert (
        "| 1* | สมชาย ใจดี | รศ. ดร. | วิชาเอกก | วท.บ. (เคมี), 2540 – ม.ก · ปร.ด. (เคมี), 2548 – ม.ข | 9 |"
        in md
    )


def test_admission_plan_tables_and_checks() -> None:
    from ocl_api.extract.plan import extract_plan
    from ocl_api.extract.render import render_plan

    blocks = [
        H("หมวดที่ 1 ข้อมูลทั่วไป", 1, 5),
        P("8. สถานที่จัดการเรียนการสอน คณะเศรษฐศาสตร์ และผ่านระบบออนไลน์", 7),
        H("หมวดที่ 2 ข้อมูลเฉพาะของหลักสูตร", 1, 11),
        H("4. แผนการรับนิสิต", 2, 14),
        Table(
            rows=[
                ["ชั้นปีที่ศึกษา", "จำนวนนิสิตแต่ละปีการศึกษา", "", "", ""],
                ["ชั้นปีที่ศึกษา", "2569", "", "2570", ""],
                ["", "แผน 1", "แผน 2", "แผน 1", "แผน 2"],
                ["ชั้นปีที่ 1", "5", "6", "5", "6"],
                ["ชั้นปีที่ 2", "-", "-", "5", "6"],
                ["รวม", "5", "6", "10", "12"],
                ["คาดว่าจะสำเร็จการศึกษา", "-", "-", "5", "6"],
            ],
            page=14,
        ),
        H("หมวดที่ 4 โครงสร้างหลักสูตร รายวิชา และหน่วยกิต", 1, 25),
        P("วอภ485 สหกิจศึกษา 6(0-18-0)", 30),
        H("หมวดที่ 5 การจัดกระบวนการเรียนรู้และการประเมินผล", 1, 40),
        H("1. การจัดกระบวนการเรียนรู้", 2, 40),
        Table(
            rows=[["ผลลัพธ์การเรียนรู้ของหลักสูตร", "วิธีการสอน/กิจกรรมการเรียนรู้"], ["PLO1: ก", "บรรยาย"]],
            page=40,
        ),
        H("2. การประเมินผลลัพธ์การเรียนรู้", 2, 41),
    ]
    doc = Document(source_name="p.docx", source_type="docx", blocks=blocks)
    r = extract_plan(doc)
    d = r.data
    assert [p["name"] for p in d["plans"]] == ["แผน 1", "แผน 2"], "side-by-side plans are split"
    p1, p2 = d["plans"]
    assert (
        p1["years"] == ["2569", "2570"]
        and p1["rows"][1]["values"] == [0, 5]
        and p1["total"] == [5, 10]
    )
    assert p2["graduates"] == [0, 6] and d["intake_per_year"] == 11 and d["duration_years"] == 2
    assert (
        d["teaching_modes"] == ["On-site", "Online", "Hybrid", "WIL"]
        and d["meta"]["teaching_modes"]["inferred"]
    )
    assert d["teaching_methods"] == [
        {"outcome": "PLO1: ก", "methods": "บรรยาย", "meta": d["teaching_methods"][0]["meta"]}
    ]
    checks = {
        c.key: c
        for c in run_checks(
            {"plan": d, "info": {"values": {"start_year": 2570, "duration_years": 2}}}
        )
    }
    assert checks["plan_present"].status == "pass" and checks["plan_totals"].status == "pass"
    assert checks["plan_vs_start"].status == "warn" and checks["plan_vs_duration"].status == "pass"
    assert checks["teaching_modes_inferred"].status == "info"
    md = render_plan(d)
    assert (
        "## แผน 2" in md and "| ชั้นปีที่ 2 | 0 | 6 |" in md and "On-site · Online · Hybrid · WIL" in md
    )

    # single plan with a merged "จำนวนนิสิต | 2570 | 2571" header and a mismatching total
    t = Table(
        rows=[
            ["จำนวนนิสิต", "2570", "2571"],
            ["ชั้นปีที่ 1", "70", "70"],
            ["ชั้นปีที่ 2", "-", "70"],
            ["รวม", "70", "150"],
        ],
        page=15,
    )
    doc2 = Document(
        source_name="q.docx",
        source_type="docx",
        blocks=[H("หมวดที่ 2 ข้อมูลเฉพาะของหลักสูตร", 1, 11), H("4. แผนการรับนิสิต", 2, 15), t],
    )
    d2 = extract_plan(doc2).data
    assert d2["plans"][0]["name"] is None and d2["plans"][0]["total"] == [70, 150]
    checks = {c.key: c for c in run_checks({"plan": d2, "info": {}})}
    assert checks["plan_totals"].status == "warn" and "2571" in checks["plan_totals"].message


def test_modules_headings_descriptions_and_checks() -> None:
    from ocl_api.extract.modules import extract_modules, parse_heading
    from ocl_api.extract.render import render_modules

    assert parse_heading("3.2.2.4 ชุดวิชาการประกอบอาหารเพื่อสุขภาพ (Health Food Preparation)") == {
        "number": "3.2.2.4",
        "name_th": "การประกอบอาหารเพื่อสุขภาพ",
        "name_en": "Health Food Preparation",
        "credits": None,
        "counted": True,
        "description_inline": None,
    }
    assert (
        parse_heading("3.2.2.2 ชุดวิชาการเงินเพื่อความยั่งยืน (Sustainable Finance) จำนวน 4 หน่วยกิต")[
            "credits"
        ]
        == 4
    )
    assert parse_heading("3.2.1.2 ชุดวิชาปรับพื้นฐาน (Foundation) ไม่นับหน่วยกิต")["counted"] is False
    assert parse_heading("1) ชุดวิชาวิถีชีวิตและชุมชน มีรายวิชาต่อไปนี้") == {
        "number": "1",
        "name_th": "วิถีชีวิตและชุมชน",
        "name_en": None,
        "credits": None,
        "counted": True,
        "description_inline": None,
    }
    assert parse_heading("3.2.1 วิชาบังคับ กำหนดให้เรียน จำนวน 10 ชุดวิชา") is None

    blocks = [
        H("หมวดที่ 4 โครงสร้างหลักสูตร รายวิชา และหน่วยกิต", 1, 25),
        H("2. รายละเอียดของหมวดวิชาและหน่วยกิต", 2, 26),
        P("2.2.1 วิชาบังคับ กำหนดให้เรียน จำนวน 2 ชุดวิชา รวม 6 หน่วยกิต ดังนี้", 27),
        P("2.2.1.1 ชุดวิชาพื้นฐานเคมี", 27),
        P("คม100 เคมีทั่วไป 1 3(3-0-6)", 27),
        P("2.2.1.2 ชุดวิชาฟิสิกส์", 27),
        P("ฟส100 ฟิสิกส์ทั่วไป 3(3-0-6)", 27),
        H("3. คำอธิบายชุดวิชา/รายวิชา", 2, 30),
        P("3.2.1 วิชาบังคับ กำหนดให้เรียน จำนวน 2 ชุดวิชา รวม 6 หน่วยกิต ดังนี้", 34),
        P("3.2.1.1 ชุดวิชาพื้นฐานเคมี", 34),
        P("(Basic Chemistry)", 34),
        P("ปริมาณสัมพันธ์ โครงสร้างอะตอม และสมดุลเคมี", 34),
        P("Stoichiometry, atomic structure and chemical equilibrium.", 34),
        P("คม100 เคมีทั่วไป 1 3(3-0-6)", 34),
        P("CH100 General Chemistry I", 34),
        P("ปริมาณสัมพันธ์ โครงสร้างอะตอม", 34),
        P("3.2.1.2 ชุดวิชาฟิสิกส์ (Physics) จำนวน 3 หน่วยกิต", 35),
        Table(rows=[["ฟส100", "ฟิสิกส์ทั่วไป", "3(3-0-6)"], ["PY100", "General Physics", ""]], page=35),
        P("3.2.2 วิชาเลือก กำหนดให้เลือกเรียน จำนวน 1 ชุดวิชา รวมไม่น้อยกว่า 10 หน่วยกิต จากชุดวิชาต่อไปนี้", 36),
    ]
    doc = Document(source_name="m.docx", source_type="docx", blocks=blocks)
    r = extract_modules(doc)
    mods = r.data["modules"]
    assert [m["name_th"] for m in mods] == ["พื้นฐานเคมี", "ฟิสิกส์"] and r.data["listed_in_item2"] == [
        "พื้นฐานเคมี",
        "ฟิสิกส์",
    ]
    assert mods[0]["name_en"] == "Basic Chemistry" and mods[0]["group"] == "วิชาบังคับ"
    assert mods[0]["description_th"] == "ปริมาณสัมพันธ์ โครงสร้างอะตอม และสมดุลเคมี"
    assert mods[0]["description_en"].startswith("Stoichiometry") and mods[0]["course_codes"] == [
        "คม100"
    ]
    assert (
        mods[1]["credits"] == 3
        and mods[1]["course_codes"] == ["ฟส100"]
        and mods[1]["description_th"] is None
    )
    assert mods[1]["meta"]["note"] == "ไม่พบคำอธิบายชุดวิชา"
    assert r.data["groups"][0] == {
        "name": "วิชาบังคับ",
        "declared_modules": 2,
        "declared_credits": 6,
        "page": 34,
    }
    assert (
        r.data["groups"][1]["declared_modules"] == 1
        and r.data["groups"][1]["declared_credits"] == 10
    )

    courses = {"courses": [{"code_th": "คม100", "credits": 3}, {"code_th": "ฟส100", "credits": 4}]}
    checks = {c.key: c for c in run_checks({"modules": r.data, "courses": courses})}
    assert checks["modules_present"].status == "pass"
    assert checks["modules_vs_declared"].status == "pass", "electives declare how many to choose"
    assert checks["modules_fields"].status == "warn" and "ฟิสิกส์" in checks["modules_fields"].message
    assert checks["modules_vs_courses"].status == "pass"
    assert (
        checks["modules_credits"].status == "warn" and "4 ≠ 3" in checks["modules_credits"].message
    )
    md = render_modules(r.data)
    assert "### 3.2.1.1 ชุดวิชาพื้นฐานเคมี (Basic Chemistry)" in md and "รายวิชา: ฟส100" in md


def test_info_fewshot_matches_missing_fields_and_falls_back(monkeypatch) -> None:
    import json as _json

    import ocl_api.extract.info as info_mod
    from ocl_api.fewshot import narrow_fields
    from ocl_api.llm.gateway import LLMTruncated

    shot = ("จากหมวดที่ 1 ด้านล่าง ให้ค่าของฟิลด์: program_code, name_th, total_credits\n\nรหัส 1",
            _json.dumps({"program_code": None, "name_th": "ก", "total_credits": 127}))  # fmt: skip
    ((inp, out),) = narrow_fields([shot], ["total_credits"])
    assert "ให้ค่าของฟิลด์: total_credits\n" in inp and inp.endswith("รหัส 1")
    assert _json.loads(out) == {"total_credits": 127}

    # a one-field request with examples loops until max_tokens: ask again without them
    monkeypatch.setattr(info_mod, "fewshot_examples", lambda part, src: [shot])
    doc = info_doc()
    doc.blocks = [b for b in doc.blocks if "ชื่อเต็ม" not in b.text and "ชื่อย่อ" not in b.text]
    calls = []

    class FakeGateway:
        provider, model = "fake", "fake"

        def chat_json(self, system, user, schema=None, max_tokens=None, examples=None):
            calls.append(examples)
            if examples:
                assert _json.loads(examples[0][1]).keys() == {"degree_full_th", "degree_abbr_th",
                                                               "degree_full_en", "degree_abbr_en"}  # fmt: skip
                raise LLMTruncated("reply truncated at max_tokens=1024")

            class R:
                data = {"degree_full_en": "Bachelor of Science Program in Testing"}

                class usage:
                    @staticmethod
                    def to_dict():
                        return {"calls": 1}

            return R()

    r = info_mod.extract_info(doc, FakeGateway())
    assert len(calls) == 2 and calls[1] is None
    assert r.data["values"]["degree_full_en"] == "Bachelor of Science Program in Testing"
    assert any("ถามซ้ำโดยไม่ใช้ตัวอย่าง" in n for n in r.notes)


def _geo_words(page: int, y: int, *items: tuple[int, str]) -> list[list]:
    """Words [page, x0, x1, y, text] centred at x."""
    return [[page, x - 3, x + 3, y, text] for x, text in items]


def _ksec_geo_table() -> Table:
    """A 4.2 table whose K/S/E/C/L headers the PDF reader lost ('K S E C L' in one cell, no
    numbers) and whose values ran together; the words still sit under their headers."""
    rows = [
        ["ชุดวิชา/รายวิชา", "ผลลัพธ์การเรียนรู้ของหลักสูตร", "", "", ""],
        ["", "PLO1", "", "PLO2", ""],
        ["", "K S E C L", "", "K S E1 C", ""],
        ["ศษ251 การพัฒนาหลักสูตร", "4,5 1 1,2", "", "1,3 3", ""],
        ["", "", "", "2", ""],  # wrapped cell of ศษ251
        ["81 12", "", "", "", ""],  # a stray line: no course, values ignored
    ]
    words = [
        *_geo_words(81, 25, (110, "PLO1"), (210, "PLO2")),
        *_geo_words(81, 35, (72, "K"), (92, "S"), (112, "E"), (132, "C"), (152, "L")),
        *_geo_words(81, 35, (172, "K"), (192, "S"), (212, "E1"), (232, "C")),
        *_geo_words(81, 45, (92, "4,5"), (112, "1"), (152, "1,2"), (172, "1,3"), (232, "3")),
        *_geo_words(81, 65, (192, "2")),
        *_geo_words(81, 75, (212, "12")),
    ]
    bands = [[81, 10, 20], [81, 20, 30], [81, 30, 40], [81, 40, 60], [81, 60, 70], [81, 70, 80]]
    return Table(rows=rows, page=81, geo={"rows": bands, "words": words})


def test_mapping_42_reads_values_under_the_header_they_sit_under() -> None:
    """MIG-3f-3b-3: with Table.geo a value belongs to the nearest K/S/E/C/L header by x; a
    header's PLO number comes from the PLO word above it ('E1' printed under PLO2 is E2).
    L is read too (7 books had an empty Mapping KSEC because these headers were lost)."""
    from ocl_api.extract.mapping import extract_mapping

    r = extract_mapping(_map_doc(_ksec_geo_table()))
    (row,) = r.data["ksec_rows"]
    assert row["course_code"] == "ศษ251"
    assert row["by_column"] == {
        "S1": ["S1-4", "S1-5"],
        "E1": ["E1-1"],
        "L1": ["L1-1", "L1-2"],
        "K2": ["K2-1", "K2-3"],
        "S2": ["S2-2"],
        "C2": ["C2-3"],
    }
    assert r.data["ksec_columns"] == ["K1", "S1", "E1", "C1", "L1", "K2", "S2", "E2", "C2"]


def test_mapping_42_geo_continuation_page_and_header_numbers() -> None:
    """MIG-3f-3b-3: a continuation page without a header gets the header page's geo too; a
    group with no PLO word above it keeps its written number ('PL07' is no PLO word) and
    'K5' under Sub-PLO 'PLO5.1' stays K5."""
    from ocl_api.extract.mapping import extract_mapping

    head = Table(
        rows=[
            ["ชุดวิชา/รายวิชา", "ผลลัพธ์การเรียนรู้ของหลักสูตร", "", ""],
            ["", "PLO1", "PLO5", "PL07"],
            ["", "K1 S1", "K5 S5", "K7 S7"],
            ["ศษ111 ความเป็นครู", "1", "2", "3"],
        ],
        page=10,
        geo={
            "rows": [[10, 10, 20], [10, 20, 30], [10, 30, 40], [10, 40, 50]],
            "words": [
                *_geo_words(10, 25, (110, "PLO1"), (210, "PLO5.1")),
                *_geo_words(10, 35, (100, "K1"), (120, "S1"), (200, "K5"), (220, "S5")),
                *_geo_words(10, 35, (300, "K7"), (320, "S7")),
                *_geo_words(10, 45, (100, "1"), (220, "2"), (320, "3")),
            ],
        },
    )
    cont = Table(
        rows=[["ศษ112 การพัฒนาหลักสูตร", "1,2", "", "4"]],
        page=11,
        geo={"rows": [[11, 10, 20]], "words": _geo_words(11, 15, (120, "1,2"), (300, "4"))},
    )
    rows = {r["course_code"]: r["by_column"] for r in extract_mapping(_map_doc(head, cont)).data["ksec_rows"]}  # fmt: skip
    assert rows == {
        "ศษ111": {"K1": ["K1-1"], "S5": ["S5-2"], "S7": ["S7-3"]},
        "ศษ112": {"S1": ["S1-1", "S1-2"], "K7": ["K7-4"]},
    }


def test_mapping_42_geo_row_running_on_under_a_repeated_header() -> None:
    """MIG-3f-3b-3: the last course of a page runs onto the next page, where the header is
    repeated and the rest of its values sit in a row with an empty first cell right under it
    (25540091103396 ชว222 p.86 → p.87); that row belongs to the course, not to the header."""
    from ocl_api.extract.mapping import extract_mapping

    def page(no: int, body: list[list[str]], values: list[list]) -> Table:
        head = [["ชุดวิชา/รายวิชา", "", ""], ["", "PLO1", "PLO2"], ["", "K1 S1", "K2 S2"]]
        words = [
            *_geo_words(no, 25, (110, "PLO1"), (210, "PLO2")),
            *_geo_words(no, 35, (100, "K1"), (120, "S1"), (200, "K2"), (220, "S2")),
            *values,
        ]
        bands = [[no, 10, 20], [no, 20, 30], [no, 30, 40]]
        bands += [[no, 40 + 10 * i, 50 + 10 * i] for i in range(len(body))]
        return Table(rows=head + body, page=no, geo={"rows": bands, "words": words})

    p86 = page(86, [["ชว222 สัตว์ไม่มีกระดูกสันหลัง", "1,", "1,"]], _geo_words(86, 45, (100, "1,"), (200, "1,")))  # fmt: skip
    p87 = page(
        87,
        [["", "", "2"], ["ชว297 ปฏิบัติการ", "1", ""]],
        [*_geo_words(87, 45, (200, "2")), *_geo_words(87, 55, (120, "1"))],
    )
    rows = {r["course_code"]: r["by_column"] for r in extract_mapping(_map_doc(p86, p87)).data["ksec_rows"]}  # fmt: skip
    assert rows == {"ชว222": {"K1": ["K1-1"], "K2": ["K2-1", "K2-2"]}, "ชว297": {"S1": ["S1-1"]}}


def test_mapping_42_geo_header_letter_over_number() -> None:
    """MIG-3f-3e: a header written 'K' on one line and '1' under it (25540091103385 p.77–91)
    puts a row of bare numbers in the header, one under each column and equal to its PLO
    number. It is part of the header, not values of the course above: read as values it gave
    the last course of each page K1-1 · S2-2 … for every column."""
    from ocl_api.extract.mapping import extract_mapping

    def page(no: int, course: str, values: list[tuple[int, str]]) -> Table:
        head = [
            ["ชุดวิชา/รายวิชา", "", ""],
            ["", "PLO1", "PLO2"],
            ["", "K S E C", "K S E C"],
            ["", "1 1 1 1", "2 2 2 2"],
        ]
        xs = [100, 120, 140, 160, 200, 220, 240, 260]
        words = [
            *_geo_words(no, 25, (130, "PLO1"), (230, "PLO2")),
            *_geo_words(no, 35, *zip(xs, "KSECKSEC", strict=True)),
            *_geo_words(no, 45, *zip(xs, "11112222", strict=True)),
            *_geo_words(no, 55, *values),
        ]
        bands = [[no, 10, 20], [no, 20, 30], [no, 30, 40], [no, 40, 50], [no, 50, 60]]
        return Table(rows=[*head, [course, "", ""]], page=no, geo={"rows": bands, "words": words})

    p77 = page(77, "มศว197 พลเมืองไทยและพลเมืองโลก", [(100, "2,3"), (120, "1,2"), (140, "3"), (160, "2")])  # fmt: skip
    p78 = page(78, "ศษ131 จิตวิทยาสำหรับครู", [(120, "2,3"), (160, "4"), (200, "1")])
    rows = {r["course_code"]: r["by_column"] for r in extract_mapping(_map_doc(p77, p78)).data["ksec_rows"]}  # fmt: skip
    assert rows == {
        "มศว197": {"K1": ["K1-2", "K1-3"], "S1": ["S1-1", "S1-2"], "E1": ["E1-3"], "C1": ["C1-2"]},
        "ศษ131": {"S1": ["S1-2", "S1-3"], "C1": ["C1-4"], "K2": ["K2-1"]},
    }


def test_mapping_42_course_code_one_column_right() -> None:
    """MIG-3f-3c-1: the PDF reader splits an indented course cell, so in one 4.2 table some
    courses sit in column 1 with column 0 empty (25530091102372 p.94 · 25530091102078
    p.44–49). They are courses, not values running on from the course above; a row with
    a course further right is still skipped (25630094000248 p.82)."""
    from ocl_api.extract.mapping import extract_mapping

    text = Table(
        rows=[
            ["", "ชุดวิชา/รายวิชา", "ผลลัพธ์", "", "", ""],
            ["", "", "PLO1", "", "PLO2", ""],
            ["", "", "K1", "S1", "K2", "S2"],
            ["ทศร111 การวาดเส้น", "", "1", "", "", ""],
            ["", "ทศร242 จิตรกรรม", "", "", "1,2", "3"],
            ["", "", "", "", "", "4"],  # wrapped cell of ทศร242
        ],
        page=44,
    )  # fmt: skip
    rows = {r["course_code"]: r["by_column"] for r in extract_mapping(_map_doc(text)).data["ksec_rows"]}  # fmt: skip
    assert rows == {
        "ทศร111": {"K1": ["K1-1"]},
        "ทศร242": {"K2": ["K2-1", "K2-2"], "S2": ["S2-3", "S2-4"]},
    }

    geo_rows = [
        ["ชุดวิชา/รายวิชา", "", ""],
        ["", "PLO1", "PLO2"],
        ["", "K1 S1", "K2 S2"],
        ["มศว191 การเรียนรู้", "", ""],
        ["", "มศว193 การฟังและการพูด", ""],
        ["", "สขก101 ไม่ใช่วิชา", "สขก102 อยู่ไกลกว่า"],
    ]
    words = [
        *_geo_words(94, 25, (110, "PLO1"), (210, "PLO2")),
        *_geo_words(94, 35, (100, "K1"), (120, "S1"), (200, "K2"), (220, "S2")),
        *_geo_words(94, 45, (100, "1")),
        *_geo_words(94, 55, (120, "2,3"), (200, "1")),
        *_geo_words(94, 65, (220, "9")),
    ]
    bands = [[94, 10 * i + 10, 10 * i + 20] for i in range(len(geo_rows))]
    geo = Table(rows=geo_rows, page=94, geo={"rows": bands, "words": words})
    rows = {r["course_code"]: r["by_column"] for r in extract_mapping(_map_doc(geo)).data["ksec_rows"]}  # fmt: skip
    assert rows == {"มศว191": {"K1": ["K1-1"]}, "มศว193": {"S1": ["S1-2", "S1-3"], "K2": ["K2-1"]}}


def test_mapping_42_single_plo_and_sub_plo_tables() -> None:
    """MIG-3f-3c-2: 25500091109354 splits 4.2 per PLO. p.83 holds only 'PLO1' over 'K1 S1 E1
    C1' (two PLO cells were required, so the table was skipped); p.84 holds 'PLO2' over Sub-PLO
    headers 'K2.1 … K2.2', whose items the KSEC list writes K2-1-1 (K2.1-1). A lone 'PLO1'
    without a K/S/E/C row under it is still no 4.2 header."""
    from ocl_api.extract.mapping import _plo_columns, cell_codes, extract_mapping

    assert cell_codes("1, 4", "K", "2.1") == ["K2-1-1", "K2-1-4"]

    def page(no: int, plo_rows: list[list[str]], words: list[list], body: list[list[str]]) -> Table:
        rows = [["ชุดวิชา/รายวิชา", "", "", "", ""], *plo_rows, *body]
        bands = [[no, 10 * i + 10, 10 * i + 20] for i in range(len(rows))]
        return Table(rows=rows, page=no, geo={"rows": bands, "words": words})

    p83 = page(
        83,
        [["", "PLO1", "", "", ""], ["", "K1", "S1", "E1", "C1"]],
        [
            *_geo_words(83, 25, (130, "PLO1")),
            *_geo_words(83, 35, (100, "K1"), (120, "S1"), (140, "E1"), (160, "C1")),
            *_geo_words(83, 45, (100, "1"), (120, "1,4"), (160, "1,3")),
        ],
        [["มศว191 การเรียนรู้สู่โลก", "1", "1, 4", "", "1, 3"]],
    )
    p84 = page(
        84,
        [
            ["", "PLO2", "", "", ""],
            ["", "PLO2.1", "", "PLO2.2", ""],
            ["", "K2.1", "S2.1", "K2.2", "S2.2"],
        ],
        [
            *_geo_words(84, 25, (130, "PLO2")),
            *_geo_words(84, 35, (110, "PLO2.1"), (150, "PLO2.2")),
            *_geo_words(84, 45, (100, "K2.1"), (120, "S2.1"), (140, "K2.2"), (160, "S2.2")),
            *_geo_words(84, 55, (100, "1,4"), (160, "1")),
        ],
        [["อสส101 แฟชั่นเบื้องต้น", "1, 4", "", "", "1"]],
    )
    rows = {r["course_code"]: r["by_column"] for r in extract_mapping(_map_doc(p83, p84)).data["ksec_rows"]}  # fmt: skip
    assert rows == {
        "มศว191": {"K1": ["K1-1"], "S1": ["S1-1", "S1-4"], "C1": ["C1-1", "C1-3"]},
        "อสส101": {"K2.1": ["K2-1-1", "K2-1-4"], "S2.2": ["S2-2-1"]},
    }
    stray = Table(rows=[["", "PLO1", ""], ["วิชา", "●", ""]], page=9)
    assert _plo_columns(stray, ksec=True) is None


def test_mapping_42_title_row_header_and_wrapped_name() -> None:
    """MIG-3f-3c-4: 25530091102089 p.107 writes the end of the title 'หลักสูตร' in the first
    cell of its K/S/E/C row, so that row ended the header and the table fell to the text path,
    which read the book's repeated 'E1 C1' under PLO3 as PLO1. A course name that wraps opens
    a row 'ออกแบบ' holding the second line of the values; it continues the course, while a
    group row with values ('ชุดวิชาที่ 2', a misread code) still does not. The lower part
    of the page, cut off as a table of fewer columns, keeps the header by x."""
    from ocl_api.extract.mapping import extract_mapping

    rows = [
        ["ชุดวิชา/รายวิชา ผลลัพธ์", "PLO1", "", "PLO2", ""],
        ["หลักสูตร", "K1", "C1", "K1", "C1"],
        ["อบส102 ประวัติศาสตร์ศิลปะและการ", "", "", "", "1,2,"],
        ["ออกแบบ", "1", "", "", "4"],
        ["ชุดวิชาที่ 2 ทุนทางวัฒนธรรม", "", "3", "", ""],
        ["อบส200 ทุนทางวัฒนธรรม", "", "1", "2", ""],
    ]
    bands = [[107, 10 * i + 10, 10 * i + 20] for i in range(len(rows))]
    words = [
        *_geo_words(107, 15, (110, "PLO1"), (150, "PLO2")),
        *_geo_words(107, 25, (100, "K1"), (120, "C1"), (140, "K1"), (160, "C1")),
        *_geo_words(107, 35, (160, "1,2,")),
        *_geo_words(107, 45, (100, "1"), (160, "4")),
        *_geo_words(107, 55, (120, "3")),
        *_geo_words(107, 65, (120, "1"), (140, "2")),
    ]
    t = Table(rows=rows, page=107, geo={"rows": bands, "words": words})
    # the reader cut the same ruled table at '2.3 วิชาบังคับ': fewer columns, no header
    low = Table(
        rows=[["2.3 วิชาบังคับ", ""], ["อบส110 การเขียนแบบ", "1"]],
        page=107,
        geo={
            "rows": [[107, 80, 90], [107, 90, 100]],
            "words": _geo_words(107, 95, (120, "1"), (160, "2")),
        },
    )
    got = {r["course_code"]: r for r in extract_mapping(_map_doc(t, low)).data["ksec_rows"]}
    assert {c: r["by_column"] for c, r in got.items()} == {
        "อบส102": {"C2": ["C2-1", "C2-2", "C2-4"], "K1": ["K1-1"]},
        "อบส200": {"C1": ["C1-1"], "K2": ["K2-2"]},
        "อบส110": {"C1": ["C1-1"], "C2": ["C2-2"]},
    }
    assert got["อบส102"]["course_name"] == "ประวัติศาสตร์ศิลปะและการออกแบบ"


def test_mapping_42_number_wrapped_in_narrow_column() -> None:
    """MIG-3f-3c-8: a narrow column wraps '10' as '1' over '0' (25510091108027 p.80
    '5 / 1 / 0' = 5, 10 · 25520091104294 p.90 '1,1 / 0' = 1, 10) or '11' as '1,1' over '1'.
    Most line breaks part items ('1' over '2' = 1, 2), so lines are glued only when the
    lower one starts with 0 or the upper one ends with a number already in the cell. A word
    on the line between two bands counts for the first row only (25520091104294 p.96)."""
    from ocl_api.extract.mapping import extract_mapping

    rows = [["วิชา", "PLO1", "", "PLO2", ""], ["", "K1", "S1", "K2", "S2"], ["สขก101 กายวิภาค", "", "", "", ""], ["", "", "", "", ""]]  # fmt: skip
    # the run-on row's band starts on the last line: its '0' is read once, by the course row
    bands = [[90, 10, 20], [90, 20, 30], [90, 30, 61], [90, 61, 80]]
    words = [
        *_geo_words(90, 15, (110, "PLO1"), (150, "PLO2")),
        *_geo_words(90, 25, (100, "K1"), (120, "S1"), (140, "K2"), (160, "S2")),
        *_geo_words(90, 35, (100, "1,1"), (120, "5"), (140, "1"), (160, "1,1")),
        *_geo_words(90, 48, (100, "0"), (120, "1"), (140, "2"), (160, "1")),
        *_geo_words(90, 61, (120, "0")),
    ]
    t = Table(rows=rows, page=90, geo={"rows": bands, "words": words})
    (row,) = extract_mapping(_map_doc(t)).data["ksec_rows"]
    assert row["by_column"] == {
        "K1": ["K1-1", "K1-10"],
        "S1": ["S1-5", "S1-10"],
        "K2": ["K2-1", "K2-2"],
        "S2": ["S2-1", "S2-11"],
    }


def _dash_rows(*cells: tuple[str, str]) -> dict:
    """ksec mapping data with one course whose cells under key hold value ('K3', '8-10')."""
    from ocl_api.extract.mapping import _note_dashes, cell_codes

    row = {"course_code": "ภภน570", "by_column": {}}
    for key, value in cells:
        row["by_column"][key] = cell_codes(value, key[0], key[1:])
        _note_dashes(row, key, value)
    return {"ksec_columns": [k for k, _ in cells], "ksec_rows": [row]}


def test_mapping_42_dash_is_a_range_in_books_that_write_ranges() -> None:
    """MIG-3f-3d: '8-13' under K3 is K3-8..K3-13 (25620092100293 ภภน570), not the code K8-13;
    '1,3-7' under K2 is K2-1, K2-3..K2-7 (25540091103407 คม485)."""
    from ocl_api.extract.mapping import resolve_dash_codes

    data = _dash_rows(("K3", "8-10"), ("K2", "1,3-5"), ("S1", "1-3,5"), ("C4", "1"))
    notes = resolve_dash_codes(data)
    (row,) = data["ksec_rows"]
    assert row["by_column"] == {
        "K3": ["K3-8", "K3-9", "K3-10"],
        "K2": ["K2-1", "K2-3", "K2-4", "K2-5"],
        "S1": ["S1-1", "S1-2", "S1-3", "S1-5"],
        "C4": ["C4-1"],
    }
    assert row["ksec_codes"][:3] == ["K3-8", "K3-9", "K3-10"] and "dash" not in row
    assert notes == ["4.2: เล่มนี้เขียน 'a-b' เป็นช่วง → อ่านเป็นช่วง 3 ค่า"]


def test_mapping_42_dash_stays_a_code_in_books_that_write_codes() -> None:
    """MIG-3f-3d: a book that writes full codes has codes no range can be ('1-1', '5-2':
    25580091101376 · 25520091104035 'K5: 5-1,5-2'); one is enough, and '1-3' under E2 stays
    the code E1-3."""
    from ocl_api.extract.mapping import resolve_dash_codes

    data = _dash_rows(("S1", "1-1, 1-4"), ("K5", "5-1,5-2"), ("E2", "1-3"))
    one = _dash_rows(("S2", "2-1"), ("E2", "1-3"))
    resolve_dash_codes(one)
    assert one["ksec_rows"][0]["by_column"] == {"S2": ["S2-1"], "E2": ["E1-3"]}
    notes = resolve_dash_codes(data)
    assert data["ksec_rows"][0]["by_column"] == {
        "S1": ["S1-1", "S1-4"],
        "K5": ["K5-1", "K5-2"],
        "E2": ["E1-3"],
    }
    assert "รหัสเต็ม" in notes[0] and "dash" not in data["ksec_rows"][0]
    assert resolve_dash_codes(_dash_rows(("C4", "1,2"))) == [], "no 'a-b': no note"


def test_extract_mapping_reads_dash_ranges_and_notes_it() -> None:
    """MIG-3f-3d through extract_mapping: the note reaches the part's notes."""
    from ocl_api.extract.mapping import extract_mapping

    t = Table(
        rows=[
            ["ชุดวิชา/รายวิชา", "ผลลัพธ์การเรียนรู้ของหลักสูตร", "", "", "", "", "", "", ""],
            ["", "PLO1", "", "", "", "PLO2", "", "", ""],
            ["", "K1", "S1", "E1", "C1", "K2", "S2", "E2", "C2"],
            ["ภภน570 การจัดการผลิตภัณฑ์", "", "2-4", "", "", "2", "", "", ""],
        ],
        page=5,
    )
    r = extract_mapping(_map_doc(t))
    (row,) = r.data["ksec_rows"]
    assert row["by_column"] == {"S1": ["S1-2", "S1-3", "S1-4"], "K2": ["K2-2"]}
    assert "dash_notes" not in r.data and any("อ่านเป็นช่วง 1 ค่า" in n for n in r.notes)
