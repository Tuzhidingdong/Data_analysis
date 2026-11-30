from __future__ import annotations

import hashlib
import json
from pathlib import Path

import jsonschema
import pytest

from data_analysis.artifact_store import open_artifact, resolve_artifact_path
from data_analysis.managed_handoff import import_managed_handoff


def _make_handoff(storage: Path, handoff_path: Path, *, entries=None, handoff_id="HF-SYNTH-1"):
    entries = entries if entries is not None else [("MF-1", "sample.csv", b"potential,current\n1,2\n")]
    records = []
    for index, (managed_id, rel, content) in enumerate(entries):
        target = storage / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
        records.append({
            "manager_record_id": f"MR-{index+1}",
            "manager_record_version_id": f"MRV-{index+1}",
            "submission_id": "SUB-SYNTH",
            "test_type_raw": "synthetic-table",
            "sample_id_raw": f"SYN-{index+1}",
            "v6_source": {"workbook_name": "synthetic.xlsx", "sheet": "synthetic", "row": index + 2},
            "files": [{
                "managed_file_id": managed_id,
                "artifact_id": None,
                "original_name": target.name,
                "relative_path": rel,
                "sha256": hashlib.sha256(content).hexdigest(),
                "size_bytes": len(content),
                "access_mode": "read_only",
            }],
        })
    handoff_path.parent.mkdir(parents=True, exist_ok=True)
    handoff_path.write_text(json.dumps({
        "schema_version": "1.0.0", "handoff_id": handoff_id,
        "source_system": "Data_manager", "target_system": "Data_analysis",
        "read_only": True, "record_count": len(records), "records": records,
    }), encoding="utf-8")


def _artifact_records(project: Path):
    return [json.loads(path.read_text(encoding="utf-8"))
            for path in (project / "registry" / "artifacts").glob("*.json")]


def test_valid_handoff_import_is_external_and_does_not_copy_source(tmp_path: Path):
    storage = tmp_path / "managed"
    storage.mkdir()
    handoff = tmp_path / "handoff.json"
    project = tmp_path / "analysis"
    _make_handoff(storage, handoff)
    original = storage / "sample.csv"
    original_bytes = original.read_bytes()
    receipt = import_managed_handoff(project, handoff, storage)
    assert receipt["imported_count"] == 1 and receipt["failed_count"] == 0
    assert receipt["source_files_copied"] is False and original.read_bytes() == original_bytes
    assert not (project / "data" / "original_received").exists()
    record = _artifact_records(project)[0]
    assert record["storage_mode"] == "external_managed_reference"
    assert "stored_relative_path" not in record
    assert record["external_reference"]["manager_record_id"] == "MR-1"
    assert record["external_reference"]["manager_record_version_id"] == "MRV-1"
    assert record["external_reference"]["submission_id"] == "SUB-SYNTH"
    assert record["external_reference"]["v6_source"] == {"workbook_name": "synthetic.xlsx", "sheet": "synthetic", "row": 2}
    assert record["original_name"] == "sample.csv"
    schema = json.loads((Path(__file__).parents[1] / "schemas" / "artifact.schema.json").read_text(encoding="utf-8"))
    jsonschema.Draft202012Validator(schema).validate(record)


def test_duplicate_handoff_import_is_idempotent(tmp_path: Path):
    storage = tmp_path / "managed"
    storage.mkdir()
    handoff = tmp_path / "handoff.json"
    project = tmp_path / "analysis"
    _make_handoff(storage, handoff)
    first = import_managed_handoff(project, handoff, storage)
    second = import_managed_handoff(project, handoff, storage)
    assert first["imported_count"] == 1 and second["imported_count"] == 0
    assert second["skipped_count"] == 1 and len(_artifact_records(project)) == 1


def test_same_hash_with_different_managed_file_ids_keeps_distinct_identity(tmp_path: Path):
    storage = tmp_path / "managed"
    storage.mkdir()
    handoff = tmp_path / "handoff.json"
    project = tmp_path / "analysis"
    content = b"a,b\n1,2\n"
    _make_handoff(storage, handoff, entries=[("MF-A", "a.csv", content), ("MF-B", "b.csv", content)])
    receipt = import_managed_handoff(project, handoff, storage)
    records = _artifact_records(project)
    assert receipt["imported_count"] == 2 and len({x["artifact_id"] for x in records}) == 2
    assert {x["sha256"] for x in records} == {hashlib.sha256(content).hexdigest()}
    assert {x["external_reference"]["managed_file_id"] for x in records} == {"MF-A", "MF-B"}


@pytest.mark.parametrize("relative", ["../outside.csv", "/tmp/outside.csv", "C:\\outside.csv", "..\\outside.csv"])
def test_unsafe_managed_paths_are_rejected(tmp_path: Path, relative: str):
    storage = tmp_path / "managed"
    storage.mkdir()
    handoff = tmp_path / "handoff.json"
    project = tmp_path / "analysis"
    _make_handoff(storage, handoff)
    payload = json.loads(handoff.read_text(encoding="utf-8"))
    payload["records"][0]["files"][0]["relative_path"] = relative
    handoff.write_text(json.dumps(payload), encoding="utf-8")
    receipt = import_managed_handoff(project, handoff, storage)
    assert receipt["failed_count"] == 1 and _artifact_records(project) == []


