"""MIG-1 / MIG-1b: export the extracted parts of each book as one Excel workbook.

Input: extract directories written by `ocl extract` (each has `<part>.json`, `checks.json` and
`report.json`). Output: one `.xlsx` per book, named after the book's file. Every sheet starts
with `curriculum_ref`: the 14 digits that begin the book's file name, which มศว uses as the
foreign key when it migrates the books (customer, 17 ธ.ค. 2569). `program_code` stays what the
book itself says (blank when it says nothing); sheet "สรุป" says whether the two agree and
whether the file name has the usual `<14 digits>_` form. "สรุป" also holds counts per part and
check results; "คำอธิบาย" lists every sheet, its rows and what one row is; then one sheet per
table, one row per thing. Parts that hold nested lists get a
second sheet (อาจารย์ -> วุฒิอาจารย์, mapping -> Mapping PLO + Mapping KSEC).

Every sheet has two header rows: Thai for people, then the key for importing. Cells:
whitespace and line breaks collapse to one space; lists are joined with " | "; confidence /
page / by / inferred come from each value's `meta`. Sheets and the guide are written from
SHEETS below, so the guide cannot drift from what is written.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

PARTS = [
    "info", "teachers", "plan", "plo", "ksec", "structure", "modules", "courses", "mapping",
    "appr",
]  # fmt: skip
JOIN = " | "
# the key is the first 14 digits even when the "_" after them is missing (one file has 22)
CODE_IN_NAME = re.compile(r"^(\d{14})")
NAME_FORM = re.compile(r"^\d{14}_")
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
    def curriculum_ref(self) -> str:
        """The foreign key for มศว's migration: the 14 digits that begin the file name."""
        m = CODE_IN_NAME.match(Path(self.source).name)
        return m.group(1) if m else ""

    @property
    def program_code(self) -> str:
        """The 14-digit code as the book writes it (blank when the book has none)."""
        return str(self.info.get("program_code") or "").strip()

    @property
    def program_code_check(self) -> str:
        if not self.program_code:
            return "not in book"
        return "match" if self.program_code == self.curriculum_ref else "differs"

    @property
    def file_name_form(self) -> str:
        if NAME_FORM.match(Path(self.source).name):
            return "ok"
        return "no 14-digit key" if not self.curriculum_ref else "no '_' after the 14 digits"

    def key(self) -> dict[str, Any]:
        return {"curriculum_ref": self.curriculum_ref}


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
KEY = ["curriculum_ref"]  # first column of every sheet


# ---------------------------------------------------------------- one function per table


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


# '2.2.3.8 ชุดวิชาการออกแบบ… (Event Design) การออกแบบการจัดแสดงสินค้า': the module heading
# above the course ran into its name (18 courses in 4 books, MIG-3f-3c-12). The user chose
# to flag them for the reviewer rather than cut the heading (18 ธ.ค. 2569).
RE_NAME_WITH_HEADING = re.compile(r"^\s*(?:\d+(?:\.\d+)+\.?|\d+[.)])\s*ชุด")


def course_review(c: dict[str, Any]) -> str:
    if RE_NAME_WITH_HEADING.match(c.get("name_th") or ""):
        return "ชื่อวิชาอาจมีหัวข้อชุดวิชาติดมาข้างหน้า ให้ตรวจชื่อกับเล่ม"
    return ""


def _module_key(name: str | None) -> str:
    return re.sub(r"\s+|\(.*?\)|^ชุด(?:รายวิชา|วิชา)?", "", name or "")


