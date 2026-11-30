"""Optional Plotly 3D Cube rendering and guarded electron-density differences."""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
from pathlib import Path
import tempfile
from typing import Any, Mapping, Sequence

from .artifact_store import (
    load_artifact_record,
    register_derived_artifact,
    resolve_artifact_path,
)
from .dft_provenance import create_dft_analysis_run, persist_dft_analysis_run

ISOSURFACE_OPERATION = "dft.cube.isosurface.plot"
DIFFERENCE_OPERATION = "dft.cube.charge_density_difference"
OPERATION_VERSION = "1.0.0"
def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _write_json_new(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(payload, stream, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False)
        stream.write("\n")


def _artifact_descriptor(project_root: Path, artifact_id: str) -> dict[str, Any]:
    record = load_artifact_record(project_root, artifact_id)
    relative = record.get("stored_relative_path") or record.get("relative_path")
    return {
        "artifact_id": artifact_id,
        "sha256": str(record["sha256"]),
        "role": record.get("format_id") or "input",
        "format_id": record.get("format_id"),
        "source_locator": {
            "stored_relative_path": relative,
            "original_name": record.get("original_name"),
        },
    }


def _load_volume_pair(
    root: Path,
    volume_artifact_id: str,
    metadata_artifact_id: str,
) -> tuple[Any, dict[str, Any], dict[str, Any], dict[str, Any]]:
    """Verify the two registered file-backed artifacts before loading a volume."""
    import numpy as np

    volume_path = resolve_artifact_path(root, volume_artifact_id)
    metadata_path = resolve_artifact_path(root, metadata_artifact_id)
    volume_record = load_artifact_record(root, volume_artifact_id)
    metadata_record = load_artifact_record(root, metadata_artifact_id)

    if volume_record.get("format_id") != "dft_cube_volume_npy":
        raise ValueError(f"{volume_artifact_id} is not a dft_cube_volume_npy Artifact")
    if metadata_record.get("format_id") != "dft_cube_volume_metadata":
        raise ValueError(f"{metadata_artifact_id} is not a dft_cube_volume_metadata Artifact")

    if metadata_record.get("size_bytes") != metadata_path.stat().st_size:
        raise ValueError("Cube volume metadata size does not match its Artifact record")
    if metadata_record.get("sha256") != _sha256(metadata_path):
        raise ValueError("Cube volume metadata SHA-256 verification failed")

    metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    if volume_artifact_id not in metadata_record.get("parent_artifact_ids", []):
        raise ValueError("volume metadata Artifact does not declare the requested volume as a parent")
    if metadata.get("volume_artifact_id") != volume_artifact_id:
        raise ValueError("metadata does not identify the requested volume Artifact")
    if metadata.get("volume_artifact_sha256") != volume_record.get("sha256"):
        raise ValueError("volume Artifact SHA-256 does not match metadata")

    storage = metadata.get("storage")
    if not isinstance(storage, Mapping):
        raise ValueError("Cube volume metadata is missing its storage descriptor")
    stored_volume_id = storage.get("volume_artifact_id", metadata.get("volume_artifact_id"))
    stored_volume_sha = storage.get(
        "volume_artifact_sha256", metadata.get("volume_artifact_sha256"),
    )
    if stored_volume_id != volume_artifact_id:
        raise ValueError("Cube storage descriptor does not identify the requested volume Artifact")
    if stored_volume_sha != volume_record.get("sha256"):
        raise ValueError("Cube storage descriptor volume SHA-256 does not match its Artifact record")
    actual_size = volume_path.stat().st_size
    actual_sha = _sha256(volume_path)
    if actual_size != storage.get("size_bytes") or actual_size != volume_record.get("size_bytes"):
        raise ValueError("Cube volume NPY size does not match metadata and Artifact records")
    if actual_sha != storage.get("sha256") or actual_sha != volume_record.get("sha256"):
        raise ValueError("Cube volume NPY SHA-256 does not match metadata and Artifact records")

    values = np.load(volume_path, mmap_mode="r", allow_pickle=False)
    if list(values.shape) != metadata.get("shape") or list(values.shape) != storage.get("shape"):
        raise ValueError("Cube volume array shape does not match metadata")
    if values.ndim != 3 or any(int(length) < 1 for length in values.shape):
        raise ValueError("Cube volume must be a non-empty three-dimensional array")
    return values, metadata, volume_record, metadata_record


def _artifact_destination(root: Path, output_dir: str | Path | None, default_name: str) -> Path:
    derived_root = (root / "data" / "derived").resolve()
    destination = (
        Path(output_dir).expanduser().resolve()
        if output_dir is not None
        else derived_root / default_name
    )
    try:
        destination.relative_to(derived_root)
    except ValueError as exc:
        raise ValueError("Cube 3D outputs must be stored beneath project data/derived") from exc
    destination.mkdir(parents=True, exist_ok=True)
    return destination


def _write_recovery_record(path: Path, payload: Mapping[str, Any]) -> None:
    """Atomically update the operation-owned recovery record."""
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent),
    )
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as stream:
            json.dump(payload, stream, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False)
            stream.write("\n")
        os.replace(temporary_name, path)
    finally:
        if os.path.exists(temporary_name):
            os.unlink(temporary_name)


def _read_event_matches(event_path: Path, *, event_type: str, id_field: str, identifier: str) -> list[dict[str, Any]]:
    if not event_path.is_file():
        return []
    matches: list[dict[str, Any]] = []
    with event_path.open("r", encoding="utf-8") as stream:
        for line in stream:
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(event, Mapping) and event.get("event_type") == event_type and event.get(id_field) == identifier:
                matches.append(dict(event))
    return matches


def _ensure_artifact_registered_event(root: Path, record: Mapping[str, Any]) -> None:
    artifact_id = str(record["artifact_id"])
    record_path = root / "registry" / "artifacts" / f"{artifact_id}.json"
    event_path = root / "registry" / "events" / "events.jsonl"
    expected = {
        "event_type": "artifact_registered",
        "artifact_kind": "derived",
        "timestamp": record.get("receipt_time"),
        "artifact_id": artifact_id,
        "sha256": record.get("sha256"),
        "parent_artifact_ids": list(record.get("parent_artifact_ids") or []),
        "record_relative_path": record_path.relative_to(root).as_posix(),
    }
    matches = _read_event_matches(
        event_path, event_type="artifact_registered", id_field="artifact_id", identifier=artifact_id,
    )
    if len(matches) > 1:
        raise ValueError(f"duplicate artifact_registered events exist for {artifact_id}")
    if matches:
        if any(matches[0].get(key) != value for key, value in expected.items()):
            raise ValueError(f"artifact_registered event conflicts with the registered Artifact {artifact_id}")
        return
    event_path.parent.mkdir(parents=True, exist_ok=True)
    with event_path.open("a", encoding="utf-8", newline="\n") as stream:
        stream.write(json.dumps(expected, ensure_ascii=False, sort_keys=True) + "\n")


