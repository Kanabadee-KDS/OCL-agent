"""MIG-1: export the extracted parts of one or more books as CSV files for a migration.

Input: extract directories written by `ocl extract` (each has `<part>.json`, `checks.json` and
`report.json`). Output: one folder of CSV files, every row keyed by `book` (the source file
name) and `program_code` (14 digits: the book's own value, else the one at the start of the
file name). Parts that hold nested lists get a second file (teachers -> teacher_degrees, plan ->
teaching, mapping -> mapping_plo + mapping_ksec) so each file stays one row per thing.

Cells: whitespace and line breaks collapse to one space; lists are joined with " | ";
confidence / page / by / inferred come from each value's `meta`. Files are UTF-8 with a BOM so
Excel shows Thai. `README.txt` lists every file and column and is written from FILES below, so
it cannot drift from what is written.
"""

from __future__ import annotations

import csv
import json
import re
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

PARTS = [
    "info", "teachers", "plan", "plo", "ksec", "structure", "modules", "courses", "mapping",
    "appr",
]  # fmt: skip
JOIN = " | "
CODE_IN_NAME = re.compile(r"^(\d{14})(?!\d)")
_WS = re.compile(r"\s+")


@dataclass
class Book:
    extract_dir: Path
    source: str
    provider: str | None
    model: str | None
    parts: dict[str, dict[str, Any]] = field(default_factory=dict)
    llm: dict[str, dict[str, Any]] = field(default_factory=dict)
    checks: list[dict[str, Any]] = field(default_factory=list)

    @property
    def info(self) -> dict[str, Any]:
        return (self.parts.get("info") or {}).get("values") or {}

    @property
    def program_code(self) -> str:
        code = str(self.info.get("program_code") or "").strip()
        if code:
            return code
        m = CODE_IN_NAME.match(self.source)
        return m.group(1) if m else ""

    @property
    def program_code_from(self) -> str:
        """Where program_code came from: the book's own text, or the file name."""
        if str(self.info.get("program_code") or "").strip():
            return "book"
        return "file name" if self.program_code else ""

    def key(self) -> dict[str, Any]:
        return {"book": self.source, "program_code": self.program_code}


def load_book(extract_dir: str | Path) -> Book:
    d = Path(extract_dir)
    report = _json(d / "report.json") or {}
    book = Book(
        extract_dir=d,
        source=str(report.get("source") or d.parent.name),
        provider=report.get("provider"),
        model=report.get("model"),
    )
    for key in PARTS:
        j = _json(d / f"{key}.json")
        if j is None:
            continue
        book.parts[key] = j.get("data") or {}
        if j.get("llm"):
            book.llm[key] = j["llm"]
    book.checks = _json(d / "checks.json") or []
    return book


def find_extract_dirs(paths: Iterable[str | Path]) -> list[Path]:
    """An extract dir is given as is; any other folder is searched for dirs named `extract`
    (the layout `ocl extract` writes), so `extract-llm` / `extract-parser` copies are skipped."""
    out: list[Path] = []
    for p in map(Path, paths):
        if (p / "checks.json").is_file() and (p / "info.json").is_file():
            out.append(p)
        elif p.is_dir():
            out += sorted(
                c for c in p.rglob("extract") if c.is_dir() and (c / "checks.json").is_file()
            )
    seen: set[Path] = set()
    return [p for p in out if not (p.resolve() in seen or seen.add(p.resolve()))]


# ---------------------------------------------------------------- cell helpers


def cell(v: Any) -> Any:
    if v is None:
        return ""
    if isinstance(v, bool):
        return "yes" if v else "no"
    if isinstance(v, list | tuple):
        return JOIN.join(str(cell(x)) for x in v if x not in (None, ""))
    if isinstance(v, dict):
        return json.dumps(v, ensure_ascii=False)
    if isinstance(v, str):
        return _WS.sub(" ", v).strip()
    return v


