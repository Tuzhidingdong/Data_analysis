"""DFT provenance envelopes built on the existing Artifact and Analysis Run records.

This module deliberately does not implement an Artifact Store, file resolver, CP2K
parser, PDOS algorithm, cube parser, or scientific calculation engine.
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone
from typing import Any, Mapping, Sequence

_SHA256 = re.compile(r"^[a-fA-F0-9]{64}$")


def _canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _descriptor(item: Mapping[str, Any], *, role: str) -> dict[str, Any]:
    artifact_id = item.get("artifact_id")
    digest = item.get("sha256")
    if not isinstance(artifact_id, str) or not artifact_id.strip():
        raise ValueError(f"{role} artifact requires a non-empty artifact_id")
    if not isinstance(digest, str) or not _SHA256.fullmatch(digest):
        raise ValueError(f"{role} artifact {artifact_id!r} requires a valid SHA-256")
    return {
        "artifact_id": artifact_id,
        "sha256": digest.lower(),
        "role": str(item.get("role") or role),
        "format_id": item.get("format_id"),
        "source_locator": item.get("source_locator"),
    }


def create_dft_analysis_run(
    *,
    operation_id: str,
    operation_version: str,
    input_artifacts: Sequence[Mapping[str, Any]],
    output_artifacts: Sequence[Mapping[str, Any]],
    parameters: Mapping[str, Any],
    software: Mapping[str, str],
    status: str = "completed",
    structure_artifact_id: str | None = None,
    structure_sha256: str | None = None,
    approved_model_sha256: str | None = None,
    upstream_job_reference: str | None = None,
    parser_id: str | None = None,
    parser_version: str | None = None,
    units: Mapping[str, str] | None = None,
    assumptions: Sequence[str] = (),
    warnings: Sequence[str] = (),
    qc_status: str = "not_assessed",
    source_locators: Sequence[Mapping[str, Any]] = (),
    cache_key: str | None = None,
    environment: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Create a deterministic, schema-compatible Analysis Run provenance record.

    Artifact bytes remain in the existing project storage. This function only
    records existing Artifact IDs and their SHA-256 values.
    """
    if not operation_id or not operation_version:
        raise ValueError("operation_id and operation_version are required")
    if status not in {"completed", "partial", "failed", "cancelled"}:
        raise ValueError(f"unsupported Analysis Run status: {status}")
    if not input_artifacts:
        raise ValueError("at least one input Artifact is required")
    if not isinstance(parameters, Mapping) or not isinstance(software, Mapping):
        raise TypeError("parameters and software must be mappings")
    inputs = [_descriptor(item, role="input") for item in input_artifacts]
    outputs = [_descriptor(item, role="output") for item in output_artifacts]
    if structure_sha256 is not None and not _SHA256.fullmatch(structure_sha256):
        raise ValueError("structure_sha256 must be a 64-character SHA-256")
    if approved_model_sha256 is not None and not _SHA256.fullmatch(approved_model_sha256):
        raise ValueError("approved_model_sha256 must be a 64-character SHA-256")
    if qc_status not in {"not_assessed", "passed", "passed_with_warnings", "failed", "blocked"}:
        raise ValueError(f"unsupported DFT QC status: {qc_status}")
    if status == "completed" and not outputs:
        raise ValueError("a completed DFT Analysis Run requires at least one output Artifact")

    software_record = {str(key): str(value) for key, value in software.items()}
    identity = {
        "operation_id": operation_id,
        "operation_version": operation_version,
        "inputs": inputs,
        "outputs": outputs,
        "parameters": dict(parameters),
        "software": software_record,
        "environment": dict(environment or {}),
        "structure_artifact_id": structure_artifact_id,
        "structure_sha256": structure_sha256,
        "approved_model_sha256": approved_model_sha256,
        "upstream_job_reference": upstream_job_reference,
        "parser_id": parser_id,
        "parser_version": parser_version,
        "status": status,
        "qc_status": qc_status,
        "units": dict(units or {}),
        "warnings": list(warnings),
        "assumptions": list(assumptions),
        "source_locators": [dict(item) for item in source_locators],
    }
    digest = hashlib.sha256(_canonical(identity).encode("utf-8")).hexdigest()
    run_id = "RUN-DFT-" + digest[:16].upper()
    source_hashes = {item["artifact_id"]: item["sha256"] for item in inputs}
    output_hashes = {item["artifact_id"]: item["sha256"] for item in outputs}
    effective_cache_key = cache_key or hashlib.sha256(_canonical({
        "inputs": sorted(source_hashes.items()),
        "operation_id": operation_id,
        "operation_version": operation_version,
        "parameters": dict(parameters),
        "software": software_record,
        "environment": dict(environment or {}),
        "structure_artifact_id": structure_artifact_id,
        "structure_sha256": structure_sha256,
        "approved_model_sha256": approved_model_sha256,
        "parser_id": parser_id,
        "parser_version": parser_version,
    }).encode("utf-8")).hexdigest()
    return {
        "schema_version": "1.0.0",
        "analysis_run_id": run_id,
        "operation_id": operation_id,
        "operation_version": operation_version,
        "input_artifact_ids": [item["artifact_id"] for item in inputs],
        "output_artifact_ids": [item["artifact_id"] for item in outputs],
        "input_hashes": source_hashes,
        "output_hashes": output_hashes,
        "parameters": dict(parameters),
        "software": software_record,
        "environment": dict(environment or {}),
        "started_at": None,
        "completed_at": datetime.now(timezone.utc).isoformat(),
        "deterministic": True,
        "status": status,
        "warnings": list(warnings),
        "assumptions": list(assumptions),
        "source_locators": [dict(item) for item in source_locators],
        "cache_key": effective_cache_key,
        "dft_provenance": {
            "input_artifacts": inputs,
            "output_artifacts": outputs,
            "structure_artifact_id": structure_artifact_id,
            "structure_sha256": structure_sha256,
            "approved_model_sha256": approved_model_sha256,
            "upstream_job_reference": upstream_job_reference,
            "parser_id": parser_id,
            "parser_version": parser_version,
            "units": dict(units or {}),
            "qc_status": qc_status,
            "source_locators": [dict(item) for item in source_locators],
        },
    }


def package_normalized_dft_result(
    normalized_result: Mapping[str, Any],
    *,
    analysis_run: Mapping[str, Any],
) -> dict[str, Any]:
    """Attach an already-normalized result to its Analysis Run without re-parsing it."""
    required = {"analysis_run_id", "operation_id", "input_artifact_ids", "output_artifact_ids",
                "input_hashes", "output_hashes", "dft_provenance"}
    missing = required.difference(analysis_run)
    if missing:
        raise ValueError(f"Analysis Run is missing provenance fields: {sorted(missing)}")
    if not isinstance(normalized_result, Mapping):
        raise TypeError("normalized_result must be a mapping")
    return {
        "schema_version": "1.0.0",
        "result_type": "normalized_dft_result",
        "analysis_run_id": analysis_run["analysis_run_id"],
        "operation_id": analysis_run["operation_id"],
        "input_artifact_ids": list(analysis_run["input_artifact_ids"]),
        "output_artifact_ids": list(analysis_run["output_artifact_ids"]),
        "input_hashes": dict(analysis_run["input_hashes"]),
        "output_hashes": dict(analysis_run["output_hashes"]),
        "dft_provenance": dict(analysis_run["dft_provenance"]),
        "normalized_result": dict(normalized_result),
        "warnings": list(analysis_run.get("warnings", [])),
        "assumptions": list(analysis_run.get("assumptions", [])),
        "cache_key": analysis_run.get("cache_key"),
    }
