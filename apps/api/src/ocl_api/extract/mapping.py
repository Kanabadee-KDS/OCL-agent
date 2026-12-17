"""Part 9: Curriculum Mapping 4.1 (course × PLO) from the chapter 4 table.

The table carries a two-row header (merged "ผลลัพธ์การเรียนรู้ของหลักสูตร" over PLO1..n) and
Wingdings bullets that ingestion already turned into "●". Deterministic: no LLM.
Part 4.2 (course × K/S/E/C per PLO, cells hold item numbers such as "1,2", "1-6" or
"6.1.2") is read from the tables whose PLO header has a second row of K1 S1 E1 C1 ...
and no ● marks; each cell value becomes a KSEC code (letter from the column, numbers
from the cell, a bare number gets the column's PLO number) so it can be checked against
part 5.
"""

from __future__ import annotations

import re
from typing import Any

from ocl_api.extract.base import PartResult, chapter, meta, subsection, tables
from ocl_api.ingest.model import Document, Table

RE_PLO_COL = re.compile(r"^\s*PLO\s?(\d+)\*?\s*$", re.I)  # "PLO4*" carries a footnote
RE_SUB_PLO_COL = re.compile(r"^\s*(?:sub\s*)?PLO\s?(\d+)\.(\d+)\*?\s*$", re.I)
RE_COURSE = re.compile(r"^\s*([ก-ฮ]{2,4}\s?\d{3}(?:-\d)?)\s*(.*)$")
# "⚫" (U+26AB) is what Word's own bullet becomes in several books; "!" is the text layer of a
# symbol-font bullet that some exporters write without a symbol font name (MIG-3f-1: every
# "!" cell in a PLO mapping table of the 60 books is a drawn ● on the page)
MARKS = {"●", "⚫", "⬤", "!", "✓", "✔", "√", "x", "X", "■", "☑", "◉", "•"}
# Wingdings codes ingestion has no entry for but that are drawn as a bullet in mapping tables
SYMBOL_MARKS = re.compile(r"(?:⟨sym wingdings:B7⟩\s*)+")


def _plo_columns(t: Table) -> tuple[int, dict[int, str]] | None:
    """Return (header_row_index, {col: 'PLOn'}) for the first row that names PLO columns."""
    for i, row in enumerate(t.rows[:4]):
        cols = {
            j: f"PLO{RE_PLO_COL.match(c).group(1)}"
            for j, c in enumerate(row)
            if RE_PLO_COL.match(c or "")
        }
        if len(cols) >= 2:
            return i, cols
    return None


def _is_mark(cell: str) -> bool:
    c = (cell or "").strip()
    return bool(c) and (
        c in MARKS or all(ch in MARKS for ch in c) or bool(SYMBOL_MARKS.fullmatch(c))
    )


def _course_rows(t: Table, header_i: int) -> list[list[str]]:
    return [r for r in t.rows[header_i + 1 :] if RE_COURSE.match((r[0] or "").strip())]


def mark_columns(t: Table, header_i: int, cols: dict[int, str]) -> dict[int, str]:
    """{col: 'PLOn' or 'PLOn.m'} for every column that holds a mark (MIG-3f-1).

    The PLO header row alone is not enough: (1) a row of Sub-PLO headers ("Sub PLO2.1") under
    a merged PLO cell names the real columns; (2) PDF column detection can put the marks one
    column left of their header (header text centred in a span of 3, marks in the span's
    first column); (3) a merged PLO cell spans empty header cells to its right."""
    out = dict(cols)
    if header_i + 1 < len(t.rows):
        for j, c in enumerate(t.rows[header_i + 1]):
            m = RE_SUB_PLO_COL.match(c or "")
            if m and j > 0:
                out[j] = f"PLO{m.group(1)}.{m.group(2)}"
    marked = sorted(
        {j for r in _course_rows(t, header_i) for j, c in enumerate(r) if j > 0 and _is_mark(c)}
    )
    off = [j for j in marked if j not in out]
    shift = bool(off) and sum((j + 1) in cols for j in off) * 2 > len(off)
    header = t.rows[header_i]
    for j in off:
        if shift and (j + 1) in out:
            out[j] = out[j + 1]
        elif not (header[j] if j < len(header) else "").strip():
            # an empty header cell is part of the merged PLO cell on its left; a cell with
            # text we cannot read is left out rather than guessed
            left = [k for k in out if k < j]
            if left:
                out[j] = out[max(left)]
    return out


