"""Part 5: KSEC codes per PLO from the chapter 3 table (ผลลัพธ์การเรียนรู้ 4 ด้าน).

The table has one row per PLO and one column per ด้าน (K ความรู้ · S ทักษะ · E จริยธรรม ·
C คุณลักษณะ); each cell lists "K1-1: text" items separated by line breaks (docx) or
spaces (PDF). Codes are normalised to letter + dash-separated numbers ("K1.1" and
"K6.1.1" become "K1-1" and "K6-1-1") so Mapping 4.2 can reference them. A code may be
reused under another PLO (S1-7 under PLO2), which is why items are kept per PLO.
Deterministic: no LLM.
"""

from __future__ import annotations

import re
from collections import Counter
from typing import Any

from ocl_api.extract.base import PartResult, chapter, meta
from ocl_api.ingest.model import Block, Document, Paragraph, Table

# L = ด้านวิทยาการการจัดการเรียนรู้, the 5th ด้าน of education books (16 of 60 migration books)
RE_CAT_HEADER = re.compile(r"\(\s*([KSECL])\s*\)")
# "Sub PLO 4.2" / "Sub-PLO2.1" is PLO4.2 / PLO2.1 (25500091109354 · MIG-3e-3)
RE_PLO_CELL = re.compile(
    r"^\s*(?:Sub\s?-?\s?)?(PLO\s?\d+(?:\.\d+)?)\s*[:：.)]?\s*(.*)$", re.I | re.S
)
RE_CODE = re.compile(r"(?<![A-Za-z])([KSECL])\s?(\d+(?:\s?[-.]\s?\d+)+)\s*[:：]?\s*")
# a code inside (...) cites another standard, not an item: 'S3-1 ทักษะ (S15.1, 15.2)' in
# 25500091109354 numbers up to K38 in a 7-PLO book (MIG-3e-3). An unclosed bracket counts only
# when a code opens it ('(S15.1,' wrapping to the next line): education books leave
# '(ต่อตนเอง … และต่อสังคม' open right before the item 'E3-1 เคารพความแตกต่าง'
RE_PAREN = re.compile(r"\([^()]*\)|\(\s*(?=[KSECL]\s?\d)[^()]*$")
# '18' · '- 18 -' · 'หน้า 20' · 'หน้า | 19' · ''
RE_PAGE_NO = re.compile(r"[\s\-–—|]*(?:หน้า|page)?[\s\-–—|]*(?:\d{1,3})?[\s\-–—|]*", re.I)
RE_SUBTYPE = re.compile(r"^\s*(?:ทักษะ|คุณลักษณะ)?\s*(ทั่วไป|ลักษณะเฉพาะ|เฉพาะ)\s*$")
RE_PLAN = re.compile(r"(แผน\s*\d+(?:\.\d+)?(?:\s*แบบ\S+)?)")


def clean_plan(raw: str | None) -> str | None:
    """One spelling per plan: 'แผน1แบบวิชาการ)' / '(แผน 1 แบบวิชาการ)' -> 'แผน 1 แบบวิชาการ'.

    RE_PLAN's `แบบ\\S+` also swallows a closing bracket or comma that follows the plan name,
    and models squash the spaces, so the same plan came out in several spellings. PLO and KSEC
    both use this, so `ksec_vs_plo` can match plans by plain string equality.
    """
    if not raw:
        return raw
    plan = re.sub(r"แผน\s*", "แผน ", raw)
    plan = re.sub(r"(\d)\s*แบบ", r"\1 แบบ", plan)
    return plan.strip(" \t()[]{}<>,.:;\"'") or None


CATEGORY_TH = {
    "K": "ความรู้",
    "S": "ทักษะ",
    "E": "จริยธรรม",
    "C": "คุณลักษณะ",
    "L": "วิทยาการการจัดการเรียนรู้",
}


def normalize_code(letter: str, numbers: str) -> str:
    return letter.upper() + "-".join(re.split(r"\s?[-.]\s?", numbers.strip()))


HEADER_ROWS = 10  # PDF tables put up to 7 empty/title rows above the ด้าน row (MIG-3e-1)


def _category_columns(t: Table) -> tuple[int, dict[int, str]] | None:
    """(header_row_index, {col: 'K'|'S'|'E'|'C'}) from the row naming the 4 ด้าน."""
    for i, row in enumerate(t.rows[:HEADER_ROWS]):
        cols = {}
        for j, c in enumerate(row):
            m = RE_CAT_HEADER.search(c or "")
            if m:
                cols[j] = m.group(1)
        if len(cols) >= 3:
            return i, cols
    return None