def module_fixes(b: Book) -> dict[str, tuple[str, str]]:
    """Courses whose module disagrees with the one module that lists them: {code: (module from
    sheet ชุดวิชา, note)}. The course parser keeps the last module heading it read, so when a
    heading runs into a course line it carries the previous module on (183 courses in 12
    books, e.g. 25600091100491 คณ115 'Smart Life' of general education instead of
    'วิทยาศาสตร์พื้นฐาน 1'); the module part lists each module's own course codes and agreed
    wherever looked at (MIG-3f-3c-13). Two owners, or none, leave the course as it is."""
    owners: dict[str, list[str]] = {}
    for m in (b.parts.get("modules") or {}).get("modules") or []:
        for code in m.get("course_codes") or []:
            owners.setdefault(re.sub(r"\s+", "", code), []).append(m.get("name_th") or "")
    out: dict[str, tuple[str, str]] = {}
    for c in (b.parts.get("courses") or {}).get("courses") or []:
        code, mod = re.sub(r"\s+", "", c.get("code_th") or ""), c.get("module")
        own = owners.get(code) or []
        if not mod or len(set(own)) != 1:
            continue
        k, ko = _module_key(mod), _module_key(own[0])
        if k and ko and (k == ko or k in ko or ko in k):
            continue
        out[code] = (
            own[0],
            f"ชุดวิชาแก้ตาม sheet ชุดวิชา (หมวดรายวิชาอ่านได้ '{cell(mod)}') ให้ยืนยันกับเล่ม",
        )
    return out


def rows_courses(b: Book) -> Iterator[dict[str, Any]]:
    fixes = module_fixes(b)
    for c in (b.parts.get("courses") or {}).get("courses") or []:
        fix = fixes.get(re.sub(r"\s+", "", c.get("code_th") or ""))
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
            "module": cell(fix[0] if fix else c.get("module")),
            "prerequisite": cell(c.get("prerequisite")),
            "description_th": cell(c.get("description_th")),
            "description_en": cell(c.get("description_en")),
            "note": cell((c.get("meta") or {}).get("note")),
            "review": " · ".join(n for n in (course_review(c), fix[1] if fix else "") if n),
            **meta_cols(c.get("meta")),
        }


def _plo_list(plos: Iterable[str]) -> str:
    return ", ".join(plos) or "ไม่มี PLO"


def mapping_review(b: Book) -> tuple[dict[str, str], dict[str, str]]:
    """Notes for whoever checks the book, per course: (4.1 rows, 4.2 rows). The customer reads
    them in column 'หมายเหตุให้ผู้ตรวจ' (18 ธ.ค. 2569): a course whose 4.1 marks and 4.2 numbers
    give other PLOs (the book disagrees with itself: the export keeps 4.1 in Mapping PLO and
    4.2 in Mapping KSEC as printed), a course code one table has and the other has as a twin
    (a misprint in one of them, MIG-3f-3c-7b), and how a row was inferred."""
    from ocl_api.extract.mapping import _code_twins, _plo_key

    m = b.parts.get("mapping") or {}
    rows = {r["course_code"]: r for r in m.get("rows") or []}
    ks = {r["course_code"]: r for r in m.get("ksec_rows") or []}
    listed = {
        re.sub(r"\s+", "", c.get("code_th") or "")
        for c in (b.parts.get("courses") or {}).get("courses") or []
    }
    n41: dict[str, list[str]] = {c: [] for c in rows}
    n42: dict[str, list[str]] = {c: [] for c in ks}
    for c, r in rows.items():
        if (r.get("meta") or {}).get("inferred"):
            n41[c].append("ไม่มีในตาราง 4.1 · PLO อนุมานจากเลขข้อในตาราง 4.2 ให้ยืนยันกับเล่ม")
            continue
        if c in ks and set(ks[c].get("plos") or []) != set(r.get("plos") or []):
            p41 = _plo_list(sorted(r.get("plos") or [], key=_plo_key))
            p42 = _plo_list(sorted(ks[c].get("plos") or [], key=_plo_key))
            note = f"4.1 ≠ 4.2: ตาราง 4.1 ให้ {p41} แต่ตาราง 4.2 ให้ {p42} ให้ยืนยันกับเล่ม"
            n41[c].append(note)
            n42[c].append(note)
    only41 = sorted(c for c in rows if c not in ks and not rows[c]["meta"].get("inferred"))
    only42 = sorted(c for c in ks if c not in rows)

    def where(code: str) -> str:
        return "อยู่ในรายการรายวิชา" if code in listed else "ไม่อยู่ในรายการรายวิชา"

    for c42 in only42:
        for c41 in only41:
            if _code_twins(c41, c42):
                note = (
                    f"รหัสอาจพิมพ์ผิด: ตาราง 4.1 มี {c41} ({where(c41)}) · ตาราง 4.2 มี {c42} "
                    f"({where(c42)}) ให้ยืนยันรหัสที่ถูกกับเล่ม"
                )
                n41[c41].append(note)
                n42[c42].append(note)
    j = " · ".join
    return {c: j(v) for c, v in n41.items() if v}, {c: j(v) for c, v in n42.items() if v}