def parse_mapping_table(t: Table) -> list[dict[str, Any]]:
    found = _plo_columns(t)
    if not found:
        return []
    header_i, header_cols = found
    cols = mark_columns(t, header_i, header_cols)
    rows: list[dict[str, Any]] = []
    group: str | None = None
    for row in t.rows[header_i + 1 :]:
        first = (row[0] or "").strip()
        if not first:
            continue
        m = RE_COURSE.match(first)
        if not m:
            group = first
            continue
        plos = sorted(
            {name for j, name in cols.items() if j < len(row) and _is_mark(row[j])}, key=_plo_key
        )
        rows.append(
            {
                "course_code": re.sub(r"\s+", "", m.group(1)),
                "course_name": m.group(2).strip() or None,
                "group": group,
                "plos": plos,
                "meta": meta("high", t.page, " | ".join(c for c in row if c)[:160]),
            }
        )
    return rows


def _header_end(t: Table, header_i: int) -> int:
    """First row after the PLO header row that is not a header row (sub-PLO / K-S-E-C rows
    have an empty first cell)."""
    i = header_i + 1
    while i < len(t.rows) and not (t.rows[i][0] or "").strip():
        if any(RE_COURSE.match((c or "").strip()) for c in t.rows[i]):
            break
        i += 1
    return i


def _last_page(t: Table) -> int | None:
    return None if t.page is None else t.page + max(t.merged_from, 1) - 1


def with_carried_headers(candidates: list[Table]) -> list[Table]:
    """A mapping table that runs onto the next page often has no header there; the page was
    skipped and its courses lost (25480091109069 p.60 · 25690094023601 p.53 · MIG-3f-3).
    A table without a PLO header row that directly follows a PLO-headed table (same or next
    page, same column count, has course rows) gets that table's header rows put back."""
    out: list[Table] = []
    # header rows, n_cols, last page covered (ingest merges a table running over pages)
    head: tuple[list[list[str]], int, int | None] | None = None
    for t in candidates:
        found = _plo_columns(t)
        if found:
            hrows = t.rows[: _header_end(t, found[0])]
            head = (hrows, t.n_cols, _last_page(t))
            out.append(t)
            continue
        has_courses = any(RE_COURSE.match((r[0] or "").strip()) for r in t.rows)
        if (
            head is not None
            and has_courses
            and t.n_cols == head[1]
            and t.page is not None
            and head[2] is not None
            and 0 <= t.page - head[2] <= 1
        ):
            body = list(t.rows)
            while (
                body
                and not RE_COURSE.match((body[0][0] or "").strip())
                and ((body[0][0] or "").strip() == (head[0][0][0] or "").strip())
            ):
                body.pop(0)  # a repeated title row without the PLO row
            out.append(
                Table(rows=[*head[0], *body], page=t.page, merged_from=t.merged_from, ocr=t.ocr)
            )
            head = (head[0], head[1], _last_page(t))
            continue
        out.append(t)
        head = None
    return out


