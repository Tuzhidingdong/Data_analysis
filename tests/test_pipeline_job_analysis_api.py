from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from data_analysis import pipeline_api as api


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _reference():
    return {
        "job_record_id": "JOBREC-1",
        "scheduler_job_id": "slurm-42",
        "workflow_run_id": "WF-1",
        "project_run_id": "PRUN-1",
        "task_id": "TASK-1",
        "stage_id": "STAGE-1",
        "backend_id": "slurm",
    }


def _members():
    ref = _reference()
    return [
        {
            "artifact_id": "ART-INP", "sha256": _sha("input"), "format_id": "cp2k_input",
            "role": "cp2k_input", "size_bytes": 5, "parent_artifact_ids": [],
            "direction": "input", "job_reference": ref,
        },
        {
            "artifact_id": "ART-XYZ", "sha256": _sha("xyz"), "format_id": "xyz_trajectory",
            "role": "position_trajectory", "size_bytes": 3, "parent_artifact_ids": [],
            "direction": "output", "job_reference": ref,
        },
    ]


def _request():
    members = sorted(_members(), key=lambda item: (item["direction"], item["role"], item["artifact_id"]))
    manifest = {"schema_version": "1.0.0", "job_reference": _reference(), "artifacts": members}
    canonical = json.dumps(manifest, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    manifest_sha = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    return {
        "contract_id": "pipeline-job-analysis", "contract_version": "1.0.0",
        "request_id": "REQ-1", "project_run_id": "PRUN-1", "workflow_run_id": "WF-1",
        "task_id": "TASK-1", "stage_id": "STAGE-1", "job_reference": _reference(),
        "job_artifacts": _members(), "job_artifact_manifest_sha256": manifest_sha,
        # Position trajectories are scheduler outputs but may be selected analysis inputs.
        "selected_input_artifact_ids": ["ART-XYZ", "ART-INP"],
        "producer_provenance": {
            "pipeline_repository": "Tuzhidingdong/Computation--pipeline",
            "pipeline_branch": "feat/job-record-artifact-manifest-20261130",
            "pipeline_commit": "a" * 40,
            "job_record_schema_version": "1.0.0",
            "project_run_id": "PRUN-1",
            # Project Manifest SHA is deliberately distinct from the Job Artifact Manifest SHA.
            "manifest_sha256": _sha("project-manifest"),
            "source_document_sha256": _sha("source-docx"),
            "calculation_plan_id": "PLAN-1", "calculation_plan_sha256": _sha("plan"),
            "model_artifact_id": "MODEL-1", "model_artifact_sha256": _sha("model"),
        },
        "operation_id": "md.rdf", "operation_version": "1.0.0",
        "parameters": {"selection_a": "all", "selection_b": "all", "range_angstrom": [0.1, 4.0]},
        "confirmed_metadata": {}, "idempotency_key": "idem-1",
        "output_policy": {"persist_derived_artifacts": True, "create_evidence_package": True},
    }


def test_manifest_matches_pipeline_canonicalization_and_keeps_two_manifest_hashes_separate():
    request = _request()
    manifest, digest, identity = api._manifest(request)
    producer = api._validate_producer(request, identity["job_reference"], digest)
    assert digest == request["job_artifact_manifest_sha256"]
    assert producer["manifest_sha256"] != digest
    assert producer["project_run_id"] == "PRUN-1"
    assert [item["artifact_id"] for item in manifest["artifacts"]] == ["ART-INP", "ART-XYZ"]


def test_manifest_id_is_optional_but_source_sha_conflict_blocks():
    request = _request()
    _, digest, identity = api._manifest(request)
    producer = api._validate_producer(request, identity["job_reference"], digest)
    assert "manifest_id" not in producer
    request["producer_provenance"]["project_manifest_source_document_sha256"] = _sha("different-docx")
    with pytest.raises(api.PipelineJobAnalysisError) as error:
        api._validate_producer(request, identity["job_reference"], digest)
    assert error.value.code == "METADATA_SOURCE_CONFLICT"


def test_manifest_digest_tampering_is_rejected():
    request = _request()
    request["job_artifact_manifest_sha256"] = "0" * 64
    with pytest.raises(api.PipelineJobAnalysisError) as error:
        api._manifest(request)
    assert error.value.code == "ARTIFACT_SHA_MISMATCH"


def test_selected_ids_must_be_unique_manifest_members():
    request = _request()
    request["selected_input_artifact_ids"] = ["ART-XYZ", "ART-XYZ"]
    with pytest.raises(api.PipelineJobAnalysisError) as error:
        api._manifest(request)
    assert error.value.code == "MISSING_ARTIFACT"


def test_all_members_are_re_resolved_and_registry_job_identity_is_checked(tmp_path: Path, monkeypatch):
    members = _members()
    paths = {}
    records = {}
    for member, value in zip(members, ("input", "xyz")):
        path = tmp_path / member["artifact_id"]
        path.write_text(value, encoding="utf-8")
        paths[member["artifact_id"]] = path
        records[member["artifact_id"]] = {
            "artifact_id": member["artifact_id"], "sha256": member["sha256"],
            "size_bytes": member["size_bytes"], "format_id": member["format_id"],
            "parent_artifact_ids": [], "job_reference": _reference(),
        }
    monkeypatch.setattr(api, "load_artifact_record", lambda root, aid: records[aid])
    monkeypatch.setattr(api, "resolve_artifact_path", lambda root, aid: paths[aid])
    verified = api._verify_registry_members(tmp_path, members, _reference())
    assert {item["artifact_id"] for item in verified} == {"ART-INP", "ART-XYZ"}
    records["ART-XYZ"]["job_reference"] = {**_reference(), "job_record_id": "OTHER-JOB"}
    with pytest.raises(api.PipelineJobAnalysisError) as error:
        api._verify_registry_members(tmp_path, members, _reference())
    assert error.value.code == "CROSS_JOB_ARTIFACT"


def test_registered_size_and_sha_are_verified(tmp_path: Path, monkeypatch):
    member = _members()[0]
    path = tmp_path / "input"
    path.write_text("input", encoding="utf-8")
    monkeypatch.setattr(api, "load_artifact_record", lambda root, aid: {
        "artifact_id": aid, "sha256": member["sha256"], "size_bytes": 99,
        "format_id": "cp2k_input", "parent_artifact_ids": [], "job_reference": _reference(),
    })
    monkeypatch.setattr(api, "resolve_artifact_path", lambda root, aid: path)
    with pytest.raises(api.PipelineJobAnalysisError) as error:
        api._verify_registry_members(tmp_path, [member], _reference())
    assert error.value.code == "ARTIFACT_SIZE_MISMATCH"


def test_idempotency_key_fingerprint_conflict_is_not_overwritten(tmp_path: Path):
    folder = tmp_path / "registry" / "analysis_runs"
    folder.mkdir(parents=True)
    run = {"job_scoped_provenance": {
        "job_record_id": "JOBREC-1", "idempotency_key": "same-key",
        "request_fingerprint": "a" * 64,
    }}
    (folder / "run.json").write_text(json.dumps(run), encoding="utf-8")
    assert api._existing_run(tmp_path, job_record_id="JOBREC-1", key="same-key", fingerprint="a" * 64).name == "run.json"
    with pytest.raises(api.PipelineJobAnalysisError) as error:
        api._existing_run(tmp_path, job_record_id="JOBREC-1", key="same-key", fingerprint="b" * 64)
    assert error.value.code == "IDEMPOTENCY_CONFLICT"


def test_missing_project_manifest_id_is_not_a_readiness_gate():
    request = _request()
    request["producer_provenance"].pop("manifest_id", None)
    _, digest, identity = api._manifest(request)
    assert api._validate_producer(request, identity["job_reference"], digest)["manifest_sha256"] == _sha("project-manifest")


def test_request_fingerprint_ignores_envelope_request_id_but_tracks_scope_and_parameters():
    request = _request()
    _, digest, identity = api._manifest(request)
    producer = api._validate_producer(request, identity["job_reference"], digest)
    scope = api._scope(request, {"job_reference": identity["job_reference"], "artifacts": identity["members"]}, digest, producer)
    first = api._fingerprint(request, scope)
    retry = dict(request)
    retry["request_id"] = "REQ-RETRY-2"
    retry_scope = dict(scope)
    retry_scope["request_id"] = retry["request_id"]
    assert api._fingerprint(retry, retry_scope) == first
    retry["parameters"] = {**request["parameters"], "nbins": 101}
    assert api._fingerprint(retry, retry_scope) != first


def test_request_and_response_json_schemas_accept_valid_contract_and_reject_missing_lineage(tmp_path):
    from jsonschema import ValidationError, validate

    schema_dir = Path(__file__).parents[1] / "schemas"
    request_schema = json.loads((schema_dir / "pipeline_job_analysis_request.schema.json").read_text(encoding="utf-8"))
    response_schema = json.loads((schema_dir / "pipeline_job_analysis_response.schema.json").read_text(encoding="utf-8"))
    request = _request()
    validate(request, request_schema)

    invalid = json.loads(json.dumps(request))
    invalid["producer_provenance"].pop("model_artifact_sha256")
    with pytest.raises(ValidationError):
        validate(invalid, request_schema)

    response = api._response_base({}, status="blocked", blockers=[
        {"code": "METADATA_AMBIGUITY", "message": "invalid request"}
    ])
    validate(response, response_schema)


def test_public_api_rejects_unregistered_operation_without_fallback(tmp_path):
    response = api.run_job_analysis({"contract_id": "wrong", "contract_version": "1.0.0"}, project_root=tmp_path)
    assert response["status"] == "blocked"
    assert response["blocking_reasons"][0]["code"] == "METADATA_SOURCE_CONFLICT"


def test_dft_provenance_operation_uses_one_existing_dispatcher(monkeypatch):
    from data_analysis import dft_operations

    captured = {}

    def fake_create(**kwargs):
        captured.update(kwargs)
        return {"record_path": "registry/analysis_runs/dft.json", "analysis_run": {"analysis_run_id": "DFT-1"}}

    monkeypatch.setattr(dft_operations, "create_dft_analysis_run_from_project", fake_create)
    result = dft_operations.run_dft_operation(
        "dft.provenance.package",
        project_root="project",
        input_artifact_ids=["IN-1"],
        output_artifacts=[{"artifact_id": "OUT-1", "sha256": "a" * 64, "role": "cp2k_output"}],
    )
    assert result["status"] == "completed"
    assert captured["operation_id"] == "dft.provenance.package"
    assert captured["input_artifact_ids"] == ["IN-1"]


def test_derived_json_writer_reuses_identical_output_but_never_overwrites(tmp_path: Path):
    target = api._write_json_new(tmp_path, "data/derived/pipeline_job_analysis/test.json", {"value": 1})
    assert target.read_text(encoding="utf-8").endswith("\n")
    assert api._write_json_new(tmp_path, "data/derived/pipeline_job_analysis/test.json", {"value": 1}) == target
    with pytest.raises(api.PipelineJobAnalysisError) as error:
        api._write_json_new(tmp_path, "data/derived/pipeline_job_analysis/test.json", {"value": 2})
    assert error.value.code == "IDEMPOTENCY_CONFLICT"


def test_derived_artifact_registration_reuses_verified_prior_record(tmp_path: Path, monkeypatch):
    relative = "data/derived/pipeline_job_analysis/fingerprint/result.json"
    path = tmp_path / relative
    path.parent.mkdir(parents=True)
    path.write_text('{"value":1}\n', encoding="utf-8")
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    registry = tmp_path / "registry" / "artifacts"
    registry.mkdir(parents=True)
    (registry / "DERIVED-1.json").write_text(json.dumps({
        "artifact_id": "DERIVED-1", "sha256": digest, "size_bytes": path.stat().st_size,
        "format_id": "json_records", "parent_artifact_ids": ["SOURCE-1"],
        "stored_relative_path": relative,
        "provenance": {"pipeline_job_analysis": {"request_fingerprint": "a" * 64}},
    }), encoding="utf-8")
    monkeypatch.setattr(api, "resolve_artifact_path", lambda root, artifact_id: path)
    monkeypatch.setattr(api, "register_derived_artifact", lambda *args, **kwargs: pytest.fail("must reuse existing Artifact"))
    result = api._register_derived_once(
        tmp_path, path, source_artifact_ids=["SOURCE-1"], format_id="json_records",
        provenance={"pipeline_job_analysis": {"request_fingerprint": "a" * 64}},
    )
    assert result["artifact_id"] == "DERIVED-1"
    assert result["sha256"] == digest


def test_public_response_uses_pipeline_caller_v1_0_0_field_names():
    request = _request()
    base = api._response_base(request, status="blocked", blockers=[])
    assert "consumed_input_artifacts" in base
    assert base["operation"] == {
        "operation_id": "md.rdf",
        "operation_version": "1.0.0",
        "effective_parameters": {},
    }
    assert "input_artifacts" in base  # retained as a backward-compatible alias


def test_pipeline_caller_v1_0_0_producer_names_and_output_policy_are_required():
    from jsonschema import ValidationError, validate

    schema_dir = Path(__file__).parents[1] / "schemas"
    schema = json.loads((schema_dir / "pipeline_job_analysis_request.schema.json").read_text(encoding="utf-8"))
    request = _request()
    validate(request, schema)
    invalid = json.loads(json.dumps(request))
    invalid["producer_provenance"]["pipeline_commit_sha"] = invalid["producer_provenance"].pop("pipeline_commit")
    invalid["producer_provenance"]["pipeline_commit_sha"] = "a" * 40
    with pytest.raises(ValidationError):
        validate(invalid, schema)
    invalid = json.loads(json.dumps(request))
    invalid["output_policy"] = {"derived_artifacts": True, "evidence_package": True}
    with pytest.raises(ValidationError):
        validate(invalid, schema)


def test_idempotent_restore_response_uses_same_pipeline_caller_fields(tmp_path: Path, monkeypatch):
    scope = {
        "job_record_id": "JOBREC-1",
        "job_artifacts": [
            {"artifact_id": "IN-1", "format_id": "cp2k_input", "role": "cp2k_input"},
        ],
    }
    run_path = tmp_path / "registry" / "analysis_runs" / "run.json"
    run_path.parent.mkdir(parents=True)
    run = {
        "analysis_run_id": "RUN-1",
        "input_artifact_ids": ["IN-1"],
        "input_hashes": {"IN-1": "a" * 64},
        "output_artifact_ids": [],
        "parameters": {"temperature": 300},
        "software": {"Data_analysis": "1.0.0"},
        "qc_status": "not_assessed",
        "warnings": [],
        "job_scoped_provenance": {"derived_artifact_ids": []},
    }
    run_path.write_text(json.dumps(run), encoding="utf-8")
    artifact_root = tmp_path / "registry" / "artifacts"
    artifact_root.mkdir(parents=True)
    evidence_path = tmp_path / "data" / "evidence.json"
    evidence_path.parent.mkdir(parents=True)
    evidence_payload = {"evidence_package_id": "EVID-1", "schema_version": "1.0.0", "contract_id": "evidence", "contract_version": "1.0.0"}
    evidence_path.write_text(json.dumps(evidence_payload), encoding="utf-8")
    (artifact_root / "EVID-ART.json").write_text(json.dumps({
        "artifact_id": "EVID-ART", "format_id": "json_records", "stored_relative_path": "data/evidence.json",
        "parent_artifact_ids": ["IN-1"], "provenance": {"evidence_package_id": "EVID-1",
        "pipeline_job_analysis": {"job_record_id": "JOBREC-1", "request_fingerprint": "b" * 64}},
    }), encoding="utf-8")
    monkeypatch.setattr(api, "resolve_artifact_path", lambda root, aid: evidence_path)
    response = api._restore_response(
        tmp_path, run_path,
        {"request_id": "REQ-1", "project_run_id": "PRUN-1", "workflow_run_id": "WF-1",
         "task_id": "TASK-1", "stage_id": "STAGE-1", "job_reference": {"job_record_id": "JOBREC-1"},
         "job_artifact_manifest_sha256": "c" * 64, "operation_id": "md.rdf", "operation_version": "1.0.0"},
        scope, "b" * 64,
    )
    assert response["status"] == "completed"
    assert response["consumed_input_artifacts"][0]["artifact_id"] == "IN-1"
    assert response["operation"]["operation_id"] == "md.rdf"
    assert response["operation"]["effective_parameters"] == {"temperature": 300}


def _scf_request(project: Path, tmp_path: Path):
    from data_analysis.register import register_inputs

    incoming = tmp_path / "scf-incoming"
    incoming.mkdir()
    source = incoming / "pipeline-scf.out"
    source.write_text(
        "CP2K| version string: CP2K version 2025.2\n"
        "GLOBAL| Run type ENERGY\n"
        "PROGRAM STARTED AT fixture\n"
        "SCF WAVEFUNCTION OPTIMIZATION\n"
        "  Step     Update method      Time    Convergence         Total energy    Change\n"
        "     1 OT DIIS    0.10E+00  1.0E-04  -10.0000000000 -1.00E+01\n"
        "     2 OT DIIS    0.10E+00  1.0E-05  -10.1000000000 -1.00E-01\n"
        "*** SCF run converged in 2 steps ***\n"
        "ENERGY| Total FORCE_EVAL ( QS ) energy [hartree] -10.1\n"
        "PROGRAM ENDED AT fixture\n",
        encoding="utf-8",
    )
    manifest = register_inputs(project, source, source_class="computational_output")
    source_id = manifest["artifact_ids"][0]
    record_path = project / "registry" / "artifacts" / f"{source_id}.json"
    record = json.loads(record_path.read_text(encoding="utf-8"))
    reference = _reference()
    record["semantic_role"] = "cp2k_output"
    record["direction"] = "input"
    record["job_reference"] = reference
    record_path.write_text(
        json.dumps(record, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
        encoding="utf-8",
    )

    member = {
        "artifact_id": source_id,
        "sha256": record["sha256"],
        "format_id": record["format_id"],
        "role": "cp2k_output",
        "size_bytes": record["size_bytes"],
        "parent_artifact_ids": [],
        "direction": "input",
        "job_reference": reference,
    }
    job_manifest = {
        "schema_version": "1.0.0",
        "job_reference": reference,
        "artifacts": [member],
    }
    canonical = json.dumps(
        job_manifest, ensure_ascii=False, sort_keys=True,
        separators=(",", ":"), allow_nan=False,
    )
    request = _request()
    request.update({
        "job_reference": reference,
        "job_artifacts": [member],
        "job_artifact_manifest_sha256": hashlib.sha256(canonical.encode("utf-8")).hexdigest(),
        "selected_input_artifact_ids": [source_id],
        "operation_id": "dft.scf.convergence.plot",
        "operation_version": "1.0.0",
        "parameters": {"dpi": 180},
        "idempotency_key": f"scf-{source_id}",
        "request_id": f"SCF-{source_id}",
    })
    return source_id, request


def test_scf_job_api_rejects_selected_artifact_outside_manifest(tmp_path: Path):
    project = tmp_path / "project"
    project.mkdir()
    _, request = _scf_request(project, tmp_path)
    request["selected_input_artifact_ids"] = ["ART-NOT-IN-MANIFEST"]

    response = api.run_job_analysis(request, project_root=project)
    assert response["status"] == "blocked"
    assert response["blocking_reasons"][0]["code"] == "MISSING_ARTIFACT"


@pytest.mark.parametrize(
    ("operation_status", "expected_code"),
    [
        ("insufficient_data", "INSUFFICIENT_DATA"),
        ("operation_unavailable", "OPERATION_UNAVAILABLE"),
        ("output_conflict", "OUTPUT_CONFLICT"),
        ("unsupported_format", "UNSUPPORTED_FORMAT"),
        ("parse_failed", "PARSE_FAILURE"),
    ],
)
def test_scf_job_api_preserves_operation_status_and_diagnostics(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
    operation_status: str, expected_code: str,
):
    from data_analysis import dft_operations

    project = tmp_path / "project"
    project.mkdir()
    source_id, request = _scf_request(project, tmp_path)

    monkeypatch.setattr(
        dft_operations, "run_dft_operation",
        lambda *args, **kwargs: {
            "status": operation_status,
            "error": f"fixture error for {operation_status}",
        },
    )
    response = api.run_job_analysis(request, project_root=project)
    assert response["status"] == "blocked"
    blocker = response["blocking_reasons"][0]
    assert blocker["code"] == expected_code
    assert blocker["details"]["operation_status"] == operation_status
    assert blocker["details"]["source_artifact_id"] == source_id
    assert blocker["details"]["operation_error"] == f"fixture error for {operation_status}"


def test_scf_job_api_returns_scoped_derived_artifacts_and_evidence(tmp_path: Path):
    pytest.importorskip("matplotlib")
    from data_analysis import artifact_store

    project = tmp_path / "project"
    project.mkdir()
    source_id, request = _scf_request(project, tmp_path)
    response = api.run_job_analysis(request, project_root=project)

    assert response["status"] == "completed"
    assert [item["artifact_id"] for item in response["consumed_input_artifacts"]] == [source_id]
    assert response["analysis_run_id"]
    assert response["evidence_package"]["artifact_id"]
    derived = response["derived_artifacts"]
    assert {item["format_id"] for item in derived} == {"json_records", "png_image"}
    assert any(item["role"] == "evidence_package" for item in derived)
    assert all(source_id in item["parent_artifact_ids"] for item in derived)

    run_path = project / response["analysis_run_locator"]
    run = json.loads(run_path.read_text(encoding="utf-8"))
    job_scope = run["job_scoped_provenance"]
    assert job_scope["job_record_id"] == request["job_reference"]["job_record_id"]
    assert job_scope["request_fingerprint"]

    for item in derived:
        record = artifact_store.load_artifact_record(project, item["artifact_id"])
        assert record["provenance"]["pipeline_job_analysis"]["job_record_id"] == job_scope["job_record_id"]
        assert record["provenance"]["pipeline_job_analysis"]["request_fingerprint"] == job_scope["request_fingerprint"]
        resolved = artifact_store.resolve_artifact_path(project, item["artifact_id"])
        assert resolved.is_file()


def _request_with_job_members(members, selected_ids):
    request = _request()
    reference = _reference()
    normalized = []
    for member in members:
        normalized.append({**member, "job_reference": reference})
    manifest = {
        "schema_version": "1.0.0",
        "job_reference": reference,
        "artifacts": sorted(normalized, key=lambda item: (item["direction"], item["role"], item["artifact_id"])),
    }
    canonical = json.dumps(manifest, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    request.update({
        "job_reference": reference,
        "job_artifacts": normalized,
        "job_artifact_manifest_sha256": hashlib.sha256(canonical.encode("utf-8")).hexdigest(),
        "selected_input_artifact_ids": selected_ids,
    })
    return request


@pytest.mark.parametrize(
    ("role", "format_id", "operation_id"),
    [
        ("pdos", "cp2k_pdos", "dft.pdos.plot"),
        ("volumetric_field", "gaussian_cube", "dft.cube.read"),
        ("volumetric_field", "dft_cube_volume_npy", "dft.cube.slice.plot"),
        ("volumetric_metadata", "dft_cube_volume_metadata", "dft.cube.slice.plot"),
    ],
)
def test_pipeline_manifest_accepts_explicit_dft_visualization_roles(role, format_id, operation_id):
    member = {
        "artifact_id": f"ART-{role}-{format_id}",
        "sha256": _sha(role + format_id),
        "format_id": format_id,
        "role": role,
        "size_bytes": 10,
        "parent_artifact_ids": [],
        "direction": "input",
    }
    request = _request_with_job_members([member], [member["artifact_id"]])
    request["operation_id"] = operation_id
    manifest, digest, identity = api._manifest(request)
    assert digest == request["job_artifact_manifest_sha256"]
    assert identity["selected_members"][0]["role"] == role
    assert manifest["artifacts"][0]["format_id"] == format_id


def test_pipeline_manifest_rejects_cube_role_format_mismatch():
    member = {
        "artifact_id": "ART-BAD-CUBE",
        "sha256": _sha("bad-cube"),
        "format_id": "cp2k_output",
        "role": "volumetric_field",
        "size_bytes": 10,
        "parent_artifact_ids": [],
        "direction": "input",
    }
    request = _request_with_job_members([member], [member["artifact_id"]])
    with pytest.raises(api.PipelineJobAnalysisError) as error:
        api._manifest(request)
    assert error.value.code == "ROLE_MISMATCH"


def _job_request_from_members(members, selected_ids, operation_id, parameters, *, job_suffix):
    reference = _reference()
    reference = {
        **reference,
        "job_record_id": f"JOBREC-{job_suffix}",
        "scheduler_job_id": f"slurm-{job_suffix}",
        "task_id": f"TASK-{job_suffix}",
        "stage_id": f"STAGE-{job_suffix}",
    }
    normalized = [
        {
            **member,
            "parent_artifact_ids": sorted(member["parent_artifact_ids"]),
            "job_reference": reference,
        }
        for member in members
    ]
    manifest = {
        "schema_version": "1.0.0",
        "job_reference": reference,
        "artifacts": sorted(normalized, key=lambda item: (item["direction"], item["role"], item["artifact_id"])),
    }
    canonical = json.dumps(manifest, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    request = _request()
    request.update({
        "request_id": f"REQ-{job_suffix}",
        "task_id": reference["task_id"],
        "stage_id": reference["stage_id"],
        "workflow_run_id": reference["workflow_run_id"],
        "project_run_id": reference["project_run_id"],
        "job_reference": reference,
        "job_artifacts": normalized,
        "job_artifact_manifest_sha256": hashlib.sha256(canonical.encode("utf-8")).hexdigest(),
        "selected_input_artifact_ids": selected_ids,
        "operation_id": operation_id,
        "operation_version": "1.0.0",
        "parameters": parameters,
        "idempotency_key": f"idem-{job_suffix}",
    })
    return request


def _register_job_cube_density_pair(project, incoming, name, values, atoms, *, role):
    from data_analysis.cp2k_cube import read_cube_artifact
    from data_analysis.register import register_inputs

    incoming.mkdir(parents=True, exist_ok=True)
    source = incoming / f"{name}.cube"
    lines = [
        "synthetic Cube for Pipeline Job density output isolation",
        "OUTER LOOP: X, MIDDLE LOOP: Y, INNER LOOP: Z",
        f"{len(atoms)} 0.0 0.0 0.0",
        "2 1.0 0.0 0.0",
        "2 0.0 1.0 0.0",
        "2 0.0 0.0 1.0",
    ]
    lines.extend(
        f"{number} 0.0 {position[0]} {position[1]} {position[2]}"
        for number, position in atoms
    )
    flat = list(values.ravel(order="C"))
    lines.extend(
        " ".join(f"{value:.12e}" for value in flat[offset:offset + 6])
        for offset in range(0, len(flat), 6)
    )
    source.write_text("\n".join(lines) + "\n", encoding="ascii")
    registered = register_inputs(project, source, source_class="computational_output")
    parsed = read_cube_artifact(
        project,
        registered["artifact_ids"][0],
        field_role="electron_density",
        field_name="electron_density",
        field_unit="e/bohr^3",
    )
    pair = []
    for artifact_id, semantic_role in (
        (parsed["data"]["volume_artifact_id"], "volumetric_field"),
        (parsed["data"]["metadata_artifact_id"], "volumetric_metadata"),
    ):
        record_path = project / "registry" / "artifacts" / f"{artifact_id}.json"
        record = json.loads(record_path.read_text(encoding="utf-8"))
        record["semantic_role"] = semantic_role
        record["direction"] = "input"
        record.pop("job_reference", None)
        record_path.write_text(
            json.dumps(record, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
            encoding="utf-8",
        )
        artifact_path = api.resolve_artifact_path(project, artifact_id)
        pair.append({
            "artifact_id": artifact_id,
            "sha256": api.sha256_file(artifact_path),
            "format_id": record["format_id"],
            "role": semantic_role,
            "size_bytes": artifact_path.stat().st_size,
            "parent_artifact_ids": list(record.get("parent_artifact_ids") or []),
            "direction": "input",
        })
    return pair


def _assert_artifacts_confined_to_job_scope(project, response, expected_subdir):
    fingerprint = response["provenance"]["request_fingerprint"]
    expected = (
        project / "data" / "derived" / "pipeline_job_analysis"
        / fingerprint / expected_subdir
    ).resolve()
    run_path = project / response["analysis_run_locator"]
    run = json.loads(run_path.read_text(encoding="utf-8"))
    for artifact_id in run["output_artifact_ids"]:
        record = api.load_artifact_record(project, artifact_id)
        output_path = api.resolve_artifact_path(project, artifact_id)
        assert output_path.parent.resolve() == expected
        assert record["provenance"]["pipeline_job_analysis"]["request_fingerprint"] == fingerprint


def test_job_cube_output_rejects_windows_junction_to_sibling_job_without_writes(tmp_path: Path):
    import os
    import subprocess

    if os.name != "nt" or not hasattr(Path, "is_junction"):
        pytest.skip("Windows Python 3.12 directory Junction regression")

    project = tmp_path / "project"
    jobs_root = project / "data" / "derived" / "pipeline_job_analysis"
    fingerprint = "a" * 64
    sibling_job = jobs_root / ("b" * 64)
    sibling_output = sibling_job / "cube_isosurface"
    sibling_output.mkdir(parents=True)
    sentinel = sibling_output / "sentinel.txt"
    sentinel.write_bytes(b"do-not-modify")
    before = {
        path.relative_to(sibling_job): path.read_bytes()
        for path in sibling_job.rglob("*")
        if path.is_file()
    }

    junction = jobs_root / fingerprint
    created = subprocess.run(
        ["cmd.exe", "/c", "mklink", "/J", str(junction), str(sibling_job)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert created.returncode == 0, created.stdout + created.stderr
    try:
        assert junction.is_junction()
        with pytest.raises(api.PipelineJobAnalysisError) as caught:
            with api._job_cube_output_dir(project, fingerprint, "cube_isosurface"):
                pytest.fail("a pre-existing Junction must be rejected before yielding")
        assert caught.value.code == "CROSS_JOB_ARTIFACT"
        after = {
            path.relative_to(sibling_job): path.read_bytes()
            for path in sibling_job.rglob("*")
            if path.is_file()
        }
        assert after == before
        assert sentinel.read_bytes() == b"do-not-modify"
    finally:
        junction.rmdir()


def test_job_cube_isosurface_ignores_caller_output_dir_and_stays_in_current_job(tmp_path: Path):
    pytest.importorskip("ase")
    pytest.importorskip("plotly")
    import numpy as np

    project = tmp_path / "project"
    project.mkdir()
    pair = _register_job_cube_density_pair(
        project, tmp_path / "incoming-iso", "ab",
        np.linspace(1.0, 3.0, 8).reshape((2, 2, 2)),
        [(1, (0.0, 0.0, 0.0)), (8, (1.0, 0.0, 0.0))],
        role="AB",
    )
    hostile = project / "data" / "derived" / "pipeline_job_analysis" / "OTHER-JOB" / "cube_isosurface"
    request = _job_request_from_members(
        pair, [item["artifact_id"] for item in pair],
        "dft.cube.isosurface.plot",
        {"iso_value": 1.5, "output_dir": str(hostile)},
        job_suffix="CUBE-ISO-OUTPUT-ISOLATION",
    )
    response = api.run_job_analysis(request, project_root=project)
    assert response["status"] == "completed", response["blocking_reasons"]
    _assert_artifacts_confined_to_job_scope(project, response, "cube_isosurface")
    assert not hostile.exists()


def test_job_cube_density_difference_ignores_caller_output_dir_and_stays_in_current_job(tmp_path: Path):
    pytest.importorskip("ase")
    import numpy as np

    project = tmp_path / "project"
    project.mkdir()
    delta = np.linspace(-0.5, 0.5, 8).reshape((2, 2, 2))
    ab_pair = _register_job_cube_density_pair(
        project, tmp_path / "incoming-ab", "ab", 2.0 + delta,
        [(1, (0.0, 0.0, 0.0)), (8, (1.0, 0.0, 0.0))],
        role="AB",
    )
    a_pair = _register_job_cube_density_pair(
        project, tmp_path / "incoming-a", "a", np.ones((2, 2, 2)),
        [(1, (0.0, 0.0, 0.0))],
        role="A",
    )
    b_pair = _register_job_cube_density_pair(
        project, tmp_path / "incoming-b", "b", np.ones((2, 2, 2)),
        [(8, (1.0, 0.0, 0.0))],
        role="B",
    )
    pairs = [*ab_pair, *a_pair, *b_pair]
    ids = [item["artifact_id"] for item in pairs]
    hostile = project / "data" / "derived" / "pipeline_job_analysis" / "OTHER-JOB" / "cube_density_difference"
    request = _job_request_from_members(
        pairs,
        ids,
        "dft.cube.charge_density_difference",
        {
            "ab_volume_artifact_id": ab_pair[0]["artifact_id"],
            "ab_metadata_artifact_id": ab_pair[1]["artifact_id"],
            "a_volume_artifact_id": a_pair[0]["artifact_id"],
            "a_metadata_artifact_id": a_pair[1]["artifact_id"],
            "b_volume_artifact_id": b_pair[0]["artifact_id"],
            "b_metadata_artifact_id": b_pair[1]["artifact_id"],
            "calculation_context": {
                "engine": "CP2K",
                "functional": "PBE",
                "basis_set": "DZVP-MOLOPT-SR",
                "pseudopotential": "GTH-PBE",
                "charge_spin": "charge=0; multiplicity=1",
                "density_type": "electron_density",
                "density_definition": "TOTAL_DENSITY",
                "geometry_policy": "frozen_AB_geometry",
                "fragment_basis_policy": "ghost_basis_on_absent_fragment",
                "grid_policy": "same_grid",
                "attestation": "Synthetic fixtures; common grid and frozen AB geometry declared.",
            },
            "output_dir": str(hostile),
        },
        job_suffix="CUBE-DIFF-OUTPUT-ISOLATION",
    )
    response = api.run_job_analysis(request, project_root=project)
    assert response["status"] == "completed", response["blocking_reasons"]
    _assert_artifacts_confined_to_job_scope(project, response, "cube_density_difference")
    assert not hostile.exists()


def test_cube_job_api_reads_file_backed_volume_then_plots_scoped_slice_and_replays(tmp_path: Path):
    pytest.importorskip("ase")
    pytest.importorskip("matplotlib")
    pytest.importorskip("PIL")
    from data_analysis.register import register_inputs

    project = tmp_path / "project"
    project.mkdir()
    incoming = tmp_path / "incoming"
    incoming.mkdir()
    source = incoming / "density.cube"
    source.write_text(
        "synthetic cube fixture\n"
        "scalar field fixture\n"
        "1 0.0 0.0 0.0\n"
        "2 1.0 0.0 0.0\n"
        "2 0.0 1.0 0.0\n"
        "2 0.0 0.0 1.0\n"
        "1 1.0 0.0 0.0 0.0\n"
        "0.0 1.0 2.0 3.0 4.0 5.0 6.0 7.0\n",
        encoding="utf-8",
    )
    registered = register_inputs(project, source, source_class="computational_output")
    source_id = registered["artifact_ids"][0]
    source_record_path = project / "registry" / "artifacts" / f"{source_id}.json"
    source_record = json.loads(source_record_path.read_text(encoding="utf-8"))
    source_record.update({"semantic_role": "volumetric_field", "direction": "input"})
    source_record_path.write_text(json.dumps(source_record, ensure_ascii=False, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    source_member = {
        "artifact_id": source_id,
        "sha256": source_record["sha256"],
        "format_id": source_record["format_id"],
        "role": "volumetric_field",
        "size_bytes": source_record["size_bytes"],
        "parent_artifact_ids": list(source_record.get("parent_artifact_ids") or []),
        "direction": "input",
    }
    read_request = _job_request_from_members(
        [source_member], [source_id], "dft.cube.read",
        {"field_role": "unknown", "field_name": "synthetic scalar field", "field_unit": "unknown"},
        job_suffix="CUBE-READ",
    )
    # The fixture is structurally recognized as Gaussian Cube, not merely by suffix.
    assert source_member["format_id"] == "gaussian_cube"
    read_response = api.run_job_analysis(read_request, project_root=project)
    assert read_response["status"] == "completed", read_response["blocking_reasons"]
    assert read_response["qc"]["status"] == "not_assessed"
    assert read_response["evidence_package"]["artifact_id"]
    volume = next(item for item in read_response["derived_artifacts"] if item["format_id"] == "dft_cube_volume_npy")
    metadata = next(item for item in read_response["derived_artifacts"] if item["format_id"] == "dft_cube_volume_metadata")
    assert source_id in volume["parent_artifact_ids"]
    assert source_id in metadata["parent_artifact_ids"]
    read_replay = api.run_job_analysis(read_request, project_root=project)
    assert read_replay["status"] == "completed"
    assert read_replay.get("idempotent_reuse") is True
    assert read_replay["analysis_run_id"] == read_response["analysis_run_id"]
    for item, role in ((volume, "volumetric_field"), (metadata, "volumetric_metadata")):
        record_path = project / "registry" / "artifacts" / f"{item['artifact_id']}.json"
        record = json.loads(record_path.read_text(encoding="utf-8"))
        record["semantic_role"] = role
        record["direction"] = "input"
        # The consumer Job supplies its own complete manifest reference. The
        # producer Job lineage stays in pipeline_job_analysis provenance.
        record.pop("job_reference", None)
        record_path.write_text(json.dumps(record, ensure_ascii=False, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    second_members = []
    for item, role in ((volume, "volumetric_field"), (metadata, "volumetric_metadata")):
        record_path = project / "registry" / "artifacts" / f"{item['artifact_id']}.json"
        record = json.loads(record_path.read_text(encoding="utf-8"))
        artifact_path = api.resolve_artifact_path(project, item["artifact_id"])
        second_members.append({
            "artifact_id": item["artifact_id"],
            "sha256": api.sha256_file(artifact_path),
            "format_id": record["format_id"],
            "role": role,
            "size_bytes": artifact_path.stat().st_size,
            "parent_artifact_ids": list(record.get("parent_artifact_ids") or []),
            "direction": "input",
        })
    slice_request = _job_request_from_members(
        second_members, [item["artifact_id"] for item in second_members],
        "dft.cube.slice.plot", {"axis": "z", "index": 1, "export_mode": "draft"},
        job_suffix="CUBE-SLICE",
    )
    slice_response = api.run_job_analysis(slice_request, project_root=project)
    assert slice_response["status"] == "completed", slice_response["blocking_reasons"]
    assert slice_response["qc"]["status"] == "not_assessed"
    assert slice_response["evidence_package"]["artifact_id"]
    slice_formats = {item["format_id"] for item in slice_response["derived_artifacts"]}
    assert {"png_image", "tiff_image", "svg_document", "dft_cube_slice_metadata"} <= slice_formats
    replay = api.run_job_analysis(slice_request, project_root=project)
    assert replay["status"] == "completed"
    assert replay.get("idempotent_reuse") is True
    assert replay["analysis_run_id"] == slice_response["analysis_run_id"]
def test_pdos_job_api_plots_selected_pdos_with_job_scope_evidence_and_replay(tmp_path: Path):
    pytest.importorskip("matplotlib")
    pytest.importorskip("PIL")
    from data_analysis.register import register_inputs

    project = tmp_path / "project"
    incoming = tmp_path / "incoming"
    incoming.mkdir()
    (incoming / "demo.inp").write_text(
        "&GLOBAL\n PROJECT demo\n RUN_TYPE ENERGY\n&END GLOBAL\n"
        "&FORCE_EVAL\n METHOD QS\n &DFT\n &END DFT\n&END FORCE_EVAL\n",
        encoding="utf-8",
    )
    (incoming / "demo-BETA_list1_curve-1_0.pdos").write_text(
        "# Projected DOS for atom list 1 at iteration step i = 1\n"
        "# E(Fermi) = 0.200000 a.u. = 5.442277 eV\n"
        "# E(HOCO)  = 0.100000 a.u. = 2.721139 eV\n"
        "# Energy zero: AUTO -> FERMI\n"
        "# Broadening: Gaussian, width 0.100000 eV\n"
        "# Energy[eV]  total  s  p\n"
        "-5.00000000  0.10000000  0.04000000  0.06000000\n"
        " 0.00000000  1.00000000  0.40000000  0.60000000\n"
        " 5.00000000  0.20000000  0.10000000  0.10000000\n",
        encoding="utf-8",
    )
    intake = register_inputs(project, incoming, source_class="computational_output")
    members = []
    selected_ids = []
    pdos_id = None
    cp2k_input_id = None
    for artifact_id in intake["artifact_ids"]:
        record_path = project / "registry" / "artifacts" / f"{artifact_id}.json"
        record = json.loads(record_path.read_text(encoding="utf-8"))
        role = "pdos" if record["format_id"] == "cp2k_pdos" else "cp2k_input"
        record["semantic_role"] = role
        record["direction"] = "input"
        record.pop("job_reference", None)
        record_path.write_text(json.dumps(record, ensure_ascii=False, sort_keys=True, indent=2) + "\n", encoding="utf-8")
        members.append({
            "artifact_id": artifact_id,
            "sha256": record["sha256"],
            "format_id": record["format_id"],
            "role": role,
            "size_bytes": record["size_bytes"],
            "parent_artifact_ids": list(record.get("parent_artifact_ids") or []),
            "direction": "input",
        })
        selected_ids.append(artifact_id)
        if role == "pdos":
            pdos_id = artifact_id
        else:
            cp2k_input_id = artifact_id
    assert pdos_id and cp2k_input_id

    request = _job_request_from_members(
        members,
        selected_ids,
        "dft.pdos.plot",
        {
            "projection_selectors": ["p"],
            "energy_reference": "auto",
            "export_mode": "draft",
            "calculation_family": "ground_state_dft",
            "calculation_input_artifact_ids": [cp2k_input_id],
        },
        job_suffix="PDOS-PLOT",
    )
    response = api.run_job_analysis(request, project_root=project)
    assert response["status"] == "completed", response["blocking_reasons"]
    assert response["qc"]["status"] == "not_assessed"
    assert response["evidence_package"]["artifact_id"]
    assert {item["artifact_id"] for item in response["consumed_input_artifacts"]} == {pdos_id, cp2k_input_id}
    formats = {item["format_id"] for item in response["derived_artifacts"]}
    assert {"png_image", "svg_document", "json_records"} <= formats

    analysis_path = project / response["analysis_run_locator"]
    analysis = json.loads(analysis_path.read_text(encoding="utf-8"))
    assert set(analysis["input_artifact_ids"]) == {pdos_id, cp2k_input_id}
    job_scope = analysis["job_scoped_provenance"]
    assert job_scope["job_record_id"] == request["job_reference"]["job_record_id"]
    for artifact_id in analysis["output_artifact_ids"]:
        record_path = project / "registry" / "artifacts" / f"{artifact_id}.json"
        record = json.loads(record_path.read_text(encoding="utf-8"))
        assert record["provenance"]["pipeline_job_analysis"]["job_record_id"] == job_scope["job_record_id"]

    replay = api.run_job_analysis(request, project_root=project)
    assert replay["status"] == "completed"
    assert replay["idempotent_reuse"] is True
    assert replay["analysis_run_id"] == response["analysis_run_id"]
    assert replay["evidence_package"]["artifact_id"] == response["evidence_package"]["artifact_id"]

    import copy
    invalid_request = copy.deepcopy(request)
    invalid_request["request_id"] = "REQ-PDOS-INVALID-INPUT"
    invalid_request["idempotency_key"] = "idem-pdos-invalid-input"
    invalid_request["parameters"]["calculation_input_artifact_ids"] = ["NOT-SELECTED"]
    blocked = api.run_job_analysis(invalid_request, project_root=project)
    assert blocked["status"] == "blocked"
    assert blocked["blocking_reasons"][0]["code"] == "ROLE_MISMATCH"



def test_job_cube_request_fails_closed_when_fingerprint_is_replaced_after_preflight(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
):
    import os
    import subprocess

    if os.name != "nt" or not hasattr(Path, "is_junction"):
        pytest.skip("Windows Python 3.12 directory Junction race regression")
    pytest.importorskip("ase")
    pytest.importorskip("plotly")
    import numpy as np

    project = tmp_path / "project"
    project.mkdir()
    pair = _register_job_cube_density_pair(
        project, tmp_path / "incoming-race", "race-ab",
        np.linspace(1.0, 3.0, 8).reshape((2, 2, 2)),
        [(1, (0.0, 0.0, 0.0)), (8, (1.0, 0.0, 0.0))],
        role="AB",
    )
    request = _job_request_from_members(
        pair, [item["artifact_id"] for item in pair],
        "dft.cube.isosurface.plot",
        {"iso_value": 1.5},
        job_suffix="CUBE-TOCTOU-RACE",
    )

    jobs_root = project / "data" / "derived" / "pipeline_job_analysis"
    jobs_root.mkdir(parents=True, exist_ok=True)
    sibling_job = jobs_root / ("b" * 64)
    sibling_output = sibling_job / "cube_isosurface"
    sibling_output.mkdir(parents=True)
    sentinel = sibling_output / "sentinel.bin"
    sentinel.write_bytes(b"sibling-job-must-remain-byte-identical\x00\xff")
    before = {
        path.relative_to(sibling_job).as_posix(): path.read_bytes()
        for path in sibling_job.rglob("*") if path.is_file()
    }
    race = {"inserted": False}
    junction_path = {"value": None}

    def replace_after_preflight(root, fingerprint, operation_subdir):
        assert root == project
        assert operation_subdir == "cube_isosurface"
        assert not race["inserted"]
        target = jobs_root / fingerprint
        assert target != sibling_job
        # Model a writer replacing the just-checked real directory with a Junction.
        target.mkdir()
        target.rmdir()
        created = subprocess.run(
            ["cmd.exe", "/c", "mklink", "/J", str(target), str(sibling_job)],
            capture_output=True,
            text=True,
            check=False,
        )
        assert created.returncode == 0, created.stdout + created.stderr
        assert target.is_junction()
        race["inserted"] = True
        junction_path["value"] = target

    monkeypatch.setattr(api, "_after_job_cube_path_preflight", replace_after_preflight)
    response = api.run_job_analysis(request, project_root=project)

    assert race["inserted"] is True
    assert response["status"] == "blocked"
    assert response["blocking_reasons"][0]["code"] == "CROSS_JOB_ARTIFACT"
    after = {
        path.relative_to(sibling_job).as_posix(): path.read_bytes()
        for path in sibling_job.rglob("*") if path.is_file()
    }
    assert after == before
    assert sentinel.read_bytes() == b"sibling-job-must-remain-byte-identical\x00\xff"
    assert not list(sibling_job.rglob("*.html"))
    assert not list(sibling_job.rglob("*.metadata.json"))
    junction_path["value"].rmdir()



def test_windows_job_cube_directory_handles_deny_write_and_rename_while_pinned(tmp_path):
    import ctypes
    import os

    if os.name != "nt":
        pytest.skip("Windows directory-handle sharing regression")

    project = tmp_path / "project"
    project.mkdir()
    fingerprint = "c" * 64
    moved = (
        project / "data" / "derived" / "pipeline_job_analysis"
        / fingerprint / "moved"
    )
    with api._job_cube_output_dir(project, fingerprint, "cube_isosurface") as output_dir:
        target = Path(output_dir)
        with pytest.raises(OSError):
            target.rename(moved)
        assert target.is_dir()
        assert not getattr(target, "is_junction", lambda: False)()

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        create_file = kernel32.CreateFileW
        create_file.argtypes = [
            ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p,
            ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p,
        ]
        create_file.restype = ctypes.c_void_p
        attempted = create_file(
            str(target),
            0x00000002 | 0x00000100,  # FILE_WRITE_DATA | FILE_WRITE_ATTRIBUTES
            0x00000001 | 0x00000002 | 0x00000004,
            None,
            3,  # OPEN_EXISTING
            0x02000000 | 0x00200000,  # BACKUP_SEMANTICS | OPEN_REPARSE_POINT
            None,
        )
        invalid_handle = ctypes.c_void_p(-1).value
        if attempted is not None and attempted != invalid_handle:
            close_handle = kernel32.CloseHandle
            close_handle.argtypes = [ctypes.c_void_p]
            close_handle.restype = ctypes.c_int
            close_handle(attempted)
            pytest.fail("a concurrent WRITE handle unexpectedly opened while the directory was pinned")
        assert attempted is None or attempted == invalid_handle
        assert ctypes.get_last_error() == 32  # ERROR_SHARING_VIOLATION

    # The directory becomes movable again only after the context releases its handles.
    target.rename(moved)
    moved.rmdir()
