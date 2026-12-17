"""tools/geo_backfill.py (MIG-3f-3b-2): a book ingested before table geometry gets exactly the
geo a fresh ingest would give, and nothing else in document.json changes."""

from __future__ import annotations

import importlib.util
import json
import shutil
from pathlib import Path

from ocl_api.ingest.pipeline import ingest

from .test_ingest_pdf import build_pdf

ROOT = Path(__file__).resolve().parents[3]
spec = importlib.util.spec_from_file_location("geo_backfill", ROOT / "tools" / "geo_backfill.py")
gb = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gb)


def _strip_geo(d: dict) -> dict:
    for s in d["sections"]:
        for b in s["blocks"]:
            b.pop("geo", None)
    return d


def test_backfill_gives_the_geo_a_fresh_ingest_gives(tmp_path: Path) -> None:
    pdfs = tmp_path / "pdfs"
    pdfs.mkdir()
    pdf = pdfs / "book.pdf"
    build_pdf(pdf)
    ingest(pdf, tmp_path / "fresh", ocr=False)
    fresh = (tmp_path / "fresh" / "document.json").read_text(encoding="utf-8")
    assert '"geo"' in fresh, "the merged two-page table carries geo"

    old = tmp_path / "run" / "book" / "ingest"
    old.mkdir(parents=True)
    before = gb.dump(_strip_geo(json.loads(fresh)))
    (old / "document.json").write_text(before, encoding="utf-8")

    stats = gb.run_book(old, pdfs)
    assert stats == {"tables": 1, "matched": 1, "ocr": 0, "unmatched": 0}
    assert (old / "document.json").read_text(encoding="utf-8") == fresh
    assert (old / gb.BACKUP).read_text(encoding="utf-8") == before

    again = gb.run_book(old, pdfs)
    assert again["matched"] == 1 and (old / "document.json").read_text(encoding="utf-8") == fresh
    assert (old / gb.BACKUP).read_text(encoding="utf-8") == before, "backup kept from the first run"


def test_backfill_leaves_a_table_whose_rows_differ_and_ocr_tables_alone(tmp_path: Path) -> None:
    pdfs = tmp_path / "pdfs"
    pdfs.mkdir()
    build_pdf(pdfs / "book.pdf")
    ingest(pdfs / "book.pdf", tmp_path / "fresh", ocr=False)
    d = _strip_geo(json.loads((tmp_path / "fresh" / "document.json").read_text(encoding="utf-8")))
    table = next(b for s in d["sections"] for b in s["blocks"] if b["kind"] == "table")
    table["rows"][1][1] = "edited"
    ocr = dict(table, ocr=True, rows=[["a"]])
    next(s for s in d["sections"] if table in s["blocks"])["blocks"].append(ocr)
    ingest_dir = tmp_path / "run" / "ingest"
    ingest_dir.mkdir(parents=True)
    (ingest_dir / "document.json").write_text(gb.dump(d), encoding="utf-8")

    stats = gb.run_book(ingest_dir, pdfs)
    assert stats == {"tables": 2, "matched": 0, "ocr": 1, "unmatched": 1}
    assert not (ingest_dir / gb.BACKUP).exists(), "nothing matched: file untouched"


def test_backfill_refuses_a_file_not_in_ingest_format(tmp_path: Path) -> None:
    ingest_dir = tmp_path / "ingest"
    ingest_dir.mkdir()
    (ingest_dir / "document.json").write_text('{"sections": []}', encoding="utf-8")
    assert "error" in gb.run_book(ingest_dir, tmp_path)
    shutil.rmtree(ingest_dir)


def test_backfill_runs_each_book_in_its_own_process_and_without_layout(tmp_path: Path) -> None:
    """A segfault in PyMuPDF's layout model must not stop the batch; the no-layout read is
    the fallback (25530091102091 p.126)."""
    pdfs = tmp_path / "pdfs"
    pdfs.mkdir()
    build_pdf(pdfs / "book.pdf")
    ingest(pdfs / "book.pdf", tmp_path / "fresh", ocr=False)
    fresh = (tmp_path / "fresh" / "document.json").read_text(encoding="utf-8")
    for ref in ("a", "b"):
        d = tmp_path / "run" / ref / "ingest"
        d.mkdir(parents=True)
        (d / "document.json").write_text(gb.dump(_strip_geo(json.loads(fresh))), encoding="utf-8")

    st = gb.run_isolated(tmp_path / "run", pdfs, "a")
    assert st == {"tables": 1, "matched": 1, "ocr": 0, "unmatched": 0}
    assert gb.run_book(tmp_path / "run" / "b" / "ingest", pdfs, use_layout=False)["matched"] == 1
    a = tmp_path / "run" / "a" / "ingest" / "document.json"
    assert a.read_text(encoding="utf-8") == fresh
    # without the layout model the cell boxes may differ by a few points: same text, own geo
    b = json.loads(
        (tmp_path / "run" / "b" / "ingest" / "document.json").read_text(encoding="utf-8")
    )
    table = next(x for s in b["sections"] for x in s["blocks"] if x["kind"] == "table")
    assert len(table["geo"]["rows"]) == len(table["rows"])
    assert gb.dump(_strip_geo(b)) == gb.dump(_strip_geo(json.loads(fresh)))