def meta_cols(meta: dict[str, Any] | None) -> dict[str, Any]:
    m = meta or {}
    return {
        "confidence": m.get("confidence") or "",
        "page": (m.get("source") or {}).get("page") or "",
        "by": m.get("by") or "",
        "inferred": cell(bool(m.get("inferred"))) if m else "",
    }


META = ["confidence", "page", "by", "inferred"]
KEY = ["book", "program_code"]


# ---------------------------------------------------------------- one function per file


def rows_info(b: Book) -> Iterator[dict[str, Any]]:
    fields = (b.parts.get("info") or {}).get("fields") or []
    values = {f["key"]: cell(b.info.get(f["key"])) for f in fields if f["key"] not in KEY}
    # program_code is the key column (the book's value, else the file name's); a second
    # program_code column holding only the book's value would be ambiguous and could be empty
    yield {**b.key(), "program_code_from": b.program_code_from, **values}


def info_columns(books: list[Book]) -> list[str]:
    """info.csv has one column per info field, in the order the extractor declares them."""
    cols: list[str] = []
    for b in books:
        for f in (b.parts.get("info") or {}).get("fields") or []:
            if f["key"] not in cols and f["key"] not in KEY:
                cols.append(f["key"])
    return KEY + ["program_code_from"] + cols


def rows_info_fields(b: Book) -> Iterator[dict[str, Any]]:
    info = b.parts.get("info") or {}
    metas = info.get("meta") or {}
    for f in info.get("fields") or []:
        yield {
            **b.key(),
            "field": f["key"],
            "label": f.get("label"),
            "group": f.get("group"),
            "value": cell(b.info.get(f["key"])),
            **meta_cols(metas.get(f["key"])),
        }


def rows_info_lists(b: Book) -> Iterator[dict[str, Any]]:
    info = b.parts.get("info") or {}
    for kind, items in (
        ("major", info.get("majors")),
        ("collaboration", info.get("collaborations")),
        ("career", info.get("careers")),
    ):
        for it in items or []:
            yield {
                **b.key(),
                "kind": kind,
                "name": cell(it.get("name") or it.get("institution")),
                "group": cell(it.get("group")),
                "country": cell(it.get("country")),
                "domestic": cell(it.get("domestic")) if "domestic" in it else "",
                **meta_cols(it.get("meta")),
            }


def _degree_text(d: dict[str, Any]) -> str:
    s = str(d.get("degree") or "")
    if d.get("field"):
        s += f" ({d['field']})"
    if d.get("year"):
        s += f", {d['year']}"
    if d.get("institution"):
        s += f" – {d['institution']}"
    return s


def rows_teachers(b: Book) -> Iterator[dict[str, Any]]:
    for t in (b.parts.get("teachers") or {}).get("teachers") or []:
        yield {
            **b.key(),
            "order": t.get("order"),
            "name": cell(t.get("name")),
            "rank": cell(t.get("rank")),
            "doctor": cell(t.get("doctor")),
            "responsible": cell(t.get("responsible")),
            "group": cell(t.get("group")),
            "highest_level": cell(t.get("highest_level")),
            "degrees": cell([_degree_text(d) for d in t.get("degrees") or []]),
            "institutions_text": cell(t.get("institutions_text")),
            **meta_cols(t.get("meta")),
        }


def rows_teacher_degrees(b: Book) -> Iterator[dict[str, Any]]:
    for t in (b.parts.get("teachers") or {}).get("teachers") or []:
        for i, d in enumerate(t.get("degrees") or [], 1):
            yield {
                **b.key(),
                "teacher_order": t.get("order"),
                "teacher": cell(t.get("name")),
                "seq": i,
                "degree": cell(d.get("degree")),
                "field": cell(d.get("field")),
                "year": cell(d.get("year")),
                "level": cell(d.get("level")),
                "institution": cell(d.get("institution")),
            }