def extract_mapping(doc: Document, gateway=None) -> PartResult:  # noqa: ARG001 - no LLM here
    res = PartResult(key="mapping", data={"plo_codes": [], "rows": [], "meta": {}})
    ch4 = chapter(doc, "4")
    if ch4 is None:
        res.notes.append("chapter 4 not found")
        return res
    candidates = list(tables(subsection(ch4.blocks, "4"))) or list(tables(ch4.blocks))
    candidates = with_carried_headers(candidates)
    # Books split the mapping into one table per group (PhD) or keep one big table
    # (bachelor). Take every PLO-headed table that actually carries marks; tables with
    # PLO columns but no marks are the KSEC-number layout of item 4.2 (R1).
    marked: list[tuple[Table, dict[int, str], list[dict[str, Any]]]] = []
    for t in candidates:
        found = _plo_columns(t)
        if not found:
            continue
        has_marks = any(_is_mark(c) for row in t.rows[found[0] + 1 :] for c in row[1:])
        if not has_marks:
            continue
        marked.append((t, found[1], parse_mapping_table(t)))
    if not marked:
        res.notes.append("no course × PLO table with marks found in chapter 4")
        res.data.update(extract_ksec_mapping(doc))
        res.data["ksec_count"] = len(res.data["ksec_rows"])
        _plo_rows_from_ksec(res)
        return res
    # the biggest marked table defines the PLO set (4.1); other tables join when they share
    # that exact set (split-per-group layouts) or carry PLO columns no accepted table has (a
    # wide table split by columns: PLO1–2 on one page, PLO3–7 on the next · MIG-3f-1). A
    # partly overlapping set (the 4-ด้าน table) stays out.
    primary = max(marked, key=lambda m: len(m[2]))
    groups = [set(primary[1].values())]
    best: list[dict[str, Any]] = []
    for t, cols, rows in [primary, *(m for m in marked if m is not primary)]:
        s = set(cols.values())
        if s in groups:
            best.extend(rows)
        elif s.isdisjoint(set().union(*groups)):
            groups.append(s)
            best.extend(rows)
        else:
            res.notes.append(f"skipped table p.{t.page} with PLO columns {sorted(s)}")
    best_cols = {i: c for i, c in enumerate(sorted(set().union(*groups), key=_plo_key))}
    # merge duplicates (same course listed twice keeps the union of marks)
    merged: dict[str, dict[str, Any]] = {}
    for r in best:
        if r["course_code"] in merged:
            merged[r["course_code"]]["plos"] = sorted(
                set(merged[r["course_code"]]["plos"]) | set(r["plos"]), key=_plo_key
            )
        else:
            merged[r["course_code"]] = r
    codes = set(best_cols.values()) | {p for r in merged.values() for p in r["plos"]}
    res.data["plo_codes"] = sorted(codes, key=_plo_key)
    res.data["rows"] = list(merged.values())
    res.data["count"] = len(merged)
    res.data["unmapped_courses"] = [r["course_code"] for r in merged.values() if not r["plos"]]
    res.data.update(extract_ksec_mapping(doc))
    res.data["ksec_count"] = len(res.data["ksec_rows"])
    return res


def _plo_rows_from_ksec(res: PartResult) -> None:
    """Books whose only Curriculum Mapping is the 4.2 table (PLO × K/S/E/C cells holding item
    numbers, no ● column per PLO): a course with any item under a PLO's columns is mapped to
    that PLO. Flagged inferred so the reviewer sees it was not a mark in the book (MIG-3f-1)."""
    ks = res.data.get("ksec_rows") or []
    rows = [
        {
            "course_code": r["course_code"],
            "course_name": r.get("course_name"),
            "group": r.get("group"),
            "plos": list(r.get("plos") or []),
            "meta": {
                **r["meta"],
                "confidence": "medium",
                "inferred": True,
                "note": "อนุมานจากตาราง 4.2: มีเลขข้อ K/S/E/C ในคอลัมน์ของ PLO นั้น",
            },
        }
        for r in ks
        if r.get("plos")
    ]
    if not rows:
        return
    res.data["rows"] = rows
    res.data["plo_codes"] = sorted({p for r in rows for p in r["plos"]}, key=_plo_key)
    res.data["count"] = len(rows)
    res.data["unmapped_courses"] = []
    res.notes.append(f"course × PLO inferred from the 4.2 table for {len(rows)} courses")


RE_KSEC_HEADER = re.compile(r"^\s*([KSEC])\s?(\d+)\*?\s*$")
RE_CELL_TOKEN = re.compile(r"\d+(?:\s?[-.]\s?\d+)*")


def _ksec_columns(t: Table, header_i: int) -> dict[int, tuple[str, str, bool]] | None:
    """{col: (letter, plo_number, inherited)} from the K1 S1 E1 C1 ... row under the PLO
    header; an empty header cell (merged span, PDF phantom column) inherits the header on
    its left and is flagged `inherited`."""
    for row in t.rows[header_i + 1 : header_i + 3]:
        cols: dict[int, tuple[str, str, bool]] = {}
        last: tuple[str, str] | None = None
        hits = 0
        for j, c in enumerate(row):
            m = RE_KSEC_HEADER.match(c or "")
            if m:
                last = (m.group(1).upper(), m.group(2))
                hits += 1
                cols[j] = (*last, False)
            elif last and j > 0:
                cols[j] = (*last, True)
        if hits >= 4:
            return cols
    return None


