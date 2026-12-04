from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from data_analysis.artifact_store import register_derived_artifact, resolve_artifact_path
from data_analysis.dft_provenance import create_dft_analysis_run_from_project
from data_analysis.register import register_inputs


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _project_with_input(tmp_path: Path) -> tuple[Path, str]:
    project = tmp_path / "project"
    incoming = tmp_path / "incoming"
    incoming.mkdir()
    source = incoming / "input.inp"
    source.write_text(
        "&GLOBAL\n  PROJECT artifact-api-test\n&END GLOBAL\n&FORCE_EVAL\n&END FORCE_EVAL\n",
        encoding="utf-8",
    )
    manifest = register_inputs(project, source, source_class="computational_output")
    return project, manifest["artifact_ids"][0]


def test_register_derived_artifact_and_reference_it_from_analysis_run(tmp_path: Path):
    project, source_id = _project_with_input(tmp_path)
    output = project / "data" / "derived" / "dft" / "parsed-result.json"
    output.parent.mkdir(parents=True)
    output.write_text('{"energy_hartree": -1.25}\n', encoding="utf-8")

    derived = register_derived_artifact(
        project,
        output,
        source_artifact_ids=[source_id],
        format_id="json_records",
        parser_id="synthetic-parser",
        parser_version="1.0",
        parse_status="parsed",
        provenance={
            "operation_id": "dft.artifact.read",
            "operation_version": "1.0.0",
            "parameters": {"fixture": True},
        },
    )

    assert derived["sha256"] == _sha(output)
    assert derived["format_id"] == "json_records"
    assert derived["artifact"]["custody_class"] == "generated"
    assert derived["artifact"]["parent_artifact_ids"] == [source_id]
    assert resolve_artifact_path(project, derived["artifact_id"]) == output.resolve()

    created = create_dft_analysis_run_from_project(
        project_root=str(project),
        input_artifact_ids=[source_id],
        output_artifacts=[derived],
        operation_id="dft.analysis.synthetic",
        operation_version="1.0.0",
        parameters={"fixture": True},
        software={"data-analysis": "0.1.0"},
        status="completed",
        parser_id="synthetic-parser",
        parser_version="1.0",
    )
    run = created["analysis_run"]
    assert run["output_artifact_ids"] == [derived["artifact_id"]]
    assert run["output_hashes"][derived["artifact_id"]] == derived["sha256"]
    assert Path(created["record_path"]).is_file()

    events = (project / "registry" / "events" / "events.jsonl").read_text(encoding="utf-8").splitlines()
    assert any(
        json.loads(line).get("artifact_id") == derived["artifact_id"]
        and json.loads(line).get("artifact_kind") == "derived"
        for line in events
    )


def test_resolver_rechecks_sha256_and_rejects_tampering(tmp_path: Path):
    project, source_id = _project_with_input(tmp_path)
    output = project / "data" / "derived" / "parsed.json"
    output.parent.mkdir(parents=True)
    output.write_text('{"parsed": true}\n', encoding="utf-8")
    derived = register_derived_artifact(
        project, output, source_artifact_ids=[source_id], format_id="json_records"
    )

    assert resolve_artifact_path(project, derived["artifact_id"]) == output.resolve()
    output.write_text('{"parsed": truX}\n', encoding="utf-8")
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        resolve_artifact_path(project, derived["artifact_id"])


def test_registration_requires_a_real_persisted_file_under_data_derived(tmp_path: Path):
    project, source_id = _project_with_input(tmp_path)
    with pytest.raises(FileNotFoundError):
        register_derived_artifact(
            project,
            project / "data" / "derived" / "not-yet-written.json",
            source_artifact_ids=[source_id],
        )

    elsewhere = project / "results" / "parsed.json"
    elsewhere.parent.mkdir(parents=True)
    elsewhere.write_text('{"parsed": true}\n', encoding="utf-8")
    with pytest.raises(ValueError, match="under project data/derived"):
        register_derived_artifact(project, elsewhere, source_artifact_ids=[source_id])


def test_registration_requires_registered_source_artifacts(tmp_path: Path):
    project = tmp_path / "project"
    output = project / "data" / "derived" / "parsed.json"
    output.parent.mkdir(parents=True)
    output.write_text('{"parsed": true}\n', encoding="utf-8")
    with pytest.raises(FileNotFoundError, match="registered Artifact record not found"):
        register_derived_artifact(
            project, output, source_artifact_ids=["ART-NOT-REGISTERED"]
        )


def test_project_analysis_run_rejects_unregistered_or_tampered_output_artifacts(tmp_path: Path):
    project, source_id = _project_with_input(tmp_path)
    output = project / "data" / "derived" / "dft" / "partial-result.json"
    output.parent.mkdir(parents=True)
    output.write_text('{"status": "partial"}\\n', encoding="utf-8")
    derived = register_derived_artifact(
        project,
        output,
        source_artifact_ids=[source_id],
        format_id="json_records",
        source_class="other",
        parser_id="synthetic-parser",
        parser_version="1.0",
        parse_status="partial",
        parse_assurance="structurally_validated",
        warnings=["Synthetic truncated output fixture"],
        limitations=["Output ended before a normal-termination marker."],
        provenance={"fixture": "truncated-output"},
    )

    common = {
        "project_root": str(project),
        "input_artifact_ids": [source_id],
        "operation_id": "dft.provenance.package",
        "operation_version": "1.0.0",
        "parameters": {"fixture": "truncated"},
        "software": {"data-analysis": "0.1.0"},
        "status": "partial",
        "parser_id": "synthetic-parser",
        "parser_version": "1.0",
        "warnings": ["Synthetic truncated output fixture"],
        "qc_status": "blocked",
    }

    with pytest.raises(FileNotFoundError, match="registered Artifact record not found"):
        create_dft_analysis_run_from_project(
            **common,
            output_artifacts=[{
                "artifact_id": "ART-NOT-REGISTERED",
                "sha256": hashlib.sha256(b"forged output").hexdigest(),
                "role": "dft_result",
            }],
        )

    forged = {**derived, "sha256": hashlib.sha256(b"forged output").hexdigest()}
    with pytest.raises(ValueError, match="output Artifact SHA-256 mismatch"):
        create_dft_analysis_run_from_project(**common, output_artifacts=[forged])

    created = create_dft_analysis_run_from_project(**common, output_artifacts=[derived])
    run = created["analysis_run"]
    assert run["status"] == "partial"
    assert run["output_artifact_ids"] == [derived["artifact_id"]]
    assert run["output_hashes"][derived["artifact_id"]] == derived["sha256"]
    assert run["dft_provenance"]["qc_status"] == "blocked"
    stored_artifact = json.loads(
        (project / "registry" / "artifacts" / f"{derived['artifact_id']}.json").read_text(encoding="utf-8")
    )
    assert stored_artifact["parse_status"] == "partial"
    assert "Output ended before a normal-termination marker." in stored_artifact["limitations"]
    assert json.loads(Path(created["record_path"]).read_text(encoding="utf-8"))["output_hashes"] == run["output_hashes"]

    output.write_text('{"energy_hartree": -9.99}\\n', encoding="utf-8")
    with pytest.raises(ValueError, match="registered Artifact SHA-256 mismatch"):
        create_dft_analysis_run_from_project(**common, output_artifacts=[derived])