def parse_cell(cell: str, category: str, page: int | None) -> list[dict[str, Any]]:
    """Split one ด้าน cell into coded items; short lines without a code set the subtype."""
    items: list[dict[str, Any]] = []
    subtype: str | None = None
    for line in cell.split("\n"):
        line = line.strip()
        if not line:
            continue
        m = RE_SUBTYPE.match(line)
        if m:
            subtype = "ลักษณะเฉพาะ" if "เฉพาะ" in m.group(1) else "ทั่วไป"
            continue
        refs = [g.span() for g in RE_PAREN.finditer(line) if RE_CODE.search(g.group(0))]
        hits = [h for h in RE_CODE.finditer(line) if not any(a < h.start() < b for a, b in refs)]
        if not hits:
            if items:  # wrapped continuation of the previous item
                items[-1]["text"] = (items[-1]["text"] + " " + line).strip()
            continue
        for k, h in enumerate(hits):
            end = hits[k + 1].start() if k + 1 < len(hits) else len(line)
            text = line[h.end() : end].strip(" :：")
            items.append(
                {
                    "code": normalize_code(h.group(1), h.group(2)),
                    "category": h.group(1).upper(),
                    "subtype": subtype,
                    "text": text,
                    "meta": meta("high", page, line[h.start() : end]),
                }
            )
    for it in items:
        if it["category"] != category:
            it["meta"]["confidence"] = "medium"
            it["meta"]["note"] = f"รหัส {it['code']} อยู่ในคอลัมน์ด้าน {category}"
    return items


def _plan_before(blocks: list[Block], index: int) -> str | None:
    """Plan label ("แผน 1 แบบวิชาการ") from the few paragraphs above a table, if any."""
    for b in reversed(blocks[max(0, index - 6) : index]):
        if isinstance(b, Paragraph):
            m = RE_PLAN.search(b.text)
            if m and len(b.text) < 160:
                return clean_plan(m.group(1))
    return None


def _nearest(cols: dict[int, str], j: int) -> str:
    """ด้าน of the header column nearest to column j (ties go right: PDF ghost columns sit
    left of their header)."""
    return cols[min(cols, key=lambda c: (abs(c - j), -c))]


def parse_ksec_table(
    t: Table,
    plan: str | None,
    carry: dict[str, Any] | None = None,
    cols: dict[int, str] | None = None,
) -> list[dict[str, Any]]:
    """PLO rows of one ด้าน table. Every cell right of the PLO label is read, not only the
    header columns: PDF tables put the values in a ghost column next to the header
    (25540091103396 'K1-1' in column 3 under 'ด้านความรู้ (K)' in column 4 · MIG-3e-1). Each
    item takes its ด้าน from its own code; the nearest header only marks a mismatch.

    `carry` is the last PLO of the table on the page before: rows above this table's first PLO
    label continue it (25510091108027 'K2-6 … K2-9' at the top of page 22), and a table with no
    ด้าน header at all (25520091104024 pages 22–26) is read with the previous table's `cols`
    (MIG-3e-4). extract_ksec merges the continued entry by (plan, PLO)."""
    found = _category_columns(t)
    if found:
        header_i, cols = found
    elif carry is not None and cols:
        header_i = -1
    else:
        return []
    plos: list[dict[str, Any]] = []
    group: str | None = carry.get("group") if carry else None
    if carry is not None:
        plos.append(
            {
                **{k: carry[k] for k in ("code", "group", "meta")},
                "plan": plan,
                "text": "",
                "items": [],
            }
        )
    for row in t.rows[header_i + 1 :]:
        first = (row[0] or "").strip()
        if _category_columns(Table(rows=[row], page=t.page)):
            continue  # repeated header after a page break
        m = RE_PLO_CELL.match(first)
        label_j = 0  # a parent PLO sits one column right in 25500091109354 ('PLO2' over its Subs)
        if not m and not first and len(row) > 1:
            m = RE_PLO_CELL.match((row[1] or "").strip())
            label_j = 1 if m else 0
        has_items = any((c or "").strip() for c in row[1:])
        if m:
            code = re.sub(r"\s+", "", m.group(1).upper())
            plos.append(
                {
                    "code": code,
                    "plan": plan,
                    "group": group,
                    "text": re.sub(r"\s+", " ", m.group(2)).strip(),
                    "items": [],
                    "meta": meta("high", t.page, (row[label_j] or "").strip()),
                }
            )
        elif first and not has_items:
            group = first  # e.g. "เอกการจัดการภูมิสังคม", also at the top of a page
            continue
        elif not plos:
            continue
        for j in range(label_j + 1, len(row)):
            if (row[j] or "").strip():
                plos[-1]["items"].extend(parse_cell(row[j], _nearest(cols, j), t.page))
    if carry is not None and not plos[0]["items"]:
        plos.pop(0)  # nothing continued: no extra entry to merge
    return plos


