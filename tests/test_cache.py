from __future__ import annotations

from pathlib import Path

import pytest

from data_analysis.cache import ExtractionCache, make_cache_key

def test_cache_key_changes_with_operation_version_and_config():
    args = {"source_sha256":"a"*64,"operation_id":"reader","operation_version":"1.0","config":{"axis":"energy"}}
    baseline = make_cache_key(**args)
    assert baseline != make_cache_key(**{**args,"operation_version":"1.1"})
    assert baseline != make_cache_key(**{**args,"config":{"axis":"k"}})

def test_cache_hit_requires_existing_hash_matching_outputs(tmp_path: Path):
    project = tmp_path / "project"
    output = project / "derived" / "table.csv"
    output.parent.mkdir(parents=True)
    output.write_text("x,y\n1,2\n", encoding="utf-8")
    key = make_cache_key(source_sha256="b"*64,operation_id="table-reader",operation_version="1")
    cache = ExtractionCache(project / "metadata" / "cache",project)
    cache.put(key,operation_id="table-reader",operation_version="1",source_sha256="b"*64,
              config={},output_paths=["derived/table.csv"],assurance="structurally_validated")
    assert cache.get(key)["assurance"] == "structurally_validated"
    output.write_text("x,y\n1,99\n", encoding="utf-8")
    assert cache.get(key) is None

def test_cache_rejects_output_outside_project(tmp_path: Path):
    project = tmp_path / "project"
    project.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_text("x", encoding="utf-8")
    key = make_cache_key(source_sha256="c"*64,operation_id="reader",operation_version="1")
    cache = ExtractionCache(project / "cache",project)
    with pytest.raises(ValueError):
        cache.put(key,operation_id="reader",operation_version="1",source_sha256="c"*64,
                  config={},output_paths=[outside])

def test_cache_rejects_invalid_sha():
    with pytest.raises(ValueError):
        make_cache_key(source_sha256="not-a-hash",operation_id="reader",operation_version="1")