def rows_plan(b: Book) -> Iterator[dict[str, Any]]:
    for p in (b.parts.get("plan") or {}).get("plans") or []:
        years = p.get("years") or []
        lines = [(r.get("label"), r.get("values") or []) for r in p.get("rows") or []]
        if p.get("total"):
            lines.append(("รวม", p["total"]))
        if p.get("graduates"):
            lines.append(("คาดว่าจะสำเร็จการศึกษา", p["graduates"]))
        for label, values in lines:
            for year, v in zip(years, values, strict=False):
                yield {
                    **b.key(),
                    "plan": cell(p.get("name")),
                    "row": cell(label),
                    "year": cell(year),
                    "students": cell(v),
                    **meta_cols(p.get("meta")),
                }


def rows_teaching(b: Book) -> Iterator[dict[str, Any]]:
    plan = b.parts.get("plan") or {}
    mode_meta = (plan.get("meta") or {}).get("teaching_modes")
    for m in plan.get("teaching_modes") or []:
        yield {**b.key(), "kind": "mode", "outcome": "", "value": cell(m), **meta_cols(mode_meta)}
    for t in plan.get("teaching_methods") or []:
        yield {
            **b.key(),
            "kind": "method",
            "outcome": cell(t.get("outcome")),
            "value": cell(t.get("methods")),
            **meta_cols(t.get("meta")),
        }


def rows_plo(b: Book) -> Iterator[dict[str, Any]]:
    for p in (b.parts.get("plo") or {}).get("plos") or []:
        alts = (p.get("meta") or {}).get("alternatives") or []
        yield {
            **b.key(),
            "plan": cell(p.get("plan")),
            "code": cell(p.get("code")),
            "parent": "",
            "text": cell(p.get("text")),
            "other_wording": cell([a.get("text") for a in alts]),
            **meta_cols(p.get("meta")),
        }
        for s in p.get("sub_plos") or []:
            yield {
                **b.key(),
                "plan": cell(p.get("plan")),
                "code": cell(s.get("code")),
                "parent": cell(p.get("code")),
                "text": cell(s.get("text")),
                "other_wording": "",
                **meta_cols(s.get("meta")),
            }


def rows_ksec(b: Book) -> Iterator[dict[str, Any]]:
    for p in (b.parts.get("ksec") or {}).get("plos") or []:
        for it in p.get("items") or []:
            yield {
                **b.key(),
                "plan": cell(p.get("plan")),
                "plo": cell(p.get("code")),
                "plo_group": cell(p.get("group")),
                "code": cell(it.get("code")),
                "category": cell(it.get("category")),
                "subtype": cell(it.get("subtype")),
                "text": cell(it.get("text")),
                **meta_cols(it.get("meta")),
            }


def rows_structure(b: Book) -> Iterator[dict[str, Any]]:
    def walk(nodes: list[dict[str, Any]], parent: str, path: list[str]) -> Iterator[dict]:
        for n in nodes or []:
            here = [*path, str(n.get("name") or "")]
            yield {
                **b.key(),
                "number": cell(n.get("number")),
                "level": n.get("level"),
                "parent": parent,
                "name": cell(n.get("name")),
                "credits": cell(n.get("credits")),
                "is_plan": cell(bool(n.get("plan"))),
                "path": cell(" > ".join(here)),
                **meta_cols(n.get("meta")),
            }
            yield from walk(n.get("children") or [], str(n.get("number") or ""), here)

    yield from walk((b.parts.get("structure") or {}).get("tree") or [], "", [])


def rows_modules(b: Book) -> Iterator[dict[str, Any]]:
    for m in (b.parts.get("modules") or {}).get("modules") or []:
        yield {
            **b.key(),
            "number": cell(m.get("number")),
            "name_th": cell(m.get("name_th")),
            "name_en": cell(m.get("name_en")),
            "credits": cell(m.get("credits")),
            "counted": cell(m.get("counted")),
            "group": cell(m.get("group")),
            "major": cell(m.get("major")),
            "course_codes": cell(m.get("course_codes")),
            "description_th": cell(m.get("description_th")),
            "description_en": cell(m.get("description_en")),
            **meta_cols(m.get("meta")),
        }


