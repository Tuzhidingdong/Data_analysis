"""Versioned, fail-closed Pipeline Job -> Data_analysis handoff."""
from __future__ import annotations

import ctypes
import hashlib
import json
import os
import re
import stat
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from . import __version__ as DATA_ANALYSIS_VERSION
from .artifact_store import (
    load_artifact_record,
    register_derived_artifact,
    resolve_artifact_path,
)
from .inventory import sha256_file

CONTRACT_ID = "pipeline-job-analysis"
CONTRACT_VERSION = "1.0.0"
JOB_RECORD_SCHEMA_VERSION = "1.0.0"
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_JOB_ROLES = {
    "structure", "optimized_structure", "cp2k_input", "cp2k_output",
    "restart", "energy", "energy_trajectory", "position_trajectory",
    "force_trajectory", "stdout", "stderr", "pdos", "volumetric_field", "volumetric_metadata",
}
_ROLE_FORMATS = {
    "structure": {"cif", "xyz", "extxyz", "pdb", "vasp_structure"},
    "optimized_structure": {"cif", "xyz", "extxyz", "pdb", "vasp_structure"},
    "cp2k_input": {"cp2k_input"},
    "cp2k_output": {"cp2k_output"},
    "restart": {"cp2k_restart", "cp2k_motion_restart", "cp2k_restart_file"},
    "energy": {"cp2k_energy_trajectory"},
    "energy_trajectory": {"cp2k_energy_trajectory"},
    "position_trajectory": {"xyz_trajectory"},
    "force_trajectory": {"xyz_trajectory"},
    "stdout": {"generic_log", "text", "cp2k_output"},
    "stderr": {"generic_log", "text", "cp2k_output"},
    "pdos": {"cp2k_pdos"},
    "volumetric_field": {"gaussian_cube", "dft_cube_volume_npy"},
    "volumetric_metadata": {"dft_cube_volume_metadata"},
}


