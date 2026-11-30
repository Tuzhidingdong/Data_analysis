from __future__ import annotations

import json
from pathlib import Path


def _load_json(rel: str) -> dict:
    root = Path(__file__).resolve().parents[1]
    return json.loads((root / rel).read_text(encoding="utf-8"))


def test_reader_ids_unique_and_format_candidates_resolvable():
    readers_doc = _load_json("registries/readers.json")
    formats_doc = _load_json("registries/formats.json")
    reader_ids = [r["reader_id"] for r in readers_doc["readers"]]
    assert len(reader_ids) == len(set(reader_ids)), "reader_id values must be unique"
    known = set(reader_ids)
    for fmt in formats_doc["formats"]:
        for candidate in fmt.get("reader_candidates", []):
            assert candidate in known, f"{fmt.get('format_id')} references unknown reader {candidate}"


def test_neware_format_references_openreadout_python():
    formats_doc = _load_json("registries/formats.json")
    neware = next(f for f in formats_doc["formats"] if f["format_id"] == "neware_ndax_archive")
    assert neware.get("reader_candidates") == ["openreadout-python"]
