"""Cube slice extraction and Figure Engine output.

The operation core is intentionally independent of the shared DFT registry.
The integration owner can register OPERATION_ID in operations.json and dispatch
this module from dft_operations.py without changing the volumetric data model.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
from pathlib import Path
from typing import Any, Mapping

from .artifact_store import (
    load_artifact_record,
    register_derived_artifact,
    resolve_artifact_path,
)
from .dft_provenance import create_dft_analysis_run, persist_dft_analysis_run

OPERATION_ID = "dft.cube.slice.plot"
OPERATION_VERSION = "1.0.0"
_AXIS = {"x": 0, "y": 1, "z": 2}


def _axis_index(axis: str | int) -> int:
    if isinstance(axis, bool):
        raise ValueError("axis must be X, Y, Z or integer 0, 1, 2")
    if isinstance(axis, int):
        if axis in {0, 1, 2}:
            return axis
        raise ValueError("axis integer must be 0, 1 or 2")
    if isinstance(axis, str) and axis.strip().lower() in _AXIS:
        return _AXIS[axis.strip().lower()]
    raise ValueError("axis must be X, Y or Z")


def extract_cube_slice(
    values: Any,
    metadata: Mapping[str, Any],
    *,
    axis: str | int,
    index: int | None = None,
    coordinate_angstrom: float | None = None,
) -> dict[str, Any]:
    """Extract one plane and calculate its true in-plane Cartesian coordinates.

    A physical coordinate is the signed projection r·n (Angstrom) onto the
    selected slice-plane normal. This definition remains meaningful for skewed
    voxel bases, unlike selecting a Cartesian component of an oblique grid.
    """
    import numpy as np

    axis_number = _axis_index(axis)
    if (index is None) == (coordinate_angstrom is None):
        raise ValueError("provide exactly one of index or coordinate_angstrom")
    shape = tuple(int(value) for value in getattr(values, "shape", ()))
    if len(shape) != 3 or any(length < 1 for length in shape):
        raise ValueError("volumetric values must be a non-empty three-dimensional array")
    expected_shape = tuple(int(value) for value in metadata.get("shape", ()))
    if shape != expected_shape:
        raise ValueError(f"array shape {shape} does not match metadata shape {expected_shape}")
    origin = np.asarray(metadata.get("origin_angstrom"), dtype=float)
    vectors = np.asarray(metadata.get("voxel_vectors_angstrom"), dtype=float)
    if origin.shape != (3,) or vectors.shape != (3, 3):
        raise ValueError("metadata must contain a 3-vector origin and a 3x3 voxel-vector matrix")
    if not np.isfinite(origin).all() or not np.isfinite(vectors).all():
        raise ValueError("origin and voxel vectors must contain finite coordinates")
    if any(np.linalg.norm(vector) <= 1e-14 for vector in vectors):
        raise ValueError("voxel vectors must be non-zero")

    in_plane_axes = [axis for axis in range(3) if axis != axis_number]
    u_axis, v_axis = in_plane_axes
    vector_axis = vectors[axis_number]
    vector_u = vectors[u_axis]
    vector_v = vectors[v_axis]
    normal = np.cross(vector_u, vector_v)
    normal_length = float(np.linalg.norm(normal))
    if normal_length <= 1e-14:
        raise ValueError("selected slice plane has linearly dependent in-plane voxel vectors")
    normal = normal / normal_length
    plane_step = float(np.dot(vector_axis, normal))
    if abs(plane_step) <= 1e-14:
        raise ValueError("selected voxel axis does not advance between distinct physical slice planes")

    plane_positions = np.asarray(
        [float(np.dot(origin + offset * vector_axis, normal)) for offset in range(shape[axis_number])],
        dtype=float,
    )
    if index is not None:
        if isinstance(index, bool) or not isinstance(index, int):
            raise ValueError("index must be an integer")
        if index < 0 or index >= shape[axis_number]:
            raise IndexError(f"slice index {index} is outside axis length {shape[axis_number]}")
        selected_index = index
        requested_coordinate = None
    else:
        requested_coordinate = float(coordinate_angstrom)
        if not math.isfinite(requested_coordinate):
            raise ValueError("coordinate_angstrom must be finite")
        low = float(plane_positions.min())
        high = float(plane_positions.max())
        tolerance = max(1e-9, abs(plane_step) * 1e-8)
        if requested_coordinate < low - tolerance or requested_coordinate > high + tolerance:
            raise ValueError(
                f"requested plane coordinate {requested_coordinate:g} Å is outside "
                f"the available range [{low:g}, {high:g}] Å"
            )
        selected_index = int(np.argmin(np.abs(plane_positions - requested_coordinate)))

    selected_coordinate = float(plane_positions[selected_index])
    plane_origin = origin + selected_index * vector_axis
    u_length = float(np.linalg.norm(vector_u))
    u_hat = vector_u / u_length
    v_projection = vector_v - float(np.dot(vector_v, u_hat)) * u_hat
    v_projected_length = float(np.linalg.norm(v_projection))
    if v_projected_length <= 1e-14:
        raise ValueError("in-plane voxel vectors do not span a two-dimensional slice")
    iu, iv = np.meshgrid(
        np.arange(shape[u_axis], dtype=float),
        np.arange(shape[v_axis], dtype=float),
        indexing="xy",
    )
    x_coordinates = iu * u_length + iv * float(np.dot(vector_v, u_hat))
    y_coordinates = iv * v_projected_length
    raw_slice = np.take(values, selected_index, axis=axis_number)
    display_values = np.asarray(raw_slice).T
    if display_values.shape != x_coordinates.shape:
        raise ValueError("slice data and projected coordinate grid have inconsistent shapes")
    if not np.isfinite(display_values).all():
        raise ValueError("selected slice contains non-finite field values")

    return {
        "axis": "XYZ"[axis_number],
        "axis_index": axis_number,
        "index": selected_index,
        "requested_coordinate_angstrom": requested_coordinate,
        "selected_coordinate_angstrom": selected_coordinate,
        "plane_normal": [float(value) for value in normal],
        "plane_origin_angstrom": [float(value) for value in plane_origin],
        "in_plane_axes": ["XYZ"[u_axis], "XYZ"[v_axis]],
        "in_plane_basis_angstrom": [
            [float(value) for value in u_hat],
            [float(value) for value in (v_projection / v_projected_length)],
        ],
        "x_label": f"Projection along voxel axis {'XYZ'[u_axis]} from slice origin (Å)",
        "y_label": f"Perpendicular in-plane projection toward voxel axis {'XYZ'[v_axis]} (Å)",
        "x_coordinates_angstrom": x_coordinates,
        "y_coordinates_angstrom": y_coordinates,
        "values": display_values,
        "shape": list(display_values.shape),
    }


def _write_json_new(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp-" + os.urandom(4).hex())
    try:
        with temporary.open("x", encoding="utf-8", newline="\n") as stream:
            json.dump(payload, stream, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False)
            stream.write("\n")
        if path.exists():
            raise FileExistsError(f"refusing to overwrite Cube slice output: {path}")
        temporary.replace(path)
    except Exception:
        temporary.unlink(missing_ok=True)
        raise


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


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


def plot_cube_slice(
    project_root: str | Path,
    volume_artifact_id: str,
    metadata_artifact_id: str,
    *,
    axis: str | int,
    index: int | None = None,
    coordinate_angstrom: float | None = None,
    output_dir: str | Path | None = None,
    export_mode: str = "draft",
    colormap: str = "viridis",
) -> dict[str, Any]:
    """Artifact-ID operation: load a volume, plot one physical slice and register outputs.

    PNG and editable SVG are delivered alongside the TIFF/SVG pair emitted by
    the repository Figure Engine. All plot outputs remain derived Artifacts.
    """
    import numpy as np

    root = Path(project_root).expanduser().resolve()
    values_path = resolve_artifact_path(root, volume_artifact_id)
    metadata_path = resolve_artifact_path(root, metadata_artifact_id)
    volume_record = load_artifact_record(root, volume_artifact_id)
    metadata_record = load_artifact_record(root, metadata_artifact_id)
    if metadata_record.get("size_bytes") != metadata_path.stat().st_size:
        raise ValueError("metadata JSON size does not match its Artifact record")
    if metadata_record.get("sha256") != _sha256(metadata_path):
        raise ValueError("metadata Artifact SHA-256 verification failed")
    metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    if metadata.get("volume_artifact_id") != volume_artifact_id:
        raise ValueError("metadata Artifact does not identify the requested volume Artifact")
    if metadata.get("volume_artifact_sha256") != volume_record.get("sha256"):
        raise ValueError("volume Artifact SHA-256 does not match its metadata record")
    storage = metadata.get("storage")
    if not isinstance(storage, Mapping):
        raise ValueError("volume metadata is missing its file-backed storage record")
    actual_volume_size = values_path.stat().st_size
    if storage.get("size_bytes") != actual_volume_size or volume_record.get("size_bytes") != actual_volume_size:
        raise ValueError("volume NPY size does not match its metadata and Artifact records")
    actual_volume_sha = _sha256(values_path)
    if storage.get("sha256") != actual_volume_sha or volume_record.get("sha256") != actual_volume_sha:
        raise ValueError("volume NPY SHA-256 does not match its metadata and Artifact records")
    volume_values = np.load(values_path, mmap_mode="r", allow_pickle=False)
    if list(volume_values.shape) != metadata.get("shape") or list(volume_values.shape) != storage.get("shape"):
        raise ValueError("stored NPY shape does not match the volume metadata")
    extracted = extract_cube_slice(
        volume_values, metadata, axis=axis, index=index,
        coordinate_angstrom=coordinate_angstrom,
    )

    derived_root = (root / "data" / "derived").resolve()
    destination = Path(output_dir).expanduser().resolve() if output_dir is not None else derived_root / "cube_slices"
    try:
        destination.relative_to(derived_root)
    except ValueError as exc:
        raise ValueError("Cube slice outputs must be stored beneath project data/derived") from exc
    destination.mkdir(parents=True, exist_ok=True)
    field = metadata.get("field", {})
    field_name = str(field.get("name") or "unknown")
    field_role = str(field.get("role") or "unknown")
    unit = str(field.get("unit") or "unknown")
    coord_label = f"{extracted['selected_coordinate_angstrom']:.6f}".replace("-", "m").replace(".", "p")
    stem = f"cube-slice-{volume_artifact_id}-{extracted['axis'].lower()}-{extracted['index']}-{coord_label}"
    paths = {
        "png": destination / f"{stem}.png",
        "tiff": destination / f"{stem}.tiff",
        "svg": destination / f"{stem}.svg",
        "slice_metadata": destination / f"{stem}.metadata.json",
        "preflight": destination / f"{stem}.preflight.json",
    }
    collisions = [str(path) for path in paths.values() if path.exists()]
    if collisions:
        raise FileExistsError(f"refusing to overwrite Cube slice outputs: {collisions}")

    from .figure_preflight import preflight_figure
    from .figure_plotting import create_fixed_figure, export_figure, resolve_figure_width, style_axes
    from .figure_style import default_style_path, load_style_profile, publication_style

    profile = load_style_profile()
    width_decision = resolve_figure_width(
        profile,
        width_class="auto",
        series_count=1,
        panel_count=1,
        legend_mode="none",
        axis_labels=[extracted["x_label"], extracted["y_label"]],
    )
    figure_size = (
        float(width_decision["width_cm"]),
        float(profile["canvas"]["default_heights_cm"]["single_panel"]),
    )
    with publication_style(profile) as font_info:
        fig, ax = create_fixed_figure(
            figure_size[0], figure_size[1], profile,
            width_decision=width_decision if width_decision["width_class"] == "full" else None,
        )
        try:
            mesh = ax.pcolormesh(
                extracted["x_coordinates_angstrom"],
                extracted["y_coordinates_angstrom"],
                extracted["values"],
                shading="nearest",
                cmap=colormap,
                rasterized=True,
            )
            ax.set_xlabel(extracted["x_label"])
            ax.set_ylabel(extracted["y_label"])
            ax.set_aspect("equal", adjustable="box")
            colorbar = fig.colorbar(mesh, ax=ax)
            colorbar.set_label(
                "Unknown field value" if unit == "unknown"
                else (f"{field_name} ({unit})" if field_name != "unknown" else f"Field value ({unit})")
            )
            ax.set_title(
                f"Cube slice — {extracted['axis']} = {extracted['selected_coordinate_angstrom']:.5g} Å\n"
                f"Field role: {field_role}"
            )
            style_axes([ax], profile)
            engine_outputs = export_figure(
                fig, destination / stem, profile, mode=export_mode,
            )
            dpi = int(profile["export"][export_mode]["dpi"])
            fig.savefig(
                paths["png"], format="png", dpi=dpi, bbox_inches=None, pad_inches=0.0,
                facecolor=profile["rendering"]["background"],
            )
            axis_metadata = [{
                "x": {"label": extracted["x_label"], "unit": "angstrom"},
                "y": {"label": extracted["y_label"], "unit": "angstrom"},
            }]
            preflight = preflight_figure(
                fig, [ax], engine_outputs, profile,
                axis_metadata=axis_metadata,
                font_info=font_info,
                export_mode=export_mode,
            )
        finally:
            import matplotlib.pyplot as plt
            plt.close(fig)

    slice_metadata = {
        "schema_version": "1.0.0",
        "operation_id": OPERATION_ID,
        "operation_version": OPERATION_VERSION,
        "volume_artifact_id": volume_artifact_id,
        "volume_sha256": volume_record["sha256"],
        "metadata_artifact_id": metadata_artifact_id,
        "metadata_sha256": metadata_record["sha256"],
        "source_artifact_ids": list(volume_record.get("parent_artifact_ids", [])),
        "field": field,
        "slice": {
            "axis": extracted["axis"],
            "index": extracted["index"],
            "requested_coordinate_angstrom": extracted["requested_coordinate_angstrom"],
            "selected_coordinate_angstrom": extracted["selected_coordinate_angstrom"],
            "plane_normal": extracted["plane_normal"],
            "plane_origin_angstrom": extracted["plane_origin_angstrom"],
            "in_plane_axes": extracted["in_plane_axes"],
            "shape": extracted["shape"],
        },
        "figure": {
            "style_profile_id": profile["profile_id"],
            "style_profile_version": profile["profile_version"],
            "export_mode": export_mode,
            "physical_size_cm": list(figure_size),
            "preflight_status": preflight["status"],
            "preflight_summary": preflight["summary"],
            "files": {key: str(path.relative_to(root).as_posix()) for key, path in paths.items()},
        },
        "scientific_qc_status": "not_assessed",
        "warnings": [
            "The scalar field role and unit are shown as unknown unless explicitly supplied in source metadata.",
            "A Figure Engine preflight is not scientific QC or validation of the underlying calculation.",
        ],
        "limitations": list(metadata.get("limitations", [])),
    }
    _write_json_new(paths["slice_metadata"], slice_metadata)
    _write_json_new(paths["preflight"], preflight)

    source_parents = list(volume_record.get("parent_artifact_ids", []))
    if not source_parents:
        source_parents = list(metadata_record.get("parent_artifact_ids", []))
    parent_ids = []
    for artifact_id in [*source_parents, volume_artifact_id, metadata_artifact_id]:
        if artifact_id not in parent_ids:
            parent_ids.append(artifact_id)

    generated: dict[str, Any] = {}
    for output_key in ("png", "tiff", "svg", "slice_metadata", "preflight"):
        path = paths[output_key]
        format_id = {
            "png": "png_image",
            "tiff": "tiff_image",
            "svg": "svg_document",
            "slice_metadata": "dft_cube_slice_metadata",
            "preflight": "figure_preflight_report",
        }[output_key]
        generated[output_key] = register_derived_artifact(
            root,
            path,
            source_artifact_ids=parent_ids,
            format_id=format_id,
            parser_id=OPERATION_ID,
            parser_version=OPERATION_VERSION,
            provenance={
                "operation_id": OPERATION_ID,
                "volume_artifact_id": volume_artifact_id,
                "metadata_artifact_id": metadata_artifact_id,
                "slice": slice_metadata["slice"],
            },
            parse_status="parsed",
            parse_assurance="structurally_validated",
            quality_status="not_assessed",
            warnings=slice_metadata["warnings"],
            limitations=slice_metadata["limitations"],
        )

    input_artifacts = [
        _artifact_descriptor(root, volume_artifact_id),
        _artifact_descriptor(root, metadata_artifact_id),
    ]
    outputs = list(generated.values())
    import matplotlib
    analysis_run = create_dft_analysis_run(
        operation_id=OPERATION_ID,
        operation_version=OPERATION_VERSION,
        input_artifacts=input_artifacts,
        output_artifacts=outputs,
        parameters={
            "axis": extracted["axis"],
            "index": extracted["index"],
            "requested_coordinate_angstrom": extracted["requested_coordinate_angstrom"],
            "selected_coordinate_angstrom": extracted["selected_coordinate_angstrom"],
            "export_mode": export_mode,
            "colormap": colormap,
        },
        software={"matplotlib": str(matplotlib.__version__), "numpy": str(np.__version__)},
        units={"coordinates": "angstrom", **({"field": unit} if unit != "unknown" else {})},
        warnings=slice_metadata["warnings"],
        assumptions=["Slice plane selection is defined by the normal of the other two voxel vectors."],
        source_locators=[
            input_artifacts[0]["source_locator"],
            input_artifacts[1]["source_locator"],
        ],
        qc_status="not_assessed",
    )
    analysis_run_path = persist_dft_analysis_run(str(root), analysis_run)

    return {
        "status": "completed" if preflight["status"] == "PASS" else "completed_with_warnings",
        "operation_id": OPERATION_ID,
        "operation_version": OPERATION_VERSION,
        "volume_artifact_id": volume_artifact_id,
        "slice": slice_metadata["slice"],
        "preflight": preflight,
        "output_artifacts": generated,
        "analysis_run_path": analysis_run_path,
        "scientific_qc_status": "not_assessed",
    }