def rows_mapping_plo(b: Book) -> Iterator[dict[str, Any]]:
    review = mapping_review(b)[0]
    for r in (b.parts.get("mapping") or {}).get("rows") or []:
        for plo in r.get("plos") or []:
            yield {
                **b.key(),
                "course_code": cell(r.get("course_code")),
                "course_name": cell(r.get("course_name")),
                "group": cell(r.get("group")),
                "plo": cell(plo),
                "review": review.get(r.get("course_code"), ""),
                **meta_cols(r.get("meta")),
            }


def rows_mapping_ksec(b: Book) -> Iterator[dict[str, Any]]:
    review = mapping_review(b)[1]
    # MIG-3f-3c-7e: a 4.2 number the KSEC table of chapter 3 does not have (50 books; the
    # check only said so per book) is flagged on its own row
    known = set((b.parts.get("ksec") or {}).get("codes") or [])
    for r in (b.parts.get("mapping") or {}).get("ksec_rows") or []:
        for column, codes in (r.get("by_column") or {}).items():
            for code in codes or []:
                notes = [review.get(r.get("course_code"), "")]
                if known and code not in known:
                    notes.insert(0, f"รหัส {code} ไม่มีในตาราง KSEC หมวดที่ 3 (sheet KSEC) ให้ตรวจกับเล่ม")
                yield {
                    **b.key(),
                    "course_code": cell(r.get("course_code")),
                    "course_name": cell(r.get("course_name")),
                    "group": cell(r.get("group")),
                    "column": cell(column),
                    "ksec_code": cell(code),
                    "review": " · ".join(n for n in notes if n),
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
        "book": b.source,
        "file_name_form": b.file_name_form,
        "program_code": b.program_code,
        "program_code_check": b.program_code_check,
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


@dataclass(frozen=True)
class Sheet:
    name: str  # Thai, at most 31 characters (Excel's limit)
    rows: Rows
    columns: list[str]  # keys after curriculum_ref, which every sheet starts with
    row_is: str  # what one row is, for the guide sheet
    labels: dict[str, str] = field(default_factory=dict)  # Thai headers that differ here


# Thai header (top row) per key (second row). Sheet.labels overrides where a key means
# something narrower on that sheet.
LABELS: dict[str, str] = {
    "curriculum_ref": "รหัสอ้างอิงหลักสูตร (จากชื่อไฟล์)", "book": "ไฟล์เล่มต้นทาง",
    "file_name_form": "รูปแบบชื่อไฟล์", "program_code": "รหัสหลักสูตร 14 หลัก (ตามเล่ม)",
    "program_code_check": "รหัสในเล่มเทียบรหัสอ้างอิง", "name_th": "ชื่อ (ไทย)", "name_en": "ชื่อ (อังกฤษ)",
    "level": "ระดับ", "faculty": "คณะ/หน่วยงาน", "total_credits": "หน่วยกิตรวม",
    "info_fields_filled": "ฟิลด์ข้อมูลหลักที่มีค่า", "teachers": "จำนวนอาจารย์",
    "plo": "PLO", "ksec_codes": "จำนวนรหัส KSEC", "structure_nodes": "จำนวนโหนดโครงสร้าง",
    "modules": "จำนวนชุดวิชา", "courses": "จำนวนรายวิชา",
    "mapping_rows": "จำนวนรายวิชาใน Curriculum Mapping", "approvals": "จำนวนมติอนุมัติ",
    "checks_pass": "ผลตรวจ: ผ่าน", "checks_warn": "ผลตรวจ: เตือน", "checks_fail": "ผลตรวจ: ไม่ผ่าน",
    "llm_provider": "ผู้ให้บริการ AI", "llm_models": "โมเดล AI", "llm_calls": "จำนวนครั้งที่เรียก AI",
    "llm_prompt_tokens": "token ขาเข้า", "llm_completion_tokens": "token ขาออก",
    "missing_parts": "ส่วนที่ไม่มีผลสกัด",
    "confidence": "ความมั่นใจ", "page": "หน้าในเล่ม", "by": "สกัดโดย", "inferred": "ค่าอนุมาน",
    "field": "ชื่อฟิลด์ (key)", "label": "ชื่อฟิลด์", "group": "กลุ่ม", "value": "ค่า",
    "kind": "ประเภท", "name": "ชื่อ", "country": "ประเทศ", "domestic": "ในประเทศ",
    "order": "ลำดับ", "rank": "ตำแหน่งทางวิชาการ", "doctor": "วุฒิปริญญาเอก",
    "responsible": "อาจารย์ผู้รับผิดชอบหลักสูตร", "highest_level": "วุฒิสูงสุด",
    "degrees": "คุณวุฒิ", "institutions_text": "สถาบัน (ข้อความในเล่ม)",
    "teacher_order": "ลำดับอาจารย์", "teacher": "อาจารย์", "seq": "ลำดับวุฒิ", "degree": "คุณวุฒิ",
    "year": "ปี", "institution": "สถาบัน", "plan": "แผนการศึกษา", "row": "แถว",
    "students": "จำนวนนิสิต", "outcome": "ผลลัพธ์การเรียนรู้", "code": "รหัส", "parent": "อยู่ใต้",
    "text": "ข้อความ", "other_wording": "ถ้อยคำอื่นในเล่ม", "plo_group": "กลุ่ม PLO",
    "category": "หมวด (K/S/E/C)", "subtype": "ประเภทย่อย", "number": "เลขที่",
    "credits": "หน่วยกิต", "is_plan": "เป็นแผนการศึกษา", "path": "ตำแหน่งในโครงสร้าง",
    "counted": "นับหน่วยกิต", "major": "วิชาเอก", "course_codes": "รหัสรายวิชาในชุด",
    "description_th": "คำอธิบาย (ไทย)", "description_en": "คำอธิบาย (อังกฤษ)",
    "code_th": "รหัสวิชา (ไทย)", "code_en": "รหัสวิชา (อังกฤษ)", "credit_text": "หน่วยกิต (ตามเล่ม)",
    "lecture": "ชั่วโมงบรรยาย", "lab": "ชั่วโมงปฏิบัติ", "self_study": "ชั่วโมงศึกษาด้วยตนเอง",
    "module": "ชุดวิชา", "prerequisite": "วิชาบังคับก่อน", "note": "หมายเหตุ", "review": "หมายเหตุให้ผู้ตรวจ",
    "course_code": "รหัสวิชา", "course_name": "ชื่อวิชา", "column": "คอลัมน์ในตาราง",
    "ksec_code": "รหัส KSEC", "status": "สถานภาพหลักสูตร",
    "start_semester": "ภาคการศึกษาที่เริ่มใช้", "start_year": "ปีการศึกษาที่เริ่มใช้",
    "previous_program": "หลักสูตรเดิม", "previous_year": "ปีของหลักสูตรเดิม",
    "missing_levels": "ระดับอนุมัติที่ยังไม่พบ", "level_key": "ระดับการอนุมัติ (key)",
    "meeting_no": "ครั้งที่ประชุม", "date": "วันที่ (ค.ศ.)", "date_text": "วันที่ (ตามเล่ม)",
    "resolution": "มติ", "pending": "รอดำเนินการ", "part": "ส่วน", "check": "รายการตรวจ",
    "message": "รายละเอียด", "item": "หัวข้อ (key)", "sheet": "sheet", "rows": "จำนวนแถว",
    "row_is": "1 แถวคือ",
}  # fmt: skip

SUMMARY = "สรุป"
GUIDE = "คำอธิบาย"
SUMMARY_COLUMNS = ["label", "item", "value"]
SUMMARY_LABELS = {"label": "หัวข้อ", "level": "ระดับปริญญา", "plo": "จำนวน PLO"}
GUIDE_COLUMNS = ["sheet", "rows", "row_is"]

SHEETS: list[Sheet] = [
    Sheet("ข้อมูลหลัก", rows_info_fields, ["label", "field", "group", "value", *META],
          "1 ฟิลด์ข้อมูลหลัก (ส่วนที่ 1) พร้อมความมั่นใจและหน้าในเล่ม"),
    Sheet("วิชาเอก ความร่วมมือ อาชีพ", rows_info_lists,
          ["kind", "name", "group", "country", "domestic", *META],
          "1 วิชาเอก / ความร่วมมือ / อาชีพ (ดูคอลัมน์ประเภท)"),
    Sheet("อาจารย์", rows_teachers, [
        "order", "name", "rank", "doctor", "responsible", "group", "highest_level", "degrees",
        "institutions_text", *META], "1 อาจารย์ (ส่วนที่ 2)",
          {"name": "ชื่อ-สกุล", "group": "กลุ่มอาจารย์"}),
    Sheet("วุฒิอาจารย์", rows_teacher_degrees, [
        "teacher_order", "teacher", "seq", "degree", "field", "year", "level", "institution"],
          "1 วุฒิของอาจารย์", {"field": "สาขาวิชา", "year": "ปีที่สำเร็จ", "level": "ระดับวุฒิ"}),
    Sheet("แผนรับนิสิต", rows_plan, ["plan", "row", "year", "students", *META],
          "1 ช่องในตารางแผนรับนิสิต (ชั้นปี/รวม/คาดว่าจะสำเร็จ × ปีการศึกษา) ส่วนที่ 3",
          {"row": "ชั้นปี/แถว", "year": "ปีการศึกษา"}),
    Sheet("รูปแบบและวิธีสอน", rows_teaching, ["kind", "outcome", "value", *META],
          "1 รูปแบบการสอน (mode) หรือวิธีสอนต่อผลลัพธ์ (method)", {"value": "รูปแบบ/วิธีสอน"}),
    Sheet("PLO", rows_plo, ["plan", "code", "parent", "text", "other_wording", *META],
          "1 PLO หรือ Sub-PLO ส่วนที่ 4", {"code": "รหัส PLO", "parent": "PLO แม่"}),
    Sheet("KSEC", rows_ksec, [
        "plan", "plo", "plo_group", "code", "category", "subtype", "text", *META],
          "1 รหัส KSEC ใต้ PLO ส่วนที่ 5", {"code": "รหัส KSEC"}),
    Sheet("โครงสร้างหลักสูตร", rows_structure, [
        "number", "level", "parent", "name", "credits", "is_plan", "path", *META],
          "1 หมวด/กลุ่มในโครงสร้างหลักสูตร ส่วนที่ 6",
          {"level": "ชั้นในโครงสร้าง", "parent": "เลขที่ของหมวดแม่", "name": "ชื่อหมวด/กลุ่ม"}),
    Sheet("ชุดวิชา", rows_modules, [
        "number", "name_th", "name_en", "credits", "counted", "group", "major", "course_codes",
        "description_th", "description_en", *META], "1 ชุดวิชา ส่วนที่ 7",
          {"number": "ชุดที่", "group": "กลุ่มวิชา"}),
    Sheet("รายวิชา", rows_courses, [
        "code_th", "code_en", "name_th", "name_en", "credit_text", "credits", "lecture", "lab",
        "self_study", "group", "module", "prerequisite", "description_th", "description_en",
        "note", "review", *META], "1 รายวิชา ส่วนที่ 8", {"group": "หมวด/กลุ่มวิชา"}),
    Sheet("Mapping PLO", rows_mapping_plo, [
        "course_code", "course_name", "group", "plo", "review", *META],
          "1 คู่ รายวิชา × PLO ที่เล่มทำเครื่องหมาย (Curriculum Mapping 4.1) ส่วนที่ 9",
          {"group": "หมวด/กลุ่มวิชา"}),
    Sheet("Mapping KSEC", rows_mapping_ksec, [
        "course_code", "course_name", "group", "column", "ksec_code", "review", *META],
          "1 คู่ รายวิชา × รหัส KSEC (Curriculum Mapping 4.2)", {"group": "หมวด/กลุ่มวิชา"}),
    Sheet("การอนุมัติ", rows_approval, [
        "status", "start_semester", "start_year", "previous_program", "previous_year",
        "missing_levels", "level_key", "level", "meeting_no", "date", "date_text", "resolution",
        "pending", *META], "1 มติอนุมัติ พร้อมสถานภาพหลักสูตร ส่วนที่ 10",
          {"level": "ระดับการอนุมัติ"}),
    Sheet("ผลตรวจ", rows_checks, ["part", "check", "status", "message"],
          "1 ผลตรวจความสอดคล้อง (pass / warn / fail / info)", {"status": "ผล"}),
]  # fmt: skip

# columns whose text runs long: fixed width and wrapped
WRAP = {
    "description_th", "description_en", "text", "message", "value", "institutions_text",
    "degrees", "path", "other_wording", "course_codes", "resolution", "name", "name_th",
    "name_en", "course_name", "teacher", "label", "row_is", "review",
}  # fmt: skip
_BAD_NAME = re.compile(r'[\\/:*?"<>|\[\]]')
_HEAD_FILL = PatternFill("solid", fgColor="DDE7F3")
_KEY_FILL = PatternFill("solid", fgColor="F2F2F2")
_FILLS = {
    "low": PatternFill("solid", fgColor="FCE4D6"),  # confidence low
    "fail": PatternFill("solid", fgColor="F8CBAD"),
    "warn": PatternFill("solid", fgColor="FFF2CC"),
}


def workbook_name(book: Book) -> str:
    """The book's own file name with .xlsx (it starts with the 14-digit code)."""
    stem = Path(book.source).stem or book.curriculum_ref or "book"
    return _BAD_NAME.sub("_", stem).strip() + ".xlsx"


def _value(v: Any) -> Any:
    """A cell value Excel keeps as is: no control characters, text never read as a formula."""
    if v == "" or v is None:
        return None
    if isinstance(v, str):
        return ILLEGAL_CHARACTERS_RE.sub("", v)
    return v


def _write_table(
    ws: Any, columns: list[str], rows: list[dict[str, Any]], labels: dict[str, str]
) -> None:
    ws.append([labels.get(c) or LABELS[c] for c in columns])
    ws.append(columns)
    for r in rows:
        ws.append([_value(r.get(c)) for c in columns])
    for cell_ in ws[1]:
        cell_.font = Font(bold=True)
        cell_.fill = _HEAD_FILL
        cell_.alignment = Alignment(wrap_text=True, vertical="top")
    for cell_ in ws[2]:
        cell_.font = Font(italic=True, color="595959", size=9)
        cell_.fill = _KEY_FILL
    top, wrapped = Alignment(vertical="top"), Alignment(wrap_text=True, vertical="top")
    for row in ws.iter_rows(min_row=3):
        for c, cell_ in zip(columns, row, strict=True):
            # every cell at the top: a wrapped description makes its row tall
            cell_.alignment = wrapped if c in WRAP else top
            if isinstance(cell_.value, str):
                cell_.data_type = "s"  # "=..." stays text, never a formula
            fill = _FILLS.get(cell_.value) if c in ("confidence", "status") else None
            if c == "review" and cell_.value:
                fill = _FILLS["warn"]
            if fill is not None:
                cell_.fill = fill
    for i, c in enumerate(columns, 1):
        texts = [str(labels.get(c) or LABELS[c])] + [str(r.get(c) or "") for r in rows]
        width = 50 if c in WRAP else min(max(max(map(len, texts)) + 2, 8), 40)
        ws.column_dimensions[get_column_letter(i)].width = width
    ws.freeze_panes = "A3"
    ws.auto_filter.ref = f"A2:{get_column_letter(len(columns))}{max(ws.max_row, 2)}"


def write_workbook(book: Book, path: str | Path) -> dict[str, int]:
    """One workbook for one book: สรุป, คำอธิบาย, then one sheet per table. Returns rows per sheet."""
    wb = Workbook()
    summary = next(rows_summary(book))
    ws = wb.active
    ws.title = SUMMARY
    labels = {**LABELS, **SUMMARY_LABELS}
    _write_table(
        ws,
        [*KEY, *SUMMARY_COLUMNS],
        [{**book.key(), "label": labels[k], "item": k, "value": v} for k, v in summary.items()],
        SUMMARY_LABELS,
    )
    guide = wb.create_sheet(GUIDE)
    counts: dict[str, int] = {SUMMARY: len(summary)}
    guide_rows = []
    for sheet in SHEETS:
        rows = list(sheet.rows(book))
        _write_table(wb.create_sheet(sheet.name), [*KEY, *sheet.columns], rows, sheet.labels)
        counts[sheet.name] = len(rows)
        guide_rows.append({"sheet": sheet.name, "rows": len(rows), "row_is": sheet.row_is})
    guide_rows.append(
        {
            "sheet": "(ทุก sheet)",
            "rows": None,
            "row_is": "แถว 1 = ชื่อคอลัมน์ภาษาไทย · แถว 2 = key สำหรับนำเข้าระบบ · "
            "คอลัมน์แรก curriculum_ref = เลข 14 หลักหน้าชื่อไฟล์ ใช้เป็น foreign key · ค่าที่เป็นรายการคั่นด้วย "
            "' | ' · ความมั่นใจ/หน้าในเล่ม/สกัดโดย (parser หรือ llm)/ค่าอนุมาน มาจากตัวสกัด · "
            "สีส้ม = ความมั่นใจต่ำ · สีแดง = ผลตรวจไม่ผ่าน · สีเหลือง = เตือน หรือมีหมายเหตุให้ผู้ตรวจ",
        }
    )
    _write_table(guide, GUIDE_COLUMNS, guide_rows, {})
    counts[GUIDE] = len(guide_rows)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)
    return counts


def export(paths: Iterable[str | Path], out_dir: str | Path) -> dict[str, dict[str, int]]:
    """One workbook per book under `paths`; returns {file name: rows per sheet}."""
    out = Path(out_dir)
    written: dict[str, dict[str, int]] = {}
    for d in find_extract_dirs(paths):
        book = load_book(d)
        name = workbook_name(book)
        stem, n = name[: -len(".xlsx")], 2
        while name in written:  # two books with the same file name
            name, n = f"{stem}-{n}.xlsx", n + 1
        written[name] = write_workbook(book, out / name)
    return written


def _json(p: Path) -> Any:
    return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else None
