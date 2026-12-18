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

# "PLO4*" carries a footnote · "PLO5.2" is a Sub-PLO column: 25600091100221 gives each of its
# 11 majors a PLO5.x column next to PLO1-4, and its marks were dropped (MIG-3f-3c-6)
RE_PLO_COL = re.compile(r"^\s*PLO\s?(\d+(?:\.\d+)?)\*?\s*$", re.I)
# 'PLO6 PLO7 PLO8' in one merged header cell over three mark columns (25580091101376 p.47-49)
RE_PLO_RUN = re.compile(r"^(?:\s*PLO\s?\d+\*?){2,}\s*$", re.I)
RE_SUB_PLO_COL = re.compile(r"^\s*(?:sub\s*)?PLO\s?(\d+)\.(\d+)\*?\s*$", re.I)
# 'ศษ12 2ภาษาอังกฤษ…' (25520091104024 p.59): a space can fall inside the number (MIG-3f-3c-7b)
RE_COURSE = re.compile(r"^\s*([ก-ฮ]{2,4}\s?\d(?:\s?\d){2}(?:-\d)?)\s*(.*)$")
# "⚫" (U+26AB) is what Word's own bullet becomes in several books; "!" is the text layer of a
# symbol-font bullet that some exporters write without a symbol font name (MIG-3f-1: every
# "!" cell in a PLO mapping table of the 60 books is a drawn ● on the page)
MARKS = {"●", "⚫", "⬤", "!", "✓", "✔", "√", "x", "X", "■", "☑", "◉", "•"}
# Wingdings codes ingestion has no entry for but that are drawn as a bullet in mapping tables
SYMBOL_MARKS = re.compile(r"(?:⟨sym wingdings:B7⟩\s*)+")


# a 4.2 K/S/E/C header cell, also of a Sub-PLO ('K2.1' in 25500091109354 p.84)
RE_KSEC_SUB_HEADER = re.compile(r"^\s*[KSECL]\s?\d+(?:\.\d+)?\*?\s*$")


def _plo_columns(t: Table, ksec: bool = False) -> tuple[int, dict[int, str]] | None:
    """Return (header_row_index, {col: 'PLOn'}) for the first row that names PLO columns.

    Two PLO cells are needed, so a stray 'PLO1' in another table is no header. A 4.2 table
    (`ksec`) may hold one PLO when a K/S/E/C header row follows within two rows: the general
    education table of 25500091109354 p.83 is 'PLO1' over 'K1 S1 E1 C1' (MIG-3f-3c-2)."""
    for i, row in enumerate(t.rows[:4]):
        cols = {
            j: f"PLO{RE_PLO_COL.match(c).group(1)}"
            for j, c in enumerate(row)
            if RE_PLO_COL.match(c or "")
        }
        if not ksec:
            cols |= _merged_plo_cells(row, cols)
            if len(cols) < 2 and any(RE_PLO_RUN.match(c or "") for c in row):
                cols |= _geo_plo_cells(t, i, cols)
        if len(cols) >= 2:
            return i, cols
        if ksec and len(cols) == 1:
            below = t.rows[i + 1 : i + 3]
            if any(sum(bool(RE_KSEC_SUB_HEADER.match(c or "")) for c in r) >= 3 for r in below):
                return i, cols
            return None
    return None


def _merged_plo_cells(row: list[str], cols: dict[int, str]) -> dict[int, str]:
    """Spread a header cell naming n PLOs over the n columns it covers: the run of blank header
    cells around it that no other PLO holds. Its marks sat under no PLO and were dropped (14 of
    40 courses of 25580091101376 · MIG-3f-3c-7c). A run of another width stays unread."""
    out: dict[int, str] = {}
    for j, c in enumerate(row):
        if not RE_PLO_RUN.match(c or ""):
            continue
        names = [f"PLO{n}" for n in re.findall(r"PLO\s?(\d+)", c, re.I)]
        blank = {k for k, x in enumerate(row) if not (x or "").strip() and k not in cols}
        lo, hi = j, j
        while lo > 1 and lo - 1 in blank:
            lo -= 1
        while hi + 1 in blank:
            hi += 1
        span = list(range(lo, hi + 1))
        if len(span) == len(names):
            out |= dict(zip(span, names, strict=True))
    return out


