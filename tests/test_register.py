from __future__ import annotations

import json

import jsonschema
from pathlib import Path

from data_analysis.register import register_inputs

def test_register_preserves_exact_source_bytes(tmp_path: Path):
    project = tmp_path / "project"
    incoming = tmp_path / "incoming"
    incoming.mkdir()
    source = incoming / "scan.csv"
    source.write_bytes(b"Potential,Current\r\n1,2\r\n")
    result = register_inputs(project, incoming, source_class="instrument_export", received_from="instrument")
    assert result["registered_count"] == 1
    record_path = next((project / "registry" / "artifacts").glob("*.json"))
    record = json.loads(record_path.read_text(encoding="utf-8"))
    schema = json.loads((Path(__file__).parents[1] / "schemas" / "artifact.schema.json").read_text(encoding="utf-8"))
    jsonschema.Draft202012Validator(schema).validate(record)
    assert record["storage_mode"] == "local_copy"
    assert "stored_relative_path" in record and "relative_path" not in record
    stored = project / record["stored_relative_path"]
    assert stored.read_bytes() == source.read_bytes()
    assert not (stored.parent / "batch_manifest.json").exists()
    assert record["format_id"] == "delimited_text"
    assert len(list((project / "registry" / "batches").glob("*.json"))) == 1
    assert record["custody_class"] == "original_as_received"
    assert record["parse_status"] == "not_attempted"
    assert record["quality_status"] == "not_assessed"

def test_duplicate_hash_is_linked_but_both_receipts_are_kept(tmp_path: Path):
    project = tmp_path / "project"
    first = tmp_path / "first.csv"
    second = tmp_path / "second.csv"
    first.write_text("x,y\n1,2\n", encoding="utf-8")
    second.write_text("x,y\n1,2\n", encoding="utf-8")
    register_inputs(project, first)
    register_inputs(project, second)
    records = [json.loads(p.read_text(encoding="utf-8")) for p in (project / "registry" / "artifacts").glob("*.json")]
    assert len(records) == 2
    assert sum(record["exact_duplicate_of"] is not None for record in records) == 1

def test_register_refuses_generated_storage_as_input(tmp_path: Path):
    project = tmp_path / "project"
    generated = project / "data" / "derived"
    generated.mkdir(parents=True)
    try:
        register_inputs(project, generated)
    except ValueError:
        pass
    else:
        raise AssertionError("expected refusal for generated data as intake")

def test_register_refuses_to_reingest_original_received_tree(tmp_path: Path):
    project = tmp_path / "project"
    incoming = tmp_path / "incoming"
    incoming.mkdir()
    (incoming / "file.csv").write_text("x,y\n1,2\n", encoding="utf-8")
    register_inputs(project, incoming)
    received = project / "data" / "original_received"
    try:
        register_inputs(project, received)
    except ValueError:
        pass
    else:
        raise AssertionError("expected refusal to re-ingest original_received")


def test_legacy_artifact_record_shape_remains_readable(tmp_path: Path):
    import hashlib
    from data_analysis.artifact_store import resolve_artifact_path

    project = tmp_path / "project"
    stored = project / "data" / "original_received" / "legacy" / "input.csv"
    stored.parent.mkdir(parents=True)
    stored.write_bytes(b"x,y\n1,2\n")
    artifact_id = "ART-LEGACY"
    record = {
        "artifact_id": artifact_id,
        "relative_path": "data/original_received/legacy/input.csv",
        "size_bytes": stored.stat().st_size,
        "sha256": hashlib.sha256(stored.read_bytes()).hexdigest(),
    }
    registry = project / "registry" / "artifacts"
    registry.mkdir(parents=True)
    (registry / f"{artifact_id}.json").write_text(json.dumps(record), encoding="utf-8")
    assert resolve_artifact_path(project, artifact_id) == stored
