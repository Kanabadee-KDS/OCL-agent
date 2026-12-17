"""MIG-3f-3b-2: add table geometry (`Table.geo`, MIG-3f-3b-1) to books ingested before it.

Re-ingesting would re-run OCR on scanned / garbled pages (51 of the 60 migration books) and
could change their text, which the Gemini parts were extracted from. This reads the PDF tables
again with the ingest's own reader (ToUnicode repair, `_lines`, `_tables`, `merge_split_tables`)
and gives a stored table its geo only when the rows read now are exactly the stored rows. No
OCR, no text change: only a "geo" key is added to matched tables of document.json.

    python tools/geo_backfill.py <run dir> <pdf root> [ref ...]

<run dir>/<ref>/ingest/document.json is updated in place (the first run keeps
document.pre-geo.json); the PDF is found under <pdf root> by the document's source_name.
Each book runs in its own process: PyMuPDF's layout model segfaults on some pages
(25530091102091 p.126, ingest itself too), and such a book is read again without it
(`find_tables(use_layout=False)`); tables that then read differently stay without geo.
Prints one line per book and a JSON summary at the end.
"""

from __future__ import annotations

import copy
import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pymupdf

from ocl_api.ingest.docx_reader import merge_split_tables
from ocl_api.ingest.model import Table
from ocl_api.ingest.pdf_reader import PdfReader
from ocl_api.ingest.tounicode import repair_tounicode

BACKUP = "document.pre-geo.json"


def dump(d: dict[str, Any]) -> str:
    """Exactly how ingest writes document.json (pipeline.py)."""
    return json.dumps(d, ensure_ascii=False, indent=1)


def page_tables(pdf: Path, pages: set[int], use_layout: bool = True) -> dict[int, list[Table]]:
    """The tables ingest's reader finds on each page, with geo, before any merging."""
    reader = PdfReader(pdf, Path("/nonexistent-assets"), ocr=False, render_scanned=False)
    if not use_layout:
        reader.find_tables_kwargs = {"use_layout": False}
    out: dict[int, list[Table]] = {}
    with pymupdf.open(pdf) as doc:
        repair_tounicode(doc)  # before any page is loaded, as PdfReader.read does
        for pno, page in enumerate(doc, start=1):
            if pno in pages:
                lines = reader._lines(page)
                out[pno] = [t for _, t in reader._tables(page, pno, lines)]
    return out


def _with_geo(stored: dict[str, Any], geo: dict[str, Any]) -> dict[str, Any]:
    """Put "geo" where block_dict would (just before "kind")."""
    out = {k: v for k, v in stored.items() if k not in ("geo", "kind")}
    out["geo"] = geo
    out["kind"] = stored.get("kind", "table")
    return out


def backfill(document: dict[str, Any], found: dict[int, list[Table]]) -> dict[str, int]:
    """Give each stored PDF table (not OCR) the geo of the found table(s) with the very same
    rows; a stored table merged from k page parts matches k found tables merged back."""
    queue = [t for p in sorted(found) for t in found[p]]
    used = [False] * len(queue)
    stats = {"tables": 0, "matched": 0, "ocr": 0, "unmatched": 0}
    for sec in document["sections"]:
        for i, b in enumerate(sec["blocks"]):
            if b.get("kind") != "table":
                continue
            stats["tables"] += 1
            if b.get("ocr"):
                stats["ocr"] += 1
                continue
            k = max(int(b.get("merged_from", 1)), 1)
            hit = None
            for s in range(len(queue) - k + 1):
                if used[s] or queue[s].page != b.get("page") or any(used[s : s + k]):
                    continue
                parts = merge_split_tables([copy.deepcopy(t) for t in queue[s : s + k]])
                if len(parts) == 1 and parts[0].rows == b["rows"] and parts[0].geo is not None:
                    hit = (s, parts[0].geo)
                    break
            if hit is None:
                stats["unmatched"] += 1
                continue
            s, geo = hit
            for j in range(s, s + k):
                used[j] = True
            sec["blocks"][i] = _with_geo(b, geo)
            stats["matched"] += 1
    return stats


def run_book(ingest_dir: Path, pdf_root: Path, use_layout: bool = True) -> dict[str, Any]:
    path = ingest_dir / "document.json"
    text = path.read_text(encoding="utf-8")
    document = json.loads(text)
    if dump(document) != text:
        return {"error": "document.json is not in ingest's format; not touched"}
    pdfs = list(pdf_root.rglob(document["source_name"]))
    if len(pdfs) != 1:
        return {"error": f"{len(pdfs)} PDFs named {document['source_name']!r}"}
    pages = {
        b["page"]
        for s in document["sections"]
        for b in s["blocks"]
        if b.get("kind") == "table" and not b.get("ocr") and b.get("page")
    }
    # a merged table's later parts sit on the pages after its first one
    spans = {
        p + n
        for s in document["sections"]
        for b in s["blocks"]
        if b.get("kind") == "table" and b.get("page")
        for p in [b["page"]]
        for n in range(max(int(b.get("merged_from", 1)), 1) + 2)
    }
    found = page_tables(pdfs[0], pages | spans, use_layout)
    stats = backfill(document, found)
    if stats["matched"]:
        backup = ingest_dir / BACKUP
        if not backup.exists():
            shutil.copy(path, backup)
        path.write_text(dump(document), encoding="utf-8")
    return stats


def run_isolated(run: Path, pdf_root: Path, ref: str) -> dict[str, Any]:
    """run_book in a child process; a crash (segfault) retries once without the layout model."""
    for mode in ("--one", "--one-nolayout"):
        cmd = [sys.executable, __file__, mode, str(run), str(pdf_root), ref]
        r = subprocess.run(cmd, capture_output=True, text=True)
        if r.returncode == 0 and r.stdout.strip():
            st = json.loads(r.stdout.strip().splitlines()[-1])
            if mode == "--one-nolayout":
                st["no_layout"] = True
            return st
    return {"error": f"crashed (exit {r.returncode}) with and without the layout model"}


def main(argv: list[str]) -> int:
    if argv and argv[0] in ("--one", "--one-nolayout"):
        run, pdf_root, ref = Path(argv[1]), Path(argv[2]), argv[3]
        st = run_book(run / ref / "ingest", pdf_root, use_layout=argv[0] == "--one")
        print(json.dumps(st))
        return 0
    if len(argv) < 2:
        print(__doc__)
        return 2
    run, pdf_root = Path(argv[0]), Path(argv[1])
    refs = argv[2:] or sorted(
        p.name for p in run.iterdir() if (p / "ingest/document.json").exists()
    )
    total = {"books": 0, "tables": 0, "matched": 0, "ocr": 0, "unmatched": 0, "errors": 0}
    total["no_layout"] = 0
    for ref in refs:
        st = run_isolated(run, pdf_root, ref)
        total["books"] += 1
        if "error" in st:
            total["errors"] += 1
            print(ref, "ERROR", st["error"], flush=True)
            continue
        for k in ("tables", "matched", "ocr", "unmatched"):
            total[k] += st[k]
        total["no_layout"] += bool(st.get("no_layout"))
        print(ref, json.dumps(st), flush=True)
    print(json.dumps(total))
    return 1 if total["errors"] else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