def _geo_plo_cells(t: Table, header_i: int, cols: dict[int, str]) -> dict[int, str]:
    """Name the mark columns by where their marks sit under the PLO words of a merged header
    cell, when the blank run around it is not as wide as its names: 25540091103407 p.60 has
    'PLO1 … PLO6' in one cell over 9 blank cells and its marks in 4 of them (MIG-3f-3c-7f).
    Each mark column must take one x position and each position fall on a PLO word; PLOs
    with no mark on the page take the columns left right of the marks when they fit."""
    words = [w for w in (t.geo or {}).get("words") or [] if w[0] == t.page]
    heads = [w for w in words if RE_PLO_COL.match(w[4])]
    mark_x = sorted({round(w[1]) for w in words if _is_mark(w[4])})
    body = t.rows[header_i + 1 :]
    mark_cols = sorted(
        {j for r in body for j, c in enumerate(r) if j > 0 and _is_mark(c)} - set(cols)
    )
    clusters: list[list[int]] = []
    for x in mark_x:
        if clusters and x - clusters[-1][-1] <= 4:
            clusters[-1].append(x)
        else:
            clusters.append([x])
    if not heads or not mark_cols or len(clusters) != len(mark_cols):
        return {}
    out: dict[int, str] = {}
    for j, cl in zip(mark_cols, clusters, strict=True):
        cx = sum(cl) / len(cl)
        hit = [w for w in heads if w[1] - 3 <= cx <= w[2] + 3]
        if len(hit) != 1:
            return {}
        out[j] = f"PLO{RE_PLO_COL.match(hit[0][4]).group(1)}"
    if len(set(out.values())) != len(out):
        return {}
    # PLOs right of the last mark column with no mark on this page (PLO5, PLO6) take the as
    # many columns left after it, so the page joins the 4.1 map under its whole PLO set
    last = max(out)
    rest = [
        f"PLO{RE_PLO_COL.match(w[4]).group(1)}"
        for w in sorted(heads, key=lambda w: w[1])
        if w[1]
        > max(w2[2] for w2 in heads if f"PLO{RE_PLO_COL.match(w2[4]).group(1)}" == out[last])
    ]
    free = [k for k in range(last + 1, len(t.rows[header_i])) if k not in cols]
    if rest and len(free) == len(rest):
        out |= dict(zip(free, rest, strict=True))
    return out


def _is_mark(cell: str) -> bool:
    c = (cell or "").strip()
    return bool(c) and (
        c in MARKS or all(ch in MARKS for ch in c) or bool(SYMBOL_MARKS.fullmatch(c))
    )


def _course_cell(row: list[str]) -> tuple[int, re.Match[str] | None]:
    """(column, match) of a 4.2 row's course code. Usually column 0; column 1 when column 0
    is empty and no later cell holds a course: the PDF reader splits an indented course cell
    so some rows of one table start one column right (25530091102372 p.94 'มศว193' while
    'มศว191' is in column 0 · 25530091102078 p.44–49 · MIG-3f-3c-1)."""
    m = RE_COURSE.match((row[0] or "").strip()) if row else None
    if m or not row or (row[0] or "").strip() or len(row) < 2:
        return 0, m
    m = RE_COURSE.match((row[1] or "").strip())
    if m and not any(RE_COURSE.match((c or "").strip()) for c in row[2:]):
        return 1, m
    return 0, None


# 'รายวิชาที่ 3 บธบ161 ธุรกิจ…' (25580091101376 p.48): the code after a running number
RE_COURSE_NO = re.compile(r"^\s*รายวิชาที่\s*\d+\s+(?=[ก-ฮ]{2,4}\s?\d{3})")


def row_label(row: list[str], limit: int) -> str:
    """The course / group cell of a 4.1 row: the first cell with text left of the PLO columns.
    Column detection puts it in column 2 or 3 on some pages (25540091101664 p.53 ·
    25510091108016 p.50, by indent · 25530091102091 p.52), where column 1 is empty; those
    pages' courses were never read (MIG-3f-3c-7a)."""
    first = next((c.strip() for c in row[: max(limit, 1)] if (c or "").strip()), "")
    return RE_COURSE_NO.sub("", first)


def _course_rows(t: Table, header_i: int, limit: int = 1) -> list[list[str]]:
    return [r for r in t.rows[header_i + 1 :] if RE_COURSE.match(row_label(r, limit))]


