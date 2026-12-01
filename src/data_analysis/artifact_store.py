"""Public Artifact-registry accessors.

This module is a thin API over the existing project registry and storage layout.
It does not introduce a second store or copy/move registered files.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
import uuid
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any, BinaryIO

from .inventory import detect_format

_SHA256 = re.compile(r"^[a-fA-F0-9]{64}$")
_ARTIFACT_ID = re.compile(r"^[A-Za-z0-9_-]{1,128}$")
_FORMAT_ID = re.compile(r"^[A-Za-z0-9_.-]{1,128}$")
_SOURCE_CLASSES = {
    "instrument_raw", "instrument_export", "author_processed", "computational_output",
    "ml_output", "published_dataset", "literature_document", "manuscript_asset", "other", "unknown",
}
_PARSE_STATUSES = {"not_attempted", "parsed", "partial", "failed", "unsupported", "ambiguous"}
_PARSE_ASSURANCE = {
    "unverified", "structurally_validated", "compared_with_reference",
    "vendor_verified", "not_applicable",
}


def _sha256_stream(stream: BinaryIO) -> str:
    digest = hashlib.sha256()
    for chunk in iter(lambda: stream.read(1024 * 1024), b""):
        digest.update(chunk)
    return digest.hexdigest()


def _safe_relative_path(raw: str) -> PurePosixPath:
    if not isinstance(raw, str) or not raw or "\x00" in raw:
        raise ValueError("artifact path must be a non-empty relative path")
    normalized = raw.replace("\\", "/")
    windows = PureWindowsPath(raw)
    if normalized.startswith("/") or windows.is_absolute() or windows.drive:
        raise ValueError(f"absolute artifact paths are forbidden: {raw!r}")
    if any(part in {"", ".", ".."} for part in normalized.split("/")):
        raise ValueError(f"unsafe artifact relative path: {raw!r}")
    return PurePosixPath(normalized)


def _resolve_without_symlinks(root: Path, relative: str) -> Path:
    base = root.expanduser().resolve(strict=True)
    if not base.is_dir():
        raise NotADirectoryError(base)
    rel = _safe_relative_path(relative)
    candidate = base
    for part in rel.parts:
        candidate = candidate / part
        if candidate.is_symlink():
            raise ValueError(f"symlink in artifact path is forbidden: {candidate}")
    resolved = candidate.resolve(strict=True)
    try:
        resolved.relative_to(base)
    except ValueError as exc:
        raise ValueError("artifact path escapes its configured storage root") from exc
    if not resolved.is_file():
        raise ValueError(f"artifact path is not a regular file: {resolved}")
    return resolved


def _verify_file(path: Path, record: dict) -> None:
    expected_size = record.get("size_bytes")
    expected_hash = record.get("sha256")
    if type(expected_size) is not int or expected_size < 0:
        raise ValueError("artifact record has invalid size_bytes")
    if not isinstance(expected_hash, str) or len(expected_hash) != 64:
        raise ValueError("artifact record has invalid sha256")
    before = path.stat()
    if before.st_size != expected_size:
        raise ValueError(f"artifact size mismatch: expected {expected_size}, found {before.st_size}")
    with path.open("rb") as stream:
        actual_hash = _sha256_stream(stream)
    after = path.stat()
    if before.st_size != after.st_size or before.st_mtime_ns != after.st_mtime_ns:
        raise ValueError("artifact changed while its integrity was being checked")
    if actual_hash.lower() != expected_hash.lower():
        raise ValueError(f"artifact SHA-256 mismatch: expected {expected_hash}, found {actual_hash}")




_EVENT_LOCKS_GUARD = threading.Lock()
_EVENT_LOCKS: dict[str, Any] = {}


@contextmanager
def registry_event_lock(event_path: str | Path) -> Iterator[None]:
    """Serialize registry event publication across threads and processes."""
    event_file = Path(event_path)
    event_file.parent.mkdir(parents=True, exist_ok=True)
    lock_file = event_file.with_name(f".{event_file.name}.lock")
    lock_key = os.path.normcase(os.path.abspath(lock_file))
    with _EVENT_LOCKS_GUARD:
        local_lock = _EVENT_LOCKS.setdefault(lock_key, threading.RLock())

    with local_lock:
        with lock_file.open("a+b") as stream:
            if os.name == "nt":
                import msvcrt

                stream.seek(0, os.SEEK_END)
                if stream.tell() == 0:
                    stream.write(b"\0")
                    stream.flush()
                while True:
                    stream.seek(0)
                    try:
                        msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                        break
                    except OSError:
                        time.sleep(0.05)
                try:
                    yield
                finally:
                    stream.seek(0)
                    msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(stream.fileno(), fcntl.LOCK_EX)
                try:
                    yield
                finally:
                    fcntl.flock(stream.fileno(), fcntl.LOCK_UN)


def append_registry_event_once(
    event_path: str | Path,
    event: Mapping[str, Any],
    *,
    identity_field: str,
) -> bool:
    """Append one event per (event_type, identity_field), preserving unrelated lines."""
    path = Path(event_path)
    payload = dict(event)
    event_type = payload.get("event_type")
    identifier = payload.get(identity_field)
    if not isinstance(event_type, str) or not event_type:
        raise ValueError("registry event requires a non-empty event_type")
    if not isinstance(identifier, str) or not identifier:
        raise ValueError("registry event requires a non-empty stable identity")

    with registry_event_lock(path):
        matches: list[dict[str, Any]] = []
        if path.is_file():
            with path.open("r", encoding="utf-8") as stream:
                for line in stream:
                    try:
                        existing = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if (
                        isinstance(existing, Mapping)
                        and existing.get("event_type") == event_type
                        and existing.get(identity_field) == identifier
                    ):
                        matches.append(dict(existing))
        if len(matches) > 1:
            raise ValueError(f"duplicate {event_type} events exist for {identity_field}={identifier}")
        if matches:
            if any(matches[0].get(key) != value for key, value in payload.items()):
                raise ValueError(f"existing {event_type} event conflicts for {identity_field}={identifier}")
            return False
        with path.open("a", encoding="utf-8", newline="\n") as stream:
            stream.write(json.dumps(payload, ensure_ascii=False, sort_keys=True) + "\n")
            stream.flush()
        return True


def _project_root(project_root: str | Path) -> Path:
    root = Path(project_root).expanduser().resolve(strict=True)
    if not root.is_dir():
        raise NotADirectoryError(root)
    return root


def _reject_symlink_components(root: Path, path: Path) -> None:
    """Reject symlinks in a project-relative path, including parent directories."""
    try:
        relative = path.relative_to(root)
    except ValueError as exc:
        raise ValueError(f"path escapes project root: {path}") from exc
    current = root
    for part in relative.parts:
        current = current / part
        if current.is_symlink():
            raise ValueError(f"symlink path component is not allowed: {current}")


def _project_file(root: Path, file_path: str | Path) -> tuple[Path, str]:
    supplied = Path(file_path).expanduser()
    lexical = Path(os.path.abspath(supplied if supplied.is_absolute() else root / supplied))
    _reject_symlink_components(root, lexical)
    resolved = lexical.resolve(strict=True)
    try:
        resolved.relative_to(root)
    except ValueError as exc:
        raise ValueError("Artifact path escapes project root") from exc
    if not resolved.is_file():
        raise ValueError(f"Artifact path is not a regular file: {resolved}")
    return resolved, lexical.relative_to(root).as_posix()


def _artifact_record_path(root: Path, artifact_id: str) -> Path:
    if not isinstance(artifact_id, str) or not _ARTIFACT_ID.fullmatch(artifact_id):
        raise ValueError(f"unsafe Artifact ID: {artifact_id!r}")
    record_path = root / "registry" / "artifacts" / f"{artifact_id}.json"
    _reject_symlink_components(root, record_path)
    if not record_path.is_file():
        raise FileNotFoundError(f"registered Artifact record not found: {artifact_id}")
    return record_path.resolve(strict=True)


def _stored_relative_path(record: Mapping[str, Any], artifact_id: str) -> str:
    relative = record.get("stored_relative_path") or record.get("relative_path")
    if not isinstance(relative, str) or not relative or "\\" in relative:
        raise ValueError(f"Artifact {artifact_id} has no safe stored relative path")
    parsed = PurePosixPath(relative)
    if parsed.is_absolute() or any(part in {"", ".", ".."} for part in parsed.parts):
        raise ValueError(f"Artifact {artifact_id} has an unsafe stored relative path")
    return relative


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _verified_artifact(root: Path, artifact_id: str) -> tuple[dict[str, Any], Path]:
    record_path = _artifact_record_path(root, artifact_id)
    record = json.loads(record_path.read_text(encoding="utf-8"))
    if not isinstance(record, dict) or record.get("artifact_id") != artifact_id:
        raise ValueError(f"Artifact record identity mismatch: {artifact_id}")

    if record.get("storage_mode") == "external_managed_reference":
        reference = record.get("external_reference")
        if not isinstance(reference, dict):
            raise ValueError(f"external Artifact {artifact_id} has no external_reference")
        access_mode = reference.get("access_mode")
        if reference.get("read_only") is not True or access_mode not in {
            "read_only", "read-only", "readonly", "ro", "r", "read"
        }:
            raise PermissionError(f"external Artifact {artifact_id} is not explicitly read-only")
        storage_root_value = reference.get("storage_root")
        if not isinstance(storage_root_value, str) or not storage_root_value.strip():
            raise ValueError(f"external Artifact {artifact_id} has no configured storage_root")
        stored = _resolve_without_symlinks(
            Path(storage_root_value).expanduser(), reference.get("relative_path")
        )
    else:
        # Records predating storage_mode remain readable from the original project registry.
        relative = _stored_relative_path(record, artifact_id)
        stored, _ = _project_file(root, root.joinpath(*PurePosixPath(relative).parts))

    _verify_file(stored, record)
    return record, stored


def resolve_artifact_path(project_root: str | Path, artifact_id: str) -> Path:
    """Return a registered Artifact's local path after containment and SHA-256 checks.

    The caller supplies an Artifact ID, never a registry filename or path.
    Registry lookup, path safety and byte-integrity verification remain owned here.
    """
    root = _project_root(project_root)
    _, path = _verified_artifact(root, artifact_id)
    return path


def _write_json_new(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp-" + uuid.uuid4().hex[:8])
    try:
        temporary.write_text(
            json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n",
            encoding="utf-8",
        )
        # Link publication is atomic and fails rather than replacing an existing record.
        try:
            os.link(temporary, path)
        except FileExistsError:
            raise FileExistsError(f"refusing to overwrite an existing file: {path}") from None
    finally:
        temporary.unlink(missing_ok=True)


def register_derived_artifact(
    project_root: str | Path,
    file_path: str | Path,
    *,
    source_artifact_ids: Sequence[str],
    artifact_id: str | None = None,
    format_id: str | None = None,
    source_class: str = "computational_output",
    parser_id: str | None = None,
    parser_version: str | None = None,
    provenance: Mapping[str, Any] | None = None,
    parse_status: str = "not_attempted",
    parse_assurance: str = "unverified",
    quality_status: str = "not_assessed",
    analysis_eligibility: str = "not_assessed",
    use_status: str = "undecided",
    warnings: Sequence[str] = (),
    limitations: Sequence[str] = (),
) -> dict[str, Any]:
    """Register an already-persisted file under data/derived in the existing registry.

    No bytes are created, copied or moved by this function. Source Artifact IDs are
    resolved and hash-verified before the generated record is written. The returned
    descriptor can be passed directly as an output_artifacts item to
    create_dft_analysis_run_from_project.
    """
    root = _project_root(project_root)
    path, relative = _project_file(root, file_path)
    derived_root = root / "data" / "derived"
    try:
        Path(os.path.abspath(path)).relative_to(derived_root)
    except ValueError as exc:
        raise ValueError("derived Artifact file must already exist under project data/derived") from exc
    if source_class not in _SOURCE_CLASSES:
        raise ValueError(f"unsupported source_class: {source_class}")
    if parse_status not in _PARSE_STATUSES:
        raise ValueError(f"unsupported parse_status: {parse_status}")
    if parse_assurance not in _PARSE_ASSURANCE:
        raise ValueError(f"unsupported parse_assurance: {parse_assurance}")
    if not source_artifact_ids:
        raise ValueError("at least one source_artifact_id is required")

    parents: list[str] = []
    for source_id in source_artifact_ids:
        _verified_artifact(root, source_id)
        if source_id not in parents:
            parents.append(source_id)

    if format_id is not None and (not isinstance(format_id, str) or not _FORMAT_ID.fullmatch(format_id)):
        raise ValueError(f"invalid format_id: {format_id!r}")
    provenance_record = dict(provenance or {})
    json.dumps(provenance_record, ensure_ascii=False, allow_nan=False)

    before_stat = path.stat()
    digest_before = _sha256_file(path)
    after_stat = path.stat()
    digest_after = _sha256_file(path)
    if digest_before != digest_after or before_stat.st_size != after_stat.st_size:
        raise RuntimeError("derived output changed while its Artifact record was being created")

    detected = detect_format(path)
    effective_format = format_id or detected.get("format_id")
    format_record = dict(detected)
    if format_id:
        format_record["format_id"] = format_id
        format_record["declared_by"] = "register_derived_artifact"
    now = datetime.now(timezone.utc).isoformat()
    if artifact_id is None:
        artifact_id = "ART-" + uuid.uuid4().hex[:16].upper()
    elif not isinstance(artifact_id, str) or not _ARTIFACT_ID.fullmatch(artifact_id):
        raise ValueError(f"invalid explicit Artifact ID: {artifact_id!r}")
    record = {
        "schema_version": "1.0.0",
        "artifact_id": artifact_id,
        "custody_class": "generated",
        "storage_mode": "local_copy",
        "source_class": source_class,
        "original_name": path.name,
        "relative_path": relative,
        "stored_relative_path": relative,
        "size_bytes": after_stat.st_size,
        "sha256": digest_after,
        "format": format_record,
        "format_id": effective_format,
        "receipt_time": now,
        "received_from": "Data_analysis derived output registration",
        "parent_artifact_ids": parents,
        "derived_from_artifact_ids": parents,
        "parser_id": parser_id,
        "parser_version": parser_version,
        "parse_status": parse_status,
        "parse_assurance": parse_assurance,
        "quality_status": quality_status,
        "analysis_eligibility": analysis_eligibility,
        "use_status": use_status,
        "warnings": list(warnings),
        "limitations": list(limitations),
        "provenance": provenance_record,
    }

    artifact_dir = root / "registry" / "artifacts"
    event_path = root / "registry" / "events" / "events.jsonl"
    artifact_dir.mkdir(parents=True, exist_ok=True)
    event_path.parent.mkdir(parents=True, exist_ok=True)
    _reject_symlink_components(root, artifact_dir)
    _reject_symlink_components(root, event_path)
    record_path = artifact_dir / f"{artifact_id}.json"
    _write_json_new(record_path, record)
    event = {
        "event_type": "artifact_registered",
        "artifact_kind": "derived",
        "timestamp": now,
        "artifact_id": artifact_id,
        "sha256": digest_after,
        "parent_artifact_ids": parents,
        "record_relative_path": record_path.relative_to(root).as_posix(),
    }
    append_registry_event_once(event_path, event, identity_field="artifact_id")

    source_locator = {
        "stored_relative_path": relative,
        "original_name": path.name,
    }
    return {
        "artifact_id": artifact_id,
        "sha256": digest_after,
        "role": "derived_output",
        "format_id": effective_format,
        "source_locator": source_locator,
        "relative_path": relative,
        "stored_relative_path": relative,
        "record_path": str(record_path),
        "artifact": record,
    }


def load_artifact_record(project_root: str | Path, artifact_id: str) -> dict:
    """Load an Artifact record only through the project-contained registry path."""
    root = _project_root(project_root)
    record_path = _artifact_record_path(root, artifact_id)
    payload = json.loads(record_path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict) or payload.get("artifact_id") != artifact_id:
        raise ValueError(f"invalid Artifact registry record: {artifact_id}")
    return payload


@contextmanager
def open_artifact(project_root: str | Path, artifact_id: str) -> Iterator[BinaryIO]:
    """Open an Artifact read-only and verify the opened bytes before exposing them."""
    record = load_artifact_record(project_root, artifact_id)
    path = resolve_artifact_path(project_root, artifact_id)
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    descriptor = os.open(path, flags)
    with os.fdopen(descriptor, "rb") as stream:
        before = os.fstat(stream.fileno())
        if before.st_size != record.get("size_bytes"):
            raise ValueError("artifact size changed before opening")
        digest = _sha256_stream(stream)
        after = os.fstat(stream.fileno())
        if before.st_size != after.st_size or before.st_mtime_ns != after.st_mtime_ns:
            raise ValueError("artifact changed while its opened bytes were checked")
        if digest.lower() != str(record.get("sha256", "")).lower():
            raise ValueError("artifact SHA-256 mismatch during open")
        stream.seek(0)
        yield stream