def cell_codes(value: str, letter: str, plo_number: str) -> list[str]:
    """'1,2' under K1 -> K1-1, K1-2 · '1-7' under S2 -> S1-7 · '6.1.2' under K6 -> K6-1-2."""
    out: list[str] = []
    for tok in RE_CELL_TOKEN.findall(value or ""):
        nums = [n for n in re.split(r"\s?[-.]\s?", tok) if n]
        if not nums:
            continue
        if len(nums) == 1:
            nums = [plo_number, nums[0]]
        code = letter + "-".join(nums)
        if code not in out:
            out.append(code)
    return out


def _phantom_left_columns(
    t: Table, header_i: int, cols: dict[int, tuple[str, str, bool]]
) -> dict[int, tuple[str, str, bool]]:
    """Give a header-less column to the header on its right when the table shows it is that
    column's phantom twin (MIG-3f-2).

    PDF column detection can split a cell into a phantom column on the left of the real one.
    Where both copies survive they hold the same text, and the existing de-duplication keeps
    the real one; where only the phantom has the text, inheriting from the left put it under
    the previous header (25550091102194: '3,6' under K2 landed in C1). A column is moved
    right only when, in this table, its non-empty cells equal the right neighbour more often
    than they differ from it."""
    out = dict(cols)
    body = t.rows[header_i + 1 :]
    for j, (_letter, _n, inherited) in cols.items():
        right = cols.get(j + 1)
        if not inherited or right is None or right[2]:
            continue
        same = differ = 0
        for row in body:
            a = (row[j] if j < len(row) else "").strip()
            b = (row[j + 1] if j + 1 < len(row) else "").strip()
            if a and b:
                same += a == b
                differ += a != b
        if same and same >= differ:
            out[j] = (right[0], right[1], True)
    return out


RE_NUM_GROUP = re.compile(r"^\d+(?:[,-]\d+)*$")


def _split_merged_cells(
    row: list[str],
    cols: dict[int, tuple[str, str, bool]],
    inherited_cols: dict[int, tuple[str, str, bool]] | None = None,
) -> list[str]:
    """Hand the second of two value groups in one cell to the next K/S/E/C header of the same
    PLO when that header's cell is empty in this row (MIG-3f-2).

    PDF column detection can merge two neighbouring cells: 25380091104316 ทพท611 has
    '1,2,3,4 1,2,3,6' under K2 with S2 empty, and the page shows '1,2,3,6' under S2. Only two
    complete groups with a comma in at least one are split; a wrapped list ('1,2,3,4,5, 6')
    or a range pair ('2-3 2-4') stays in its cell."""
    out = list(row)
    real = {cols[k][:2]: k for k in sorted(cols, reverse=True) if not cols[k][2]}
    # a phantom column moved right (`_phantom_left_columns`) that holds two groups spans both
    # headers: the first group is the left header's (ทพท611 '1,2,3,4 1,2,3,6' → K2 + S2)
    for j, was in (inherited_cols or {}).items():
        now = cols.get(j)
        parts = (out[j] if j < len(out) else "").split()
        if now is None or now == was or len(parts) != 2:
            continue
        if not all(RE_NUM_GROUP.match(x) for x in parts) or not any("," in x for x in parts):
            continue
        left, right = real.get(was[:2]), real.get(now[:2])
        if left is None or right is None or left >= len(out) or right >= len(out):
            continue
        if (out[left] or "").strip() or (out[right] or "").strip():
            continue
        out[left], out[j] = parts[0], parts[1]
    for j, (letter, plo_number, _inherited) in cols.items():
        parts = (out[j] if j < len(out) else "").split()
        if len(parts) != 2 or not all(RE_NUM_GROUP.match(x) for x in parts):
            continue
        if not any("," in x for x in parts):
            continue
        nxt = next(
            (k for k in sorted(cols) if k > j and not cols[k][2] and cols[k][0] != letter),
            None,
        )
        if nxt is None or cols[nxt][1] != plo_number or nxt >= len(out):
            continue
        twins = [k for k in cols if k > nxt and cols[k][:2] == cols[nxt][:2]]
        if any((out[k] or "").strip() for k in [nxt, *twins] if k < len(out)):
            continue
        # the empty header must be the only place the value can go: the header after it (same
        # PLO) holds a value, or there is none. With two empty headers in a row the page alone
        # says which one (25540091103418 คม104 '1 1,2': the 1,2 is under C5, not S5) · skip
        after = next(
            (k for k in sorted(cols) if k > nxt and not cols[k][2] and cols[k][0] != cols[nxt][0]),
            None,
        )
        if after is not None and cols[after][1] == plo_number:
            group_after = [k for k in cols if k >= after and cols[k][:2] == cols[after][:2]]
            if not any((out[k] or "").strip() for k in group_after if k < len(out)):
                continue
        out[j], out[nxt] = parts[0], parts[1]
    return out