def mark_columns(t: Table, header_i: int, cols: dict[int, str]) -> dict[int, str]:
    """{col: 'PLOn' or 'PLOn.m'} for every column that holds a mark (MIG-3f-1).

    The PLO header row alone is not enough: (1) a row of Sub-PLO headers ("Sub PLO2.1") under
    a merged PLO cell names the real columns; (2) PDF column detection can put the marks one
    column left of their header (header text centred in a span of 3, marks in the span's
    first column); (3) a merged PLO cell spans empty header cells to its right."""
    out = dict(cols)
    limit = min(cols, default=1)
    if header_i + 1 < len(t.rows):
        for j, c in enumerate(t.rows[header_i + 1]):
            m = RE_SUB_PLO_COL.match(c or "")
            if m and j > 0:
                out[j] = f"PLO{m.group(1)}.{m.group(2)}"
    marked = sorted(
        {
            j
            for r in _course_rows(t, header_i, limit)
            for j, c in enumerate(r)
            if j > 0 and _is_mark(c)  # marks may sit one column left of their header
        }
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


RE_COURSE_HEAD = re.compile(r"^\s*(?:รหัสวิชา|ชุดวิชา\s*/\s*รายวิชา)\s*$")


def _two_course_lists(t: Table, header_i: int) -> bool:
    """A header row with 'รหัสวิชา' (or 'ชุดวิชา/รายวิชา') twice: two lists side by side."""
    return any(
        sum(bool(RE_COURSE_HEAD.match(c or "")) for c in row) >= 2 for row in t.rows[: header_i + 1]
    )


def parse_mapping_table(t: Table) -> list[dict[str, Any]]:
    found = _plo_columns(t)
    if not found:
        return []
    header_i, header_cols = found
    if len(header_cols) - len(set(header_cols.values())) >= 2 or _two_course_lists(t, header_i):
        # two course lists side by side under a repeated PLO header set: the year plan (ภาค 1 |
        # ภาค 2 · 25540091105139 pp.62-66 · 25510091108027 pp.82-85), not the 4.1 map; read as
        # one it marks the left course with the right one's PLOs. One repeated name is a
        # phantom column of a merged header (25620091100299 'PLO5' twice). A year plan whose
        # PLO names share merged cells repeats its course headers instead (25490091108069
        # pp.63-67 'รหัสวิชา' twice · MIG-3f-3c-7c).
        return []
    cols = mark_columns(t, header_i, header_cols)
    limit = min(header_cols, default=1)
    rows: list[dict[str, Any]] = []
    group: str | None = None
    for row in t.rows[header_i + 1 :]:
        first = row_label(row, limit)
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
    have an empty first cell, or hold K/S/E/C headers next to the wrapped end of the title:
    'หลักสูตร | K1 | S1 …' in 25530091102089 p.107 · MIG-3f-3c-4)."""
    i = header_i + 1
    while i < len(t.rows):
        row = t.rows[i]
        ksec_row = sum(bool(RE_KSEC_SUB_HEADER.match(c or "")) for c in row[1:]) >= 3
        if (row[0] or "").strip() and not ksec_row:
            break
        if any(RE_COURSE.match((c or "").strip()) for c in row):
            break
        i += 1
    return i


def _last_page(t: Table) -> int | None:
    return None if t.page is None else t.page + max(t.merged_from, 1) - 1


def _head_geo(t: Table, n_head: int) -> dict[str, Any] | None:
    """The header rows' bands and the words inside them, to be carried to a continuation."""
    if not t.geo or len(t.geo.get("rows", [])) != len(t.rows):
        return None
    bands = t.geo["rows"][:n_head]
    words = [
        w
        for w in t.geo["words"]
        if any(w[0] == b[0] and b[1] - 1 <= w[3] <= b[2] + 1 for b in bands)
    ]
    return {"rows": bands, "words": words}