def _ensure_analysis_run_event(root: Path, run_path: Path, run: Mapping[str, Any]) -> None:
    run_id = str(run["analysis_run_id"])
    event_path = root / "registry" / "events" / "events.jsonl"
    expected = {
        "event_type": "analysis_run_recorded",
        "timestamp": run.get("completed_at"),
        "analysis_run_id": run_id,
        "operation_id": run["operation_id"],
        "input_artifact_ids": list(run["input_artifact_ids"]),
        "output_artifact_ids": list(run.get("output_artifact_ids") or []),
        "input_hashes": dict(run.get("input_hashes") or {}),
        "output_hashes": dict(run.get("output_hashes") or {}),
        "record_relative_path": run_path.relative_to(root).as_posix(),
    }
    matches = _read_event_matches(
        event_path, event_type="analysis_run_recorded",
        id_field="analysis_run_id", identifier=run_id,
    )
    if len(matches) > 1:
        raise ValueError(f"duplicate analysis_run_recorded events exist for {run_id}")
    if matches:
        if any(matches[0].get(key) != value for key, value in expected.items()):
            raise ValueError(f"analysis_run_recorded event conflicts with AnalysisRun {run_id}")
        return
    event_path.parent.mkdir(parents=True, exist_ok=True)
    with event_path.open("a", encoding="utf-8", newline="\n") as stream:
        stream.write(json.dumps(expected, ensure_ascii=False, sort_keys=True) + "\n")


def _persist_recovery_analysis_run(root: Path, analysis_run: Mapping[str, Any]) -> str:
    run_path = Path(persist_dft_analysis_run(str(root), analysis_run))
    persisted = json.loads(run_path.read_text(encoding="utf-8"))
    _ensure_analysis_run_event(root, run_path, persisted)
    return str(run_path)


def _register_recovery_artifact(
    root: Path,
    path: Path,
    artifact_id: str,
    *,
    source_artifact_ids: Sequence[str],
    format_id: str,
    parser_id: str,
    provenance: Mapping[str, Any],
    warnings: Sequence[str] = (),
    limitations: Sequence[str] = (),
) -> dict[str, Any]:
    """Register or verify one output owned by this exact operation fingerprint."""
    expected_parents = list(dict.fromkeys(source_artifact_ids))
    relative = path.relative_to(root).as_posix()
    record_path = root / "registry" / "artifacts" / f"{artifact_id}.json"
    event_path = root / "registry" / "events" / "events.jsonl"
    if record_path.exists():
        record = load_artifact_record(root, artifact_id)
        expected_fields = {
            "artifact_id": artifact_id,
            "sha256": _sha256(path),
            "size_bytes": path.stat().st_size,
            "format_id": format_id,
            "stored_relative_path": relative,
            "relative_path": relative,
            "parent_artifact_ids": expected_parents,
            "derived_from_artifact_ids": expected_parents,
            "parser_id": parser_id,
            "parser_version": OPERATION_VERSION,
            "parse_status": "parsed",
            "parse_assurance": "structurally_validated",
            "quality_status": "not_assessed",
            "provenance": dict(provenance),
        }
        if any(record.get(key) != value for key, value in expected_fields.items()):
            raise ValueError(f"existing Artifact {artifact_id} does not match this operation fingerprint")
        resolved = resolve_artifact_path(root, artifact_id)
        if resolved != path.resolve():
            raise ValueError(f"existing Artifact {artifact_id} resolves to an unexpected output path")
        _ensure_artifact_registered_event(root, record)
        return {
            "artifact_id": artifact_id,
            "sha256": record["sha256"],
            "role": "derived_output",
            "format_id": record["format_id"],
            "source_locator": {"stored_relative_path": relative, "original_name": path.name},
            "relative_path": relative,
            "stored_relative_path": relative,
            "record_path": str(record_path),
            "artifact": record,
        }

    if _read_event_matches(
        event_path, event_type="artifact_registered", id_field="artifact_id", identifier=artifact_id,
    ):
        raise ValueError(f"artifact_registered event exists without its Artifact record: {artifact_id}")
    registered = register_derived_artifact(
        root,
        path,
        source_artifact_ids=expected_parents,
        artifact_id=artifact_id,
        format_id=format_id,
        parser_id=parser_id,
        parser_version=OPERATION_VERSION,
        provenance=provenance,
        parse_status="parsed",
        parse_assurance="structurally_validated",
        quality_status="not_assessed",
        warnings=warnings,
        limitations=limitations,
    )
    record = registered["artifact"]
    _ensure_artifact_registered_event(root, record)
    return registered