def rows_courses(b: Book) -> Iterator[dict[str, Any]]:
    for c in (b.parts.get("courses") or {}).get("courses") or []:
        h = c.get("hours") or {}
        yield {
            **b.key(),
            "code_th": cell(c.get("code_th")),
            "code_en": cell(c.get("code_en")),
            "name_th": cell(c.get("name_th")),
            "name_en": cell(c.get("name_en")),
            "credit_text": cell(c.get("credit_text")),
            "credits": cell(c.get("credits")),
            "lecture": cell(h.get("lecture")),
            "lab": cell(h.get("lab")),
            "self_study": cell(h.get("self")),
            "group": cell(c.get("group")),
            "module": cell(c.get("module")),
            "prerequisite": cell(c.get("prerequisite")),
            "description_th": cell(c.get("description_th")),
            "description_en": cell(c.get("description_en")),
            "note": cell((c.get("meta") or {}).get("note")),
            **meta_cols(c.get("meta")),
        }


def rows_mapping_plo(b: Book) -> Iterator[dict[str, Any]]:
    for r in (b.parts.get("mapping") or {}).get("rows") or []:
        for plo in r.get("plos") or []:
            yield {
                **b.key(),
                "course_code": cell(r.get("course_code")),
                "course_name": cell(r.get("course_name")),
                "group": cell(r.get("group")),
                "plo": cell(plo),
                **meta_cols(r.get("meta")),
            }


def rows_mapping_ksec(b: Book) -> Iterator[dict[str, Any]]:
    for r in (b.parts.get("mapping") or {}).get("ksec_rows") or []:
        for column, codes in (r.get("by_column") or {}).items():
            for code in codes or []:
                yield {
                    **b.key(),
                    "course_code": cell(r.get("course_code")),
                    "course_name": cell(r.get("course_name")),
                    "group": cell(r.get("group")),
                    "column": cell(column),
                    "ksec_code": cell(code),
                    **meta_cols(r.get("meta")),
                }


def rows_approval(b: Book) -> Iterator[dict[str, Any]]:
    a = b.parts.get("appr") or {}
    head = {
        "status": cell(a.get("status")),
        "start_semester": cell(a.get("start_semester")),
        "start_year": cell(a.get("start_year")),
        "previous_program": cell(a.get("previous_program")),
        "previous_year": cell(a.get("previous_year")),
        "missing_levels": cell(a.get("missing_levels")),
    }
    for r in a.get("approvals") or []:
        date = r.get("date") or {}
        yield {
            **b.key(),
            **head,
            "level_key": cell(r.get("level_key")),
            "level": cell(r.get("level")),
            "meeting_no": cell(r.get("meeting_no")),
            "date": cell(date.get("iso")),
            "date_text": cell(date.get("text")),
            "resolution": cell(r.get("resolution")),
            "pending": cell(r.get("pending")),
            **meta_cols(r.get("meta")),
        }


def rows_checks(b: Book) -> Iterator[dict[str, Any]]:
    for c in b.checks:
        yield {
            **b.key(),
            "part": cell(c.get("part")),
            "check": cell(c.get("key")),
            "status": cell(c.get("status")),
            "message": cell(c.get("message")),
        }


def _count(b: Book, key: str, field_name: str) -> int:
    return len((b.parts.get(key) or {}).get(field_name) or [])


