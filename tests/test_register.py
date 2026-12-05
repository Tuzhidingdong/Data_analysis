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


def test_register_accepts_a_single_explicit_format_id(tmp_path: Path):
    project = tmp_path / "project"
    source = tmp_path / "opaque-result.bin"
    source.write_bytes(b"caller-selected format, not filename inference")

    result = register_inputs(project, source, format_id="cp2k_output")

    assert result["registered_count"] == 1
    record_path = next((project / "registry" / "artifacts").glob("*.json"))
    record = json.loads(record_path.read_text(encoding="utf-8"))
    assert record["format_id"] == "cp2k_output"
    assert record["format"]["confidence"] == "explicit"
    assert record["format"]["method"] == "caller_format_override"


def test_register_applies_exact_per_file_format_overrides_in_a_batch(tmp_path: Path):
    project = tmp_path / "project"
    incoming = tmp_path / "incoming"
    incoming.mkdir()
    for name in ("calculation.log", "deck.log", "density.log"):
        (incoming / name).write_text("same ambiguous suffix; caller declares the role", encoding="utf-8")

    result = register_inputs(
        project,
        incoming,
        format_overrides={
            "calculation.log": "cp2k_output",
            "deck.log": "cp2k_input",
            "density.log": "cp2k_pdos",
        },
    )

    assert result["registered_count"] == 3
    records = {
        record["original_name"]: record
        for path in (project / "registry" / "artifacts").glob("*.json")
        for record in [json.loads(path.read_text(encoding="utf-8"))]
    }
    assert {name: record["format_id"] for name, record in records.items()} == {
        "calculation.log": "cp2k_output",
        "deck.log": "cp2k_input",
        "density.log": "cp2k_pdos",
    }


def test_register_preserves_explicit_project_and_calculation_lineage(tmp_path: Path):
    project = tmp_path / "project"
    source = tmp_path / "result.dat"
    source.write_text("opaque result payload", encoding="utf-8")
    family_evidence = {
        "evidence_type": "owner_supplied_calculation_context",
        "calculation_family": "ground_state_dft",
        "source_artifact_id": "ART-SOURCE-001",
    }

    register_inputs(
        project,
        source,
        project_id="project-123",
        project_run_id="run-456",
        task_id="task-789",
        calculation_family="ground_state_dft",
        metadata={"instrument": "CP2K workflow"},
        provenance={"calculation_family_evidence": family_evidence, "campaign_id": "campaign-01"},
    )

    record_path = next((project / "registry" / "artifacts").glob("*.json"))
    record = json.loads(record_path.read_text(encoding="utf-8"))
    assert record["project_id"] == "project-123"
    assert record["project_run_id"] == "run-456"
    assert record["task_id"] == "task-789"
    assert record["calculation_family"] == "ground_state_dft"
    assert record["provenance"]["calculation_family_evidence"] == family_evidence
    assert record["metadata"]["calculation_family_evidence"] == family_evidence
    assert record["provenance"]["campaign_id"] == "campaign-01"
    assert record["metadata"]["instrument"] == "CP2K workflow"


def test_register_fails_closed_for_unknown_explicit_formats_before_copy(tmp_path: Path):
    import pytest

    project = tmp_path / "project"
    source = tmp_path / "unknown.dat"
    source.write_text("not format inferred", encoding="utf-8")

    with pytest.raises(ValueError, match="unsupported format_id"):
        register_inputs(project, source, format_id="cp2k_typo")

    incoming = tmp_path / "incoming"
    incoming.mkdir()
    (incoming / "valid.dat").write_text("payload", encoding="utf-8")
    (incoming / "invalid.dat").write_text("payload", encoding="utf-8")
    with pytest.raises(ValueError, match="unsupported format_id"):
        register_inputs(
            project,
            incoming,
            format_overrides={"valid.dat": "cp2k_input", "invalid.dat": "not_registered"},
        )
    assert not (project / "registry" / "artifacts").exists()


def test_explicit_cp2k_format_selectors_preserve_content_evidence(tmp_path: Path):
    cp2k_input = """@SET project_name explicit_project
&GLOBAL
  PROJECT \${project_name}
  RUN_TYPE ENERGY
&END GLOBAL
&FORCE_EVAL
  METHOD QS
  &DFT
  &END DFT
&END FORCE_EVAL
"""
    source = tmp_path / "input.deck"
    source.write_text(cp2k_input, encoding="utf-8")

    for index, selector in enumerate(("format_id", "format_overrides")):
        project = tmp_path / f"project-{index}"
        if selector == "format_id":
            result = register_inputs(project, source, format_id="cp2k_input")
        else:
            incoming = tmp_path / "incoming"
            incoming.mkdir()
            (incoming / "input.deck").write_text(cp2k_input, encoding="utf-8")
            result = register_inputs(
                project,
                incoming,
                format_overrides={"input.deck": "cp2k_input"},
            )
        assert result["registered_count"] == 1
        record_path = next((project / "registry" / "artifacts").glob("*.json"))
        record = json.loads(record_path.read_text(encoding="utf-8"))
        evidence = record["format"]["calculation_family_evidence"]
        assert record["format_id"] == "cp2k_input"
        assert evidence["project_name"] == "explicit_project"
        assert evidence["calculation_family"] == "ground_state_dft"
        assert evidence["source_sha256"] == record["sha256"]
