"""DFT provenance envelopes built on the existing Artifact and Analysis Run records.

This module deliberately does not implement an Artifact Store, file resolver, CP2K
parser, PDOS algorithm, cube parser, or scientific calculation engine.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .artifact_store import append_registry_event_once, registry_event_lock, resolve_artifact_path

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


def _registered_artifact(project_root: Path, artifact_id: str) -> dict[str, Any]:
    root = project_root.resolve()
    if not isinstance(artifact_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", artifact_id):
        raise ValueError(f"unsafe Artifact ID: {artifact_id!r}")

    # Use the public Artifact resolver as the single authority for registry identity,
    # path containment, symlink rejection and byte-level SHA-256 revalidation.
    stored = resolve_artifact_path(root, artifact_id)
    record_path = root / "registry" / "artifacts" / f"{artifact_id}.json"
    record = json.loads(record_path.read_text(encoding="utf-8"))
    if record.get("artifact_id") != artifact_id:
        raise ValueError(f"Artifact record identity mismatch: {artifact_id}")
    relative = record.get("stored_relative_path") or record.get("relative_path")
    if not isinstance(relative, str) or not relative:
        raise ValueError(f"Artifact {artifact_id} has no stored relative path")

    digest = hashlib.sha256()
    with stored.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    actual_hash = digest.hexdigest()
    expected_hash = record.get("sha256")
    if not isinstance(expected_hash, str) or actual_hash.lower() != expected_hash.lower():
        raise ValueError(f"registered Artifact SHA-256 mismatch: {artifact_id}")

    return {
        "artifact_id": artifact_id,
        "sha256": actual_hash,
        "role": record.get("format_id") or record.get("source_class") or "input",
        "format_id": record.get("format_id"),
        "source_locator": {
            "stored_relative_path": relative,
            "original_name": record.get("original_name"),
            "received_relative_path": record.get("received_relative_path"),
        },
    }

def persist_dft_analysis_run(project_root: str, analysis_run: Mapping[str, Any]) -> str:
    """Persist an Analysis Run and repair its append-only event on retry."""
    required = {
        "analysis_run_id", "operation_id", "operation_version", "input_artifact_ids",
        "input_hashes", "parameters", "software", "status", "output_artifact_ids",
    }
    missing = required.difference(analysis_run)
    if missing:
        raise ValueError(f"Analysis Run is missing required fields: {sorted(missing)}")
    run_id = str(analysis_run["analysis_run_id"])
    if not re.fullmatch(r"[A-Za-z0-9._-]{1,128}", run_id):
        raise ValueError("analysis_run_id contains unsafe path characters")
    root = Path(project_root).expanduser().resolve()
    if not root.is_dir():
        raise NotADirectoryError(root)
    run_dir = root / "registry" / "analysis_runs"
    run_dir.mkdir(parents=True, exist_ok=True)
    target = run_dir / f"{run_id}.json"
    event_path = root / "registry" / "events" / "events.jsonl"

    # Serialize the record existence check, first publication, and event repair for
    # this deterministic AnalysisRun ID. The event log has its own independent lock.
    with registry_event_lock(target):
        payload = dict(analysis_run)
        if target.exists():
            existing = json.loads(target.read_text(encoding="utf-8"))
            identity_fields = (
                "analysis_run_id", "operation_id", "operation_version",
                "input_artifact_ids", "output_artifact_ids", "input_hashes", "output_hashes",
                "parameters", "software", "environment", "status", "warnings", "assumptions",
                "source_locators", "cache_key", "dft_provenance",
            )
            if not all(existing.get(key) == payload.get(key) for key in identity_fields):
                raise FileExistsError(f"Analysis Run ID already exists with different provenance: {run_id}")
            event_payload = existing
        else:
            if not payload.get("completed_at"):
                payload["completed_at"] = datetime.now(timezone.utc).isoformat()
            descriptor, temporary_name = tempfile.mkstemp(
                prefix=".run-", suffix=".tmp", dir=str(run_dir),
            )
            try:
                with os.fdopen(descriptor, "w", encoding="utf-8", newline="\\n") as stream:
                    descriptor = -1
                    json.dump(payload, stream, ensure_ascii=False, sort_keys=True, indent=2)
                    stream.write("\\n")
                os.replace(temporary_name, target)
            finally:
                if descriptor >= 0:
                    os.close(descriptor)
                Path(temporary_name).unlink(missing_ok=True)
            event_payload = payload

        event = {
            "event_type": "analysis_run_recorded",
            "timestamp": event_payload.get("completed_at") or datetime.now(timezone.utc).isoformat(),
            "analysis_run_id": run_id,
            "operation_id": event_payload["operation_id"],
            "input_artifact_ids": list(event_payload["input_artifact_ids"]),
            "output_artifact_ids": list(event_payload.get("output_artifact_ids", [])),
            "input_hashes": dict(event_payload.get("input_hashes", {})),
            "output_hashes": dict(event_payload.get("output_hashes", {})),
            "record_relative_path": target.relative_to(root).as_posix(),
        }
        append_registry_event_once(event_path, event, identity_field="analysis_run_id")
    return str(target)


def create_dft_analysis_run_from_project(
    *,
    project_root: str,
    input_artifact_ids: Sequence[str],
    output_artifacts: Sequence[Mapping[str, Any]],
    operation_id: str,
    operation_version: str,
    parameters: Mapping[str, Any],
    software: Mapping[str, str],
    persist: bool = True,
    **metadata: Any,
) -> dict[str, Any]:
    """Create a DFT Analysis Run from existing, hash-verified registered Artifacts."""
    root = Path(project_root).expanduser().resolve()
    if not input_artifact_ids:
        raise ValueError("at least one registered input_artifact_id is required")
    inputs = [_registered_artifact(root, artifact_id) for artifact_id in input_artifact_ids]
    outputs: list[dict[str, Any]] = []
    for item in output_artifacts:
        supplied = _descriptor(item, role="output")
        registered = _registered_artifact(root, supplied["artifact_id"])
        if supplied["sha256"].lower() != registered["sha256"].lower():
            raise ValueError(
                f"output Artifact SHA-256 mismatch: {supplied['artifact_id']}"
            )
        # Keep the caller's semantic role, but take format and locator only from
        # the hash-verified Data_analysis Artifact record.
        registered["role"] = supplied["role"]
        outputs.append(registered)

    run = create_dft_analysis_run(
        operation_id=operation_id,
        operation_version=operation_version,
        input_artifacts=inputs,
        output_artifacts=outputs,
        parameters=parameters,
        software=software,
        **metadata,
    )
    record_path = persist_dft_analysis_run(str(root), run) if persist else None
    if record_path:
        run = json.loads(Path(record_path).read_text(encoding="utf-8"))
    return {"analysis_run": run, "record_path": record_path}