def parse_ksec_mapping_table(t: Table, carry: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Rows of a 4.2 table. `carry` is the last course of the previous table so a row
    whose course cell is empty (page break / wrapped cell) continues it."""
    found = _plo_columns(t)
    if not found:
        return []
    header_i, plo_cols = found
    cols = _ksec_columns(t, header_i)
    if not cols:
        return []
    inherited_cols = cols
    cols = _phantom_left_columns(t, header_i, cols)
    rows: list[dict[str, Any]] = []
    group: str | None = None
    cur = carry
    for row in t.rows[header_i + 1 :]:
        if any(RE_KSEC_HEADER.match(c or "") for c in row[1:]):
            continue  # header rows
        first = (row[0] or "").strip()
        has_values = any((row[j] or "").strip() for j in cols if j < len(row))
        m = RE_COURSE.match(first)
        if m:
            cur = {
                "course_code": re.sub(r"\s+", "", m.group(1)),
                "course_name": m.group(2).strip() or None,
                "group": group,
                "by_column": {},
                "meta": meta("high", t.page, " | ".join(c for c in row if c)[:160]),
            }
            rows.append(cur)
        elif first and not has_values:
            group = first
            continue
        elif not first and not has_values:
            continue
        if cur is None:
            continue
        row = _split_merged_cells(row, cols, inherited_cols)
        for j, (letter, plo_number, inherited) in cols.items():
            if j >= len(row) or not (row[j] or "").strip():
                continue
            # PDF column detection splits one cell into a phantom column plus the real
            # one with the same text; keep only the copy under the real header
            if (
                inherited
                and j + 1 < len(row)
                and (j + 1) in cols
                and (row[j + 1] or "").strip() == row[j].strip()
            ):
                continue
            key = f"{letter}{plo_number}"
            codes = cell_codes(row[j], letter, plo_number)
            lst = cur["by_column"].setdefault(key, [])
            lst.extend(c for c in codes if c not in lst)
    return rows


def extract_ksec_mapping(doc: Document) -> dict[str, Any]:
    """4.2 rows across every KSEC-headed table of chapter 4, in book order."""
    ch4 = chapter(doc, "4")
    if ch4 is None:
        return {"ksec_columns": [], "ksec_rows": []}
    candidates = list(tables(subsection(ch4.blocks, "4"))) or list(tables(ch4.blocks))
    candidates = with_carried_headers(candidates)
    rows: list[dict[str, Any]] = []
    columns: list[str] = []
    carry: dict[str, Any] | None = None
    for t in candidates:
        found = _plo_columns(t)
        if not found:
            continue
        cols = _ksec_columns(t, found[0])
        if not cols:
            continue
        for letter, n, _inherited in cols.values():
            key = f"{letter}{n}"
            if key not in columns:
                columns.append(key)
        parsed = parse_ksec_mapping_table(t, carry)
        rows.extend(r for r in parsed if r is not carry)
        if parsed:
            carry = parsed[-1] if parsed[-1] is not carry else carry
    merged: dict[str, dict[str, Any]] = {}
    for r in rows:
        if r["course_code"] in merged:
            for k, v in r["by_column"].items():
                lst = merged[r["course_code"]]["by_column"].setdefault(k, [])
                lst.extend(c for c in v if c not in lst)
        else:
            merged[r["course_code"]] = r
    for r in merged.values():
        r["ksec_codes"] = [c for k in columns for c in r["by_column"].get(k, [])]
        r["plos"] = sorted({"PLO" + k[1:] for k, v in r["by_column"].items() if v}, key=_plo_key)
    return {"ksec_columns": columns, "ksec_rows": list(merged.values())}


def _plo_key(code: str) -> tuple[int, ...]:
    """'PLO2' < 'PLO2.1' < 'PLO10'."""
    return tuple(int(n) for n in re.findall(r"\d+", code)) or (0,)