def test_missing_managed_file_is_rejected(tmp_path: Path):
    storage = tmp_path / "managed"
    storage.mkdir()
    handoff = tmp_path / "handoff.json"
    project = tmp_path / "analysis"
    _make_handoff(storage, handoff)
    (storage / "sample.csv").unlink()
    assert import_managed_handoff(project, handoff, storage)["failed_count"] == 1


def test_sha256_mismatch_is_rejected_during_import(tmp_path: Path):
    storage = tmp_path / "managed"
    storage.mkdir()
    handoff = tmp_path / "handoff.json"
    project = tmp_path / "analysis"
    _make_handoff(storage, handoff)
    payload = json.loads(handoff.read_text(encoding="utf-8"))
    payload["records"][0]["files"][0]["sha256"] = "0" * 64
    handoff.write_text(json.dumps(payload), encoding="utf-8")
    receipt = import_managed_handoff(project, handoff, storage)
    assert receipt["failed_count"] == 1 and _artifact_records(project) == []


def test_modified_external_file_fails_hash_check_on_reader_access(tmp_path: Path):
    storage = tmp_path / "managed"
    storage.mkdir()
    handoff = tmp_path / "handoff.json"
    project = tmp_path / "analysis"
    _make_handoff(storage, handoff)
    receipt = import_managed_handoff(project, handoff, storage)
    artifact_id = receipt["managed_file_to_artifact"][0]["artifact_id"]
    assert resolve_artifact_path(project, artifact_id) == storage / "sample.csv"
    (storage / "sample.csv").write_bytes(b"changed bytes")
    with pytest.raises(ValueError, match="size mismatch|SHA-256 mismatch"):
        resolve_artifact_path(project, artifact_id)


def test_open_artifact_returns_verified_read_only_stream(tmp_path: Path):
    storage = tmp_path / "managed"
    storage.mkdir()
    handoff = tmp_path / "handoff.json"
    project = tmp_path / "analysis"
    _make_handoff(storage, handoff)
    receipt = import_managed_handoff(project, handoff, storage)
    artifact_id = receipt["managed_file_to_artifact"][0]["artifact_id"]
    with open_artifact(project, artifact_id) as stream:
        assert stream.read().startswith(b"potential,current")
    # The source bytes are not permission-modified by the importer.
    assert (storage / "sample.csv").read_bytes().startswith(b"potential,current")


def test_handoff_rejects_non_readonly_or_record_count_mismatch(tmp_path: Path):
    storage = tmp_path / "managed"
    storage.mkdir()
    handoff = tmp_path / "handoff.json"
    _make_handoff(storage, handoff)
    project = tmp_path / "analysis"
    payload = json.loads(handoff.read_text(encoding="utf-8"))
    payload["read_only"] = False
    handoff.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(ValueError, match="read_only"):
        import_managed_handoff(project, handoff, storage)
    payload["read_only"] = True
    payload["record_count"] = 2
    handoff.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(ValueError, match="record_count"):
        import_managed_handoff(project, handoff, storage)


def test_symlinked_managed_file_is_rejected(tmp_path: Path):
    storage = tmp_path / "managed"
    storage.mkdir()
    outside = tmp_path / "outside.csv"
    outside.write_text("a,b\n1,2\n", encoding="utf-8")
    handoff = tmp_path / "handoff.json"
    project = tmp_path / "analysis"
    _make_handoff(storage, handoff, entries=[("MF-SYM", "link.csv", outside.read_bytes())])
    (storage / "link.csv").unlink()
    (storage / "link.csv").symlink_to(outside)
    receipt = import_managed_handoff(project, handoff, storage)
    assert receipt["failed_count"] == 1 and _artifact_records(project) == []


def test_upstream_revision_or_hash_change_creates_a_distinct_artifact(tmp_path: Path):
    storage = tmp_path / "managed"
    storage.mkdir()
    handoff = tmp_path / "handoff.json"
    project = tmp_path / "analysis"
    _make_handoff(storage, handoff, entries=[
        ("MF-REVISED", "old.csv", b"old,bytes\n1,2\n"),
        ("MF-REVISED", "new.csv", b"new,bytes\n3,4\n"),
    ])
    receipt = import_managed_handoff(project, handoff, storage)
    records = _artifact_records(project)
    assert receipt["imported_count"] == 2
    assert len({item["artifact_id"] for item in records}) == 2
    assert {item["external_reference"]["manager_record_version_id"] for item in records} == {
        "MRV-1", "MRV-2"
    }
    assert len({item["sha256"] for item in records}) == 2



def test_artifact_record_lookup_rejects_symlinked_registry_directory(tmp_path: Path):
    storage = tmp_path / "managed"
    storage.mkdir()
    handoff = tmp_path / "handoff.json"
    project = tmp_path / "analysis"
    _make_handoff(storage, handoff)
    receipt = import_managed_handoff(project, handoff, storage)
    artifact_id = receipt["managed_file_to_artifact"][0]["artifact_id"]

    artifact_dir = project / "registry" / "artifacts"
    moved_dir = project / "registry" / "artifacts-real"
    artifact_dir.rename(moved_dir)
    artifact_dir.symlink_to(moved_dir, target_is_directory=True)

    with pytest.raises(ValueError, match="symlink"):
        resolve_artifact_path(project, artifact_id)