def extract_ksec(doc: Document, gateway=None) -> PartResult:  # noqa: ARG001 - no LLM here
    res = PartResult(key="ksec", data={"plos": [], "codes": [], "meta": {}})
    ch3 = chapter(doc, "3")
    if ch3 is None:
        res.notes.append("chapter 3 not found")
        return res
    plos: list[dict[str, Any]] = []

    # a table continues the previous ด้าน table when only page furniture lies between them:
    # page numbers and the running header that repeats on every page (25510091108027)
    def furniture_key(text: str) -> str:  # '... (หลักสูตรปรับปรุง พ.ศ. 2566) หน้าที่ 20'
        return re.sub(r"\d+", "#", text.strip())

    seen = Counter(furniture_key(b.text) for b in ch3.blocks if isinstance(b, Paragraph))
    prev: tuple[dict[str, Any] | None, str | None, dict[int, str]] | None = None
    for i, b in enumerate(ch3.blocks):
        if not isinstance(b, Table):
            furniture = isinstance(b, Paragraph) and (
                RE_PAGE_NO.fullmatch(b.text) or seen[furniture_key(b.text)] >= 2
            )
            if not furniture:
                prev = None
            continue
        found = _category_columns(b)
        has_codes = any(RE_CODE.search(c or "") for r in b.rows for c in r[1:])
        if found:
            plan = _plan_before(ch3.blocks, i) or (prev[1] if prev else None)
            if prev is not None and plan != prev[1]:
                prev = None  # a new แผน never continues the last PLO of the one before
            got = parse_ksec_table(b, plan, prev[0] if prev else None)
            cols = found[1]
        elif prev is not None and has_codes:
            plan, cols = prev[1], prev[2]
            got = parse_ksec_table(b, plan, prev[0], cols)
        else:
            prev = None
            continue
        plos.extend(got)
        prev = (got[-1] if got else (prev[0] if prev else None), plan, cols)
    if not plos:
        res.notes.append("no PLO × (K/S/E/C) table found in chapter 3")
        return res
    # the same PLO continued in a second table (page break) merges into one entry
    merged: dict[tuple[str | None, str], dict[str, Any]] = {}
    for p in plos:
        key = (p["plan"], p["code"])
        if key in merged:
            merged[key]["items"].extend(p["items"])
            if len(p["text"]) > len(merged[key]["text"]):
                merged[key]["text"] = p["text"]
        else:
            merged[key] = p
    out = list(merged.values())
    codes: set[str] = set()
    for p in out:
        seen: set[str] = set()
        unique = []
        for it in p["items"]:
            if it["code"] in seen:
                continue
            seen.add(it["code"])
            unique.append(it)
        p["items"] = unique
        p["item_count"] = len(unique)
        codes.update(it["code"] for it in unique)
    res.data["plos"] = out
    res.data["codes"] = sorted(codes, key=_code_key)
    res.data["count"] = sum(p["item_count"] for p in out)
    res.data["plans"] = sorted({p["plan"] for p in out if p["plan"]})
    if not any(p["items"] for p in out):
        res.notes.append("PLO rows found but no coded items (K1-1: ...) inside the cells")
    return res


def _code_key(code: str) -> tuple:
    m = re.match(r"([KSECL])-?(.*)", code)
    order = {"K": 0, "S": 1, "E": 2, "C": 3, "L": 4}
    nums = tuple(int(x) for x in re.findall(r"\d+", m.group(2))) if m else ()
    return (order.get(m.group(1), 9) if m else 9, nums)


def category_th(letter: str) -> str:
    return CATEGORY_TH.get(letter, letter)