class PipelineJobAnalysisError(ValueError):
    def __init__(self, code: str, message: str, *, details: Mapping[str, Any] | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = dict(details or {})


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _sha_json(value: Any) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def _text(obj: Mapping[str, Any], key: str) -> str:
    value = obj.get(key)
    if not isinstance(value, str) or not value.strip():
        raise PipelineJobAnalysisError("METADATA_AMBIGUITY", f"{key} must be a non-empty string")
    return value


def _job_reference(value: Any) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise PipelineJobAnalysisError("CROSS_JOB_ARTIFACT", "job_reference must be an object")
    keys = (
        "job_record_id", "scheduler_job_id", "workflow_run_id",
        "task_id", "stage_id", "backend_id",
    )
    result = {key: _text(value, key) for key in keys}
    result["project_run_id"] = _text(value, "project_run_id")
    return result


def _manifest(request: Mapping[str, Any]) -> tuple[dict[str, Any], str, dict[str, Any]]:
    ref = _job_reference(request.get("job_reference"))
    if ref["project_run_id"] != request.get("project_run_id"):
        raise PipelineJobAnalysisError("CROSS_JOB_ARTIFACT", "top-level project_run_id differs from job_reference")
    if ref["workflow_run_id"] != request.get("workflow_run_id"):
        raise PipelineJobAnalysisError("CROSS_JOB_ARTIFACT", "top-level workflow_run_id differs from job_reference")
    if ref["task_id"] != request.get("task_id") or ref["stage_id"] != request.get("stage_id"):
        raise PipelineJobAnalysisError("CROSS_JOB_ARTIFACT", "top-level Task/Stage identity differs from job_reference")
    raw_members = request.get("job_artifacts")
    if not isinstance(raw_members, list) or not raw_members:
        raise PipelineJobAnalysisError("MISSING_ARTIFACT", "job_artifacts must contain the complete non-empty Job manifest")
    members = []
    seen: set[str] = set()
    for index, raw in enumerate(raw_members):
        if not isinstance(raw, Mapping):
            raise PipelineJobAnalysisError("METADATA_AMBIGUITY", f"job_artifacts[{index}] must be an object")
        artifact_id = _text(raw, "artifact_id")
        if artifact_id in seen:
            raise PipelineJobAnalysisError("METADATA_AMBIGUITY", f"duplicate Artifact ID: {artifact_id}")
        seen.add(artifact_id)
        if raw.get("job_reference") != ref:
            raise PipelineJobAnalysisError("CROSS_JOB_ARTIFACT", f"{artifact_id} does not carry the exact Job reference")
        digest = str(raw.get("sha256") or "").lower()
        if not _SHA256.fullmatch(digest):
            raise PipelineJobAnalysisError("ARTIFACT_SHA_MISMATCH", f"{artifact_id} has an invalid SHA-256")
        role = _text(raw, "role")
        if role not in _JOB_ROLES:
            raise PipelineJobAnalysisError("ROLE_MISMATCH", f"{artifact_id} has unsupported Job role {role!r}")
        format_id = _text(raw, "format_id")
        if format_id not in _ROLE_FORMATS[role]:
            raise PipelineJobAnalysisError("ROLE_MISMATCH", f"{artifact_id}: role {role!r} conflicts with format {format_id!r}")
        direction = _text(raw, "direction")
        if direction not in {"input", "output"}:
            raise PipelineJobAnalysisError("ROLE_MISMATCH", f"{artifact_id}: direction must be input or output")
        size = raw.get("size_bytes")
        if type(size) is not int or size < 0:
            raise PipelineJobAnalysisError("ARTIFACT_SIZE_MISMATCH", f"{artifact_id}: size_bytes must be non-negative")
        parents = raw.get("parent_artifact_ids")
        if not isinstance(parents, list) or any(not isinstance(v, str) or not v.strip() for v in parents):
            raise PipelineJobAnalysisError("METADATA_AMBIGUITY", f"{artifact_id}: parent_artifact_ids must be a string list")
        if len(set(parents)) != len(parents) or artifact_id in parents:
            raise PipelineJobAnalysisError("METADATA_AMBIGUITY", f"{artifact_id}: duplicate/self parent lineage")
        member = {
            "artifact_id": artifact_id, "sha256": digest, "format_id": format_id,
            "role": role, "size_bytes": size, "parent_artifact_ids": sorted(parents),
            "direction": direction, "job_reference": ref,
        }
        members.append(member)
    members.sort(key=lambda item: (item["direction"], item["role"], item["artifact_id"]))
    manifest = {"schema_version": JOB_RECORD_SCHEMA_VERSION, "job_reference": ref, "artifacts": members}
    digest = _sha_json(manifest)
    supplied_digest = str(request.get("job_artifact_manifest_sha256") or "").lower()
    if not _SHA256.fullmatch(supplied_digest) or supplied_digest != digest:
        raise PipelineJobAnalysisError(
            "ARTIFACT_SHA_MISMATCH",
            "job_artifact_manifest_sha256 does not match the canonical Pipeline 001 manifest",
            details={"expected": digest, "supplied": supplied_digest or None},
        )
    selected = request.get("selected_input_artifact_ids")
    if not isinstance(selected, list) or not selected or any(not isinstance(v, str) or not v.strip() for v in selected):
        raise PipelineJobAnalysisError("MISSING_ARTIFACT", "selected_input_artifact_ids must be a non-empty ID list")
    if len(set(selected)) != len(selected) or not set(selected).issubset(seen):
        raise PipelineJobAnalysisError("MISSING_ARTIFACT", "selected_input_artifact_ids must be unique members of the complete Job manifest")
    selected_members = [item for item in members if item["artifact_id"] in set(selected)]
    return manifest, digest, {"job_reference": ref, "members": members, "selected_members": selected_members}


def _validate_producer(request: Mapping[str, Any], ref: Mapping[str, Any], manifest_sha: str) -> dict[str, Any]:
    producer = request.get("producer_provenance")
    if not isinstance(producer, Mapping):
        raise PipelineJobAnalysisError("METADATA_AMBIGUITY", "producer_provenance must be an object")
    required = (
        "pipeline_repository", "pipeline_branch", "pipeline_commit",
        "job_record_schema_version", "project_run_id",
        "manifest_sha256", "source_document_sha256",
        "calculation_plan_id", "calculation_plan_sha256",
        "model_artifact_id", "model_artifact_sha256",
    )
    result = {key: _text(producer, key) for key in required}
    if result["job_record_schema_version"] != JOB_RECORD_SCHEMA_VERSION:
        raise PipelineJobAnalysisError("METADATA_SOURCE_CONFLICT", "unsupported Job Record schema version")
    # producer.manifest_sha256 is the Project Manifest digest; the top-level
    # job_artifact_manifest_sha256 is a distinct digest of this Job's Artifact list.
    for key in ("manifest_sha256", "source_document_sha256", "calculation_plan_sha256", "model_artifact_sha256"):
        if not _SHA256.fullmatch(result[key].lower()):
            raise PipelineJobAnalysisError("METADATA_AMBIGUITY", f"{key} must be a 64-character SHA-256")
        result[key] = result[key].lower()
    project_manifest_source_sha = producer.get("project_manifest_source_document_sha256")
    if project_manifest_source_sha is not None:
        project_manifest_source_sha = str(project_manifest_source_sha).lower()
        if not _SHA256.fullmatch(project_manifest_source_sha) or project_manifest_source_sha != result["source_document_sha256"]:
            raise PipelineJobAnalysisError("METADATA_SOURCE_CONFLICT", "Project Manifest source_document.sha256 conflicts with the DOCX ingest SHA")
        result["project_manifest_source_document_sha256"] = project_manifest_source_sha
    project_manifest = producer.get("project_manifest")
    if project_manifest is not None:
        if not isinstance(project_manifest, Mapping):
            raise PipelineJobAnalysisError("METADATA_AMBIGUITY", "project_manifest must be an object when supplied")
        source_document = project_manifest.get("source_document")
        if (
            isinstance(source_document, Mapping)
            and source_document.get("sha256") is not None
            and str(source_document["sha256"]).lower() != result["source_document_sha256"]
        ):
            raise PipelineJobAnalysisError("METADATA_SOURCE_CONFLICT", "Project Manifest source_document.sha256 conflicts with the DOCX ingest SHA")
    docx_ingest_sha = producer.get("docx_ingest_sha256")
    if docx_ingest_sha is not None and str(docx_ingest_sha).lower() != result["source_document_sha256"]:
        raise PipelineJobAnalysisError("METADATA_SOURCE_CONFLICT", "DOCX ingest/source SHA conflicts with producer source_document_sha256")
    if producer.get("manifest_id") is not None:
        result["manifest_id"] = _text(producer, "manifest_id")
    if not re.fullmatch(r"[a-fA-F0-9]{40,64}", result["pipeline_commit"]):
        raise PipelineJobAnalysisError("METADATA_AMBIGUITY", "pipeline_commit must be a full Git commit SHA")
    if result["project_run_id"] != ref.get("project_run_id") or result["project_run_id"] != request.get("project_run_id"):
        raise PipelineJobAnalysisError("CROSS_JOB_ARTIFACT", "producer Project Run does not match the Job or request")
    return result


def _verify_registry_members(project_root: Path, members: Sequence[Mapping[str, Any]], ref: Mapping[str, Any]) -> list[dict[str, Any]]:
    verified = []
    for member in members:
        artifact_id = member["artifact_id"]
        try:
            record = load_artifact_record(project_root, artifact_id)
            path = resolve_artifact_path(project_root, artifact_id)
        except FileNotFoundError as exc:
            raise PipelineJobAnalysisError("MISSING_ARTIFACT", f"registered Artifact not found: {artifact_id}") from exc
        except (OSError, ValueError) as exc:
            raise PipelineJobAnalysisError("ARTIFACT_SHA_MISMATCH", f"cannot safely resolve {artifact_id}: {exc}") from exc
        if record.get("artifact_id") != artifact_id:
            raise PipelineJobAnalysisError("CROSS_JOB_ARTIFACT", f"registry identity mismatch: {artifact_id}")
        actual = sha256_file(path)
        if actual.lower() != member["sha256"]:
            raise PipelineJobAnalysisError("ARTIFACT_SHA_MISMATCH", f"registered bytes differ from manifest for {artifact_id}")
        if path.stat().st_size != member["size_bytes"] or record.get("size_bytes") != member["size_bytes"]:
            raise PipelineJobAnalysisError("ARTIFACT_SIZE_MISMATCH", f"registered size differs from manifest for {artifact_id}")
        if record.get("format_id") != member["format_id"]:
            raise PipelineJobAnalysisError("ROLE_MISMATCH", f"registered format differs from manifest for {artifact_id}")
        semantic_role = record.get("semantic_role")
        legacy_role = record.get("role") or record.get("artifact_role")
        if semantic_role is not None and semantic_role != member["role"]:
            raise PipelineJobAnalysisError("ROLE_MISMATCH", f"registered semantic role differs from manifest for {artifact_id}")
        if semantic_role is None and legacy_role in _JOB_ROLES and legacy_role != member["role"]:
            raise PipelineJobAnalysisError("ROLE_MISMATCH", f"registered role differs from manifest for {artifact_id}")
        if semantic_role is None and legacy_role in {"input", "output"} and legacy_role != member["direction"]:
            raise PipelineJobAnalysisError("ROLE_MISMATCH", f"registered direction-like role differs from manifest for {artifact_id}")
        record_direction = record.get("direction")
        if record_direction is not None and record_direction != member["direction"]:
            raise PipelineJobAnalysisError("ROLE_MISMATCH", f"registered direction differs from manifest for {artifact_id}")
        registered_parents = record.get("parent_artifact_ids", [])
        if sorted(registered_parents or []) != member["parent_artifact_ids"]:
            raise PipelineJobAnalysisError("METADATA_SOURCE_CONFLICT", f"registered parent lineage differs from manifest for {artifact_id}")
        provenance = record.get("provenance") if isinstance(record.get("provenance"), Mapping) else {}
        registered_job = record.get("job_reference") or provenance.get("job_reference")
        if registered_job is not None and registered_job != dict(ref):
            raise PipelineJobAnalysisError(
                "CROSS_JOB_ARTIFACT",
                f"Artifact {artifact_id} has a registry-backed Job reference that conflicts with this manifest",
            )
        verified.append({**dict(member), "path": str(path), "source_locator": {
            "stored_relative_path": record.get("stored_relative_path") or record.get("relative_path"),
            "original_name": record.get("original_name"),
        }, "record": record})
    return verified


def _scope(request: Mapping[str, Any], manifest: Mapping[str, Any], manifest_sha: str, producer: Mapping[str, Any]) -> dict[str, Any]:
    ref = manifest["job_reference"]
    return {
        "contract_id": CONTRACT_ID,
        "contract_version": CONTRACT_VERSION,
        "request_id": request["request_id"],
        "project_run_id": ref["project_run_id"],
        "workflow_run_id": ref["workflow_run_id"],
        "task_id": ref["task_id"],
        "stage_id": ref["stage_id"],
        "job_reference": dict(ref),
        "job_record_id": ref["job_record_id"],
        "scheduler_job_id": ref["scheduler_job_id"],
        "backend_id": ref["backend_id"],
        "job_artifact_manifest_sha256": manifest_sha,
        "project_manifest_sha256": producer["manifest_sha256"],
        "job_artifacts": [
            {k: item[k] for k in ("artifact_id", "sha256", "format_id", "role", "size_bytes", "parent_artifact_ids", "direction")}
            for item in manifest["artifacts"]
        ],
        "selected_input_artifact_ids": list(request["selected_input_artifact_ids"]),
        "operation_id": request["operation_id"],
        "operation_version": request["operation_version"],
        "confirmed_metadata": dict(request.get("confirmed_metadata") or {}),
        "producer_provenance": dict(producer),
        "idempotency_key": request["idempotency_key"],
    }


def _fingerprint(request: Mapping[str, Any], scope: Mapping[str, Any]) -> str:
    # Request IDs and idempotency keys identify the envelope, not the scientific work.
    scope_identity = {
        key: value for key, value in scope.items()
        if key not in {"request_id", "idempotency_key"}
    }
    payload = {
        "scope": scope_identity,
        "operation_id": request["operation_id"],
        "operation_version": request["operation_version"],
        "parameters": dict(request.get("parameters") or {}),
        "confirmed_metadata": dict(request.get("confirmed_metadata") or {}),
        "output_policy": dict(request["output_policy"]),
        "consumer": {"Data_analysis": DATA_ANALYSIS_VERSION},
    }
    return _sha_json(payload)


def _existing_run(project_root: Path, *, job_record_id: str, key: str, fingerprint: str) -> Path | None:
    folder = project_root / "registry" / "analysis_runs"
    if not folder.is_dir():
        return None
    matches = []
    for path in folder.glob("*.json"):
        try:
            run = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        scope = run.get("job_scoped_provenance")
        if isinstance(scope, Mapping) and scope.get("job_record_id") == job_record_id and scope.get("idempotency_key") == key:
            matches.append(path)
    if len(matches) > 1:
        raise PipelineJobAnalysisError("IDEMPOTENCY_CONFLICT", "multiple AnalysisRuns claim the same Job Record/idempotency key")
    if not matches:
        return None
    run = json.loads(matches[0].read_text(encoding="utf-8"))
    if run.get("job_scoped_provenance", {}).get("request_fingerprint") != fingerprint:
        raise PipelineJobAnalysisError("IDEMPOTENCY_CONFLICT", "idempotency key already exists with a different manifest, operation or parameter fingerprint")
    return matches[0]


def _write_json_new(root: Path, relative: str, payload: Mapping[str, Any]) -> Path:
    rel = Path(relative)
    if rel.is_absolute() or not rel.parts or any(part in {"", ".", ".."} for part in rel.parts):
        raise PipelineJobAnalysisError("METADATA_AMBIGUITY", "derived output locator must be a safe project-relative path")
    base = root.resolve(strict=True)
    parent = base
    for part in rel.parts[:-1]:
        parent = parent / part
        if parent.is_symlink():
            raise PipelineJobAnalysisError("METADATA_AMBIGUITY", f"symlink in derived output path: {parent}")
        parent.mkdir(exist_ok=True)
        resolved_parent = parent.resolve(strict=True)
        if not resolved_parent.is_relative_to(base):
            raise PipelineJobAnalysisError("METADATA_AMBIGUITY", "derived output path escapes project root")
        parent = resolved_parent
    target = parent / rel.parts[-1]
    serialized = json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n"
    if target.is_symlink():
        raise PipelineJobAnalysisError("METADATA_AMBIGUITY", f"derived output path is a symlink: {relative}")
    if target.exists():
        if target.is_file() and target.read_text(encoding="utf-8") == serialized:
            return target
        raise PipelineJobAnalysisError("IDEMPOTENCY_CONFLICT", f"refusing to overwrite different existing output: {relative}")
    temporary = target.with_name(target.name + ".tmp")
    if temporary.exists() or temporary.is_symlink():
        raise PipelineJobAnalysisError("IDEMPOTENCY_CONFLICT", f"temporary output already exists: {relative}")
    temporary.write_text(serialized, encoding="utf-8")
    temporary.replace(target)
    return target


def _register_derived_once(
    project_root: Path,
    path: Path,
    *,
    source_artifact_ids: Sequence[str],
    **kwargs: Any,
) -> dict[str, Any]:
    """Reuse a prior registry record for the same deterministic derived locator."""
    relative = path.resolve(strict=True).relative_to(project_root.resolve(strict=True)).as_posix()
    expected_parents = list(dict.fromkeys(source_artifact_ids))
    artifact_dir = project_root / "registry" / "artifacts"
    if artifact_dir.is_dir():
        for record_path in artifact_dir.glob("*.json"):
            try:
                record = json.loads(record_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if not isinstance(record, Mapping):
                continue
            locator = record.get("stored_relative_path") or record.get("relative_path")
            if locator != relative:
                continue
            artifact_id = record.get("artifact_id")
            if not isinstance(artifact_id, str) or not artifact_id:
                raise PipelineJobAnalysisError("IDEMPOTENCY_CONFLICT", f"invalid Artifact registry record for {relative}")
            try:
                registered_path = resolve_artifact_path(project_root, artifact_id)
                actual_sha = sha256_file(registered_path)
            except (OSError, ValueError, FileNotFoundError) as exc:
                raise PipelineJobAnalysisError("ARTIFACT_SHA_MISMATCH", f"cannot verify prior derived Artifact {artifact_id}: {exc}") from exc
            expected_sha = sha256_file(path)
            expected_format = kwargs.get("format_id")
            if (
                actual_sha != expected_sha
                or str(record.get("sha256") or "").lower() != expected_sha.lower()
                or record.get("size_bytes") != path.stat().st_size
                or record.get("format_id") != expected_format
                or sorted(record.get("parent_artifact_ids") or []) != sorted(expected_parents)
            ):
                raise PipelineJobAnalysisError("IDEMPOTENCY_CONFLICT", f"prior derived Artifact at {relative} conflicts with this request")
            provenance = record.get("provenance") if isinstance(record.get("provenance"), Mapping) else {}
            expected_provenance = kwargs.get("provenance") or {}
            expected_scope = expected_provenance.get("pipeline_job_analysis") if isinstance(expected_provenance, Mapping) else None
            registered_scope = provenance.get("pipeline_job_analysis")
            if (
                isinstance(registered_scope, Mapping)
                and isinstance(expected_scope, Mapping)
                and registered_scope.get("request_fingerprint") not in (None, expected_scope.get("request_fingerprint"))
            ):
                raise PipelineJobAnalysisError("IDEMPOTENCY_CONFLICT", f"prior derived Artifact at {relative} belongs to a different request fingerprint")
            return {
                "artifact_id": artifact_id,
                "sha256": expected_sha,
                "role": "derived_output",
                "format_id": record.get("format_id"),
                "source_locator": {
                    "stored_relative_path": locator,
                    "original_name": record.get("original_name"),
                },
                "relative_path": locator,
                "stored_relative_path": locator,
                "record_path": str(record_path),
                "artifact": dict(record),
            }
    return register_derived_artifact(
        project_root, path, source_artifact_ids=expected_parents, **kwargs
    )


def _attach_scope_to_artifact(project_root: Path, artifact_id: str, scope: Mapping[str, Any]) -> dict[str, Any]:
    record_path = project_root / "registry" / "artifacts" / f"{artifact_id}.json"
    record = json.loads(record_path.read_text(encoding="utf-8"))
    provenance = dict(record.get("provenance") or {})
    provenance["pipeline_job_analysis"] = dict(scope)
    record["provenance"] = provenance
    temporary = record_path.with_name(record_path.name + ".tmp")
    temporary.write_text(json.dumps(record, ensure_ascii=False, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    temporary.replace(record_path)
    return record


def _blocker(code: str, message: str, *, details: Mapping[str, Any] | None = None) -> dict[str, Any]:
    return {"code": code, "message": message, **({"details": dict(details)} if details else {})}


def _response_base(request: Mapping[str, Any] | None, *, status: str, blockers: list[dict[str, Any]]) -> dict[str, Any]:
    request = request or {}
    return {
        "contract_id": CONTRACT_ID, "contract_version": CONTRACT_VERSION,
        "request_id": request.get("request_id"), "status": status,
        "project_run_id": request.get("project_run_id"), "workflow_run_id": request.get("workflow_run_id"),
        "task_id": request.get("task_id"), "stage_id": request.get("stage_id"),
        "job_record_id": (request.get("job_reference") or {}).get("job_record_id") if isinstance(request.get("job_reference"), Mapping) else None,
        "job_artifact_manifest_sha256": request.get("job_artifact_manifest_sha256"),
        "analysis_run_id": None, "analysis_run_locator": None,
        "input_artifacts": [], "consumed_input_artifacts": [], "derived_artifacts": [],
        "operation_id": request.get("operation_id"), "operation_version": request.get("operation_version"),
        "operation": {
            "operation_id": request.get("operation_id"),
            "operation_version": request.get("operation_version"),
            "effective_parameters": {},
        },
        "effective_parameters": {}, "software": {"Data_analysis": DATA_ANALYSIS_VERSION},
        "qc": {"status": "not_assessed", "checks": []},
        "evidence_package": None, "warnings": [], "blocking_reasons": blockers,
        "provenance": None,
    }



def _registered_output_descriptor(project_root: Path, artifact_id: str) -> dict[str, Any]:
    record = load_artifact_record(project_root, artifact_id)
    path = resolve_artifact_path(project_root, artifact_id)
    return {
        "artifact_id": artifact_id,
        "sha256": sha256_file(path),
        "format_id": record.get("format_id"),
        "role": record.get("role") or record.get("source_class") or "derived_output",
        "source_locator": {
            "stored_relative_path": record.get("stored_relative_path") or record.get("relative_path"),
            "original_name": record.get("original_name"),
        },
        "parent_artifact_ids": list(record.get("parent_artifact_ids") or []),
        "artifact": dict(record),
    }


def _is_reparse_point(path: Path) -> bool:
    """Return whether an existing component is a symlink or Windows reparse point."""
    try:
        metadata = path.lstat()
    except FileNotFoundError:
        return False
    if path.is_symlink():
        return True
    junction_check = getattr(path, "is_junction", None)
    if callable(junction_check) and junction_check():
        return True
    reparse_attribute = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
    return bool(getattr(metadata, "st_file_attributes", 0) & reparse_attribute)


def _after_job_cube_path_preflight(root: Path, fingerprint: str, operation_subdir: str) -> None:
    """Race-injection seam: runs after lexical checks and before no-follow directory pinning."""


def _extended_windows_path(path: Path) -> str:
    value = os.path.abspath(os.fspath(path))
    if value.startswith("\\\\?\\"):
        return value
    if value.startswith("\\\\"):
        return "\\\\?\\UNC\\" + value[2:]
    return "\\\\?\\" + value


def _windows_directory_file_info(handle, path: Path):
    from ctypes import wintypes

    class _ByHandleFileInformation(ctypes.Structure):
        _fields_ = [
            ("dwFileAttributes", wintypes.DWORD),
            ("ftCreationTime", wintypes.FILETIME),
            ("ftLastAccessTime", wintypes.FILETIME),
            ("ftLastWriteTime", wintypes.FILETIME),
            ("dwVolumeSerialNumber", wintypes.DWORD),
            ("nFileSizeHigh", wintypes.DWORD),
            ("nFileSizeLow", wintypes.DWORD),
            ("nNumberOfLinks", wintypes.DWORD),
            ("nFileIndexHigh", wintypes.DWORD),
            ("nFileIndexLow", wintypes.DWORD),
        ]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    get_information = kernel32.GetFileInformationByHandle
    get_information.argtypes = [wintypes.HANDLE, ctypes.POINTER(_ByHandleFileInformation)]
    get_information.restype = wintypes.BOOL
    info = _ByHandleFileInformation()
    if not get_information(handle, ctypes.byref(info)):
        raise ctypes.WinError(ctypes.get_last_error())
    if not (info.dwFileAttributes & 0x00000010) or (info.dwFileAttributes & 0x00000400):
        raise OSError(f"directory component is not a plain directory: {path}")
    return info


def _close_windows_directory_handle(handle) -> None:
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL
    kernel32.CloseHandle(handle)


def _open_windows_directory_handle(path: Path):
    """Open a trusted root without following reparse points, denying write/delete opens."""
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    create_file = kernel32.CreateFileW
    create_file.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
        wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
    ]
    create_file.restype = wintypes.HANDLE
    handle = create_file(
        _extended_windows_path(path),
        0x00000001 | 0x00000002 | 0x00000004 | 0x00000020 | 0x00000080,  # LIST_DIRECTORY | ADD_FILE | ADD_SUBDIRECTORY | TRAVERSE | READ_ATTRIBUTES
        0x00000001,  # FILE_SHARE_READ only; denies new write/delete handles
        None,
        3,  # OPEN_EXISTING
        0x02000000 | 0x00200000,  # BACKUP_SEMANTICS | OPEN_REPARSE_POINT
        None,
    )
    invalid_handle = ctypes.c_void_p(-1).value
    if handle is None or handle == invalid_handle:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        _windows_directory_file_info(handle, path)
    except OSError:
        _close_windows_directory_handle(handle)
        raise
    return handle


def _open_or_create_windows_child_directory(parent_handle, name: str, path: Path):
    """Atomically open/create one child relative to a pinned parent directory handle."""
    from ctypes import wintypes

    class _UnicodeString(ctypes.Structure):
        _fields_ = [
            ("Length", wintypes.USHORT),
            ("MaximumLength", wintypes.USHORT),
            ("Buffer", wintypes.LPWSTR),
        ]

    class _ObjectAttributes(ctypes.Structure):
        _fields_ = [
            ("Length", wintypes.ULONG),
            ("RootDirectory", wintypes.HANDLE),
            ("ObjectName", ctypes.POINTER(_UnicodeString)),
            ("Attributes", wintypes.ULONG),
            ("SecurityDescriptor", wintypes.LPVOID),
            ("SecurityQualityOfService", wintypes.LPVOID),
        ]

    class _IoStatusBlock(ctypes.Structure):
        _fields_ = [
            ("Status", ctypes.c_void_p),
            ("Information", ctypes.c_size_t),
        ]

    name_buffer = ctypes.create_unicode_buffer(name)
    unicode_name = _UnicodeString(
        len(name.encode("utf-16-le")),
        len(name.encode("utf-16-le")) + ctypes.sizeof(wintypes.WCHAR),
        ctypes.cast(name_buffer, wintypes.LPWSTR),
    )
    object_attributes = _ObjectAttributes(
        ctypes.sizeof(_ObjectAttributes),
        parent_handle,
        ctypes.pointer(unicode_name),
        0x00000040,  # OBJ_CASE_INSENSITIVE
        None,
        None,
    )
    io_status = _IoStatusBlock()
    child_handle = wintypes.HANDLE()

    ntdll = ctypes.WinDLL("ntdll")
    nt_create_file = ntdll.NtCreateFile
    nt_create_file.argtypes = [
        ctypes.POINTER(wintypes.HANDLE),
        wintypes.ULONG,
        ctypes.POINTER(_ObjectAttributes),
        ctypes.POINTER(_IoStatusBlock),
        ctypes.c_void_p,
        wintypes.ULONG,
        wintypes.ULONG,
        wintypes.ULONG,
        wintypes.ULONG,
        ctypes.c_void_p,
        wintypes.ULONG,
    ]
    nt_create_file.restype = ctypes.c_long

    desired_access = (
        0x00000001  # FILE_LIST_DIRECTORY
        | 0x00000002  # FILE_ADD_FILE
        | 0x00000004  # FILE_ADD_SUBDIRECTORY
        | 0x00000020  # FILE_TRAVERSE
        | 0x00000080  # FILE_READ_ATTRIBUTES
        | 0x00100000  # SYNCHRONIZE
    )
    create_options = (
        0x00000001  # FILE_DIRECTORY_FILE
        | 0x00000020  # FILE_SYNCHRONOUS_IO_NONALERT
        | 0x00200000  # FILE_OPEN_REPARSE_POINT
    )
    status = nt_create_file(
        ctypes.byref(child_handle),
        desired_access,
        ctypes.byref(object_attributes),
        ctypes.byref(io_status),
        None,
        0x00000010,  # FILE_ATTRIBUTE_DIRECTORY
        0x00000001,  # FILE_SHARE_READ only
        3,  # FILE_OPEN_IF: create if absent, otherwise open the existing object
        create_options,
        None,
        0,
    )
    if status < 0:
        status_to_error = ntdll.RtlNtStatusToDosError
        status_to_error.argtypes = [wintypes.ULONG]
        status_to_error.restype = wintypes.ULONG
        error_code = status_to_error(ctypes.c_ulong(status).value)
        raise ctypes.WinError(error_code)

    try:
        _windows_directory_file_info(child_handle, path)
    except OSError:
        _close_windows_directory_handle(child_handle)
        raise
    return child_handle


@contextmanager
def _windows_directory_chain_guard(root: Path, path_parts: Sequence[str]) -> Iterator[Path]:
    """Pin every directory with no-follow handles until all Cube outputs are published."""
    handles = []
    current = root
    try:
        handles.append(_open_windows_directory_handle(current))
        for part in path_parts:
            current = current / part
            # NtCreateFile resolves the leaf relative to the already-pinned parent,
            # atomically creates/opens it without following reparse points, and returns
            # a handle whose share mode denies later WRITE and DELETE opens.
            handles.append(
                _open_or_create_windows_child_directory(handles[-1], part, current)
            )
    except OSError as exc:
        for handle in reversed(handles):
            _close_windows_directory_handle(handle)
        raise PipelineJobAnalysisError(
            "CROSS_JOB_ARTIFACT",
            f"cannot safely pin the Windows Cube Job output directory chain: {exc}",
        ) from exc

    try:
        yield current
    finally:
        for handle in reversed(handles):
            _close_windows_directory_handle(handle)


@contextmanager
def _job_cube_output_dir(root: Path, fingerprint: str, operation_subdir: str) -> Iterator[str]:
    """Pin the verified Job output directory through file publication and Artifact registration."""
    if not re.fullmatch(r"[0-9a-f]{64}", fingerprint):
        raise PipelineJobAnalysisError("METADATA_AMBIGUITY", "invalid Job request fingerprint")
    if operation_subdir not in {"cube_isosurface", "cube_density_difference"}:
        raise PipelineJobAnalysisError("METADATA_AMBIGUITY", "unsupported Job Cube output scope")

    project_root = root.expanduser().resolve(strict=True)
    if not project_root.is_dir():
        raise PipelineJobAnalysisError("METADATA_AMBIGUITY", "project root must be a directory")
    data_root = project_root / "data"
    derived_root = data_root / "derived"
    jobs_root_path = derived_root / "pipeline_job_analysis"
    for component in (data_root, derived_root, jobs_root_path):
        if _is_reparse_point(component):
            raise PipelineJobAnalysisError(
                "CROSS_JOB_ARTIFACT",
                f"Cube Job output path contains a symlink or reparse point: {component}",
            )

    trusted_derived_root = derived_root.resolve(strict=False)
    trusted_jobs_root = jobs_root_path.resolve(strict=False)
    try:
        trusted_jobs_root.relative_to(trusted_derived_root)
    except ValueError as exc:
        raise PipelineJobAnalysisError(
            "CROSS_JOB_ARTIFACT",
            "trusted pipeline_job_analysis root escapes project data/derived",
        ) from exc

    expected_job_root = trusted_jobs_root / fingerprint
    target = expected_job_root / operation_subdir
    for component in (expected_job_root, target):
        if _is_reparse_point(component):
            raise PipelineJobAnalysisError(
                "CROSS_JOB_ARTIFACT",
                f"Cube Job output path contains a symlink or reparse point: {component}",
            )

    resolved_target = target.resolve(strict=False)
    try:
        resolved_target.relative_to(expected_job_root)
    except ValueError as exc:
        raise PipelineJobAnalysisError(
            "CROSS_JOB_ARTIFACT",
            "Cube output path escapes the expected request-fingerprint directory",
        ) from exc
    for component in (expected_job_root, target):
        if _is_reparse_point(component):
            raise PipelineJobAnalysisError(
                "CROSS_JOB_ARTIFACT",
                f"Cube Job output path contains a symlink or reparse point: {component}",
            )

    # The race window is closed by opening/pinning the chain immediately after preflight.
    _after_job_cube_path_preflight(project_root, fingerprint, operation_subdir)
    path_parts = ("data", "derived", "pipeline_job_analysis", fingerprint, operation_subdir)
    if os.name == "nt":
        with _windows_directory_chain_guard(project_root, path_parts) as pinned_target:
            yield str(pinned_target)
        return

    # Non-Windows fallback retains fail-closed reparse checks; Windows uses the
    # stronger handle/share-mode guard above for concurrent directory replacement.
    current = project_root
    for part in path_parts:
        current = current / part
        try:
            current.mkdir()
        except FileExistsError:
            pass
        if _is_reparse_point(current):
            raise PipelineJobAnalysisError(
                "CROSS_JOB_ARTIFACT",
                f"Cube Job output path contains a symlink or reparse point: {current}",
            )
        current = current.resolve(strict=True)
        try:
            current.relative_to(project_root)
        except ValueError as exc:
            raise PipelineJobAnalysisError(
                "CROSS_JOB_ARTIFACT",
                "Cube output path escaped the project root during directory creation",
            ) from exc
    yield str(current)


def run_job_analysis(request: Mapping[str, Any], *, project_root: str | Path) -> dict[str, Any]:
    """Execute one canonical Job-scoped request against registered Data_analysis Artifacts."""
    if not isinstance(request, Mapping):
        error = _blocker("METADATA_AMBIGUITY", "request must be an object")
        return _response_base({}, status="blocked", blockers=[error])
    try:
        if request.get("contract_id") != CONTRACT_ID or request.get("contract_version") != CONTRACT_VERSION:
            raise PipelineJobAnalysisError("METADATA_SOURCE_CONFLICT", f"expected {CONTRACT_ID} {CONTRACT_VERSION}")
        for key in ("request_id", "project_run_id", "workflow_run_id", "task_id", "stage_id", "operation_id", "operation_version", "idempotency_key"):
            _text(request, key)
        producer_input = request.get("producer_provenance")
        if not isinstance(producer_input, Mapping):
            raise PipelineJobAnalysisError("METADATA_AMBIGUITY", "producer_provenance must be an object")
        if not re.fullmatch(r"[a-fA-F0-9]{40,64}", str(producer_input.get("pipeline_commit", ""))):
            raise PipelineJobAnalysisError("METADATA_AMBIGUITY", "producer_provenance.pipeline_commit must be a commit SHA")
        if not isinstance(request.get("parameters"), Mapping) or not isinstance(request.get("confirmed_metadata"), Mapping):
            raise PipelineJobAnalysisError("METADATA_AMBIGUITY", "parameters and confirmed_metadata must be objects")
        output_policy = request.get("output_policy")
        if not isinstance(output_policy, Mapping) or output_policy.get("persist_derived_artifacts") is not True or output_policy.get("create_evidence_package") is not True:
            raise PipelineJobAnalysisError("METADATA_AMBIGUITY", "output_policy must require persist_derived_artifacts and create_evidence_package")
        root = Path(project_root).expanduser().resolve(strict=True)
        if not root.is_dir():
            raise PipelineJobAnalysisError("METADATA_AMBIGUITY", "project_root must be an existing directory")
        manifest, manifest_sha, identity = _manifest(request)
        producer = _validate_producer(request, identity["job_reference"], manifest_sha)
        verified = _verify_registry_members(root, identity["members"], identity["job_reference"])
        verified_by_id = {item["artifact_id"]: item for item in verified}
        selected = [verified_by_id[item] for item in request["selected_input_artifact_ids"]]
        scope = _scope(request, manifest, manifest_sha, producer)
        fingerprint = _fingerprint(request, scope)
        prior = _existing_run(root, job_record_id=identity["job_reference"]["job_record_id"], key=request["idempotency_key"], fingerprint=fingerprint)
        if prior is not None:
            return _restore_response(root, prior, request, scope, fingerprint)

        operation_id = request["operation_id"]
        params = dict(request["parameters"])
        metadata = dict(request["confirmed_metadata"])
        if operation_id in {"md.rdf", "md.msd"}:
            from .md_operations import get_md_operation, run_md_operation
            descriptor = get_md_operation(operation_id)
            if descriptor.get("operation_version") != request["operation_version"]:
                raise PipelineJobAnalysisError("METADATA_SOURCE_CONFLICT", "MD operation version does not match the registered operation")
            input_roles = {item["role"] for item in selected}
            if "cp2k_input" not in input_roles or "position_trajectory" not in input_roles:
                raise PipelineJobAnalysisError("MISSING_ARTIFACT", "MD operations require selected CP2K input and position_trajectory Artifacts")
            position_ids = [item["artifact_id"] for item in selected if item["role"] == "position_trajectory"]
            if len(position_ids) != 1:
                raise PipelineJobAnalysisError("METADATA_AMBIGUITY", "exactly one selected position trajectory is required")
            params.setdefault("trajectory_artifact_id", position_ids[0])
            params.setdefault("trajectory_role", "positions")
            # The complete manifest has been integrity-checked above. Only explicitly selected
            # inputs are exposed to the MD resolver; unselected optional files are not consumed.
            all_job_for_md = [
                {k: item[k] for k in ("artifact_id", "sha256", "format_id", "role", "path", "job_reference", "parent_artifact_ids", "size_bytes", "direction")}
                for item in verified
            ]
            result = run_md_operation(
                operation_id, project_root=root, input_artifact_ids=[item["artifact_id"] for item in selected],
                parameters=params, metadata={**metadata, "pipeline_job_analysis": scope},
                pipeline_task_id=request["task_id"], idempotency_key=request["idempotency_key"],
                upstream_job_reference=identity["job_reference"]["scheduler_job_id"],
                job_artifacts=all_job_for_md,
                job_reference=identity["job_reference"],
                selected_input_artifact_ids=[item["artifact_id"] for item in selected],
            )
            if result.get("status") != "completed":
                blocker = result.get("blocker") or {}
                code = _map_error_code(str(blocker.get("code") or "ANALYSIS_BLOCKED"))
                raise PipelineJobAnalysisError(code, str(blocker.get("message") or result.get("error") or "MD operation blocked"), details=blocker.get("details"))
            run_path = Path(result["analysis_run_record_path"])
            run = dict(result["analysis_run_record"])
            output_artifacts = list(result.get("output_artifacts", []))
            consumed_ids = list(run.get("input_artifact_ids", []))
            consumed = [verified_by_id[item] for item in consumed_ids]
            run["job_scoped_provenance"] = {
                **scope, "request_fingerprint": fingerprint,
                "derived_artifact_ids": [item["artifact_id"] for item in output_artifacts],
            }
            _write_analysis_run(run_path, run)
            for item in output_artifacts:
                _attach_scope_to_artifact(root, item["artifact_id"], {**scope, "request_fingerprint": fingerprint})
            from .evidence import build_evidence_package
            package = build_evidence_package(md_analysis_runs=[run_path], question=f"Pipeline Job {identity['job_reference']['job_record_id']} / {operation_id}")
            software = dict(result.get("library_versions") or {})
            effective = dict(run.get("parameters") or {})
            warnings = list(result.get("warnings") or [])
        elif operation_id.startswith("dft."):
            from .dft_operations import get_dft_operation, run_dft_operation
            descriptor = get_dft_operation(operation_id)
            if descriptor is None or descriptor.get("status") != "implemented":
                raise PipelineJobAnalysisError("UNSUPPORTED_FORMAT", f"DFT operation is not registered as implemented: {operation_id}")
            if descriptor.get("operation_version", "1.0.0") != request["operation_version"]:
                raise PipelineJobAnalysisError("METADATA_SOURCE_CONFLICT", "DFT operation version does not match the registry")
            from .dft_provenance import create_dft_analysis_run, persist_dft_analysis_run
            from .evidence import build_evidence_package

            selected_ids = [item["artifact_id"] for item in selected]
            output_members = [item for item in verified if item["direction"] == "output"]
            output_ids = [item["artifact_id"] for item in output_members]
            if operation_id == "dft.artifact.read":
                if len(selected) != 1:
                    raise PipelineJobAnalysisError("METADATA_AMBIGUITY", "dft.artifact.read requires exactly one selected input Artifact")
                source = selected[0]
                read_params = dict(params)
                # File paths and formats come only from the consumer-side Registry resolver.
                read_params.update({"path": source["path"], "format_id": source["format_id"]})
                parsed = run_dft_operation(operation_id, **read_params)
                if parsed.get("status") not in {"parsed", "validated"}:
                    status = str(parsed.get("status") or "")
                    code = "UNSUPPORTED_FORMAT" if status == "unsupported_format" else "PARSE_FAILURE"
                    raise PipelineJobAnalysisError(code, str(parsed.get("error") or f"DFT reader returned {status or 'no status'}"))
                output_rel = f"data/derived/pipeline_job_analysis/{fingerprint}/dft_reader_result.json"
                output_path = _write_json_new(root, output_rel, parsed)
                derived = _register_derived_once(
                    root, output_path, source_artifact_ids=[source["artifact_id"]],
                    format_id="json_records", source_class="computational_output",
                    parser_id=str(parsed.get("reader_id") or "data_analysis.pipeline_api"),
                    parser_version=str(parsed.get("reader_version") or DATA_ANALYSIS_VERSION),
                    parse_status="parsed", parse_assurance="structurally_validated",
                    quality_status="not_assessed", analysis_eligibility="not_assessed",
                    use_status="undecided",
                    provenance={"operation_id": operation_id, "operation_version": request["operation_version"],
                                "pipeline_job_analysis": {**scope, "request_fingerprint": fingerprint}},
                    limitations=["Reader success is not scientific quality control or scientific validation."],
                )
                run = create_dft_analysis_run(
                    operation_id=operation_id, operation_version=request["operation_version"],
                    input_artifacts=[{k: source[k] for k in ("artifact_id", "sha256", "role", "format_id", "source_locator")}],
                    output_artifacts=[{k: derived[k] for k in ("artifact_id", "sha256", "role", "format_id", "source_locator")}],
                    parameters=params,
                    software={"Data_analysis": DATA_ANALYSIS_VERSION,
                              "DFT_reader": str(parsed.get("reader_id") or "unknown"),
                              "DFT_reader_version": str(parsed.get("reader_version") or "unknown")},
                    upstream_job_reference=identity["job_reference"]["scheduler_job_id"],
                    warnings=list(parsed.get("warnings") or []), qc_status="not_assessed",
                    environment={"pipeline_job_analysis": scope},
                )
                run["job_scoped_provenance"] = {
                    **scope, "request_fingerprint": fingerprint,
                    "derived_artifact_ids": [derived["artifact_id"]],
                }
                run_path = Path(persist_dft_analysis_run(str(root), run))
                output_artifacts = [derived]
                consumed = [source]
                package = build_evidence_package(
                    dft_analysis_runs=[run_path],
                    question=f"Pipeline Job {identity['job_reference']['job_record_id']} / {operation_id}",
                )
                software = dict(run.get("software") or {})
                effective = dict(params)
                warnings = list(parsed.get("warnings") or [])

            elif operation_id == "dft.pdos.plot":
                pdos_inputs = [item for item in selected if item["role"] == "pdos" and item["format_id"] == "cp2k_pdos"]
                if not pdos_inputs or any(item["role"] not in {"pdos", "cp2k_input"} for item in selected):
                    raise PipelineJobAnalysisError(
                        "ROLE_MISMATCH",
                        "dft.pdos.plot requires one or more pdos/cp2k_pdos inputs; optional selected cp2k_input Artifacts may anchor calculation provenance",
                    )
                pdos_ids = [item["artifact_id"] for item in pdos_inputs]
                plot_params = dict(params)
                plot_params.pop("project_root", None)
                plot_params.pop("artifact_ids", None)
                declared_calculation_inputs = plot_params.get("calculation_input_artifact_ids")
                if declared_calculation_inputs is not None and (
                    not isinstance(declared_calculation_inputs, list)
                    or not set(declared_calculation_inputs).issubset({item["artifact_id"] for item in selected if item["role"] == "cp2k_input"})
                ):
                    raise PipelineJobAnalysisError(
                        "ROLE_MISMATCH",
                        "calculation_input_artifact_ids must be selected Job cp2k_input members",
                    )
                plot_params.pop("calculation_input_artifact_ids", None)
                plotted = run_dft_operation(
                    operation_id, project_root=str(root), artifact_ids=pdos_ids, **plot_params,
                )
                if plotted.get("status") != "completed":
                    operation_status = str(plotted.get("status") or "unknown")
                    raise PipelineJobAnalysisError(
                        "OPERATION_FAILURE" if operation_status != "artifact_recovery_required" else "ARTIFACT_RECOVERY_REQUIRED",
                        str((plotted.get("result") or {}).get("error") or plotted.get("error") or f"PDOS plot returned {operation_status}"),
                        details={"operation_id": operation_id, "operation_status": operation_status,
                                 "selected_input_artifact_ids": selected_ids,
                                 "operation_result": plotted.get("result")},
                    )
                summary = plotted.get("result") if isinstance(plotted.get("result"), Mapping) else {}
                run_path = Path(str(summary.get("analysis_run_path") or ""))
                if not run_path.is_absolute():
                    run_path = root / run_path
                if not run_path.is_file():
                    raise PipelineJobAnalysisError("MISSING_ARTIFACT", "PDOS operation did not persist a readable Analysis Run")
                run = json.loads(run_path.read_text(encoding="utf-8"))
                run_input_ids = list(run.get("input_artifact_ids") or [])
                if not run_input_ids or not set(run_input_ids).issubset(set(selected_ids)):
                    raise PipelineJobAnalysisError(
                        "CROSS_JOB_ARTIFACT",
                        "PDOS Analysis Run input lineage must be contained in the explicitly selected Job input Artifacts",
                        details={"analysis_run_input_artifact_ids": run_input_ids, "selected_input_artifact_ids": selected_ids},
                    )
                output_artifacts = [
                    _registered_output_descriptor(root, aid)
                    for aid in list(run.get("output_artifact_ids") or [])
                ]
                run["job_scoped_provenance"] = {
                    **scope, "request_fingerprint": fingerprint,
                    "derived_artifact_ids": [item["artifact_id"] for item in output_artifacts],
                }
                _write_analysis_run(run_path, run)
                for item in output_artifacts:
                    _attach_scope_to_artifact(root, item["artifact_id"], {**scope, "request_fingerprint": fingerprint})
                consumed = [verified_by_id[aid] for aid in run_input_ids]
                package = build_evidence_package(
                    dft_analysis_runs=[run_path],
                    question=f"Pipeline Job {identity['job_reference']['job_record_id']} / {operation_id}",
                )
                software = dict(run.get("software") or {})
                effective = dict(run.get("parameters") or {})
                warnings = list(run.get("warnings") or [])

            elif operation_id == "dft.cube.read":
                if len(selected) != 1 or selected[0]["role"] != "volumetric_field" or selected[0]["format_id"] != "gaussian_cube":
                    raise PipelineJobAnalysisError(
                        "ROLE_MISMATCH",
                        "dft.cube.read requires exactly one selected volumetric_field Artifact with format_id=gaussian_cube",
                    )
                source = selected[0]
                cube_params = dict(params)
                for reserved in ("project_root", "source_artifact_id"):
                    cube_params.pop(reserved, None)
                parsed = run_dft_operation(
                    operation_id, project_root=str(root), source_artifact_id=source["artifact_id"], **cube_params,
                )
                if parsed.get("status") != "parsed":
                    operation_status = str(parsed.get("status") or "unknown")
                    blocker_codes = {
                        "source_unavailable": "MISSING_ARTIFACT",
                        "source_changed": "ARTIFACT_SHA_MISMATCH",
                        "corrupt_input": "PARSE_FAILURE",
                        "unsupported_format": "UNSUPPORTED_FORMAT",
                        "reader_unavailable": "OPERATION_UNAVAILABLE",
                    }
                    raise PipelineJobAnalysisError(
                        blocker_codes.get(operation_status, "OPERATION_FAILURE"),
                        str(parsed.get("error") or f"Cube reader returned {operation_status}"),
                        details={"operation_id": operation_id, "operation_status": operation_status,
                                 "source_artifact_id": source["artifact_id"],
                                 "failure_stage": parsed.get("failure_stage"),
                                 "diagnostics": parsed.get("diagnostics")},
                    )
                run_path = Path(str(parsed.get("analysis_run_path") or ""))
                if not run_path.is_absolute():
                    run_path = root / run_path
                if not run_path.is_file():
                    raise PipelineJobAnalysisError("MISSING_ARTIFACT", "Cube reader did not persist its Analysis Run")
                run = json.loads(run_path.read_text(encoding="utf-8"))
                output_artifacts = [
                    _registered_output_descriptor(root, aid)
                    for aid in list(run.get("output_artifact_ids") or [])
                ]
                if len(output_artifacts) < 2:
                    raise PipelineJobAnalysisError("MISSING_ARTIFACT", "Cube reader must persist both volume and metadata Artifacts")
                run["job_scoped_provenance"] = {
                    **scope, "request_fingerprint": fingerprint,
                    "derived_artifact_ids": [item["artifact_id"] for item in output_artifacts],
                }
                _write_analysis_run(run_path, run)
                for item in output_artifacts:
                    _attach_scope_to_artifact(root, item["artifact_id"], {**scope, "request_fingerprint": fingerprint})
                consumed = [source]
                package = build_evidence_package(
                    dft_analysis_runs=[run_path],
                    question=f"Pipeline Job {identity['job_reference']['job_record_id']} / {operation_id}",
                )
                software = dict(run.get("software") or {})
                effective = dict(params)
                warnings = list(parsed.get("warnings") or [])

            elif operation_id == "dft.cube.slice.plot":
                volume_inputs = [item for item in selected if item["role"] == "volumetric_field" and item["format_id"] == "dft_cube_volume_npy"]
                metadata_inputs = [item for item in selected if item["role"] == "volumetric_metadata" and item["format_id"] == "dft_cube_volume_metadata"]
                if len(selected) != 2 or len(volume_inputs) != 1 or len(metadata_inputs) != 1:
                    raise PipelineJobAnalysisError(
                        "ROLE_MISMATCH",
                        "dft.cube.slice.plot requires exactly one selected dft_cube_volume_npy volumetric_field Artifact and one dft_cube_volume_metadata volumetric_metadata Artifact",
                    )
                slice_params = dict(params)
                for reserved in ("project_root", "volume_artifact_id", "metadata_artifact_id"):
                    slice_params.pop(reserved, None)
                plotted = run_dft_operation(
                    operation_id, project_root=str(root),
                    volume_artifact_id=volume_inputs[0]["artifact_id"],
                    metadata_artifact_id=metadata_inputs[0]["artifact_id"],
                    **slice_params,
                )
                if plotted.get("status") not in {"completed", "completed_with_warnings"}:
                    operation_status = str(plotted.get("status") or "unknown")
                    raise PipelineJobAnalysisError(
                        "OPERATION_FAILURE",
                        str(plotted.get("error") or f"Cube slice operation returned {operation_status}"),
                        details={"operation_id": operation_id, "operation_status": operation_status,
                                 "selected_input_artifact_ids": selected_ids},
                    )
                run_path = Path(str(plotted.get("analysis_run_path") or ""))
                if not run_path.is_absolute():
                    run_path = root / run_path
                if not run_path.is_file():
                    raise PipelineJobAnalysisError("MISSING_ARTIFACT", "Cube slice operation did not persist its Analysis Run")
                run = json.loads(run_path.read_text(encoding="utf-8"))
                output_artifacts = [
                    _registered_output_descriptor(root, aid)
                    for aid in list(run.get("output_artifact_ids") or [])
                ]
                run["job_scoped_provenance"] = {
                    **scope, "request_fingerprint": fingerprint,
                    "derived_artifact_ids": [item["artifact_id"] for item in output_artifacts],
                }
                _write_analysis_run(run_path, run)
                for item in output_artifacts:
                    _attach_scope_to_artifact(root, item["artifact_id"], {**scope, "request_fingerprint": fingerprint})
                consumed = selected
                package = build_evidence_package(
                    dft_analysis_runs=[run_path],
                    question=f"Pipeline Job {identity['job_reference']['job_record_id']} / {operation_id}",
                )
                software = dict(run.get("software") or {})
                effective = dict(run.get("parameters") or {})
                warnings = list(run.get("warnings") or [])

            elif operation_id == "dft.cube.isosurface.plot":
                volume_inputs = [item for item in selected if item["role"] == "volumetric_field" and item["format_id"] == "dft_cube_volume_npy"]
                metadata_inputs = [item for item in selected if item["role"] == "volumetric_metadata" and item["format_id"] == "dft_cube_volume_metadata"]
                if len(selected) != 2 or len(volume_inputs) != 1 or len(metadata_inputs) != 1:
                    raise PipelineJobAnalysisError(
                        "ROLE_MISMATCH",
                        "dft.cube.isosurface.plot requires exactly one registered volume NPY and one matching volume metadata Artifact",
                    )
                iso_params = dict(params)
                for reserved in ("project_root", "volume_artifact_id", "metadata_artifact_id"):
                    iso_params.pop(reserved, None)
                # A request parameter must never redirect a Job-scoped operation.
                iso_params.pop("output_dir", None)
                with _job_cube_output_dir(root, fingerprint, "cube_isosurface") as job_output_dir:
                    iso_params["output_dir"] = job_output_dir
                    plotted = run_dft_operation(
                        operation_id, project_root=str(root),
                        volume_artifact_id=volume_inputs[0]["artifact_id"],
                        metadata_artifact_id=metadata_inputs[0]["artifact_id"],
                        **iso_params,
                    )
                    if plotted.get("status") != "completed":
                        operation_status = str(plotted.get("status") or "unknown")
                        blocker_code = "OPERATION_UNAVAILABLE" if operation_status == "operation_unavailable" else "OPERATION_FAILURE"
                        raise PipelineJobAnalysisError(
                            blocker_code,
                            str(plotted.get("error") or f"Cube isosurface operation returned {operation_status}"),
                            details={"operation_id": operation_id, "operation_status": operation_status,
                                     "selected_input_artifact_ids": selected_ids},
                        )
                    run_path = Path(str(plotted.get("analysis_run_path") or ""))
                    if not run_path.is_absolute():
                        run_path = root / run_path
                    if not run_path.is_file():
                        raise PipelineJobAnalysisError("MISSING_ARTIFACT", "Cube isosurface operation did not persist its Analysis Run")
                    run = json.loads(run_path.read_text(encoding="utf-8"))
                    output_artifacts = [
                        _registered_output_descriptor(root, aid)
                        for aid in list(run.get("output_artifact_ids") or [])
                    ]
                    run["job_scoped_provenance"] = {
                        **scope, "request_fingerprint": fingerprint,
                        "derived_artifact_ids": [item["artifact_id"] for item in output_artifacts],
                    }
                    _write_analysis_run(run_path, run)
                    for item in output_artifacts:
                        _attach_scope_to_artifact(root, item["artifact_id"], {**scope, "request_fingerprint": fingerprint})
                    consumed = selected
                    package = build_evidence_package(
                        dft_analysis_runs=[run_path],
                        question=f"Pipeline Job {identity['job_reference']['job_record_id']} / {operation_id}",
                    )
                    software = dict(run.get("software") or {})
                    effective = dict(run.get("parameters") or {})
                    warnings = list(run.get("warnings") or [])

            elif operation_id == "dft.cube.charge_density_difference":
                volume_inputs = [item for item in selected if item["role"] == "volumetric_field" and item["format_id"] == "dft_cube_volume_npy"]
                metadata_inputs = [item for item in selected if item["role"] == "volumetric_metadata" and item["format_id"] == "dft_cube_volume_metadata"]
                parameter_names = (
                    "ab_volume_artifact_id", "ab_metadata_artifact_id",
                    "a_volume_artifact_id", "a_metadata_artifact_id",
                    "b_volume_artifact_id", "b_metadata_artifact_id",
                )
                requested_ids = [params.get(name) for name in parameter_names]
                if (
                    len(selected) != 6
                    or len(volume_inputs) != 3
                    or len(metadata_inputs) != 3
                    or any(not isinstance(value, str) or not value for value in requested_ids)
                    or len(set(requested_ids)) != 6
                    or set(requested_ids) != set(selected_ids)
                ):
                    raise PipelineJobAnalysisError(
                        "ROLE_MISMATCH",
                        "dft.cube.charge_density_difference requires exactly three selected volume NPY Artifacts and three selected volume metadata Artifacts, with explicit AB/A/B IDs",
                        details={"selected_input_artifact_ids": selected_ids, "requested_input_artifact_ids": requested_ids},
                    )
                selected_by_id = {item["artifact_id"]: item for item in selected}
                for index, name in enumerate(parameter_names):
                    expected_format = "dft_cube_volume_npy" if index % 2 == 0 else "dft_cube_volume_metadata"
                    expected_role = "volumetric_field" if index % 2 == 0 else "volumetric_metadata"
                    member = selected_by_id[str(params[name])]
                    if member["format_id"] != expected_format or member["role"] != expected_role:
                        raise PipelineJobAnalysisError(
                            "ROLE_MISMATCH",
                            f"{name} must identify a selected {expected_format} Artifact with role {expected_role}",
                        )
                diff_params = dict(params)
                diff_params.pop("project_root", None)
                diff_params.pop("idempotency_key", None)
                diff_params.pop("operation_id", None)
                # A request parameter must never redirect a Job-scoped operation.
                diff_params.pop("output_dir", None)
                with _job_cube_output_dir(root, fingerprint, "cube_density_difference") as job_output_dir:
                    diff_params["output_dir"] = job_output_dir
                    plotted = run_dft_operation(
                        operation_id, project_root=str(root), **diff_params,
                    )
                    if plotted.get("status") != "completed":
                        operation_status = str(plotted.get("status") or "unknown")
                        blocker_code = "OPERATION_UNAVAILABLE" if operation_status == "operation_unavailable" else "OPERATION_FAILURE"
                        raise PipelineJobAnalysisError(
                            blocker_code,
                            str(plotted.get("error") or f"Cube charge-density-difference operation returned {operation_status}"),
                            details={"operation_id": operation_id, "operation_status": operation_status,
                                     "selected_input_artifact_ids": selected_ids},
                        )
                    run_path = Path(str(plotted.get("analysis_run_path") or ""))
                    if not run_path.is_absolute():
                        run_path = root / run_path
                    if not run_path.is_file():
                        raise PipelineJobAnalysisError("MISSING_ARTIFACT", "Cube density-difference operation did not persist its Analysis Run")
                    run = json.loads(run_path.read_text(encoding="utf-8"))
                    output_artifacts = [
                        _registered_output_descriptor(root, aid)
                        for aid in list(run.get("output_artifact_ids") or [])
                    ]
                    run["job_scoped_provenance"] = {
                        **scope, "request_fingerprint": fingerprint,
                        "derived_artifact_ids": [item["artifact_id"] for item in output_artifacts],
                    }
                    _write_analysis_run(run_path, run)
                    for item in output_artifacts:
                        _attach_scope_to_artifact(root, item["artifact_id"], {**scope, "request_fingerprint": fingerprint})
                    consumed = selected
                    package = build_evidence_package(
                        dft_analysis_runs=[run_path],
                        question=f"Pipeline Job {identity['job_reference']['job_record_id']} / {operation_id}",
                    )
                    software = dict(run.get("software") or {})
                    effective = dict(run.get("parameters") or {})
                    warnings = list(run.get("warnings") or [])

            elif operation_id == "dft.scf.convergence.plot":
                if len(selected) != 1:
                    raise PipelineJobAnalysisError(
                        "METADATA_AMBIGUITY",
                        "dft.scf.convergence.plot requires exactly one selected CP2K output Artifact",
                    )
                source = selected[0]
                plotted = run_dft_operation(
                    operation_id,
                    project_root=str(root),
                    source_artifact_id=source["artifact_id"],
                    dpi=int(params.get("dpi", 180)),
                )
                if plotted.get("status") != "completed":
                    operation_status = str(plotted.get("status") or "unknown")
                    blocker_codes = {
                        "insufficient_data": "INSUFFICIENT_DATA",
                        "operation_unavailable": "OPERATION_UNAVAILABLE",
                        "output_conflict": "OUTPUT_CONFLICT",
                        "unsupported_format": "UNSUPPORTED_FORMAT",
                        "parse_failed": "PARSE_FAILURE",
                        "artifact_recovery_required": "ARTIFACT_RECOVERY_REQUIRED",
                    }
                    reader_result = plotted.get("reader_result")
                    details = {
                        "operation_id": operation_id,
                        "operation_status": operation_status,
                        "source_artifact_id": source["artifact_id"],
                    }
                    if plotted.get("error") is not None:
                        details["operation_error"] = str(plotted["error"])
                    for diagnostic_key in (
                        "missing_fields", "skipped_segments", "warnings",
                        "registered_artifact_ids", "recovery_journal_path",
                    ):
                        if diagnostic_key in plotted:
                            details[diagnostic_key] = plotted[diagnostic_key]
                    if isinstance(reader_result, Mapping):
                        if reader_result.get("status") is not None:
                            details["reader_status"] = str(reader_result["status"])
                        if reader_result.get("error") is not None:
                            details["reader_error"] = str(reader_result["error"])
                    raise PipelineJobAnalysisError(
                        blocker_codes.get(operation_status, "OPERATION_FAILURE"),
                        str(plotted.get("error") or f"SCF plot operation returned {operation_status}"),
                        details=details,
                    )
                run_path = Path(plotted["analysis_run_path"])
                run = json.loads(run_path.read_text(encoding="utf-8"))
                output_artifacts = list(plotted.get("derived_artifacts") or [])
                run["job_scoped_provenance"] = {
                    **scope, "request_fingerprint": fingerprint,
                    "derived_artifact_ids": [item["artifact_id"] for item in output_artifacts],
                }
                _write_analysis_run(run_path, run)
                for item in output_artifacts:
                    _attach_scope_to_artifact(
                        root, item["artifact_id"], {**scope, "request_fingerprint": fingerprint}
                    )
                consumed = [source]
                package = build_evidence_package(
                    dft_analysis_runs=[run_path],
                    question=f"Pipeline Job {identity['job_reference']['job_record_id']} / {operation_id}",
                )
                software = dict(run.get("software") or {})
                effective = dict(run.get("parameters") or {})
                warnings = list(plotted.get("warnings") or [])

            elif operation_id == "dft.provenance.package":
                if not output_members:
                    raise PipelineJobAnalysisError("MISSING_ARTIFACT", "dft.provenance.package requires at least one registered same-Job output Artifact")
                output_descriptors = [
                    {"artifact_id": item["artifact_id"], "sha256": item["sha256"], "role": item["role"]}
                    for item in output_members
                ]
                packaged = run_dft_operation(
                    operation_id, project_root=str(root),
                    input_artifact_ids=selected_ids, output_artifacts=output_descriptors,
                    operation_version=request["operation_version"],
                    parameters=params, software={"Data_analysis": DATA_ANALYSIS_VERSION},
                    upstream_job_reference=identity["job_reference"]["scheduler_job_id"],
                    environment={"pipeline_job_analysis": scope},
                )
                if packaged.get("status") != "completed" or not packaged.get("record_path"):
                    raise PipelineJobAnalysisError("PARSE_FAILURE", str(packaged.get("error") or "DFT provenance packaging failed"))
                run_path = Path(packaged["record_path"])
                run = json.loads(run_path.read_text(encoding="utf-8"))
                run["job_scoped_provenance"] = {
                    **scope, "request_fingerprint": fingerprint, "derived_artifact_ids": [],
                }
                _write_analysis_run(run_path, run)
                output_artifacts = []
                consumed = selected
                package = build_evidence_package(
                    dft_analysis_runs=[run_path],
                    question=f"Pipeline Job {identity['job_reference']['job_record_id']} / {operation_id}",
                )
                software = dict(run.get("software") or {})
                effective = dict(run.get("parameters") or {})
                warnings = list(run.get("warnings") or [])

            elif operation_id == "dft.normalized_result.package":
                normalized = params.get("normalized_result")
                if not isinstance(normalized, Mapping):
                    raise PipelineJobAnalysisError("METADATA_AMBIGUITY", "dft.normalized_result.package requires parameters.normalized_result as an object")
                if not output_members:
                    raise PipelineJobAnalysisError("MISSING_ARTIFACT", "dft.normalized_result.package requires at least one registered same-Job output Artifact")
                input_descriptors = [
                    {k: item[k] for k in ("artifact_id", "sha256", "role", "format_id", "source_locator")}
                    for item in selected
                ]
                output_descriptors = [
                    {k: item[k] for k in ("artifact_id", "sha256", "role", "format_id", "source_locator")}
                    for item in output_members
                ]
                base_run = create_dft_analysis_run(
                    operation_id="dft.provenance.package", operation_version="1.0.0",
                    input_artifacts=input_descriptors, output_artifacts=output_descriptors,
                    parameters={"source_operation_id": params.get("source_operation_id", "pipeline.normalized_result")},
                    software={"Data_analysis": DATA_ANALYSIS_VERSION},
                    upstream_job_reference=identity["job_reference"]["scheduler_job_id"],
                    qc_status="not_assessed", environment={"pipeline_job_analysis": scope},
                )
                packaged = run_dft_operation(
                    operation_id, normalized_result=dict(normalized), analysis_run=base_run,
                )
                if packaged.get("status") != "completed" or not isinstance(packaged.get("result"), Mapping):
                    raise PipelineJobAnalysisError("PARSE_FAILURE", str(packaged.get("error") or "normalized DFT result packaging failed"))
                output_rel = f"data/derived/pipeline_job_analysis/{fingerprint}/normalized_dft_result.json"
                output_path = _write_json_new(root, output_rel, packaged["result"])
                parent_ids = list(dict.fromkeys(selected_ids + output_ids))
                derived = _register_derived_once(
                    root, output_path, source_artifact_ids=parent_ids,
                    format_id="json_records", source_class="computational_output",
                    parser_id="data_analysis.dft.normalized_result", parser_version=DATA_ANALYSIS_VERSION,
                    parse_status="parsed", parse_assurance="structurally_validated",
                    quality_status="not_assessed", analysis_eligibility="not_assessed",
                    use_status="undecided",
                    provenance={"operation_id": operation_id, "operation_version": request["operation_version"],
                                "pipeline_job_analysis": {**scope, "request_fingerprint": fingerprint}},
                    limitations=["Normalized-result packaging does not re-run the source calculation or establish scientific QC."],
                )
                run = create_dft_analysis_run(
                    operation_id=operation_id, operation_version=request["operation_version"],
                    input_artifacts=input_descriptors,
                    output_artifacts=[{k: derived[k] for k in ("artifact_id", "sha256", "role", "format_id", "source_locator")}],
                    parameters={k: v for k, v in params.items() if k != "normalized_result"},
                    software={"Data_analysis": DATA_ANALYSIS_VERSION},
                    upstream_job_reference=identity["job_reference"]["scheduler_job_id"],
                    qc_status="not_assessed", environment={"pipeline_job_analysis": scope},
                )
                run["job_scoped_provenance"] = {
                    **scope, "request_fingerprint": fingerprint,
                    "derived_artifact_ids": [derived["artifact_id"]],
                }
                run_path = Path(persist_dft_analysis_run(str(root), run))
                output_artifacts = [derived]
                consumed = selected
                package = build_evidence_package(
                    dft_analysis_runs=[run_path],
                    question=f"Pipeline Job {identity['job_reference']['job_record_id']} / {operation_id}",
                )
                software = dict(run.get("software") or {})
                effective = {k: v for k, v in params.items() if k != "normalized_result"}
                warnings = list(run.get("warnings") or [])

            elif operation_id == "dft.analysis_run.persist":
                supplied_run = params.get("analysis_run")
                if not isinstance(supplied_run, Mapping):
                    raise PipelineJobAnalysisError("METADATA_AMBIGUITY", "dft.analysis_run.persist requires parameters.analysis_run as an object")
                run = dict(supplied_run)
                if run.get("operation_version") != request["operation_version"]:
                    raise PipelineJobAnalysisError("METADATA_SOURCE_CONFLICT", "supplied AnalysisRun operation_version differs from request")
                run_inputs = list(run.get("input_artifact_ids") or [])
                run_outputs = list(run.get("output_artifact_ids") or [])
                if not run_inputs or not set(run_inputs).issubset(set(selected_ids)):
                    raise PipelineJobAnalysisError("ROLE_MISMATCH", "supplied AnalysisRun inputs must be a non-empty subset of selected_input_artifact_ids")
                if not set(run_outputs).issubset(set(output_ids)):
                    raise PipelineJobAnalysisError("CROSS_JOB_ARTIFACT", "supplied AnalysisRun outputs must be members of this Job's output Artifact list")
                for artifact_id in run_inputs:
                    if str((run.get("input_hashes") or {}).get(artifact_id, "")).lower() != verified_by_id[artifact_id]["sha256"]:
                        raise PipelineJobAnalysisError("ARTIFACT_SHA_MISMATCH", f"supplied AnalysisRun input hash mismatch: {artifact_id}")
                for artifact_id in run_outputs:
                    if str((run.get("output_hashes") or {}).get(artifact_id, "")).lower() != verified_by_id[artifact_id]["sha256"]:
                        raise PipelineJobAnalysisError("ARTIFACT_SHA_MISMATCH", f"supplied AnalysisRun output hash mismatch: {artifact_id}")
                run["job_scoped_provenance"] = {
                    **scope, "request_fingerprint": fingerprint, "derived_artifact_ids": [],
                }
                persisted = run_dft_operation(operation_id, project_root=str(root), analysis_run=run)
                if persisted.get("status") != "completed" or not persisted.get("record_path"):
                    raise PipelineJobAnalysisError("PARSE_FAILURE", str(persisted.get("error") or "DFT AnalysisRun persistence failed"))
                run_path = Path(persisted["record_path"])
                run = json.loads(run_path.read_text(encoding="utf-8"))
                output_artifacts = []
                consumed = [verified_by_id[item] for item in run_inputs]
                package = build_evidence_package(
                    dft_analysis_runs=[run_path],
                    question=f"Pipeline Job {identity['job_reference']['job_record_id']} / {operation_id}",
                )
                software = dict(run.get("software") or {})
                effective = {k: v for k, v in params.items() if k != "analysis_run"}
                warnings = list(run.get("warnings") or [])
            else:
                raise PipelineJobAnalysisError("UNSUPPORTED_FORMAT", f"registered DFT operation has no Job-scoped mapping: {operation_id}")
        else:
            raise PipelineJobAnalysisError("UNSUPPORTED_FORMAT", f"operation is not implemented for Job-scoped dispatch: {operation_id}")

        package["pipeline_job_analysis"] = {**scope, "request_fingerprint": fingerprint}
        evidence_rel = f"data/derived/pipeline_job_analysis/evidence/{package['evidence_package_id']}.json"
        evidence_path = _write_json_new(root, evidence_rel, package)
        evidence_parents = list(dict.fromkeys(
            [item["artifact_id"] for item in consumed]
            + [item["artifact_id"] for item in output_artifacts]
            + list(run.get("output_artifact_ids", []))
        ))
        evidence_artifact = _register_derived_once(
            root, evidence_path, source_artifact_ids=evidence_parents,
            format_id="json_records", source_class="computational_output",
            parser_id="data_analysis.pipeline_api.evidence", parser_version=DATA_ANALYSIS_VERSION,
            parse_status="parsed", parse_assurance="structurally_validated",
            provenance={"evidence_package_id": package["evidence_package_id"], "pipeline_job_analysis": {**scope, "request_fingerprint": fingerprint}},
            limitations=["Evidence is a compact provenance export; it is not a scientific QC approval."],
        )
        _attach_scope_to_artifact(root, evidence_artifact["artifact_id"], {**scope, "request_fingerprint": fingerprint})
        run = json.loads(run_path.read_text(encoding="utf-8"))
        derived_response = [
            {
                **{k: item.get(k) for k in ("artifact_id", "sha256", "format_id", "role", "source_locator")},
                "parent_artifact_ids": list(
                    item.get("parent_artifact_ids")
                    or ((item.get("artifact") or {}).get("parent_artifact_ids"))
                    or []
                ),
            }
            for item in output_artifacts
        ]
        derived_response.append({
            "artifact_id": evidence_artifact["artifact_id"], "sha256": evidence_artifact["sha256"],
            "format_id": evidence_artifact["format_id"], "role": "evidence_package",
            "source_locator": {"stored_relative_path": evidence_artifact["stored_relative_path"]},
            "parent_artifact_ids": evidence_parents,
        })
        return {
            **_response_base(request, status="completed", blockers=[]),
            "analysis_run_id": run["analysis_run_id"],
            "analysis_run_locator": run_path.relative_to(root).as_posix(),
            "input_artifacts": [{k: item.get(k) for k in ("artifact_id", "sha256", "format_id", "role")} for item in consumed],
            "consumed_input_artifacts": [
                {k: item.get(k) for k in ("artifact_id", "sha256", "format_id", "role")}
                for item in consumed
            ],
            "derived_artifacts": derived_response,
            "operation": {
                "operation_id": operation_id,
                "operation_version": request["operation_version"],
                "effective_parameters": effective,
            },
            "effective_parameters": effective,
            "software": software,
            "qc": {"status": run.get("qc_status") or run.get("md_provenance", {}).get("qc_status") or "not_assessed", "checks": [
                {"check_id": "registered_artifact_integrity", "status": "passed"},
                {"check_id": "scientific_quality_control", "status": "not_assessed"},
            ]},
            "evidence_package": {
                "evidence_package_id": package["evidence_package_id"],
                "sha256": sha256_file(evidence_path),
                "schema_version": package["schema_version"],
                "contract_id": package["contract_id"],
                "contract_version": package["contract_version"],
                "locator": evidence_path.relative_to(root).as_posix(),
                "artifact_id": evidence_artifact["artifact_id"],
            },
            "warnings": warnings,
            "provenance": {**scope, "request_fingerprint": fingerprint},
        }
    except PipelineJobAnalysisError as exc:
        return {**_response_base(request, status="blocked", blockers=[_blocker(exc.code, exc.message, details=exc.details)]),
                "provenance": None}
    except (FileNotFoundError, OSError, ValueError, TypeError, KeyError, AttributeError, json.JSONDecodeError) as exc:
        return {**_response_base(request, status="blocked", blockers=[_blocker("METADATA_AMBIGUITY", str(exc))])}


def _write_analysis_run(path: Path, record: Mapping[str, Any]) -> None:
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(record, ensure_ascii=False, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def _map_error_code(code: str) -> str:
    if "SHA" in code or "HASH" in code:
        return "ARTIFACT_SHA_MISMATCH"
    if "SIZE" in code:
        return "ARTIFACT_SIZE_MISMATCH"
    if "CROSS_JOB" in code or "JOB_REFERENCE" in code:
        return "CROSS_JOB_ARTIFACT"
    if "FORMAT" in code or "TRAJECTORY" in code:
        return "UNSUPPORTED_FORMAT"
    if "TOPOLOGY" in code or "ROLE" in code:
        return "ROLE_MISMATCH"
    if "METADATA" in code or "AMBIGUOUS" in code:
        return "METADATA_AMBIGUITY"
    if "PARSE" in code or "CORRUPT" in code:
        return "PARSE_FAILURE"
    if "QC" in code:
        return "QC_BLOCKED"
    if "IDEMPOTENCY" in code:
        return "IDEMPOTENCY_CONFLICT"
    return "METADATA_SOURCE_CONFLICT"


def _restore_response(project_root: Path, run_path: Path, request: Mapping[str, Any], scope: Mapping[str, Any], fingerprint: str) -> dict[str, Any]:
    run = json.loads(run_path.read_text(encoding="utf-8"))
    derived = []
    for artifact_id in run.get("job_scoped_provenance", {}).get("derived_artifact_ids", run.get("output_artifact_ids", [])):
        record = load_artifact_record(project_root, artifact_id)
        path = resolve_artifact_path(project_root, artifact_id)
        derived.append({"artifact_id": artifact_id, "sha256": sha256_file(path), "format_id": record.get("format_id"), "role": record.get("role") or record.get("source_class"), "source_locator": {"stored_relative_path": record.get("stored_relative_path") or record.get("relative_path")}, "parent_artifact_ids": list(record.get("parent_artifact_ids", []))})
    evidence = None
    artifact_dir = project_root / "registry" / "artifacts"
    if artifact_dir.is_dir():
        for record_path in artifact_dir.glob("*.json"):
            try:
                record = json.loads(record_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            provenance = record.get("provenance") if isinstance(record, Mapping) else None
            job_scope = provenance.get("pipeline_job_analysis") if isinstance(provenance, Mapping) else None
            if (
                not isinstance(job_scope, Mapping)
                or job_scope.get("job_record_id") != scope.get("job_record_id")
                or job_scope.get("request_fingerprint") != fingerprint
            ):
                continue
            package_id = provenance.get("evidence_package_id")
            if not package_id:
                continue
            artifact_id = record.get("artifact_id")
            try:
                path = resolve_artifact_path(project_root, artifact_id)
                package = json.loads(path.read_text(encoding="utf-8"))
                digest = sha256_file(path)
            except (OSError, ValueError, json.JSONDecodeError):
                continue
            if package.get("evidence_package_id") == package_id:
                evidence = {"evidence_package_id": package_id, "sha256": digest,
                    "schema_version": package.get("schema_version"), "contract_id": package.get("contract_id"),
                    "contract_version": package.get("contract_version"),
                    "locator": (record.get("stored_relative_path") or record.get("relative_path")),
                    "artifact_id": artifact_id}
                derived.append({"artifact_id": artifact_id, "sha256": digest, "format_id": record.get("format_id"),
                    "role": "evidence_package", "source_locator": {"stored_relative_path": evidence["locator"]},
                    "parent_artifact_ids": list(record.get("parent_artifact_ids", []))})
                break
    if evidence is None:
        from .evidence import build_evidence_package
        operation_id = str(run.get("operation_id") or request.get("operation_id") or "")
        if operation_id in {"md.rdf", "md.msd"}:
            package = build_evidence_package(
                md_analysis_runs=[run_path],
                question=f"Pipeline Job {scope['job_record_id']} / {operation_id}",
            )
        else:
            package = build_evidence_package(
                dft_analysis_runs=[run_path],
                question=f"Pipeline Job {scope['job_record_id']} / {operation_id}",
            )
        package["pipeline_job_analysis"] = {**dict(scope), "request_fingerprint": fingerprint}
        evidence_rel = f"data/derived/pipeline_job_analysis/evidence/{package['evidence_package_id']}.json"
        evidence_path = _write_json_new(project_root, evidence_rel, package)
        parents = list(dict.fromkeys(
            list(run.get("input_artifact_ids") or [])
            + list(run.get("output_artifact_ids") or [])
            + list(run.get("job_scoped_provenance", {}).get("derived_artifact_ids") or [])
        ))
        if not parents:
            raise PipelineJobAnalysisError("IDEMPOTENCY_CONFLICT", "cannot rebuild Evidence without persisted AnalysisRun Artifact lineage")
        evidence_record = _register_derived_once(
            project_root, evidence_path, source_artifact_ids=parents,
            format_id="json_records", source_class="computational_output",
            parser_id="data_analysis.pipeline_api.evidence", parser_version=DATA_ANALYSIS_VERSION,
            parse_status="parsed", parse_assurance="structurally_validated",
            provenance={
                "evidence_package_id": package["evidence_package_id"],
                "pipeline_job_analysis": {**dict(scope), "request_fingerprint": fingerprint},
            },
            limitations=["Evidence is a compact provenance export; it is not a scientific QC approval."],
        )
        _attach_scope_to_artifact(project_root, evidence_record["artifact_id"], {
            **dict(scope), "request_fingerprint": fingerprint,
            "evidence_package_id": package["evidence_package_id"],
        })
        evidence = {
            "evidence_package_id": package["evidence_package_id"],
            "sha256": sha256_file(evidence_path),
            "schema_version": package.get("schema_version"),
            "contract_id": package.get("contract_id"),
            "contract_version": package.get("contract_version"),
            "locator": evidence_path.relative_to(project_root).as_posix(),
            "artifact_id": evidence_record["artifact_id"],
        }
        derived.append({
            "artifact_id": evidence_record["artifact_id"],
            "sha256": evidence["sha256"],
            "format_id": evidence_record["format_id"],
            "role": "evidence_package",
            "source_locator": {"stored_relative_path": evidence_record["stored_relative_path"]},
            "parent_artifact_ids": parents,
        })
    consumed = [
        {"artifact_id": aid, "sha256": run.get("input_hashes", {}).get(aid),
         "format_id": next((item.get("format_id") for item in scope.get("job_artifacts", []) if item.get("artifact_id") == aid), None),
         "role": next((item.get("role") for item in scope.get("job_artifacts", []) if item.get("artifact_id") == aid), None)}
        for aid in run.get("input_artifact_ids", [])
    ]
    effective = dict(run.get("parameters") or {})
    return {
        **_response_base(request, status="completed", blockers=[]),
        "analysis_run_id": run["analysis_run_id"], "analysis_run_locator": run_path.relative_to(project_root).as_posix(),
        "input_artifacts": consumed,
        "consumed_input_artifacts": consumed,
        "derived_artifacts": derived,
        "operation": {
            "operation_id": request.get("operation_id"),
            "operation_version": request.get("operation_version"),
            "effective_parameters": effective,
        },
        "effective_parameters": effective,
        "software": dict(run.get("software") or {}), "qc": {"status": run.get("qc_status") or run.get("md_provenance", {}).get("qc_status") or "not_assessed", "checks": []},
        "evidence_package": evidence, "warnings": list(run.get("warnings", [])),
        "provenance": {**dict(scope), "request_fingerprint": fingerprint}, "idempotent_reuse": True,
    }
