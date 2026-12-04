"""Generic, hash-verified Analysis Run persistence on the existing project ledger."""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence

from .artifact_store import resolve_artifact_path
from .dft_provenance import persist_dft_analysis_run

_SHA256 = re.compile(r"^[a-fA-F0-9]{64}$")
_ARTIFACT_ID = re.compile(r"^[A-Za-z0-9_-]{1,128}$")
_RUN_ID = re.compile(r"^[A-Za-z0-9._-]{1,128}$")


def _canonical(payload: Mapping[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _registered_artifact(root: Path, artifact_id: str) -> dict[str, Any]:
    if not isinstance(artifact_id, str) or not _ARTIFACT_ID.fullmatch(artifact_id):
        raise ValueError(f"unsafe Artifact ID: {artifact_id!r}")
    path = resolve_artifact_path(root, artifact_id)
    record_path = root / "registry" / "artifacts" / f"{artifact_id}.json"
    record = json.loads(record_path.read_text(encoding="utf-8"))
    if record.get("artifact_id") != artifact_id:
        raise ValueError(f"Artifact record identity mismatch: {artifact_id}")
    actual = _sha256(path)
    expected = record.get("sha256")
    if not isinstance(expected, str) or not _SHA256.fullmatch(expected) or actual.lower() != expected.lower():
        raise ValueError(f"registered Artifact SHA-256 mismatch: {artifact_id}")
    relative = record.get("stored_relative_path") or record.get("relative_path")
    if not isinstance(relative, str) or not relative:
        raise ValueError(f"Artifact {artifact_id} has no stored relative path")
    return {
        "artifact_id": artifact_id,
        "sha256": actual,
        "format_id": record.get("format_id"),
        "role": record.get("source_class") or record.get("format_id") or "input",
        "source_locator": {
            "stored_relative_path": relative,
            "original_name": record.get("original_name"),
            "received_relative_path": record.get("received_relative_path"),
        },
    }


def create_analysis_run_from_project(
    *,
    project_root: str | Path,
    input_artifact_ids: Sequence[str],
    output_artifacts: Sequence[Mapping[str, Any]],
    operation_id: str,
    operation_version: str,
    parameters: Mapping[str, Any],
    software: Mapping[str, str],
    md_provenance: Mapping[str, Any],
    warnings: Sequence[str] = (),
    assumptions: Sequence[str] = (),
    status: str = "completed",
    persist: bool = True,
) -> dict[str, Any]:
    """Build a generic Analysis Run using existing registered Artifact records.

    Inputs and outputs are resolved through the public Artifact API; caller-supplied
    output hashes must match the registered bytes. MD provenance is an extension
    field in the existing Analysis Run schema, not a second registry or database.
    """
    root = Path(project_root).expanduser().resolve(strict=True)
    if not input_artifact_ids:
        raise ValueError("at least one registered input_artifact_id is required")
    if status not in {"completed", "partial", "failed", "cancelled"}:
        raise ValueError(f"unsupported Analysis Run status: {status}")
    if not operation_id or not operation_version:
        raise ValueError("operation_id and operation_version are required")
    if not isinstance(parameters, Mapping) or not isinstance(software, Mapping) or not isinstance(md_provenance, Mapping):
        raise TypeError("parameters, software and md_provenance must be mappings")

    inputs = [_registered_artifact(root, artifact_id) for artifact_id in input_artifact_ids]
    outputs: list[dict[str, Any]] = []
    for supplied in output_artifacts:
        artifact_id = supplied.get("artifact_id")
        supplied_sha = supplied.get("sha256")
        if not isinstance(supplied_sha, str) or not _SHA256.fullmatch(supplied_sha):
            raise ValueError(f"output Artifact {artifact_id!r} requires a valid SHA-256")
        registered = _registered_artifact(root, str(artifact_id))
        if supplied_sha.lower() != registered["sha256"].lower():
            raise ValueError(f"output Artifact SHA-256 mismatch: {artifact_id}")
        registered["role"] = str(supplied.get("role") or "derived_output")
        outputs.append(registered)

    if status == "completed" and not outputs:
        raise ValueError("a completed Analysis Run requires at least one output Artifact")
    input_hashes = {item["artifact_id"]: item["sha256"] for item in inputs}
    output_hashes = {item["artifact_id"]: item["sha256"] for item in outputs}
    software_record = {str(key): str(value) for key, value in software.items()}
    identity = {
        "operation_id": operation_id,
        "operation_version": operation_version,
        "input_hashes": input_hashes,
        "output_hashes": output_hashes,
        "parameters": dict(parameters),
        "software": software_record,
        "md_provenance": dict(md_provenance),
        "warnings": list(warnings),
        "assumptions": list(assumptions),
        "status": status,
    }
    digest = hashlib.sha256(_canonical(identity).encode("utf-8")).hexdigest()
    now = datetime.now(timezone.utc).isoformat()
    run = {
        "schema_version": "1.0.0",
        "analysis_run_id": "RUN-MD-" + digest[:16].upper(),
        "operation_id": operation_id,
        "operation_version": operation_version,
        "input_artifact_ids": list(input_hashes),
        "input_hashes": input_hashes,
        "output_artifact_ids": list(output_hashes),
        "output_hashes": output_hashes,
        "parameters": dict(parameters),
        "software": software_record,
        "environment": {},
        "started_at": now,
        "completed_at": now,
        "deterministic": True,
        "status": status,
        "warnings": list(warnings),
        "assumptions": list(assumptions),
        "source_locators": [item["source_locator"] for item in inputs],
        "cache_key": digest,
        "md_provenance": dict(md_provenance),
    }
    record_path = persist_dft_analysis_run(str(root), run) if persist else None
    if record_path:
        run = json.loads(Path(record_path).read_text(encoding="utf-8"))
    return {"analysis_run": run, "record_path": record_path}