def rows_summary(b: Book) -> Iterator[dict[str, Any]]:
    status = {s: sum(1 for c in b.checks if c.get("status") == s) for s in ("pass", "warn", "fail")}
    llm = {
        k: sum(int(u.get(k) or 0) for u in b.llm.values())
        for k in ("calls", "prompt_tokens", "completion_tokens")
    }
    models = sorted({str(u.get("model")) for u in b.llm.values() if u.get("model")})
    filled = sum(1 for v in b.info.values() if v not in (None, "", []))
    yield {
        **b.key(),
        "program_code_from": b.program_code_from,
        "name_th": cell(b.info.get("name_th")),
        "level": cell(b.info.get("level")),
        "faculty": cell(b.info.get("faculty")),
        "total_credits": cell((b.parts.get("structure") or {}).get("total_credits")),
        "info_fields_filled": filled,
        "teachers": _count(b, "teachers", "teachers"),
        "plo": _count(b, "plo", "plos"),
        "ksec_codes": len((b.parts.get("ksec") or {}).get("codes") or []),
        "structure_nodes": sum(1 for _ in rows_structure(b)),
        "modules": _count(b, "modules", "modules"),
        "courses": _count(b, "courses", "courses"),
        "mapping_rows": _count(b, "mapping", "rows"),
        "approvals": _count(b, "appr", "approvals"),
        "checks_pass": status["pass"],
        "checks_warn": status["warn"],
        "checks_fail": status["fail"],
        "llm_provider": cell(b.provider),
        "llm_models": cell(models),
        **{f"llm_{k}": v for k, v in llm.items()},
        "missing_parts": cell([k for k in PARTS if k not in b.parts]),
    }


Rows = Callable[[Book], Iterator[dict[str, Any]]]
# file -> (row function, columns, what one row is). Order = order in README.txt.
FILES: dict[str, tuple[Rows, list[str], str]] = {
    "summary.csv": (rows_summary, KEY + [
        "program_code_from", "name_th", "level", "faculty", "total_credits", "info_fields_filled",
        "teachers", "plo", "ksec_codes", "structure_nodes", "modules", "courses", "mapping_rows",
        "approvals",
        "checks_pass", "checks_warn", "checks_fail", "llm_provider", "llm_models", "llm_calls",
        "llm_prompt_tokens", "llm_completion_tokens", "missing_parts"],
        "1 เล่ม: จำนวนรายการทุกส่วน ผลตรวจ และ LLM ที่ใช้"),
    "info.csv": (rows_info, [], "1 เล่ม: ค่าของทุกฟิลด์ข้อมูลหลัก (ส่วนที่ 1) เป็นคอลัมน์"),
    "info_fields.csv": (rows_info_fields, KEY + ["field", "label", "group", "value", *META],
        "1 ฟิลด์ข้อมูลหลัก พร้อมความมั่นใจและหน้าในเล่ม"),
    "info_lists.csv": (rows_info_lists, KEY + [
        "kind", "name", "group", "country", "domestic", *META],
        "1 วิชาเอก / ความร่วมมือ / อาชีพ (kind)"),
    "teachers.csv": (rows_teachers, KEY + [
        "order", "name", "rank", "doctor", "responsible", "group", "highest_level", "degrees",
        "institutions_text", *META], "1 อาจารย์ (ส่วนที่ 2)"),
    "teacher_degrees.csv": (rows_teacher_degrees, KEY + [
        "teacher_order", "teacher", "seq", "degree", "field", "year", "level", "institution"],
        "1 วุฒิของอาจารย์"),
    "plan.csv": (rows_plan, KEY + ["plan", "row", "year", "students", *META],
        "1 ช่องในตารางแผนรับนิสิต (ชั้นปี/รวม/คาดว่าจะสำเร็จ × ปีการศึกษา) ส่วนที่ 3"),
    "teaching.csv": (rows_teaching, KEY + ["kind", "outcome", "value", *META],
        "1 รูปแบบการสอน (mode) หรือวิธีสอนต่อผลลัพธ์ (method)"),
    "plo.csv": (rows_plo, KEY + ["plan", "code", "parent", "text", "other_wording", *META],
        "1 PLO หรือ Sub-PLO (parent = PLO แม่) ส่วนที่ 4"),
    "ksec.csv": (rows_ksec, KEY + [
        "plan", "plo", "plo_group", "code", "category", "subtype", "text", *META],
        "1 รหัส KSEC ใต้ PLO ส่วนที่ 5"),
    "structure.csv": (rows_structure, KEY + [
        "number", "level", "parent", "name", "credits", "is_plan", "path", *META],
        "1 โหนดของโครงสร้างหลักสูตร (path = ชื่อจากบนลงล่าง) ส่วนที่ 6"),
    "modules.csv": (rows_modules, KEY + [
        "number", "name_th", "name_en", "credits", "counted", "group", "major", "course_codes",
        "description_th", "description_en", *META], "1 ชุดวิชา ส่วนที่ 7"),
    "courses.csv": (rows_courses, KEY + [
        "code_th", "code_en", "name_th", "name_en", "credit_text", "credits", "lecture", "lab",
        "self_study", "group", "module", "prerequisite", "description_th", "description_en",
        "note", *META], "1 รายวิชา ส่วนที่ 8"),
    "mapping_plo.csv": (rows_mapping_plo, KEY + [
        "course_code", "course_name", "group", "plo", *META],
        "1 คู่ รายวิชา × PLO ที่เล่มทำเครื่องหมาย (Curriculum Mapping 4.1) ส่วนที่ 9"),
    "mapping_ksec.csv": (rows_mapping_ksec, KEY + [
        "course_code", "course_name", "group", "column", "ksec_code", *META],
        "1 คู่ รายวิชา × รหัส KSEC (Curriculum Mapping 4.2)"),
    "approval.csv": (rows_approval, KEY + [
        "status", "start_semester", "start_year", "previous_program", "previous_year",
        "missing_levels", "level_key", "level", "meeting_no", "date", "date_text", "resolution",
        "pending", *META], "1 มติอนุมัติ พร้อมสถานภาพหลักสูตรของเล่ม ส่วนที่ 10"),
    "checks.csv": (rows_checks, KEY + ["part", "check", "status", "message"],
        "1 ผลตรวจความสอดคล้อง (pass / warn / fail / info)"),
}  # fmt: skip


