"""Verified file access for local and externally managed Artifacts."""
from __future__ import annotations

import hashlib
import json
import os
from contextlib import contextmanager
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import BinaryIO, Iterator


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


def load_artifact_record(project_root: str | Path, artifact_id: str) -> dict:
    if not artifact_id or Path(artifact_id).name != artifact_id or artifact_id in {".", ".."}:
        raise ValueError("invalid artifact_id")
    root = Path(project_root).expanduser().resolve(strict=True)
    record_path = root / "registry" / "artifacts" / f"{artifact_id}.json"
    if record_path.is_symlink() or not record_path.is_file():
        raise FileNotFoundError(f"Artifact registry record not found: {artifact_id}")
    payload = json.loads(record_path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict) or payload.get("artifact_id") != artifact_id:
        raise ValueError(f"invalid Artifact registry record: {artifact_id}")
    return payload


def resolve_artifact_path(project_root: str | Path, artifact_id: str) -> Path:
    """Locate an Artifact and re-check its size and SHA-256 before reader use."""
    record = load_artifact_record(project_root, artifact_id)
    mode = record.get("storage_mode")
    root = Path(project_root).expanduser().resolve(strict=True)
    if mode == "external_managed_reference":
        reference = record.get("external_reference")
        if not isinstance(reference, dict):
            raise ValueError("external Artifact is missing external_reference")
        if reference.get("read_only") is not True or reference.get("access_mode") not in {
            "read_only", "read-only", "readonly", "ro", "r", "read"
        }:
            raise PermissionError("managed Artifact is not declared read-only")
        storage_root = Path(reference.get("storage_root", "")).expanduser()
        path = _resolve_without_symlinks(storage_root, reference.get("relative_path"))
    else:
        # Records predating storage_mode remain readable without a Registry migration.
        relative = record.get("stored_relative_path") or record.get("relative_path")
        if not relative:
            raise ValueError("local Artifact has no stored_relative_path")
        path = _resolve_without_symlinks(root, relative)
    _verify_file(path, record)
    return path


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