def _stage_and_publish_outputs(
    destination: Path,
    *,
    operation_id: str,
    fingerprint: str,
    stem: str,
    output_specs: Mapping[str, Mapping[str, str]],
    writers: Mapping[str, Any],
) -> dict[str, Any]:
    """Stage a complete operation-owned output set, then publish it without overwrites."""
    if operation_id not in {ISOSURFACE_OPERATION, DIFFERENCE_OPERATION}:
        raise ValueError("recovery staging is restricted to the Cube isosurface and density-difference operations")
    if not re.fullmatch(r"[0-9a-f]{64}", fingerprint):
        raise ValueError("operation recovery fingerprint must be a full SHA-256 digest")
    roles = list(output_specs)
    if not roles or set(roles) != set(writers):
        raise ValueError("recovery output specifications and writers must have identical non-empty roles")
    normalized_specs = {
        role: {"filename": str(output_specs[role]["filename"]), "artifact_id": str(output_specs[role]["artifact_id"])}
        for role in roles
    }
    for spec in normalized_specs.values():
        if Path(spec["filename"]).name != spec["filename"] or spec["filename"] in {"", ".", ".."}:
            raise ValueError("recovery output filenames must be simple basenames")

    destination.mkdir(parents=True, exist_ok=True)
    destination = destination.resolve()
    recovery_path = destination / f".{stem}.recovery.json"
    stage_dir = destination / f".{stem}.staging"
    owner_path = stage_dir / ".owner.json"
    owner = {
        "schema_version": "1.0.0",
        "operation_id": operation_id,
        "request_fingerprint": fingerprint,
        "outputs": normalized_specs,
    }
    if recovery_path.is_symlink() or stage_dir.is_symlink():
        raise ValueError("operation recovery paths must not be symlinks")

    if recovery_path.is_file():
        recovery = json.loads(recovery_path.read_text(encoding="utf-8"))
        if any(recovery.get(key) != value for key, value in owner.items()):
            raise ValueError("existing recovery record belongs to a different operation or output set")
    else:
        final_paths = [destination / spec["filename"] for spec in normalized_specs.values()]
        if any(path.exists() or path.is_symlink() for path in final_paths):
            raise FileExistsError("deterministic Cube output path exists without a matching recovery record")
        recovery = {**owner, "state": "prepared", "staged_outputs": {}, "registered_artifacts": {}}
        _write_recovery_record(recovery_path, recovery)

    if stage_dir.exists():
        if not stage_dir.is_dir() or stage_dir.is_symlink():
            raise ValueError("operation staging path is not a regular directory")
        if owner_path.is_file():
            existing_owner = json.loads(owner_path.read_text(encoding="utf-8"))
            if existing_owner != owner:
                raise ValueError("staging directory is owned by a different operation")
        elif any(stage_dir.iterdir()):
            raise ValueError("unmarked staging directory contains files and will not be adopted")
    else:
        stage_dir.mkdir(parents=True, exist_ok=False)
    if not owner_path.exists():
        _write_recovery_record(owner_path, owner)

    staged_outputs = recovery.get("staged_outputs")
    available: dict[str, Path] = {}
    final_paths = {role: destination / spec["filename"] for role, spec in normalized_specs.items()}
    stage_paths = {role: stage_dir / spec["filename"] for role, spec in normalized_specs.items()}

    if not staged_outputs:
        if any(path.exists() or path.is_symlink() for path in final_paths.values()):
            raise FileExistsError("Cube outputs exist before a complete staged set was recorded; refusing to adopt them")
        allowed_stage_names = {".owner.json", *(path.name for path in stage_paths.values())}
        unexpected = [path.name for path in stage_dir.iterdir() if path.name not in allowed_stage_names]
        if unexpected:
            raise ValueError(f"staging directory contains unowned files: {unexpected}")
        for stage_path in stage_paths.values():
            if stage_path.is_symlink():
                raise ValueError("staged output path must not be a symlink")
            stage_path.unlink(missing_ok=True)

        staged_info: dict[str, Any] = {}
        for role in roles:
            stage_path = stage_paths[role]
            writers[role](stage_path, dict(available))
            if stage_path.is_symlink() or not stage_path.is_file():
                raise ValueError(f"staging writer did not create a regular file for output role {role}")
            staged_info[role] = {
                "filename": normalized_specs[role]["filename"],
                "sha256": _sha256(stage_path),
                "size_bytes": stage_path.stat().st_size,
            }
            available[role] = stage_path
        recovery["staged_outputs"] = staged_info
        recovery["state"] = "staged"
        _write_recovery_record(recovery_path, recovery)
    else:
        if not isinstance(staged_outputs, Mapping) or set(staged_outputs) != set(roles):
            raise ValueError("recovery record contains an incomplete staged output manifest")
        for role in roles:
            expected = staged_outputs[role]
            if expected.get("filename") != normalized_specs[role]["filename"]:
                raise ValueError(f"recovery output filename changed for role {role}")
            final_path = final_paths[role]
            stage_path = stage_paths[role]
            if final_path.is_symlink() or stage_path.is_symlink():
                raise ValueError("recovery output files must not be symlinks")
            if final_path.is_file():
                candidate = final_path
            elif stage_path.is_file():
                candidate = stage_path
            else:
                writer = writers[role]
                writer(stage_path, dict(available))
                candidate = stage_path
            if _sha256(candidate) != expected.get("sha256") or candidate.stat().st_size != expected.get("size_bytes"):
                if candidate == final_path:
                    raise ValueError(f"published output hash conflicts with recovery record: {role}")
                stage_path.unlink(missing_ok=True)
                writers[role](stage_path, dict(available))
                candidate = stage_path
                if _sha256(candidate) != expected.get("sha256") or candidate.stat().st_size != expected.get("size_bytes"):
                    raise ValueError(f"regenerated staged output does not match recovery record: {role}")
            available[role] = candidate

    staged_outputs = recovery["staged_outputs"]
    for role in roles:
        final_path = final_paths[role]
        stage_path = stage_paths[role]
        expected = staged_outputs[role]
        if final_path.is_symlink() or stage_path.is_symlink():
            raise ValueError("recovery output files must not be symlinks")
        if final_path.is_file():
            if _sha256(final_path) != expected["sha256"] or final_path.stat().st_size != expected["size_bytes"]:
                raise ValueError(f"published output hash conflicts with recovery record: {role}")
            if stage_path.is_file():
                if _sha256(stage_path) != expected["sha256"]:
                    raise ValueError(f"staged output hash conflicts with recovery record: {role}")
                stage_path.unlink()
        else:
            if not stage_path.is_file() or _sha256(stage_path) != expected["sha256"]:
                raise ValueError(f"verified staged output is missing for role {role}")
            try:
                os.link(stage_path, final_path)
            except FileExistsError:
                if not final_path.is_file() or _sha256(final_path) != expected["sha256"]:
                    raise ValueError(f"output path was concurrently occupied by a different file: {role}")
            stage_path.unlink(missing_ok=True)
        if not final_path.is_file() or _sha256(final_path) != expected["sha256"]:
            raise ValueError(f"published output failed post-publication verification: {role}")

    recovery["state"] = "published"
    _write_recovery_record(recovery_path, recovery)
    return {
        "paths": final_paths,
        "recovery_path": recovery_path,
        "staged_outputs": dict(staged_outputs),
        "artifact_ids": {role: spec["artifact_id"] for role, spec in normalized_specs.items()},
    }


def _record_recovery_progress(
    recovery_path: Path,
    *,
    role: str | None = None,
    artifact_id: str | None = None,
    analysis_run_id: str | None = None,
) -> None:
    recovery = json.loads(recovery_path.read_text(encoding="utf-8"))
    if role is not None and artifact_id is not None:
        registered = dict(recovery.get("registered_artifacts") or {})
        registered[role] = artifact_id
        recovery["registered_artifacts"] = registered
    if analysis_run_id is not None:
        recovery["analysis_run_id"] = analysis_run_id
        recovery["state"] = "completed"
    _write_recovery_record(recovery_path, recovery)


def _sampling_indices(shape: Sequence[int], maximum_points: int) -> tuple[Any, Any, Any]:
    """Choose a bounded, regular display grid while retaining both grid endpoints."""
    import numpy as np

    if isinstance(maximum_points, bool) or not isinstance(maximum_points, int):
        raise ValueError("max_render_points must be an integer")
    if maximum_points < 8 or maximum_points > 2_000_000:
        raise ValueError("max_render_points must be between 8 and 2,000,000")
    dimensions = [int(value) for value in shape]
    total = math.prod(dimensions)
    if total <= maximum_points:
        return tuple(np.arange(value, dtype=int) for value in dimensions)  # type: ignore[return-value]

    scale = (maximum_points / total) ** (1.0 / 3.0)
    counts = [max(2, min(size, int(math.floor(size * scale)))) for size in dimensions]
    while math.prod(counts) > maximum_points:
        axis = max(range(3), key=lambda index: counts[index])
        if counts[axis] <= 2:
            raise ValueError("max_render_points is too small for this Cube shape")
        counts[axis] -= 1
    indices = tuple(
        np.unique(np.rint(np.linspace(0, size - 1, count)).astype(int))
        for size, count in zip(dimensions, counts)
    )
    if math.prod(len(item) for item in indices) > maximum_points:
        raise RuntimeError("display-grid sampler exceeded its configured point limit")
    return indices  # type: ignore[return-value]