def with_carried_headers(candidates: list[Table], ksec: bool = False) -> list[Table]:
    """A mapping table that runs onto the next page often has no header there; the page was
    skipped and its courses lost (25480091109069 p.60 · 25690094023601 p.53 · MIG-3f-3).
    A table without a PLO header row that directly follows a PLO-headed table (same or next
    page, same column count, has course rows) gets that table's header rows put back.

    For 4.2 (`ksec`) the column count may differ when both tables sit on the same page and
    carry word positions: values are placed by x, not by column, and the reader splits one
    ruled table in two at a full-width group row (25530091102089 p.107: 25 columns above
    '2.3 วิชาบังคับ', 13 below · MIG-3f-3c-4)."""
    out: list[Table] = []
    # header rows, n_cols, last page covered (ingest merges a table running over pages)
    head: tuple[list[list[str]], int, int | None] | None = None
    head_geo: dict[str, Any] | None = None
    for t in candidates:
        found = _plo_columns(t)
        if found:
            n_head = _header_end(t, found[0])
            hrows = t.rows[:n_head]
            head = (hrows, t.n_cols, _last_page(t))
            head_geo = _head_geo(t, n_head)
            out.append(t)
            continue
        has_courses = any(RE_COURSE.match((r[0] or "").strip()) for r in t.rows)
        same_cols = head is not None and t.n_cols == head[1]
        by_x = (
            ksec
            and head is not None
            and head_geo is not None
            and bool(t.geo)
            and len(t.geo["rows"]) == len(t.rows)
            and t.page == head[2]
        )
        if (
            head is not None
            and has_courses
            and (same_cols or by_x)
            and t.page is not None
            and head[2] is not None
            and 0 <= t.page - head[2] <= 1
        ):
            body = list(t.rows)
            dropped = 0
            while (
                body
                and not RE_COURSE.match((body[0][0] or "").strip())
                and ((body[0][0] or "").strip() == (head[0][0][0] or "").strip())
            ):
                body.pop(0)  # a repeated title row without the PLO row
                dropped += 1
            geo = None
            if head_geo is not None and t.geo and len(t.geo["rows"]) == len(t.rows):
                # header bands and words from the header page, body from this one (3b-3)
                geo = {
                    "rows": [*head_geo["rows"], *t.geo["rows"][dropped:]],
                    "words": [*head_geo["words"], *t.geo["words"]],
                }
            out.append(
                Table(
                    rows=[*head[0], *body],
                    page=t.page,
                    merged_from=t.merged_from,
                    ocr=t.ocr,
                    geo=geo,
                )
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
        res.notes += res.data.pop("dash_notes", [])
        res.data["ksec_count"] = len(res.data["ksec_rows"])
        _plo_rows_from_ksec(res)
        return res
    # the biggest marked table defines the PLO set (4.1); other tables join when they share
    # that exact set (split-per-group layouts) or carry PLO columns no accepted table has (a
    # wide table split by columns: PLO1–2 on one page, PLO3–7 on the next · MIG-3f-1). A
    # partly overlapping set (the 4-ด้าน table) stays out.
    # Sets are compared by top-level PLO: each major of 25600091100221 has PLO1-4 plus its own
    # Sub-PLO PLO5.1 … PLO5.11, one set per major that is the same split layout (MIG-3f-3c-6).
    primary = max(marked, key=lambda m: len(m[2]))
    groups = [{_plo_parent(c) for c in primary[1].values()}]
    sub_cols: set[str] = set()
    best: list[dict[str, Any]] = []
    for t, cols, rows in [primary, *(m for m in marked if m is not primary)]:
        s = {_plo_parent(c) for c in cols.values()}
        if s in groups or s.isdisjoint(set().union(*groups)):
            sub_cols |= {c for c in cols.values() if c != _plo_parent(c)}
        if s in groups:
            best.extend(rows)
        elif s.isdisjoint(set().union(*groups)):
            groups.append(s)
            best.extend(rows)
        else:
            res.notes.append(f"skipped table p.{t.page} with PLO columns {sorted(s)}")
    top = {c for c in set().union(*groups) if not any(_plo_parent(x) == c for x in sub_cols)}
    best_cols = {i: c for i, c in enumerate(sorted(top | sub_cols, key=_plo_key))}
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
    res.notes += res.data.pop("dash_notes", [])
    res.data["ksec_count"] = len(res.data["ksec_rows"])
    _ksec_only_rows(res)
    return res


def _inferred_row(r: dict[str, Any]) -> dict[str, Any]:
    """A Mapping PLO row read off a 4.2 row: the PLOs under whose columns it has an item."""
    return {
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


def _code_twins(a: str, b: str) -> bool:
    """Same number under another prefix, or the same prefix with one digit off: one code
    misprinted in 4.1 or 4.2 (MIG-3f-3c-7b)."""
    ma, mb = re.match(r"(\D+)(\d+)", a), re.match(r"(\D+)(\d+)", b)
    if not ma or not mb or len(ma[2]) != len(mb[2]):
        return False
    if ma[2] == mb[2]:
        return True
    return ma[1] == mb[1] and sum(x != y for x, y in zip(ma[2], mb[2], strict=True)) == 1


def _ksec_only_rows(res: PartResult) -> None:
    """Courses the book lists in 4.2 but not in its 4.1 map get a Mapping PLO row inferred from
    4.2, flagged like the books without 4.1 (MIG-3f-3c-7b · decided 18 ธ.ค. 2569). 4.2 gives
    every PLO the 4.1 marks in 96% of the courses that have both, plus extra ones in 33%, so
    the reviewer sees the flag. A 4.2 row with no PLO adds nothing.

    A 4.2 code whose twin sits only in 4.1 (สคศ111 | สคศ101 · กศบ261 | ศษ261) is a typo in one
    of the two tables, mostly 4.2 (6 of 8 books): inferring it would add a course the book
    does not have, so it is left to the reviewer with a note."""
    have = {r["course_code"] for r in res.data["rows"]}
    ks = res.data.get("ksec_rows") or []
    only_41 = have - {r["course_code"] for r in ks}
    extra, typo = [], []
    for r in ks:
        if r["course_code"] in have or not r.get("plos"):
            continue
        twin = next((c for c in sorted(only_41) if _code_twins(c, r["course_code"])), None)
        if twin:
            typo.append(f"{r['course_code']} (4.2) | {twin} (4.1)")
        else:
            extra.append(_inferred_row(r))
    if typo:
        res.notes.append(
            "course codes that differ between 4.1 and 4.2, not inferred: " + ", ".join(typo)
        )
    if not extra:
        return
    res.data["rows"] += extra
    res.data["count"] = len(res.data["rows"])
    res.notes.append(
        f"course × PLO inferred from the 4.2 table for {len(extra)} courses not in 4.1: "
        + ", ".join(r["course_code"] for r in extra)
    )


def _plo_rows_from_ksec(res: PartResult) -> None:
    """Books whose only Curriculum Mapping is the 4.2 table (PLO × K/S/E/C cells holding item
    numbers, no ● column per PLO): a course with any item under a PLO's columns is mapped to
    that PLO. Flagged inferred so the reviewer sees it was not a mark in the book (MIG-3f-1)."""
    ks = res.data.get("ksec_rows") or []
    rows = [_inferred_row(r) for r in ks if r.get("plos")]
    if not rows:
        return
    res.data["rows"] = rows
    res.data["plo_codes"] = sorted({p for r in rows for p in r["plos"]}, key=_plo_key)
    res.data["count"] = len(rows)
    res.data["unmapped_courses"] = []
    res.notes.append(f"course × PLO inferred from the 4.2 table for {len(rows)} courses")


# L too (MIG-3e-2): without it an L1 header cell inherited C1 and its values became C codes
RE_KSEC_HEADER = re.compile(r"^\s*([KSECL])\s?(\d+)\*?\s*$")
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
            # under a Sub-PLO column 'K2.1' item 1 is K2-1-1, as the KSEC list normalises it
            nums = [*plo_number.split("."), nums[0]]
        code = letter + "-".join(nums)
        if code not in out:
            out.append(code)
    return out


def _note_dashes(row: dict[str, Any], key: str, value: str) -> None:
    """Remember every 'a-b' of a cell (cell_codes read it as the code a-b) so that
    resolve_dash_codes can turn it into the range a..b if the book writes ranges."""
    for tok in RE_CELL_TOKEN.findall(value or ""):
        if "." in tok or "-" not in tok:
            continue
        nums = [n for n in re.split(r"\s?-\s?", tok) if n]
        entry = [key, int(nums[0]), int(nums[-1])]
        if len(nums) == 2 and entry not in row.setdefault("dash", []):
            row["dash"].append(entry)


def resolve_dash_codes(data: dict[str, Any]) -> list[str]:
    """MIG-3f-3d: 'a-b' in a 4.2 cell is either a full KSEC code or the range a..b of the
    column's PLO, and each book keeps to one. A book of full codes always has codes that
    cannot be ranges ('1-1', '5-2', '2-1': 66-170 of them in 25510091108016 · 25520091104035 ·
    25580091101376 · 25690094023601); in the 14 other books with 'a-b' there is not one, and
    their pages show ranges (25620092100293 'K3: 8-13' · 25540091103407 'K2: 1,3-7').
    So with no such code every 'a-b' with a < b is read as a..b ('1-3' under S1 -> S1-1, S1-2,
    S1-3); otherwise the book's codes stay as they are (also the sample book 4.1.4 วท.บ.
    วิทยาศาสตร์การอาหาร: 265 such codes)."""
    rows = data.get("ksec_rows") or []
    dashes = [d for r in rows for d in r.get("dash") or []]
    backward = sum(1 for _, a, b in dashes if b <= a)
    as_range = backward == 0
    n_range = 0
    for r in rows:
        changed = False
        for key, a, b in r.pop("dash", None) or []:
            lst = r["by_column"].get(key)
            code = f"{key[0]}{a}-{b}"
            if not as_range or not 0 < a < b <= a + 30 or lst is None or code not in lst:
                continue
            i = lst.index(code)
            rest = lst[:i] + lst[i + 1 :]
            span = [f"{key}-{x}" for x in range(a, b + 1)]
            lst[i : i + 1] = [c for c in span if c not in rest]  # '1-3' -> 1-1, 1-2, 1-3
            n_range += 1
            changed = True
        if changed:
            cols = data.get("ksec_columns") or list(r["by_column"])
            r["ksec_codes"] = [c for k in cols for c in r["by_column"].get(k, [])]
    if not dashes:
        return []
    if as_range:
        return [f"4.2: เล่มนี้เขียน 'a-b' เป็นช่วง → อ่านเป็นช่วง {n_range} ค่า"]
    return [f"4.2: เล่มนี้เขียน 'a-b' เป็นรหัสเต็ม (มีรหัสอย่าง '1-1' '2-1' {backward} ค่า)"]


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


RE_GEO_DOMAIN = re.compile(r"^([KSECL])(\d+(?:\.\d+)?)?(?:[.\-]\d+)*\*?$")
RE_GEO_PLO = re.compile(r"^(?:Sub)?PLO\s?(\d+(?:\.\d+)?)\*?$", re.I)
RE_GEO_VALUE = re.compile(r"^[\d.,\-–]*\d[\d.,\-–]*$")


def _in_band(w: list, band: list) -> bool:
    return w[0] == band[0] and band[1] - 1 <= w[3] <= band[2] + 1


def geo_headers(t: Table, header_i: int) -> list[tuple[float, str, str]] | None:
    """K/S/E/C/L columns of a 4.2 table read from word positions (MIG-3f-3b-3): (x centre,
    letter, PLO number) in x order, or None when the table has no geo or under 4 headers.

    The PDF reader can lose these headers (one cell 'K1 S1 E1 C1 K2', or 'K S E C L' with no
    number) while every header word still sits at its own x. Words are grouped per PLO (a new
    group at each K or repeated letter) and a group takes the number of the PLO header word
    above it, so 'E2' printed under PLO3 is read as E3; with no PLO word above, the written
    number is used, and 'K5' under Sub-PLO 'PLO5.1' stays K5."""
    if not t.geo or len(t.geo.get("rows", [])) != len(t.rows):
        return None
    bands = t.geo["rows"][: _header_end(t, header_i)]
    words = [w for w in t.geo["words"] if any(_in_band(w, b) for b in bands)]
    doms = sorted(
        ((w[1] + w[2]) / 2, m.group(1).upper(), m.group(2))
        for w in words
        if (m := RE_GEO_DOMAIN.match(w[4]))
    )
    if len(doms) < 4:
        return None
    plos = [((w[1] + w[2]) / 2, m.group(1)) for w in words if (m := RE_GEO_PLO.match(w[4]))]
    groups: list[list[tuple[float, str, str | None]]] = []
    for d in doms:
        prev = groups[-1][-1] if groups else None
        # a PLO's columns start at K; a letter already in the group also starts a new one.
        # The written number does not: 'K2 S2 E1 C1' under one PLO (25530091102089) is one group
        if prev is None or d[1] == "K" or d[1] in {x[1] for x in groups[-1]}:
            groups.append([d])
        else:
            groups[-1].append(d)
    xs = [x for x, _, _ in doms]
    gaps = sorted(b - a for a, b in zip(xs, xs[1:], strict=False) if b - a > 2)
    half = (gaps[len(gaps) // 2] if gaps else 20.0) / 2
    out: list[tuple[float, str, str]] = []
    for g in groups:
        mid = sum(x for x, _, _ in g) / len(g)
        # only a PLO word printed above this group counts: 'PL07' (zero) in 25390091100249
        # is no PLO word, and its group must not take PLO6's number from the next span
        above = [p for p in plos if g[0][0] - half <= p[0] <= g[-1][0] + half]
        number = min(above, key=lambda p: abs(p[0] - mid))[1] if above else None
        for x, letter, written in g:
            n = number or written
            if number and written and number.split(".")[0] == written:
                n = written  # 'K5' under Sub-PLO 'PLO5.1' stays K5, as the KSEC list has it
            if written and "." in written:
                n = written  # a Sub-PLO header 'K2.1' says it all (25500091109354 p.84)
            if n:
                out.append((x, letter, n))
    return out if len(out) >= 4 else None


def _header_number_row(vals: list[list], heads: list[tuple[float, str, str]], gap: float) -> bool:
    """The number line of a header written 'K' over '1' (25540091103385 p.77–91): one bare
    number under nearly every header, each the PLO number of the header right above it. Read
    as values it gave the course above K1-1 · S2-2 … L6-6 (MIG-3f-3e)."""
    if len(vals) < max(4, 0.8 * len(heads)):
        return False
    for w in vals:
        x = (w[1] + w[2]) / 2
        hx, _, n = min(heads, key=lambda h: abs(h[0] - x))
        if abs(hx - x) > 0.3 * gap or w[4].strip() != n:
            return False
    return True


MAX_ITEM = 20  # highest KSEC item number in the 60 migration books' KSEC lists
RE_PLAIN_ITEMS = re.compile(r"[\d,\s]+")  # '1,1' — no '1.2' / '1-2' codes, whose parts repeat


def join_cell_words(words: list[list]) -> str:
    """The text of one 4.2 cell from its words in reading order. A narrow column wraps a
    number over two lines ('1,1' / '0' is 1,10 · '5' / '1' / '0' is 5,10: 25520091104294
    p.90 · 25510091108027 p.80); most line breaks still part items ('2.1' / '2.2', '1' /
    '2': 574 of 583 such breaks in the 60 books). Two lines are glued only when that is the
    sole reading: the lower one starts with 0 (no item 0), or the upper one ends with a
    number the cell already has in a cell of bare numbers ('1,1' / '1' is 1,11, while
    '1-1' / '1-2' is two codes), and the glued number is an item
    number at all (<= MAX_ITEM) · MIG-3f-3c-8."""
    out = ""
    for k, w in enumerate(words):
        text = w[4]
        if k:
            prev = words[k - 1]
            glue = False
            if w[3] - prev[3] > 3 and prev[4][-1:].isdigit() and text[:1].isdigit():
                tail = re.findall(r"\d+$", out)[0]
                before = re.findall(r"\d+", out[: len(out) - len(tail)])
                lead = re.findall(r"^\d+", text)[0]
                plain = RE_PLAIN_ITEMS.fullmatch(out) and RE_PLAIN_ITEMS.fullmatch(text)
                glue = int(tail + lead) <= MAX_ITEM and (
                    text.startswith("0") or bool(plain and tail in before)
                )
            out += "" if glue else " "
        out += text
    return out


RE_GROUP_WORD = re.compile(r"^(ชุดวิชา|หมวด|กลุ่ม|วิชา)")


def _name_run_on(first: str, row: list[str]) -> bool:
    """A first cell that can only be the rest of the course name above: no digit (a group
    'ชุดวิชาที่ 6', a misread code 'ผสl222', a stray '81 12'), no group word, and no
    course in any other cell."""
    return (
        bool(first)
        and not re.search(r"\d", first)
        and not RE_GROUP_WORD.match(first)
        and not any(RE_COURSE.match((c or "").strip()) for c in row[1:])
    )


def _parse_ksec_geo(
    t: Table, header_i: int, heads: list[tuple[float, str, str]], carry: dict[str, Any] | None
) -> list[dict[str, Any]]:
    """4.2 rows with every number placed under the nearest header by x. Courses, names and
    groups still come from the row text; a row without a course continues the one above."""
    xs = [x for x, _, _ in heads]
    gaps = sorted(b - a for a, b in zip(xs, xs[1:], strict=False) if b - a > 2)
    gap = gaps[len(gaps) // 2] if gaps else 20.0  # median column pitch
    lo, hi = xs[0] - 0.8 * gap, xs[-1] + 0.8 * gap
    hdr_end = _header_end(t, header_i)
    rows: list[dict[str, Any]] = []
    group: str | None = None
    cur = carry
    runs_on = False  # the row above is the current course or its run-on
    words = t.geo["words"]
    taken: set[int] = set()
    for i in range(header_i + 1, len(t.rows)):
        row, band = t.rows[i], t.geo["rows"][i]
        if i < hdr_end and any(
            _in_band(w, band) and (RE_GEO_DOMAIN.match(w[4]) or RE_GEO_PLO.match(w[4]))
            for w in words
        ):
            continue  # header rows; a values-only row under a repeated header is the
            # previous page's last course running on (25540091103396 ชว222 p.86 → p.87)
        vals = [
            w
            for w in words
            if _in_band(w, band)
            and RE_GEO_VALUE.match(w[4])
            and lo <= (w[1] + w[2]) / 2 <= hi
            and id(w) not in taken
        ]
        if i < hdr_end and _header_number_row(vals, heads, gap):
            continue
        first = (row[0] or "").strip()
        _, m = _course_cell(row)
        if m:
            cur = {
                "course_code": re.sub(r"\s+", "", m.group(1)),
                "course_name": m.group(2).strip() or None,
                "group": group,
                "by_column": {},
                "meta": meta("high", band[0], " | ".join(c for c in row if c)[:160]),
            }
            rows.append(cur)
        elif first and not vals:
            group, runs_on = first, False
            continue
        elif runs_on and cur is not None and vals and _name_run_on(first, row):
            # the wrapped end of the course name opens a row of its own and takes the
            # second line of the values with it (25530091102089 p.107 'ออกแบบ' · MIG-3f-3c-4)
            cur["course_name"] = (cur["course_name"] or "") + first
        elif first or not vals or any(RE_COURSE.match((c or "").strip()) for c in row[1:]):
            runs_on = False
            # only a row with an empty first cell continues the course above; text there that
            # is not a course code (a stray '81 12' line, 25540091103396 p.81) gives nothing,
            # nor does a row whose courses landed in other cells (25630094000248 p.82)
            continue
        if cur is None:
            continue
        # a word on the line between two bands is read by the first row only (25520091104294
        # p.96 พล122: the '0' of K2 '1,1 / 0' gave the run-on row below a K2-0 of its own)
        taken.update(id(w) for w in vals)
        runs_on = True
        cells: dict[tuple[str, str], list[list]] = {}
        for w in sorted(vals, key=lambda w: (w[3], w[1])):
            _, letter, n = min(heads, key=lambda h: abs(h[0] - (w[1] + w[2]) / 2))
            cells.setdefault((letter, n), []).append(w)
        for (letter, n), parts in cells.items():
            text = join_cell_words(parts)
            lst = cur["by_column"].setdefault(f"{letter}{n}", [])
            lst.extend(c for c in cell_codes(text, letter, n) if c not in lst)
            _note_dashes(cur, f"{letter}{n}", text)
    return rows


def parse_ksec_mapping_table(t: Table, carry: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Rows of a 4.2 table. `carry` is the last course of the previous table so a row
    whose course cell is empty (page break / wrapped cell) continues it."""
    found = _plo_columns(t, ksec=True)
    if not found:
        return []
    header_i, plo_cols = found
    heads = geo_headers(t, header_i)
    if heads:
        return _parse_ksec_geo(t, header_i, heads, carry)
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
        label_j, m = _course_cell(row)
        has_values = any((row[j] or "").strip() for j in cols if j < len(row) and j != label_j)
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
            if j >= len(row) or j == label_j or not (row[j] or "").strip():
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
            _note_dashes(cur, key, row[j])
    return rows


def extract_ksec_mapping(doc: Document) -> dict[str, Any]:
    """4.2 rows across every KSEC-headed table of chapter 4, in book order."""
    ch4 = chapter(doc, "4")
    if ch4 is None:
        return {"ksec_columns": [], "ksec_rows": []}
    candidates = list(tables(subsection(ch4.blocks, "4"))) or list(tables(ch4.blocks))
    candidates = with_carried_headers(candidates, ksec=True)
    rows: list[dict[str, Any]] = []
    columns: list[str] = []
    carry: dict[str, Any] | None = None
    for t in candidates:
        found = _plo_columns(t, ksec=True)
        if not found:
            continue
        heads = geo_headers(t, found[0])
        cols = None if heads else _ksec_columns(t, found[0])
        if not heads and not cols:
            continue
        keys = (
            [f"{letter}{n}" for _, letter, n in heads]
            if heads
            else [f"{letter}{n}" for letter, n, _inherited in cols.values()]
        )
        for key in keys:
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
            dash = merged[r["course_code"]].setdefault("dash", [])
            dash.extend(d for d in r.get("dash") or [] if d not in dash)
        else:
            merged[r["course_code"]] = r
    for r in merged.values():
        r["ksec_codes"] = [c for k in columns for c in r["by_column"].get(k, [])]
        r["plos"] = sorted({"PLO" + k[1:] for k, v in r["by_column"].items() if v}, key=_plo_key)
    out = {"ksec_columns": columns, "ksec_rows": list(merged.values())}
    out["dash_notes"] = resolve_dash_codes(out)
    return out


def _plo_parent(code: str) -> str:
    """'PLO5.2' -> 'PLO5' · 'PLO3' stays."""
    return code.split(".")[0]


def _plo_key(code: str) -> tuple[int, ...]:
    """'PLO2' < 'PLO2.1' < 'PLO10'."""
    return tuple(int(n) for n in re.findall(r"\d+", code)) or (0,)
