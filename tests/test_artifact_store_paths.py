from __future__ import annotations

import hashlib
import json
from pathlib import Path, PurePosixPath

import pytest

from data_analysis.artifact_store import (
    _safe_relative_path,
    open_artifact,
    register_derived_artifact,
    resolve_artifact_path,
)
from data_analysis.register import register_inputs


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("results/output.dat", "results/output.dat"),
        ("results\\output.dat", "results/output.dat"),
    ],
)
def test_safe_relative_path_accepts_relative_posix_and_windows_separators(
    raw: str, expected: str
) -> None:
    parsed = _safe_relative_path(raw)
    assert isinstance(parsed, PurePosixPath)
    assert parsed.as_posix() == expected


@pytest.mark.parametrize(
    "raw",
    [
        "/var/data/output.dat",       # POSIX absolute
        "C:\\data\\output.dat",   # Windows drive absolute
        "C:output.dat",               # Windows drive relative
        "\\rooted\\output.dat",   # Windows rooted path
        "\\\\server\\share\\output.dat",  # UNC
        "../outside.dat",             # POSIX traversal
        "..\\outside.dat",          # Windows traversal
        "nested/../outside.dat",
        "nested\\..\\outside.dat",
    ],
)
def test_safe_relative_path_rejects_absolute_and_traversal_paths(raw: str) -> None:
    with pytest.raises(ValueError):
        _safe_relative_path(raw)


def _write_external_artifact(
    project: Path, storage: Path, relative_path: str, payload: bytes
) -> str:
    artifact_id = "ART-EXTERNAL-001"
    stored = storage / relative_path
    stored.parent.mkdir(parents=True, exist_ok=True)
    stored.write_bytes(payload)

    record = {
        "artifact_id": artifact_id,
        "storage_mode": "external_managed_reference",
        "size_bytes": len(payload),
        "sha256": hashlib.sha256(payload).hexdigest(),
        "external_reference": {
            "storage_root": str(storage),
            "relative_path": relative_path,
            "read_only": True,
            "access_mode": "read_only",
        },
    }
    registry = project / "registry" / "artifacts"
    registry.mkdir(parents=True, exist_ok=True)
    (registry / f"{artifact_id}.json").write_text(
        json.dumps(record), encoding="utf-8"
    )
    return artifact_id


def test_external_artifact_resolves_by_id_and_opens_exact_bytes_read_only(
    tmp_path: Path,
) -> None:
    project = tmp_path / "project"
    storage = tmp_path / "managed-storage"
    project.mkdir()
    storage.mkdir()
    payload = b"CORR artifact bytes\\x00\\r\\n"

    artifact_id = _write_external_artifact(
        project, storage, "job-001/results/output.dat", payload
    )

    assert resolve_artifact_path(project, artifact_id) == (
        storage / "job-001" / "results" / "output.dat"
    )
    with open_artifact(project, artifact_id) as stream:
        assert stream.read() == payload
        assert stream.readable()
        assert not stream.writable()
    assert hashlib.sha256(
        (storage / "job-001" / "results" / "output.dat").read_bytes()
    ).hexdigest() == hashlib.sha256(payload).hexdigest()


def test_external_artifact_rejects_symlink_escape(tmp_path: Path) -> None:
    project = tmp_path / "project"
    storage = tmp_path / "managed-storage"
    project.mkdir()
    storage.mkdir()
    outside = tmp_path / "outside.dat"
    payload = b"outside bytes"
    outside.write_bytes(payload)
    link = storage / "linked.dat"
    try:
        link.symlink_to(outside)
    except (OSError, NotImplementedError):
        pytest.skip("symlink creation is unavailable on this runner")

    artifact_id = _write_external_artifact(
        project, storage, "linked.dat", payload
    )
    with pytest.raises(ValueError, match="symlink"):
        resolve_artifact_path(project, artifact_id)


def test_local_copy_artifact_resolver_still_opens_registered_bytes(
    tmp_path: Path,
) -> None:
    project = tmp_path / "project"
    incoming = tmp_path / "incoming"
    incoming.mkdir()
    source = incoming / "calculation.out"
    payload = b"local-copy calculation output\\n"
    source.write_bytes(payload)

    receipt = register_inputs(
        project,
        source,
        source_class="computational_output",
        received_from="artifact-store regression",
    )
    artifact_id = receipt["artifact_ids"][0]

    stored_path = resolve_artifact_path(project, artifact_id)
    assert stored_path.read_bytes() == payload
    with open_artifact(project, artifact_id) as stream:
        assert stream.read() == payload
        assert not stream.writable()



def test_explicit_derived_artifact_id_never_overwrites_existing_registry_record(
    tmp_path: Path,
) -> None:
    project = tmp_path / "project"
    incoming = tmp_path / "incoming"
    incoming.mkdir()
    source = incoming / "source.out"
    source.write_text("trusted source\n", encoding="utf-8")
    source_id = register_inputs(
        project, source, source_class="computational_output"
    )["artifact_ids"][0]

    derived = project / "data" / "derived" / "generated.json"
    derived.parent.mkdir(parents=True, exist_ok=True)
    derived.write_text('{"derived": true}\n', encoding="utf-8")

    collision_id = "ART-COLLISION-001"
    record_path = project / "registry" / "artifacts" / f"{collision_id}.json"
    record_path.parent.mkdir(parents=True, exist_ok=True)
    original_record = '{"artifact_id":"ART-COLLISION-001","keep":"untouched"}\n'
    record_path.write_text(original_record, encoding="utf-8")

    with pytest.raises(FileExistsError, match="refusing to overwrite"):
        register_derived_artifact(
            project,
            derived,
            source_artifact_ids=[source_id],
            artifact_id=collision_id,
            format_id="json_records",
        )

    assert record_path.read_text(encoding="utf-8") == original_record
    assert not list(record_path.parent.glob("*.tmp-*"))
