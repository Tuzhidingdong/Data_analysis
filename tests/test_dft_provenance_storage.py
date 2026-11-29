from __future__ import annotations

import hashlib
import json
from pathlib import Path

from data_analysis.artifact_store import register_derived_artifact
from data_analysis.dft_operations import run_dft_operation
from data_analysis.register import register_inputs


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def test_project_provenance_verifies_registered_artifact_hash_and_persists_run(tmp_path: Path):
    project = tmp_path / "project"
    incoming = tmp_path / "incoming"
    incoming.mkdir()
    source = incoming / "cp2k.inp"
    payload = b"&GLOBAL\n PROJECT synthetic\n&END GLOBAL\n&FORCE_EVAL\n&END FORCE_EVAL\n"
    source.write_bytes(payload)
    manifest = register_inputs(project, source, source_class="computational_output")
    artifact_id = manifest["artifact_ids"][0]
    output = project / "data" / "derived" / "dft" / "normalized-result.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_bytes(b"synthetic output")
    output_descriptor = register_derived_artifact(
        project,
        output,
        source_artifact_ids=[artifact_id],
        format_id="json_records",
        source_class="other",
        parser_id="synthetic-parser",
        parser_version="1.0.0",
        parse_status="parsed",
        parse_assurance="structurally_validated",
        provenance={"fixture": "project Analysis Run output"},
    )

    created = run_dft_operation(
        "dft.provenance.package",
        project_root=str(project),
        input_artifact_ids=[artifact_id],
        output_artifacts=[output_descriptor],
        operation_id="dft.provenance.package",
        operation_version="1.0.0",
        parameters={"run_type":"ENERGY"},
        software={"cp2k":"2025.2","data-analysis":"0.1.0"},
        parser_id="cp2k-output-tools",
        parser_version="0.5.0",
        units={"energy":"hartree"},
        warnings=["synthetic warning"],
        assumptions=["synthetic fixture"],
        qc_status="passed_with_warnings",
    )
    assert created["status"] == "completed"
    assert created["operation_id"] == "dft.provenance.package"
    assert created["operation_version"] == "1.0.0"
    run = created["analysis_run"]
    assert run["input_artifact_ids"] == [artifact_id]
    assert run["input_hashes"][artifact_id] == _sha(payload)
    assert created["record_path"]
    stored = json.loads(Path(created["record_path"]).read_text(encoding="utf-8"))
    assert stored["analysis_run_id"] == run["analysis_run_id"]
    events = (project / "registry" / "events" / "events.jsonl").read_text(encoding="utf-8").splitlines()
    assert any(json.loads(line)["event_type"] == "analysis_run_recorded" for line in events)

    repeated = run_dft_operation(
        "dft.provenance.package",
        project_root=str(project),
        input_artifact_ids=[artifact_id],
        output_artifacts=[output_descriptor],
        operation_id="dft.provenance.package",
        operation_version="1.0.0",
        parameters={"run_type":"ENERGY"},
        software={"cp2k":"2025.2","data-analysis":"0.1.0"},
        parser_id="cp2k-output-tools",
        parser_version="0.5.0",
        units={"energy":"hartree"},
        warnings=["synthetic warning"],
        assumptions=["synthetic fixture"],
        qc_status="passed_with_warnings",
    )
    assert repeated["status"] == "completed"
    assert repeated["analysis_run"]["completed_at"] == stored["completed_at"]
    assert repeated["record_path"] == created["record_path"]


def test_project_provenance_rejects_modified_registered_source(tmp_path: Path):
    project = tmp_path / "project"
    incoming = tmp_path / "incoming"
    incoming.mkdir()
    source = incoming / "result.out"
    source.write_text("CP2K VERSION 2025.2\nPROGRAM STARTED\nENERGY|", encoding="utf-8")
    manifest = register_inputs(project, source, source_class="computational_output")
    artifact_id = manifest["artifact_ids"][0]
    record = json.loads(next((project / "registry" / "artifacts").glob("*.json")).read_text(encoding="utf-8"))
    stored = project / record["stored_relative_path"]
    stored.write_text("tampered", encoding="utf-8")
    try:
        run_dft_operation(
        "dft.provenance.package",
            project_root=str(project), input_artifact_ids=[artifact_id], output_artifacts=[],
            operation_id="dft.provenance.package", operation_version="1.0.0",
            parameters={}, software={"cp2k":"2025.2"}, status="partial",
        )
    except ValueError as exc:
        assert "SHA-256 mismatch" in str(exc)
    else:
        raise AssertionError("expected Artifact hash mismatch")
