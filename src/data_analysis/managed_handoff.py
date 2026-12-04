"""Read-only import of Data_manager Handoff v1.0.0 as external Artifacts."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any

from .artifact_store import _resolve_without_symlinks, _sha256_stream

HANDOFF_VERSION = "1.0.0"
READ_ONLY_MODES = {"read_only"}


def _canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _required_text(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be a non-empty string")
    return value.strip()


def _validate_handoff(payload: Any) -> dict:
    if not isinstance(payload, dict):
        raise ValueError("Handoff root must be a JSON object")
    if payload.get("schema_version") != HANDOFF_VERSION:
        raise ValueError(f"unsupported Handoff schema_version: {payload.get('schema_version')!r}")
    handoff_id = _required_text(payload.get("handoff_id"), "handoff_id")
    if not re.fullmatch(r"[A-Za-z0-9._-]+", handoff_id) or handoff_id in {".", ".."}:
        raise ValueError("handoff_id contains unsafe path characters")
    if payload.get("source_system") != "Data_manager":
        raise ValueError("source_system must be exactly Data_manager")
    if payload.get("target_system") != "Data_analysis":
        raise ValueError("target_system must be exactly Data_analysis")
    if payload.get("read_only") is not True:
        raise ValueError("Handoff must declare read_only=true")
    records = payload.get("records")
    if not isinstance(records, list):
        raise ValueError("records must be an array")
    count = payload.get("record_count")
    if type(count) is not int or count != len(records):
        raise ValueError(f"record_count mismatch: declared {count!r}, actual {len(records)}")
    return payload


def _resolve_managed_file(storage_root: Path, relative_path: Any) -> tuple[Path, str]:
    if not isinstance(relative_path, str) or not relative_path or "\x00" in relative_path:
        raise ValueError("relative_path must be a non-empty string")
    windows = PureWindowsPath(relative_path)
    normalized = relative_path.replace("\\", "/")
    if normalized.startswith("/") or windows.is_absolute() or windows.drive:
        raise ValueError(f"absolute or drive-qualified path is forbidden: {relative_path!r}")
    if any(part in {"", ".", ".."} for part in normalized.split("/")):
        raise ValueError(f"path traversal or empty component is forbidden: {relative_path!r}")
    path = _resolve_without_symlinks(storage_root, normalized)
    return path, PurePosixPath(normalized).as_posix()


def _verify_managed_file(path: Path, size_bytes: Any, expected_hash: Any) -> None:
    if type(size_bytes) is not int or size_bytes < 0:
        raise ValueError("size_bytes must be a non-negative integer")
    if not isinstance(expected_hash, str) or not re.fullmatch(r"[a-fA-F0-9]{64}", expected_hash):
        raise ValueError("sha256 must contain exactly 64 hexadecimal characters")
    before = path.stat()
    if before.st_size != size_bytes:
        raise ValueError(f"size_bytes mismatch: expected {size_bytes}, found {before.st_size}")
    with path.open("rb") as stream:
        actual_hash = _sha256_stream(stream)
    after = path.stat()
    if before.st_size != after.st_size or before.st_mtime_ns != after.st_mtime_ns:
        raise ValueError("managed file changed during integrity verification")
    if actual_hash.lower() != expected_hash.lower():
        raise ValueError(f"sha256 mismatch: expected {expected_hash}, found {actual_hash}")


def _atomic_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
                          encoding="utf-8")
    temporary.replace(path)


def import_managed_handoff(project_root: str | Path, handoff_path: str | Path,
                           storage_root: str | Path) -> dict:
    """Register managed files as immutable references; never copy or mutate source bytes."""
    project = Path(project_root).expanduser().resolve()
    project.mkdir(parents=True, exist_ok=True)
    if not project.is_dir():
        raise NotADirectoryError(project)
    storage = Path(storage_root).expanduser().resolve(strict=True)
    if not storage.is_dir():
        raise NotADirectoryError(storage)
    handoff_file = Path(handoff_path).expanduser().resolve(strict=True)
    payload = _validate_handoff(json.loads(handoff_file.read_text(encoding="utf-8")))
    handoff_id = payload["handoff_id"]
    artifact_dir = project / "registry" / "artifacts"
    receipt_path = project / "registry" / "handoffs" / f"{handoff_id}.import.json"
    now = datetime.now(timezone.utc).isoformat()
    imported: list[dict] = []
    skipped: list[dict] = []
    failures: list[dict] = []
    mapping: list[dict] = []

    for record_index, manager_record in enumerate(payload["records"]):
        if not isinstance(manager_record, dict):
            failures.append({"record_index": record_index, "error": "record must be an object"})
            continue
        try:
            manager_record_id = _required_text(manager_record.get("manager_record_id"), "manager_record_id")
            version_id = _required_text(manager_record.get("manager_record_version_id"),
                                        "manager_record_version_id")
            submission_id = _required_text(manager_record.get("submission_id"), "submission_id")
            for raw_field in ("test_type_raw", "sample_id_raw"):
                if raw_field not in manager_record:
                    raise ValueError(f"{raw_field} is required by Handoff v1.0.0")
                raw_value = manager_record.get(raw_field)
                if raw_value is not None and not isinstance(raw_value, str):
                    raise ValueError(f"{raw_field} must be a string or null")
            v6_source = manager_record.get("v6_source")
            if not isinstance(v6_source, dict) or not {"sheet", "row"}.issubset(v6_source):
                raise ValueError("v6_source must contain sheet and row as required by Handoff v1.0.0")
            files = manager_record.get("files")
            if not isinstance(files, list):
                raise ValueError("record files must be an array")
        except ValueError as exc:
            failures.append({"record_index": record_index, "error": str(exc)})
            continue

        for file_index, managed_file in enumerate(files):
            location = {"record_index": record_index, "file_index": file_index}
            if not isinstance(managed_file, dict):
                failures.append({**location, "error": "file entry must be an object"})
                continue
            managed_file_id = managed_file.get("managed_file_id")
            try:
                managed_file_id = _required_text(managed_file_id, "managed_file_id")
                # The upstream v1.0.0 schema requires artifact_id even though Data_manager
                # currently emits null; it is intentionally ignored and never reused.
                if "artifact_id" not in managed_file or (
                    managed_file["artifact_id"] is not None
                    and not isinstance(managed_file["artifact_id"], str)
                ):
                    raise ValueError("artifact_id must be present as a string or null")
                access_mode = _required_text(managed_file.get("access_mode"), "access_mode")
                if access_mode not in READ_ONLY_MODES:
                    raise PermissionError(f"Handoff v1.0.0 requires access_mode=read_only, found {access_mode!r}")
                path, relative = _resolve_managed_file(storage, managed_file.get("relative_path"))
                _verify_managed_file(path, managed_file.get("size_bytes"), managed_file.get("sha256"))
                digest = str(managed_file["sha256"]).lower()
                identity = {"managed_file_id": managed_file_id,
                            "manager_record_version_id": version_id, "sha256": digest}
                artifact_id = "ART-MNG-" + hashlib.sha256(
                    _canonical(identity).encode("utf-8")).hexdigest()[:20].upper()
                artifact_path = artifact_dir / f"{artifact_id}.json"
                reference = {
                    "source_system": "Data_manager", "handoff_id": handoff_id,
                    "managed_file_id": managed_file_id, "manager_record_id": manager_record_id,
                    "manager_record_version_id": version_id,
                    "submission_id": submission_id,
                    "test_type_raw": manager_record.get("test_type_raw"),
                    "sample_id_raw": manager_record.get("sample_id_raw"),
                    "v6_source": manager_record.get("v6_source"),
                    "record_location": managed_file.get("record_location"),
                    "storage_root": str(storage), "relative_path": relative,
                    "access_mode": access_mode, "read_only": True,
                }
                artifact = {
                    "schema_version": "1.0.0", "artifact_id": artifact_id,
                    "batch_id": handoff_id, "custody_class": "original_as_received",
                    "source_class": "unknown", "original_name": managed_file.get("original_name") or path.name,
                    "storage_mode": "external_managed_reference", "external_reference": reference,
                    "size_bytes": managed_file["size_bytes"], "sha256": digest,
                    "receipt_time": now, "received_from": "Data_manager",
                    "parse_status": "not_attempted", "parse_assurance": "not_applicable",
                    "quality_status": "not_assessed", "analysis_eligibility": "not_assessed",
                    "use_status": "undecided", "warnings": [],
                }
                if artifact_path.exists():
                    existing = json.loads(artifact_path.read_text(encoding="utf-8"))
                    existing_ref = existing.get("external_reference", {})
                    if (existing.get("artifact_id") != artifact_id
                            or existing.get("storage_mode") != "external_managed_reference"
                            or existing.get("sha256") != digest
                            or existing_ref.get("managed_file_id") != managed_file_id
                            or existing_ref.get("manager_record_version_id") != version_id):
                        raise RuntimeError("deterministic Artifact identity collision")
                    outcome = {"status": "skipped", "reason": "already_imported"}
                    skipped.append({**location, **identity, "artifact_id": artifact_id, **outcome})
                else:
                    _atomic_json(artifact_path, artifact)
                    outcome = {"status": "imported"}
                    imported.append({**location, **identity, "artifact_id": artifact_id, **outcome})
                mapping.append({"managed_file_id": managed_file_id,
                                "manager_record_id": manager_record_id,
                                "manager_record_version_id": version_id,
                                "sha256": digest, "artifact_id": artifact_id})
            except (OSError, ValueError, PermissionError, RuntimeError, KeyError) as exc:
                failures.append({**location, "managed_file_id": managed_file_id, "error": str(exc)})

    receipt = {
        "schema_version": "1.0.0", "contract_id": "data-manager-handoff-import-receipt",
        "contract_version": "1.0.0", "handoff_id": handoff_id,
        "source_system": payload["source_system"], "target_system": payload["target_system"],
        "created_at": datetime.now(timezone.utc).isoformat(), "project_root": str(project),
        "storage_root": str(storage), "record_count": payload["record_count"],
        "imported_count": len(imported), "skipped_count": len(skipped),
        "failed_count": len(failures), "managed_file_to_artifact": mapping,
        "imported": imported, "skipped": skipped, "failures": failures,
        "receipt_path": str(receipt_path), "read_only": True, "source_files_copied": False,
    }
    _atomic_json(receipt_path, receipt)
    return receipt


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-root", required=True, type=Path)
    parser.add_argument("--handoff", required=True, type=Path)
    parser.add_argument("--storage-root", required=True, type=Path,
                        help="user-configured Data_manager managed storage root")
    args = parser.parse_args()
    result = import_managed_handoff(args.project_root, args.handoff, args.storage_root)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 1 if result["failed_count"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