def plot_cube_isosurface(
    project_root: str | Path,
    volume_artifact_id: str,
    metadata_artifact_id: str,
    *,
    iso_value: float,
    max_render_points: int = 150_000,
    surface_count: int = 1,
    output_dir: str | Path | None = None,
    title: str | None = None,
) -> dict[str, Any]:
    """Create a self-contained, interactive 3D Plotly isosurface Artifact."""
    import numpy as np

    try:
        import plotly
        import plotly.graph_objects as go
    except ImportError:
        return {
            "status": "operation_unavailable",
            "operation_id": ISOSURFACE_OPERATION,
            "error": "Plotly is optional; install the dft-visualization extra to render Cube isosurfaces",
            "missing_dependency": "plotly",
        }

    if isinstance(iso_value, bool) or not isinstance(iso_value, (int, float)):
        raise ValueError("iso_value must be a finite non-zero number")
    threshold = float(iso_value)
    if not math.isfinite(threshold) or threshold == 0.0:
        raise ValueError("iso_value must be a finite non-zero number")
    if isinstance(surface_count, bool) or not isinstance(surface_count, int) or surface_count != 1:
        raise ValueError("this exact-isovalue API supports one surface; surface_count must be 1")

    root = Path(project_root).expanduser().resolve()
    values, metadata, volume_record, metadata_record = _load_volume_pair(
        root, volume_artifact_id, metadata_artifact_id,
    )
    origin = np.asarray(metadata.get("origin_angstrom"), dtype=float)
    vectors = np.asarray(metadata.get("voxel_vectors_angstrom"), dtype=float)
    if origin.shape != (3,) or vectors.shape != (3, 3):
        raise ValueError("Cube metadata must contain an origin and 3x3 voxel-vector matrix")
    if not np.isfinite(origin).all() or not np.isfinite(vectors).all():
        raise ValueError("Cube geometry contains non-finite coordinates")
    if abs(float(np.linalg.det(vectors))) <= 1e-14:
        raise ValueError("Cube voxel vectors do not span a three-dimensional volume")
    if not np.isfinite(values).all():
        raise ValueError("Cube volume contains non-finite values")

    sample_indices = _sampling_indices(values.shape, max_render_points)
    ix, iy, iz = sample_indices
    sampled = np.asarray(values[np.ix_(ix, iy, iz)], dtype=np.float32)
    ii, jj, kk = np.meshgrid(ix, iy, iz, indexing="ij")
    coordinates = (
        origin[None, None, None, :]
        + ii[..., None] * vectors[0]
        + jj[..., None] * vectors[1]
        + kk[..., None] * vectors[2]
    )
    x_values = coordinates[..., 0].ravel()
    y_values = coordinates[..., 1].ravel()
    z_values = coordinates[..., 2].ravel()
    scalar_values = sampled.ravel()
    data_min = float(np.min(sampled))
    data_max = float(np.max(sampled))
    if not math.isfinite(data_min) or not math.isfinite(data_max) or data_min == data_max:
        raise ValueError("Cube scalar field has no finite value range for an isosurface")

    field = metadata.get("field") if isinstance(metadata.get("field"), Mapping) else {}
    field_role = str(field.get("role") or "unknown")
    field_name = str(field.get("name") or "unknown")
    field_unit = str(field.get("unit") or "unknown")
    is_difference = field_role == "electron_density_difference"
    figure = go.Figure()

    def add_surface(
        *,
        level: float,
        name: str,
        colorscale: str,
        showscale: bool,
        values_for_surface: Any = scalar_values,
    ) -> None:
        figure.add_trace(go.Isosurface(
            x=x_values,
            y=y_values,
            z=z_values,
            value=values_for_surface,
            customdata=scalar_values,
            isomin=level,
            isomax=level,
            surface_count=1,
            caps={"x_show": False, "y_show": False, "z_show": False},
            colorscale=colorscale,
            showscale=showscale,
            opacity=0.62,
            name=name,
            hovertemplate=(
                "x=%{x:.4f} Å<br>y=%{y:.4f} Å<br>z=%{z:.4f} Å"
                "<br>value=%{customdata:.6g}<extra>" + name + "</extra>"
            ),
        ))

    actual_levels: list[float] = []
    if is_difference:
        positive_level = abs(threshold)
        if data_max >= positive_level:
            actual_levels.append(positive_level)
            add_surface(
                level=positive_level,
                name=f"Electron accumulation at +{positive_level:g} Δρ",
                colorscale="Reds",
                showscale=False,
            )
        if data_min <= -positive_level:
            actual_levels.append(-positive_level)
            add_surface(
                level=positive_level,
                name=f"Electron depletion at {-positive_level:g} Δρ",
                colorscale="Blues",
                showscale=False,
                values_for_surface=-scalar_values,
            )
        if not figure.data:
            raise ValueError("absolute iso_value is outside both positive and negative data ranges")
    elif threshold > 0:
        if data_max < threshold:
            raise ValueError(f"iso_value {threshold:g} exceeds the sampled maximum {data_max:g}")
        actual_levels.append(threshold)
        add_surface(
            level=threshold,
            name=f"Isosurface at +{threshold:g}",
            colorscale="Viridis",
            showscale=True,
        )
    else:
        if data_min > threshold:
            raise ValueError(f"iso_value {threshold:g} is below the sampled minimum {data_min:g}")
        actual_levels.append(threshold)
        add_surface(
            level=-threshold,
            name=f"Isosurface at {threshold:g}",
            colorscale="Viridis",
            showscale=True,
            values_for_surface=-scalar_values,
        )

    atom_numbers = metadata.get("atom_atomic_numbers") or []
    atom_positions = np.asarray(metadata.get("atom_positions_angstrom") or [], dtype=float)
    if atom_numbers and atom_positions.shape == (len(atom_numbers), 3):
        mask = [int(number) > 0 for number in atom_numbers]
        if any(mask):
            positions = atom_positions[np.asarray(mask, dtype=bool)]
            numbers = [int(number) for number, keep in zip(atom_numbers, mask) if keep]
            try:
                from ase.data import chemical_symbols
                labels = [chemical_symbols[number] for number in numbers]
            except (ImportError, IndexError):
                labels = [str(number) for number in numbers]
            figure.add_trace(go.Scatter3d(
                x=positions[:, 0], y=positions[:, 1], z=positions[:, 2],
                mode="markers",
                name="Atoms",
                text=labels,
                marker={"size": 3, "color": "black"},
                hovertemplate="%{text}<br>x=%{x:.4f} Å<br>y=%{y:.4f} Å<br>z=%{z:.4f} Å<extra></extra>",
            ))

    label = field_name if field_name != "unknown" else "Scalar field"
    if field_unit != "unknown":
        label = f"{label} ({field_unit})"
    if title is None:
        title = f"3D Cube isosurface — {label}"
    figure.update_layout(
        title=title,
        scene={
            "xaxis_title": "X (Å)",
            "yaxis_title": "Y (Å)",
            "zaxis_title": "Z (Å)",
            "aspectmode": "data",
        },
        margin={"l": 0, "r": 0, "t": 55, "b": 0},
        legend={"itemsizing": "constant"},
    )

    destination = _artifact_destination(root, output_dir, "cube_isosurfaces")
    fingerprint = hashlib.sha256(json.dumps({
        "operation_id": ISOSURFACE_OPERATION,
        "output_directory": destination.relative_to(root).as_posix(),
        "volume": [volume_artifact_id, volume_record["sha256"]],
        "metadata": [metadata_artifact_id, metadata_record["sha256"]],
        "iso_value": threshold,
        "max_render_points": max_render_points,
        "surface_count": 1,
    }, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()
    stem = f"cube-isosurface-{fingerprint}"
    output_ids = {
        "html": f"ART-D3-{fingerprint}-HTML",
        "metadata": f"ART-D3-{fingerprint}-METADATA",
    }
    render_metadata = {
        "schema_version": "1.0.0",
        "operation_id": ISOSURFACE_OPERATION,
        "operation_version": OPERATION_VERSION,
        "volume_artifact_id": volume_artifact_id,
        "volume_sha256": volume_record["sha256"],
        "metadata_artifact_id": metadata_artifact_id,
        "metadata_sha256": metadata_record["sha256"],
        "field": dict(field),
        "geometry": {
            "origin_angstrom": origin.tolist(),
            "voxel_vectors_angstrom": vectors.tolist(),
            "source_shape": [int(value) for value in values.shape],
            "display_shape": [int(len(item)) for item in sample_indices],
            "display_indices": [item.tolist() for item in sample_indices],
            "display_point_count": int(sampled.size),
            "display_stride": [
                float((size - 1) / max(1, count - 1))
                for size, count in zip(values.shape, sampled.shape)
            ],
        },
        "isosurface": {
            "requested_iso_value": threshold,
            "surface_count": 1,
            "actual_levels": actual_levels,
            "data_min": data_min,
            "data_max": data_max,
            "positive_negative_split": is_difference,
        },
        "renderer": {
            "library": "plotly",
            "version": str(plotly.__version__),
            "html_self_contained": True,
        },
        "output_artifact_ids": output_ids,
        "scientific_qc_status": "not_assessed",
        "warnings": [
            "An isosurface is a visualization of sampled scalar values, not scientific quality control.",
            "Unknown field identity and units remain unknown; no meaning is inferred from the source filename.",
            "The display grid may be downsampled; metadata records the exact sampled index vectors.",
        ],
        "limitations": list(metadata.get("limitations", [])),
    }

    def write_html(path: Path, _available: Mapping[str, Path]) -> None:
        figure.write_html(
            str(path),
            full_html=True,
            include_plotlyjs=True,
            auto_open=False,
            config={"responsive": True, "displaylogo": False},
        )

    def write_render_metadata(path: Path, _available: Mapping[str, Path]) -> None:
        _write_json_new(path, render_metadata)

    staged = _stage_and_publish_outputs(
        destination,
        operation_id=ISOSURFACE_OPERATION,
        fingerprint=fingerprint,
        stem=stem,
        output_specs={
            "html": {"filename": f"{stem}.html", "artifact_id": output_ids["html"]},
            "metadata": {"filename": f"{stem}.metadata.json", "artifact_id": output_ids["metadata"]},
        },
        writers={"html": write_html, "metadata": write_render_metadata},
    )
    html_path = staged["paths"]["html"]
    metadata_path = staged["paths"]["metadata"]
    parent_ids = [volume_artifact_id, metadata_artifact_id]
    html_warnings = render_metadata["warnings"]
    html_limitations = render_metadata["limitations"]
    html_artifact = _register_recovery_artifact(
        root,
        html_path,
        output_ids["html"],
        source_artifact_ids=parent_ids,
        format_id="html_document",
        parser_id=ISOSURFACE_OPERATION,
        provenance={
            "operation_id": ISOSURFACE_OPERATION,
            "request_fingerprint": fingerprint,
            "output_role": "html",
            "iso_value": threshold,
            "display_point_count": int(sampled.size),
        },
        warnings=html_warnings,
        limitations=html_limitations,
    )
    _record_recovery_progress(staged["recovery_path"], role="html", artifact_id=html_artifact["artifact_id"])
    metadata_artifact = _register_recovery_artifact(
        root,
        metadata_path,
        output_ids["metadata"],
        source_artifact_ids=[*parent_ids, html_artifact["artifact_id"]],
        format_id="dft_cube_isosurface_metadata",
        parser_id=ISOSURFACE_OPERATION,
        provenance={
            "operation_id": ISOSURFACE_OPERATION,
            "request_fingerprint": fingerprint,
            "output_role": "metadata",
            "html_artifact_id": html_artifact["artifact_id"],
        },
        warnings=html_warnings,
        limitations=html_limitations,
    )
    _record_recovery_progress(staged["recovery_path"], role="metadata", artifact_id=metadata_artifact["artifact_id"])

    inputs = [
        _artifact_descriptor(root, volume_artifact_id),
        _artifact_descriptor(root, metadata_artifact_id),
    ]
    outputs = [html_artifact, metadata_artifact]
    analysis_run = create_dft_analysis_run(
        operation_id=ISOSURFACE_OPERATION,
        operation_version=OPERATION_VERSION,
        input_artifacts=inputs,
        output_artifacts=outputs,
        parameters={
            "iso_value": threshold,
            "max_render_points": max_render_points,
            "surface_count": 1,
            "display_shape": [int(len(item)) for item in sample_indices],
        },
        software={"plotly": str(plotly.__version__), "numpy": str(np.__version__)},
        units={"coordinates": "angstrom", **({"field": field_unit} if field_unit != "unknown" else {})},
        warnings=render_metadata["warnings"],
        assumptions=["The renderer uses normalized XYZ Cube array axes and the matching voxel-vector basis."],
        source_locators=[item["source_locator"] for item in inputs],
        qc_status="not_assessed",
    )
    run_path = _persist_recovery_analysis_run(root, analysis_run)
    _record_recovery_progress(
        staged["recovery_path"], analysis_run_id=json.loads(Path(run_path).read_text(encoding="utf-8"))["analysis_run_id"],
    )
    return {
        "status": "completed",
        "operation_id": ISOSURFACE_OPERATION,
        "operation_version": OPERATION_VERSION,
        "output_artifacts": {"html": html_artifact, "metadata": metadata_artifact},
        "analysis_run_path": run_path,
        "display_shape": [int(len(item)) for item in sample_indices],
        "scientific_qc_status": "not_assessed",
    }


def _normalize_unit(unit: str) -> str:
    return unit.strip().lower().replace(" ", "").replace("å", "angstrom")


def _atom_subset_indices(
    fragment: Mapping[str, Any],
    combined: Mapping[str, Any],
    *,
    tolerance_angstrom: float,
) -> set[int]:
    """Match real atoms by element and Cartesian position; ignore Z=0 ghost centers."""
    import numpy as np

    frag_numbers = [int(value) for value in fragment.get("atom_atomic_numbers", [])]
    all_numbers = [int(value) for value in combined.get("atom_atomic_numbers", [])]
    frag_positions = np.asarray(fragment.get("atom_positions_angstrom"), dtype=float)
    all_positions = np.asarray(combined.get("atom_positions_angstrom"), dtype=float)
    if frag_positions.shape != (len(frag_numbers), 3):
        raise ValueError("fragment Cube metadata has incomplete atom positions")
    if all_positions.shape != (len(all_numbers), 3):
        raise ValueError("combined Cube metadata has incomplete atom positions")
    if not np.isfinite(frag_positions).all() or not np.isfinite(all_positions).all():
        raise ValueError("atom geometry contains non-finite coordinates")

    available = {index for index, number in enumerate(all_numbers) if number > 0}
    matched: set[int] = set()
    for number, position in zip(frag_numbers, frag_positions):
        if number <= 0:
            continue
        candidates = [
            index for index in available
            if all_numbers[index] == number
            and float(np.linalg.norm(all_positions[index] - position)) <= tolerance_angstrom
        ]
        if len(candidates) != 1:
            raise ValueError(
                "fragment atom is not uniquely matched to the combined structure "
                f"(atomic_number={number}, position={position.tolist()})"
            )
        selected = candidates[0]
        available.remove(selected)
        matched.add(selected)
    return matched


def _validate_calculation_context(context: Mapping[str, Any]) -> dict[str, Any]:
    if not isinstance(context, Mapping):
        raise TypeError("calculation_context must be a JSON-compatible mapping of caller attestations")
    required = (
        "engine", "functional", "basis_set", "pseudopotential",
        "charge_spin", "density_type", "density_definition",
        "geometry_policy", "fragment_basis_policy", "grid_policy", "attestation",
    )
    missing = [key for key in required if not str(context.get(key) or "").strip()]
    if missing:
        raise ValueError(f"calculation_context is missing required caller attestations: {missing}")
    if str(context["density_type"]).strip().lower() != "electron_density":
        raise ValueError("calculation_context.density_type must explicitly be electron_density")
    for key in required:
        if str(context.get(key) or "").strip().lower() in {"unknown", "not known", "not supplied", "n/a"}:
            raise ValueError(f"calculation_context.{key} must contain a concrete declaration, not an unknown placeholder")
    if str(context["geometry_policy"]).strip().lower() not in {
        "frozen_ab_geometry", "frozen-ab-geometry", "same_ab_geometry",
    }:
        raise ValueError("geometry_policy must attest that fragment calculations use the frozen AB geometry")
    if str(context["fragment_basis_policy"]).strip().lower() not in {
        "ghost_basis_on_absent_fragment", "same_full_ab_basis",
    }:
        raise ValueError(
            "fragment_basis_policy must attest that both fragment calculations retain the same AB basis, "
            "including ghost basis centers on the absent fragment"
        )
    if str(context["grid_policy"]).strip().lower() not in {
        "same_grid", "identical_grid", "shared_grid",
    }:
        raise ValueError("grid_policy must attest that all three densities were generated on the same grid")
    normalized = dict(context)
    json.dumps(normalized, ensure_ascii=False, allow_nan=False)
    normalized["attestation_basis"] = "caller_supplied_not_independently_verified"
    return normalized


def calculate_charge_density_difference(
    project_root: str | Path,
    *,
    ab_volume_artifact_id: str,
    ab_metadata_artifact_id: str,
    a_volume_artifact_id: str,
    a_metadata_artifact_id: str,
    b_volume_artifact_id: str,
    b_metadata_artifact_id: str,
    calculation_context: Mapping[str, Any],
    atom_tolerance_angstrom: float = 1.0e-4,
    output_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Calculate Δρ = ρ_AB - ρ_A - ρ_B after strict identity/grid validation."""
    import numpy as np

    context = _validate_calculation_context(calculation_context)
    if isinstance(atom_tolerance_angstrom, bool) or not math.isfinite(float(atom_tolerance_angstrom)) or float(atom_tolerance_angstrom) <= 0:
        raise ValueError("atom_tolerance_angstrom must be finite and positive")
    root = Path(project_root).expanduser().resolve()
    requested = [
        ab_volume_artifact_id, ab_metadata_artifact_id,
        a_volume_artifact_id, a_metadata_artifact_id,
        b_volume_artifact_id, b_metadata_artifact_id,
    ]
    if len(set(requested)) != 6:
        raise ValueError("AB, A and B must reference six distinct volume/metadata Artifacts")

    volumes = []
    for volume_id, metadata_id in (
        (ab_volume_artifact_id, ab_metadata_artifact_id),
        (a_volume_artifact_id, a_metadata_artifact_id),
        (b_volume_artifact_id, b_metadata_artifact_id),
    ):
        volumes.append(_load_volume_pair(root, volume_id, metadata_id))

    (rho_ab, meta_ab, rec_ab, meta_rec_ab), (rho_a, meta_a, rec_a, meta_rec_a), (rho_b, meta_b, rec_b, meta_rec_b) = volumes
    reference_shape = tuple(int(value) for value in rho_ab.shape)
    reference_axes = meta_ab.get("data_axis_order")
    reference_origin = np.asarray(meta_ab.get("origin_angstrom"), dtype=float)
    reference_vectors = np.asarray(meta_ab.get("voxel_vectors_angstrom"), dtype=float)
    reference_unit = _normalize_unit(str((meta_ab.get("field") or {}).get("unit") or ""))

    for name, array, metadata in (("A", rho_a, meta_a), ("B", rho_b, meta_b)):
        if tuple(int(value) for value in array.shape) != reference_shape:
            raise ValueError(f"{name} density grid shape does not match AB; automatic resampling is prohibited")
        if metadata.get("data_axis_order") != reference_axes:
            raise ValueError(f"{name} density data axis order does not match AB")
        origin = np.asarray(metadata.get("origin_angstrom"), dtype=float)
        vectors = np.asarray(metadata.get("voxel_vectors_angstrom"), dtype=float)
        if origin.shape != (3,) or vectors.shape != (3, 3):
            raise ValueError(f"{name} density is missing normalized Cube geometry")
        if not np.allclose(origin, reference_origin, rtol=0.0, atol=1.0e-8):
            raise ValueError(f"{name} density grid origin does not match AB")
        if not np.allclose(vectors, reference_vectors, rtol=0.0, atol=1.0e-8):
            raise ValueError(f"{name} density voxel vectors do not match AB")
        unit = _normalize_unit(str((metadata.get("field") or {}).get("unit") or ""))
        if not reference_unit or unit != reference_unit:
            raise ValueError(f"{name} density unit does not exactly match AB")
    if not isinstance(reference_axes, list) or len(reference_axes) != 3 or set(reference_axes) != {"X", "Y", "Z"}:
        raise ValueError("AB Cube metadata does not declare a valid normalized XYZ data_axis_order")
    if reference_origin.shape != (3,) or reference_vectors.shape != (3, 3):
        raise ValueError("AB Cube metadata is missing origin or voxel vectors")

    for name, metadata in (("AB", meta_ab), ("A", meta_a), ("B", meta_b)):
        field = metadata.get("field") if isinstance(metadata.get("field"), Mapping) else {}
        if (
            field.get("role") != "electron_density"
            or field.get("identity_basis") != "explicit_caller_metadata"
            or not str(field.get("name") or "").strip()
            or not str(field.get("unit") or "").strip()
            or _normalize_unit(str(field.get("unit"))) == "unknown"
        ):
            raise ValueError(
                f"{name} Cube field must be explicitly identified as electron_density with a declared unit; "
                "filenames and Cube comments are not sufficient"
            )
    if not np.isfinite(rho_ab).all() or not np.isfinite(rho_a).all() or not np.isfinite(rho_b).all():
        raise ValueError("one or more electron-density grids contain non-finite values")

    ab_real = {index for index, number in enumerate(meta_ab.get("atom_atomic_numbers", [])) if int(number) > 0}
    a_indices = _atom_subset_indices(meta_a, meta_ab, tolerance_angstrom=float(atom_tolerance_angstrom))
    b_indices = _atom_subset_indices(meta_b, meta_ab, tolerance_angstrom=float(atom_tolerance_angstrom))
    if a_indices.intersection(b_indices):
        raise ValueError("A and B fragment geometries overlap in the combined AB atom structure")
    if a_indices.union(b_indices) != ab_real:
        raise ValueError("A and B real atoms do not exactly partition the real atoms in AB")

    delta = np.asarray(rho_ab, dtype=np.float64) - np.asarray(rho_a, dtype=np.float64) - np.asarray(rho_b, dtype=np.float64)
    if not np.isfinite(delta).all():
        raise ValueError("computed charge-density difference contains non-finite values")
    voxel_volume_angstrom3 = abs(float(np.linalg.det(reference_vectors)))
    if not math.isfinite(voxel_volume_angstrom3) or voxel_volume_angstrom3 <= 0:
        raise ValueError("Cube voxel volume is invalid")

    declared_bohr_factors = [
        metadata.get("parser", {}).get("bohr_angstrom")
        for metadata in (meta_ab, meta_a, meta_b)
        if isinstance(metadata.get("parser"), Mapping)
        and metadata["parser"].get("bohr_angstrom") is not None
    ]
    if declared_bohr_factors:
        bohr_angstrom = float(declared_bohr_factors[0])
        if (
            not math.isfinite(bohr_angstrom)
            or bohr_angstrom <= 0
            or any(
                not math.isclose(float(value), bohr_angstrom, rel_tol=0.0, abs_tol=0.0)
                for value in declared_bohr_factors[1:]
            )
        ):
            raise ValueError("AB, A and B Cube metadata declare inconsistent ASE Bohr-to-Angstrom constants")
    else:
        try:
            from ase.units import Bohr
        except ImportError as exc:
            raise ValueError("ASE Bohr conversion constant is unavailable for electron-count integration") from exc
        bohr_angstrom = float(Bohr)

    integrated_electrons = None
    integrated_basis = None
    if reference_unit in {"e/bohr^3", "electron/bohr^3", "electrons/bohr^3"}:
        integrated_electrons = float(
            np.sum(delta, dtype=np.float64) * voxel_volume_angstrom3 / (bohr_angstrom ** 3)
        )
        integrated_basis = "voxel_volume_angstrom3_converted_to_bohr3_using_recorded_ase_constant"
    elif reference_unit in {"e/angstrom^3", "electron/angstrom^3", "electrons/angstrom^3"}:
        integrated_electrons = float(np.sum(delta, dtype=np.float64) * voxel_volume_angstrom3)
        integrated_basis = "voxel_volume_angstrom3"
    if integrated_electrons is not None and not math.isfinite(integrated_electrons):
        raise ValueError("integrated electron-count difference is non-finite")

    destination = _artifact_destination(root, output_dir, "cube_density_differences")
    fingerprint = hashlib.sha256(json.dumps({
        "operation_id": DIFFERENCE_OPERATION,
        "output_directory": destination.relative_to(root).as_posix(),
        "inputs": [
            [ab_volume_artifact_id, rec_ab["sha256"], ab_metadata_artifact_id, meta_rec_ab["sha256"]],
            [a_volume_artifact_id, rec_a["sha256"], a_metadata_artifact_id, meta_rec_a["sha256"]],
            [b_volume_artifact_id, rec_b["sha256"], b_metadata_artifact_id, meta_rec_b["sha256"]],
        ],
        "calculation_context": context,
    }, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")).hexdigest()
    stem = f"delta-rho-{fingerprint}"
    values_path = destination / f"{stem}.values.npy"
    cube_path = destination / f"{stem}.cube"
    metadata_path = destination / f"{stem}.metadata.json"
    output_ids = {
        "volume": f"ART-D3-{fingerprint}-VOLUME",
        "cube": f"ART-D3-{fingerprint}-CUBE",
        "metadata": f"ART-D3-{fingerprint}-METADATA",
    }

    try:
        from ase import Atoms
        from ase.io.cube import write_cube
    except ImportError:
        return {
            "status": "operation_unavailable",
            "operation_id": DIFFERENCE_OPERATION,
            "error": "ASE is required to export the derived Cube file",
            "missing_dependency": "ase",
        }

    atom_numbers = [int(value) for value in meta_ab.get("atom_atomic_numbers", [])]
    atom_positions = np.asarray(meta_ab.get("atom_positions_angstrom"), dtype=float)
    if atom_positions.shape != (len(atom_numbers), 3):
        raise ValueError("AB Cube metadata has incomplete atom positions for Cube export")
    output_cell = reference_vectors * np.asarray(reference_shape, dtype=float)[:, None]
    atoms = Atoms(
        numbers=atom_numbers,
        positions=atom_positions,
        cell=output_cell,
        pbc=True,
    )
    input_ids = requested
    input_sha = {
        ab_volume_artifact_id: rec_ab["sha256"],
        ab_metadata_artifact_id: meta_rec_ab["sha256"],
        a_volume_artifact_id: rec_a["sha256"],
        a_metadata_artifact_id: meta_rec_a["sha256"],
        b_volume_artifact_id: rec_b["sha256"],
        b_metadata_artifact_id: meta_rec_b["sha256"],
    }
    parent_ids = list(input_ids)
    field = {
        "role": "electron_density_difference",
        "name": "rho_AB - rho_A - rho_B",
        "unit": str((meta_ab.get("field") or {}).get("unit")),
        "identity_basis": "derived_from_explicit_density_metadata_and_caller_attestation",
    }

    def write_values(path: Path, _available: Mapping[str, Path]) -> None:
        with path.open("xb") as stream:
            np.save(stream, delta, allow_pickle=False)

    def write_cube_output(path: Path, _available: Mapping[str, Path]) -> None:
        with path.open("x", encoding="ascii", newline="\n") as stream:
            write_cube(
                stream,
                atoms,
                data=delta,
                origin=reference_origin,
                comment=(
                    "Electron density difference: rho_AB - rho_A - rho_B; "
                    f"field_unit={field['unit']}; metadata Artifact contains caller attestation and provenance"
                ),
            )

    def write_difference_metadata(path: Path, available: Mapping[str, Path]) -> None:
        volume_stage = available["volume"]
        cube_stage = available["cube"]
        volume_sha = _sha256(volume_stage)
        cube_sha = _sha256(cube_stage)
        output_metadata = {
            "schema_version": "1.0.0",
            "dataset_type": "volumetric_electron_density_difference",
            "operation_id": DIFFERENCE_OPERATION,
            "operation_version": OPERATION_VERSION,
            "formula": "delta_rho = rho_AB - rho_A - rho_B",
            "sign_convention": {
                "positive": "electron accumulation relative to isolated fragments",
                "negative": "electron depletion relative to isolated fragments",
            },
            "field": field,
            "shape": list(reference_shape),
            "dtype": str(delta.dtype),
            "voxel_count": int(delta.size),
            "finite_value_count": int(np.isfinite(delta).sum()),
            "origin_angstrom": reference_origin.tolist(),
            "voxel_vectors_angstrom": reference_vectors.tolist(),
            "data_axis_order": list(reference_axes),
            "voxel_volume_angstrom3": voxel_volume_angstrom3,
            "bohr_angstrom": bohr_angstrom,
            "value_statistics": {
                "minimum": float(np.min(delta)),
                "maximum": float(np.max(delta)),
                "mean": float(np.mean(delta)),
                "absolute_maximum": float(np.max(np.abs(delta))),
            },
            "integrated_electron_count_difference": integrated_electrons,
            "integrated_electron_count_basis": integrated_basis,
            "calculation_context": context,
            "input_artifacts": [
                {"artifact_id": artifact_id, "sha256": input_sha[artifact_id]}
                for artifact_id in input_ids
            ],
            "fragment_geometry": {
                "atom_tolerance_angstrom": float(atom_tolerance_angstrom),
                "A_matched_AB_indices": sorted(a_indices),
                "B_matched_AB_indices": sorted(b_indices),
                "AB_real_atom_indices": sorted(ab_real),
                "matching_status": "exact_partition_within_tolerance",
            },
            "volume_artifact_id": output_ids["volume"],
            "volume_artifact_sha256": volume_sha,
            "storage": {
                "format": "NumPy NPY",
                "path": values_path.relative_to(root).as_posix(),
                "sha256": volume_sha,
                "size_bytes": volume_stage.stat().st_size,
                "dtype": str(delta.dtype),
                "shape": list(reference_shape),
                "memory_mappable": True,
                "cube_path": cube_path.relative_to(root).as_posix(),
                "cube_sha256": cube_sha,
                "cube_size_bytes": cube_stage.stat().st_size,
                "cube_artifact_id": output_ids["cube"],
                "cube_artifact_sha256": cube_sha,
            },
            "scientific_qc_status": "not_assessed",
            "warnings": [
                "The calculation context and density-generation equivalence are caller-attested; they are not verified from Cube files.",
                "No interpolation, regridding, geometry relaxation or unit conversion of the source densities was performed.",
                "The integrated electron-count difference is omitted when the explicitly declared density unit is not recognized.",
            ],
            "limitations": [
                "A successful subtraction is not proof that the three CP2K calculations used identical basis, functional, pseudopotential, charge, spin and density settings.",
                "The result is a difference of the supplied electron-density fields; it is not a Bader charge transfer or atomic charge population.",
            ],
        }
        _write_json_new(path, output_metadata)

    staged = _stage_and_publish_outputs(
        destination,
        operation_id=DIFFERENCE_OPERATION,
        fingerprint=fingerprint,
        stem=stem,
        output_specs={
            "volume": {"filename": values_path.name, "artifact_id": output_ids["volume"]},
            "cube": {"filename": cube_path.name, "artifact_id": output_ids["cube"]},
            "metadata": {"filename": metadata_path.name, "artifact_id": output_ids["metadata"]},
        },
        writers={
            "volume": write_values,
            "cube": write_cube_output,
            "metadata": write_difference_metadata,
        },
    )
    values_path = staged["paths"]["volume"]
    cube_path = staged["paths"]["cube"]
    metadata_path = staged["paths"]["metadata"]
    output_metadata = json.loads(metadata_path.read_text(encoding="utf-8"))

    values_artifact = _register_recovery_artifact(
        root,
        values_path,
        output_ids["volume"],
        source_artifact_ids=parent_ids,
        format_id="dft_cube_volume_npy",
        parser_id=DIFFERENCE_OPERATION,
        provenance={
            "operation_id": DIFFERENCE_OPERATION,
            "request_fingerprint": fingerprint,
            "output_role": "volume",
            "input_artifact_hashes": input_sha,
        },
        warnings=["Calculation settings and frozen-fragment equivalence are caller-attested, not independently verified."],
        limitations=["The result is only valid when the three input densities were generated with compatible electronic-structure settings."],
    )
    _record_recovery_progress(staged["recovery_path"], role="volume", artifact_id=values_artifact["artifact_id"])
    cube_artifact = _register_recovery_artifact(
        root,
        cube_path,
        output_ids["cube"],
        source_artifact_ids=[*parent_ids, values_artifact["artifact_id"]],
        format_id="gaussian_cube",
        parser_id=DIFFERENCE_OPERATION,
        provenance={
            "operation_id": DIFFERENCE_OPERATION,
            "request_fingerprint": fingerprint,
            "output_role": "cube",
            "difference_values_artifact_id": values_artifact["artifact_id"],
        },
        warnings=["The Cube comment contains a unit hint; use the metadata Artifact for authoritative field identity and units."],
        limitations=["Cube format does not encode the full calculation-context attestation or Artifact lineage."],
    )
    _record_recovery_progress(staged["recovery_path"], role="cube", artifact_id=cube_artifact["artifact_id"])
    metadata_artifact = _register_recovery_artifact(
        root,
        metadata_path,
        output_ids["metadata"],
        source_artifact_ids=[*parent_ids, values_artifact["artifact_id"], cube_artifact["artifact_id"]],
        format_id="dft_cube_volume_metadata",
        parser_id=DIFFERENCE_OPERATION,
        provenance={
            "operation_id": DIFFERENCE_OPERATION,
            "request_fingerprint": fingerprint,
            "output_role": "metadata",
            "volume_artifact_id": values_artifact["artifact_id"],
            "cube_artifact_id": cube_artifact["artifact_id"],
        },
        warnings=output_metadata["warnings"],
        limitations=output_metadata["limitations"],
    )
    _record_recovery_progress(staged["recovery_path"], role="metadata", artifact_id=metadata_artifact["artifact_id"])

    inputs = [_artifact_descriptor(root, artifact_id) for artifact_id in input_ids]
    outputs = [values_artifact, cube_artifact, metadata_artifact]
    analysis_run = create_dft_analysis_run(
        operation_id=DIFFERENCE_OPERATION,
        operation_version=OPERATION_VERSION,
        input_artifacts=inputs,
        output_artifacts=outputs,
        parameters={
            "formula": output_metadata["formula"],
            "calculation_context": context,
            "atom_tolerance_angstrom": float(atom_tolerance_angstrom),
            "automatic_resampling": False,
        },
        software={"ase": __import__("ase").__version__, "numpy": str(np.__version__)},
        units={"coordinates": "angstrom", "density": field["unit"]},
        warnings=output_metadata["warnings"],
        assumptions=["Grid equality and caller-supplied calculation-context attestations are required before subtraction."],
        source_locators=[item["source_locator"] for item in inputs],
        qc_status="not_assessed",
    )
    run_path = _persist_recovery_analysis_run(root, analysis_run)
    _record_recovery_progress(
        staged["recovery_path"], analysis_run_id=json.loads(Path(run_path).read_text(encoding="utf-8"))["analysis_run_id"],
    )
    return {
        "status": "completed",
        "operation_id": DIFFERENCE_OPERATION,
        "operation_version": OPERATION_VERSION,
        "formula": output_metadata["formula"],
        "integrated_electron_count_difference": integrated_electrons,
        "output_artifacts": {
            "volume": values_artifact,
            "cube": cube_artifact,
            "metadata": metadata_artifact,
        },
        "analysis_run_path": run_path,
        "scientific_qc_status": "not_assessed",
    }
