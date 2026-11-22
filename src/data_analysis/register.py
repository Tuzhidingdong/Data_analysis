"""Immutable registration of researcher-supplied files into a project workspace."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import uuid
from datetime import datetime, timezone
from pathlib import Path

from .inventory import _load_registry, detect_format

SOURCE_CLASSES = {
    "instrument_raw", "instrument_export", "author_processed", "computational_output",
    "ml_output", "published_dataset", "literature_document", "manuscript_asset", "other", "unknown"
}
IGNORED_DIRS = {".git", ".venv", "venv", "__pycache__", ".pytest_cache", ".ruff_cache"}

def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()

def _is_within(path: Path, parent: Path) -> bool:
    try:
        path.relative_to(parent)
        return True
    except ValueError:
        return False

def _collect_files(source: Path, project_root: Path) -> tuple[list[tuple[Path, str]], list[str]]:
    if source.is_symlink():
        raise ValueError("refusing to register a symlink as a source")
    if not source.exists():
        raise FileNotFoundError(source)
    reserved = [
        (project_root / "data" / "original_received").resolve(),
        (project_root / "data" / "derived").resolve(),
        (project_root / "registry").resolve(),
    ]
    if any(_is_within(source.resolve(), location) for location in reserved):
        raise ValueError("input points into a generated/original storage area; choose the incoming source folder")
    if source.is_file():
        return [(source, source.name)], []
    if not source.is_dir():
        raise ValueError(f"input is neither a regular file nor a directory: {source}")

    collected: list[tuple[Path, str]] = []
    skipped: list[str] = []
    for current, dirnames, filenames in os.walk(source, topdown=True, followlinks=False):
        current_path = Path(current)
        kept_dirs = []
        for name in sorted(dirnames):
            candidate = current_path / name
            resolved = candidate.resolve()
            if name in IGNORED_DIRS or candidate.is_symlink() or any(_is_within(resolved, item) for item in reserved):
                skipped.append(candidate.relative_to(source).as_posix() + "/")
                continue
            kept_dirs.append(name)
        dirnames[:] = kept_dirs
        for name in sorted(filenames):
            candidate = current_path / name
            relative = candidate.relative_to(source).as_posix()
            if candidate.is_symlink():
                skipped.append(relative)
                continue
            if candidate.is_file():
                collected.append((candidate, relative))
    return collected, skipped

def _load_existing_hashes(artifact_dir: Path) -> dict[str, str]:
    existing: dict[str, str] = {}
    if not artifact_dir.exists():
        return existing
    for record_path in sorted(artifact_dir.glob("*.json")):
        try:
            record = json.loads(record_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        digest = record.get("sha256")
        artifact_id = record.get("artifact_id")
        if digest and artifact_id:
            existing.setdefault(str(digest), str(artifact_id))
    return existing

def _write_json_new(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp-" + uuid.uuid4().hex[:8])
    temporary.write_text(json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    try:
        temporary.replace(path)
    except Exception:
        temporary.unlink(missing_ok=True)
        raise

def register_inputs(
    project_root: str | Path,
    input_path: str | Path,
    *,
    source_class: str = "unknown",
    received_from: str | None = None,
) -> dict:
    if source_class not in SOURCE_CLASSES:
        raise ValueError(f"unsupported source_class: {source_class}")
    root = Path(project_root).expanduser().resolve()
    source_input = Path(input_path).expanduser()
    if source_input.is_symlink():
        raise ValueError("refusing to register a symlink as a source")
    source = source_input.resolve()
    if not root.exists():
        root.mkdir(parents=True)
    if not root.is_dir():
        raise NotADirectoryError(root)

    files, skipped = _collect_files(source, root)
    if not files:
        raise ValueError("no regular files found in the requested intake scope")

    now = datetime.now(timezone.utc)
    batch_id = "BATCH-" + now.strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:8].upper()
    batch_root = root / "data" / "original_received" / batch_id
    artifact_dir = root / "registry" / "artifacts"
    event_path = root / "registry" / "events" / "events.jsonl"
    existing_hashes = _load_existing_hashes(artifact_dir)
    registry_path = Path(__file__).resolve().parents[2] / "registries" / "formats.json"
    format_registry = _load_registry(registry_path) if registry_path.is_file() else {}
    records = []
    failures = []

    for original, relative in files:
        artifact_id = "ART-" + uuid.uuid4().hex[:16].upper()
        destination = batch_root / relative
        temporary = destination.with_name(destination.name + ".copying")
        try:
            if not original.is_file():
                raise FileNotFoundError(original)
            source_hash_before = sha256_file(original)
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(original, temporary)
            copied_hash = sha256_file(temporary)
            source_hash_after = sha256_file(original)
            if source_hash_before != copied_hash or source_hash_before != source_hash_after:
                temporary.unlink(missing_ok=True)
                raise RuntimeError("source changed during copy or copied bytes did not match")
            if destination.exists():
                raise FileExistsError(destination)
            temporary.replace(destination)
            duplicate_of = existing_hashes.get(copied_hash)
            detected = detect_format(original, registry=format_registry)
            record = {
                "schema_version": "1.0.0",
                "artifact_id": artifact_id,
                "batch_id": batch_id,
                "custody_class": "original_as_received",
                "storage_mode": "local_copy",
                "source_class": source_class,
                "original_name": original.name,
                "received_relative_path": relative,
                "stored_relative_path": destination.relative_to(root).as_posix(),
                "size_bytes": destination.stat().st_size,
                "sha256": copied_hash,
                "format": detected,
                "format_id": detected.get("format_id"),
                "receipt_time": now.isoformat(),
                "received_from": received_from,
                "exact_duplicate_of": duplicate_of,
                "parse_status": "not_attempted",
                "parse_assurance": "not_applicable",
                "quality_status": "not_assessed",
                "analysis_eligibility": "not_assessed",
                "use_status": "undecided",
                "warnings": [],
            }
            _write_json_new(artifact_dir / f"{artifact_id}.json", record)
            existing_hashes.setdefault(copied_hash, artifact_id)
            records.append(record)
        except Exception as exc:
            temporary.unlink(missing_ok=True)
            failures.append({"relative_path": relative, "error": str(exc)})

    event_path.parent.mkdir(parents=True, exist_ok=True)
    with event_path.open("a", encoding="utf-8", newline="\n") as stream:
        for record in records:
            event = {"event_type": "artifact_registered", "timestamp": now.isoformat(),
                     "batch_id": batch_id, "artifact_id": record["artifact_id"],
                     "sha256": record["sha256"], "exact_duplicate_of": record["exact_duplicate_of"]}
            stream.write(json.dumps(event, ensure_ascii=False, sort_keys=True) + "\n")

    manifest = {
        "schema_version": "1.0.0",
        "batch_id": batch_id,
        "created_at": now.isoformat(),
        "input_name": source.name,
        "source_class": source_class,
        "received_from": received_from,
        "registered_count": len(records),
        "skipped_symlinks_or_dirs": skipped,
        "failures": failures,
        "artifact_ids": [record["artifact_id"] for record in records],
    }
    _write_json_new(root / "registry" / "batches" / f"{batch_id}.json", manifest)
    return manifest

def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-root", required=True, type=Path)
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--source-class", choices=sorted(SOURCE_CLASSES), default="unknown")
    parser.add_argument("--received-from")
    args = parser.parse_args()
    result = register_inputs(args.project_root, args.input, source_class=args.source_class, received_from=args.received_from)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 1 if result["failures"] else 0

if __name__ == "__main__":
    raise SystemExit(main())