def export(paths: Iterable[str | Path], out_dir: str | Path) -> dict[str, int]:
    """Write every file in FILES for the books under `paths`; returns rows written per file."""
    books = [load_book(d) for d in find_extract_dirs(paths)]
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    counts: dict[str, int] = {}
    for name, (rows_of, cols, _) in FILES.items():
        columns = info_columns(books) if name == "info.csv" else cols
        rows = [r for b in books for r in rows_of(b)]
        with (out / name).open("w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, fieldnames=columns, extrasaction="raise")
            w.writeheader()
            w.writerows(rows)
        counts[name] = len(rows)
    (out / "README.txt").write_text(readme(books, counts), encoding="utf-8")
    return counts


def readme(books: list[Book], counts: dict[str, int]) -> str:
    lines = [
        "ผลสกัดเล่มหลักสูตร (OCL Agent · ocl export)",
        f"เล่ม {len(books)} · ทุกแถวมี book (ชื่อไฟล์ต้นทาง) และ program_code (รหัส 14 หลัก)",
        "ไฟล์เป็น UTF-8 (BOM) · ค่าที่เป็นรายการคั่นด้วย ' | ' · "
        "confidence/page/by/inferred = ความมั่นใจ หน้าในเล่ม ผู้สกัด (parser/llm) ค่าที่อนุมาน",
        "",
    ]
    for name, (_, cols, what) in FILES.items():
        columns = info_columns(books) if name == "info.csv" else cols
        lines.append(f"{name} · {counts.get(name, 0)} แถว · {what}")
        lines.append("  " + ", ".join(columns))
    return "\n".join(lines) + "\n"


def _json(p: Path) -> Any:
    return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else None
