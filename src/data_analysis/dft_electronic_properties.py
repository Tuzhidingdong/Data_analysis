"""Artifact-backed electronic-property operators with strict scientific input gates.

This module deliberately reuses the existing ASE Cube reader, native CP2K PDOS
parser, Artifact Store and Analysis Run provenance implementation. It does not
infer field quantities, units, spin channels, energy zeros or grid compatibility.
"""
from __future__ import annotations

import csv
import hashlib
import json
import math
import re
import uuid
from pathlib import Path
from typing import Any, Mapping, Sequence

from .artifact_store import (
    load_artifact_record,
    register_derived_artifact,
    resolve_artifact_path,
)
from .cp2k_cube import _read_header, parse_cube_file
from .dft_provenance import create_dft_analysis_run_from_project

OPERATION_VERSION = "1.0.0"
BOHR_TO_ANGSTROM = 0.529177210903


def _trapezoid(y: Any, x: Any) -> Any:
    """NumPy 2 renamed ``trapz`` to ``trapezoid``; support both."""
    import numpy as np

    if hasattr(np, "trapezoid"):
        return np.trapezoid(y, x)
    return getattr(np, "trapz")(y, x)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _safe_json(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, bool)):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("non-finite values cannot be written to deterministic JSON")
        return value
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, Mapping):
        return {str(key): _safe_json(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_safe_json(item) for item in value]
    if hasattr(value, "item") and callable(value.item):
        return _safe_json(value.item())
    raise TypeError(f"value of type {type(value).__name__} is not JSON serializable")


def _write_json(path: Path, payload: Mapping[str, Any]) -> None:
    path.write_text(
        json.dumps(
            _safe_json(payload),
            ensure_ascii=False,
            sort_keys=True,
            indent=2,
            allow_nan=False,
        ) + "\n",
        encoding="utf-8",
        newline="\n",
    )


def _write_csv(path: Path, header: Sequence[str], rows: Sequence[Sequence[Any]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(header)
        for row in rows:
            writer.writerow([
                "" if value is None else (
                    format(float(value), ".16g")
                    if isinstance(value, (float, int)) and not isinstance(value, bool)
                    else value
                )
                for value in row
            ])


def _metadata_sources(record: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    sources: list[Mapping[str, Any]] = [record]
    for key in ("metadata", "provenance", "format"):
        value = record.get(key)
        if isinstance(value, Mapping):
            sources.append(value)
            nested = value.get("field")
            if isinstance(nested, Mapping):
                sources.append(nested)
    nested = record.get("field")
    if isinstance(nested, Mapping):
        sources.append(nested)
    return sources


def _metadata_value(record: Mapping[str, Any], keys: Sequence[str]) -> Any:
    for source in _metadata_sources(record):
        for key in keys:
            value = source.get(key)
            if value is not None and value != "":
                return value
    return None


def _field_quantity(record: Mapping[str, Any]) -> str:
    raw = _metadata_value(record, ("field_quantity", "quantity", "field_role"))
    if raw is None:
        return ""
    return re.sub(r"[^a-z0-9]+", "_", str(raw).strip().casefold()).strip("_")


def _density_unit_scale_to_e_per_angstrom3(record: Mapping[str, Any]) -> float:
    raw = _metadata_value(
        record,
        ("field_unit", "density_unit", "unit", "units"),
    )
    if raw is None:
        raise ValueError(
            "electron-density Artifact must declare field_unit explicitly "
            "(accepted units: e/angstrom^3 or e/bohr^3)"
        )
    unit = str(raw).casefold().replace("å", "angstrom").replace("³", "^3")
    unit = re.sub(r"\s+", "", unit)
    aliases_angstrom = {
        "e/angstrom^3", "electron/angstrom^3", "electrons/angstrom^3",
        "e/angstrom**3", "electron/angstrom**3", "electrons/angstrom**3",
        "e*angstrom^-3", "electron*angstrom^-3", "electrons*angstrom^-3",
        "eangstrom^-3", "electronangstrom^-3",
    }
    aliases_bohr = {
        "e/bohr^3", "electron/bohr^3", "electrons/bohr^3",
        "e/bohr**3", "electron/bohr**3", "electrons/bohr**3",
        "e*bohr^-3", "electron*bohr^-3", "electrons*bohr^-3",
        "ebohr^-3", "electronbohr^-3",
    }
    if unit in aliases_angstrom:
        return 1.0
    if unit in aliases_bohr:
        return 1.0 / (BOHR_TO_ANGSTROM ** 3)
    raise ValueError(
        f"unsupported or ambiguous electron-density unit {raw!r}; "
        "no unit conversion will be guessed"
    )


def _assert_electron_density(record: Mapping[str, Any], *, require_bader: bool) -> float:
    quantity = _field_quantity(record)
    name = str(record.get("original_name") or "")
    marker = str(_metadata_value(record, ("cube_type", "density_kind", "field_name")) or "")
    combined = f"{quantity} {name} {marker}".casefold()
    normalized_markers = re.sub(r"[^a-z0-9]+", "_", combined).strip("_")
    if quantity == "total_charge_density" or "tot_density" in normalized_markers:
        raise ValueError(
            "TOT_DENSITY_CUBE/total_charge_density is forbidden: it is a net charge "
            "field, not the electron density required by this operation"
        )
    if quantity != "electron_density":
        raise ValueError(
            "Cube Artifact field_quantity must be explicitly 'electron_density'; "
            f"observed {quantity or 'missing'}"
        )
    if require_bader and _metadata_value(record, ("bader_eligible",)) is not True:
        raise ValueError("Bader input must explicitly declare bader_eligible=true")
    return _density_unit_scale_to_e_per_angstrom3(record)


def _resolve_inputs(
    project_root: Path,
    artifact_ids: Sequence[str],
) -> tuple[list[str], list[dict[str, Any]], list[Path]]:
    if not artifact_ids:
        raise ValueError("one or more registered Artifact IDs are required")
    ids = list(dict.fromkeys(str(value) for value in artifact_ids))
    if any(not value.strip() for value in ids):
        raise ValueError("Artifact IDs must be non-empty strings")
    records: list[dict[str, Any]] = []
    paths: list[Path] = []
    for artifact_id in ids:
        record = load_artifact_record(project_root, artifact_id)
        path = resolve_artifact_path(project_root, artifact_id)
        if not path.is_file() or path.is_symlink():
            raise ValueError(f"input Artifact is not a regular verified file: {artifact_id}")
        records.append(record)
        paths.append(path)
    return ids, records, paths


def _cube_ids(parameters: Mapping[str, Any]) -> list[str]:
    explicit = [
        parameters.get("complex_ab_artifact_id"),
        parameters.get("fragment_a_artifact_id"),
        parameters.get("fragment_b_artifact_id"),
    ]
    if all(item is not None for item in explicit):
        return [str(item) for item in explicit]
    raw = parameters.get("artifact_ids") or parameters.get("input_artifact_ids")
    if isinstance(raw, str):
        raw = [raw]
    if isinstance(raw, Sequence) and not isinstance(raw, (str, bytes)) and len(raw) == 3:
        return [str(item) for item in raw]
    raise ValueError(
        "dft.cube.cdd requires complex_ab_artifact_id, fragment_a_artifact_id, "
        "fragment_b_artifact_id or exactly three artifact_ids in that order"
    )


def _coordinate_override(parameters: Mapping[str, Any], artifact_id: str) -> str | None:
    overrides = parameters.get("coordinate_unit_overrides")
    if isinstance(overrides, Mapping) and artifact_id in overrides:
        value = str(overrides[artifact_id]).strip().casefold()
        if value not in {"bohr", "angstrom"}:
            raise ValueError("coordinate_unit_overrides values must be 'bohr' or 'angstrom'")
        return value
    value = parameters.get("coordinate_unit_override")
    if value is None:
        return None
    normalized = str(value).strip().casefold()
    if normalized not in {"bohr", "angstrom"}:
        raise ValueError("coordinate_unit_override must be 'bohr' or 'angstrom'")
    return normalized


def _parse_density(
    artifact_id: str,
    record: Mapping[str, Any],
    path: Path,
    parameters: Mapping[str, Any],
    *,
    require_bader: bool = False,
) -> tuple[Any, dict[str, Any], float]:
    if record.get("format_id") != "gaussian_cube":
        raise ValueError(f"Artifact {artifact_id} is not registered as gaussian_cube")
    scale = _assert_electron_density(record, require_bader=require_bader)
    parsed = parse_cube_file(
        path,
        coordinate_unit_override=_coordinate_override(parameters, artifact_id),
        field_role="electron_density",
        field_name=str(_metadata_value(record, ("field_name", "cube_type")) or "electron_density"),
        field_unit=str(_metadata_value(record, ("field_unit", "density_unit", "unit")) or ""),
    )
    if parsed.metadata.get("source_sha256", "").lower() != str(record.get("sha256", "")).lower():
        raise ValueError(f"Cube Artifact SHA-256 changed while parsing: {artifact_id}")
    return parsed.values, parsed.metadata, scale


def _grid_geometry(metadata: Mapping[str, Any]) -> dict[str, Any]:
    import numpy as np

    shape = tuple(int(value) for value in metadata["shape"])
    origin = np.asarray(metadata["origin_angstrom"], dtype=float)
    vectors = np.asarray(metadata["voxel_vectors_angstrom"], dtype=float)
    if len(shape) != 3 or min(shape) < 1 or origin.shape != (3,) or vectors.shape != (3, 3):
        raise ValueError("Cube grid geometry is incomplete or dimensionally inconsistent")
    cell = vectors * np.asarray(shape, dtype=float)[:, None]
    return {
        "shape": shape,
        "origin": origin,
        "vectors": vectors,
        "cell": cell,
    }


def _validate_identical_grids(
    metadata_items: Sequence[Mapping[str, Any]],
    *,
    tolerance: float,
) -> dict[str, Any]:
    import numpy as np

    if not math.isfinite(tolerance) or tolerance < 0:
        raise ValueError("tolerance must be finite and non-negative")
    geometries = [_grid_geometry(item) for item in metadata_items]
    reference = geometries[0]
    reasons: list[str] = []
    for label, geometry in zip(("fragment_a", "fragment_b"), geometries[1:]):
        if geometry["shape"] != reference["shape"]:
            reasons.append(f"{label}:voxel_dimensions")
        if not np.allclose(geometry["origin"], reference["origin"], rtol=0.0, atol=tolerance):
            reasons.append(f"{label}:grid_origin")
        if not np.allclose(geometry["vectors"], reference["vectors"], rtol=0.0, atol=tolerance):
            reasons.append(f"{label}:voxel_step_vectors")
        if not np.allclose(geometry["cell"], reference["cell"], rtol=0.0, atol=tolerance):
            reasons.append(f"{label}:cell_vectors")
    if reasons:
        raise ValueError(
            "Cube grids are not exactly compatible within the declared absolute "
            f"tolerance {tolerance:g}: {', '.join(reasons)}"
        )
    return {
        "compatible": True,
        "tolerance_angstrom": float(tolerance),
        "shape": list(reference["shape"]),
        "origin_angstrom": reference["origin"].tolist(),
        "voxel_vectors_angstrom": reference["vectors"].tolist(),
        "cell_vectors_angstrom": reference["cell"].tolist(),
        "validated_fields": [
            "origin_angstrom", "voxel_dimensions", "voxel_step_vectors_angstrom",
            "cell_vectors_angstrom",
        ],
        "interpolation": "none; direct voxel-wise arithmetic only",
    }


def _write_gaussian_cube(
    source_path: Path,
    output_path: Path,
    values: Any,
    *,
    max_voxels: int = 5_000_000,
) -> None:
    import numpy as np

    header = _read_header(source_path, max_voxels=max_voxels)
    axis_order = list(header["axis_order"])
    inverse_order = list(np.argsort(axis_order))
    raw_order_values = np.transpose(np.asarray(values, dtype=float), axes=inverse_order)
    if tuple(raw_order_values.shape) != tuple(header["grid_counts"]):
        raise ValueError(
            "difference field shape does not match the AB Cube's original header ordering"
        )
    with output_path.open("w", encoding="utf-8", newline="") as stream:
        stream.writelines(header["header_lines"])
        flat = raw_order_values.ravel(order="C")
        for start in range(0, flat.size, 6):
            stream.write(" ".join(format(float(item), ".16e") for item in flat[start:start + 6]))
            stream.write("\n")


def _register_output(
    root: Path,
    path: Path,
    source_ids: Sequence[str],
    operation_id: str,
    *,
    format_id: str,
    provenance: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    return register_derived_artifact(
        root,
        path,
        source_artifact_ids=source_ids,
        format_id=format_id,
        parser_id=f"data_analysis.{operation_id}",
        parser_version=OPERATION_VERSION,
        provenance={
            "operation_id": operation_id,
            "operation_version": OPERATION_VERSION,
            **dict(provenance or {}),
        },
        parse_status="parsed",
        parse_assurance="structurally_validated",
        quality_status="not_assessed",
        analysis_eligibility="not_assessed",
        use_status="undecided",
    )


def run_cube_cdd(**parameters: Any) -> dict[str, Any]:
    """Calculate AB − A − B and register Cube, planar integral and summary outputs."""
    import numpy as np

    root = Path(parameters.get("project_root", "")).expanduser().resolve()
    if not root.is_dir():
        raise NotADirectoryError(root)
    source_ids, records, paths = _resolve_inputs(root, _cube_ids(parameters))
    tolerance = float(parameters.get("tolerance", 1.0e-8))
    axis_name = str(parameters.get("axis", "z")).strip().casefold()
    if axis_name not in {"x", "y", "z"}:
        raise ValueError("axis must be one of 'x', 'y' or 'z'")
    axis = {"x": 0, "y": 1, "z": 2}[axis_name]

    parsed = [
        _parse_density(artifact_id, record, path, parameters)
        for artifact_id, record, path in zip(source_ids, records, paths)
    ]
    grid = _validate_identical_grids(
        [item[1] for item in parsed],
        tolerance=tolerance,
    )
    scales = [item[2] for item in parsed]
    if not all(math.isclose(value, scales[0], rel_tol=0.0, abs_tol=1.0e-14) for value in scales[1:]):
        raise ValueError("the three electron-density Cube Artifacts use incompatible density units")
    ab_raw, fragment_a_raw, fragment_b_raw = [
        np.asarray(item[0], dtype=float) for item in parsed
    ]
    if ab_raw.shape != fragment_a_raw.shape or ab_raw.shape != fragment_b_raw.shape:
        raise ValueError("Cube field arrays have inconsistent shapes despite header validation")
    # Keep the emitted Cube in the declared source density unit. A separate
    # normalized field in e/angstrom^3 is used for all physical integrals.
    delta_raw = ab_raw - fragment_a_raw - fragment_b_raw
    delta = delta_raw * scales[0]
    cube_output_unit = str(
        _metadata_value(records[0], ("field_unit", "density_unit", "unit"))
    )

    vectors = np.asarray(grid["voxel_vectors_angstrom"], dtype=float)
    origin = np.asarray(grid["origin_angstrom"], dtype=float)
    voxel_volume = abs(float(np.linalg.det(vectors)))
    if not math.isfinite(voxel_volume) or voxel_volume <= 0:
        raise ValueError("Cube voxel vectors do not define a positive finite voxel volume")
    integrated_charge = float(np.sum(delta, dtype=np.float64) * voxel_volume)

    transverse = [index for index in range(3) if index != axis]
    plane_cross = np.cross(vectors[transverse[0]], vectors[transverse[1]])
    plane_area = float(np.linalg.norm(plane_cross))
    if plane_area <= 0:
        raise ValueError("selected Cube plane has zero physical area")
    normal = plane_cross / plane_area
    signed_step = float(np.dot(vectors[axis], normal))
    if signed_step < 0:
        normal = -normal
        signed_step = -signed_step
    if signed_step <= 0 or not math.isfinite(signed_step):
        raise ValueError("selected Cube axis has zero or invalid normal spacing")
    plane_integrals = np.sum(delta, axis=tuple(transverse), dtype=np.float64) * plane_area
    coordinates = np.asarray([
        float(np.dot(origin + index * vectors[axis], normal))
        for index in range(delta.shape[axis])
    ])
    cumulative = np.cumsum(plane_integrals * signed_step, dtype=np.float64)
    if not np.all(np.diff(coordinates) > 0):
        raise ValueError("physical planar coordinates are not strictly increasing")

    output_dir = root / "data" / "derived" / "dft_cube_cdd" / uuid.uuid4().hex[:12]
    output_dir.mkdir(parents=True, exist_ok=False)
    cube_path = output_dir / "cdd.cube"
    csv_path = output_dir / "cdd_planar_average.csv"
    summary_path = output_dir / "cdd_summary.json"
    _write_gaussian_cube(paths[0], cube_path, delta_raw)
    _write_csv(
        csv_path,
        (
            "coord_angstrom",
            "planar_avg_e_per_angstrom",
            "cumulative_charge_transfer_e",
        ),
        [
            (float(coordinates[index]), float(plane_integrals[index]), float(cumulative[index]))
            for index in range(len(coordinates))
        ],
    )

    # Re-read the written Cube using the same explicit unit override to prove that
    # the emitted native Cube header and payload preserve the AB field geometry.
    round_trip = parse_cube_file(
        cube_path,
        coordinate_unit_override=_coordinate_override(parameters, source_ids[0]),
        field_role="electron_density_difference",
        field_name="cdd",
        field_unit=cube_output_unit,
    )
    if round_trip.values.shape != delta_raw.shape or not np.allclose(
        round_trip.values,
        delta_raw,
        rtol=0.0,
        atol=2.0e-14,
    ):
        raise RuntimeError("written cdd.cube did not survive a lossless parser round trip")

    max_index = int(np.argmax(cumulative))
    min_index = int(np.argmin(cumulative))
    source_hashes = {
        artifact_id: str(record.get("sha256", "")).lower()
        for artifact_id, record in zip(source_ids, records)
    }
    cube_sha = _sha256(cube_path)
    csv_sha = _sha256(csv_path)
    summary = {
        "schema_version": "1.0.0",
        "operation_id": "dft.cube.cdd",
        "operation_version": OPERATION_VERSION,
        "status": "completed",
        "axis": axis_name,
        "grid_validation": grid,
        "density_unit_normalization": "electron/angstrom^3",
        "cube_output_density_unit": cube_output_unit,
        "voxel_volume_angstrom3": voxel_volume,
        "plane_area_angstrom2": plane_area,
        "plane_spacing_angstrom": signed_step,
        "net_integral_signed_e": integrated_charge,
        "net_integral_residual_e": abs(integrated_charge),
        "maximum_charge_accumulation": {
            "value_e": float(cumulative[max_index]),
            "coord_angstrom": float(coordinates[max_index]),
            "plane_index": max_index,
        },
        "maximum_charge_depletion": {
            "value_e": float(cumulative[min_index]),
            "coord_angstrom": float(coordinates[min_index]),
            "plane_index": min_index,
        },
        "source_artifacts": [
            {
                "role": role,
                "artifact_id": artifact_id,
                "sha256": source_hashes[artifact_id],
            }
            for role, artifact_id in zip(("complex_ab", "fragment_a", "fragment_b"), source_ids)
        ],
        "derived_file_sha256": {
            "cdd.cube": cube_sha,
            "cdd_planar_average.csv": csv_sha,
        },
        "integration_convention": (
            "voxel-sum Riemann integration; planar profile is the transverse-plane "
            "integral of density (e/angstrom) and cumulative transfer is its "
            "forward cumulative sum multiplied by the normal voxel spacing"
        ),
        "limitations": [
            "No grid interpolation, registration, atom remapping or field-unit inference is performed.",
            "The net integral residual is reported as a diagnostic and is not forced to zero.",
        ],
    }
    _write_json(summary_path, summary)

    descriptors = [
        _register_output(
            root, cube_path, source_ids, "dft.cube.cdd",
            format_id="gaussian_cube",
            provenance={"field_quantity": "electron_density_difference", "field_unit": cube_output_unit, "axis": axis_name},
        ),
        _register_output(
            root, csv_path, source_ids, "dft.cube.cdd",
            format_id="csv_table",
            provenance={"axis": axis_name, "coordinate_unit": "angstrom", "density_integral_unit": "e/angstrom"},
        ),
        _register_output(
            root, summary_path, source_ids, "dft.cube.cdd",
            format_id="json_records",
            provenance={"source_sha256": source_hashes, "derived_file_sha256": summary["derived_file_sha256"]},
        ),
    ]
    analysis = create_dft_analysis_run_from_project(
        project_root=str(root),
        input_artifact_ids=source_ids,
        output_artifacts=descriptors,
        operation_id="dft.cube.cdd",
        operation_version=OPERATION_VERSION,
        parameters={
            "axis": axis_name,
            "tolerance": tolerance,
            "density_unit": "e/angstrom^3",
        },
        software={
            "data-analysis": "0.3.0",
            "numpy": str(np.__version__),
            "ase": str(round_trip.metadata["parser"]["software_version"]),
        },
        parser_id="ase.io.cube.read_cube",
        parser_version=str(round_trip.metadata["parser"]["software_version"]),
        status="completed",
        qc_status="passed",
        units={
            "coordinates": "angstrom",
            "density": "e/angstrom^3",
            "planar_integral": "e/angstrom",
            "cumulative_charge_transfer": "e",
        },
        assumptions=[
            "All three input Artifacts explicitly describe electron density with compatible units.",
            "The three Cube grids are identical within the requested absolute tolerance.",
        ],
    )
    summary["analysis_run_id"] = analysis["analysis_run"]["analysis_run_id"]
    summary["analysis_run_path"] = analysis["record_path"]
    return {
        "status": "completed",
        "operation_id": "dft.cube.cdd",
        "operation_version": OPERATION_VERSION,
        "result": summary,
        "outputs": descriptors,
        "output_artifacts": descriptors,
        "analysis_run_id": analysis["analysis_run"]["analysis_run_id"],
        "analysis_run_path": analysis["record_path"],
        "evidence": {
            "source_artifact_ids": source_ids,
            "source_sha256": source_hashes,
            "derived_artifact_ids": [item["artifact_id"] for item in descriptors],
            "derived_sha256": [item["sha256"] for item in descriptors],
        },
    }


def _expected_valence_electrons(parameters: Mapping[str, Any]) -> float:
    explicit = parameters.get("expected_valence_electrons")
    if explicit is None:
        explicit = parameters.get("expected_electron_count")
    if explicit is not None:
        value = float(explicit)
    else:
        mapping = parameters.get("valence_electrons")
        atoms = parameters.get("expected_atoms")
        if not isinstance(mapping, Mapping) or not isinstance(atoms, Sequence) or isinstance(atoms, (str, bytes)):
            raise ValueError(
                "Bader density gate requires expected_valence_electrons/expected_electron_count "
                "or both expected_atoms and a valence_electrons mapping"
            )
        total = 0.0
        for item in atoms:
            if isinstance(item, Mapping):
                symbol = item.get("element") or item.get("symbol")
            elif isinstance(item, Sequence) and not isinstance(item, (str, bytes)) and len(item) >= 2:
                symbol = item[1]
            else:
                raise ValueError("expected_atoms entries must identify an element/symbol")
            if not isinstance(symbol, str) or symbol not in mapping:
                raise ValueError(f"valence_electrons has no entry for expected atom element {symbol!r}")
            total += float(mapping[symbol])
        value = total
    if not math.isfinite(value) or value <= 0:
        raise ValueError("expected valence electron count must be finite and greater than zero")
    return value


def validate_bader_density_artifact(
    project_root: str | Path,
    artifact_id: str,
    parameters: Mapping[str, Any],
) -> dict[str, Any]:
    """Fail-closed Bader input semantics and whole-volume electron-count gate."""
    import numpy as np

    root = Path(project_root).expanduser().resolve()
    ids, records, paths = _resolve_inputs(root, [artifact_id])
    scale = _assert_electron_density(records[0], require_bader=True)
    values, metadata, _ = _parse_density(
        ids[0], records[0], paths[0], parameters, require_bader=True,
    )
    density = np.asarray(values, dtype=float) * scale
    vectors = np.asarray(metadata["voxel_vectors_angstrom"], dtype=float)
    voxel_volume = abs(float(np.linalg.det(vectors)))
    if not math.isfinite(voxel_volume) or voxel_volume <= 0:
        raise ValueError("Bader Cube grid has an invalid voxel volume")
    integrated = float(np.sum(density, dtype=np.float64) * voxel_volume)
    expected = _expected_valence_electrons(parameters)
    tolerance = float(parameters.get("electron_count_relative_tolerance", 0.02))
    if not math.isfinite(tolerance) or tolerance < 0:
        raise ValueError("electron_count_relative_tolerance must be finite and non-negative")
    near_zero_cutoff = max(1.0e-12, expected * 1.0e-8)
    if abs(integrated) <= near_zero_cutoff:
        raise ValueError(
            "Bader input integrates to approximately zero; this is consistent with "
            "a total/net charge-density Cube (for example TOT_DENSITY_CUBE), not E_DENSITY_CUBE"
        )
    relative_error = abs(integrated - expected) / expected
    if relative_error > tolerance:
        raise ValueError(
            "Bader electron-count hard gate failed: "
            f"integral={integrated:.12g} e, expected_valence={expected:.12g} e, "
            f"relative_error={relative_error:.6%}, tolerance={tolerance:.6%}"
        )
    return {
        "status": "passed",
        "artifact_id": artifact_id,
        "source_sha256": str(records[0]["sha256"]).lower(),
        "field_quantity": "electron_density",
        "field_unit": str(_metadata_value(records[0], ("field_unit", "density_unit", "unit"))),
        "integrated_electrons": integrated,
        "expected_valence_electrons": expected,
        "relative_error": relative_error,
        "relative_tolerance": tolerance,
        "voxel_volume_angstrom3": voxel_volume,
        "grid_shape": list(metadata["shape"]),
        "integration": "sum(density_e_per_angstrom3) * abs(det(voxel_vectors_angstrom))",
        "core_density_cube_artifact_id": parameters.get("core_density_cube_artifact_id"),
    }


def _validate_core_density_reference(
    project_root: Path,
    artifact_id: str,
) -> None:
    record = load_artifact_record(project_root, artifact_id)
    path = resolve_artifact_path(project_root, artifact_id)
    if record.get("format_id") != "gaussian_cube" or not path.is_file():
        raise ValueError("core_density_cube_artifact_id must reference a registered Gaussian Cube")
    quantity = _field_quantity(record)
    if quantity != "core_density":
        raise ValueError(
            "core_density_cube_artifact_id must explicitly declare field_quantity='core_density'"
        )


def run_bader_with_density_gate(**parameters: Any) -> dict[str, Any]:
    """Apply the hard electron-density gate before invoking the legacy Bader adapter."""
    artifact_id = (
        parameters.get("artifact_id")
        or parameters.get("input_artifact_id")
        or parameters.get("cube_artifact_id")
    )
    raw_ids = parameters.get("artifact_ids") or parameters.get("input_artifact_ids")
    if artifact_id is None and isinstance(raw_ids, Sequence) and not isinstance(raw_ids, (str, bytes)) and raw_ids:
        artifact_id = raw_ids[0]
    if not artifact_id:
        raise ValueError("dft.charge.bader requires one registered electron-density Cube Artifact")
    root = Path(parameters.get("project_root", "")).expanduser().resolve()
    gate = validate_bader_density_artifact(root, str(artifact_id), parameters)
    core_id = parameters.get("core_density_cube_artifact_id")
    lineage_ids = [str(artifact_id)]
    if core_id:
        _validate_core_density_reference(root, str(core_id))
        lineage_ids.append(str(core_id))
    forwarded = dict(parameters)
    forwarded["artifact_ids"] = lineage_ids
    forwarded.setdefault("expected_electron_count", gate["expected_valence_electrons"])
    forwarded["density_integral_gate"] = gate
    from .chem_scitoolkit_operations import run_chem_scitoolkit_operation

    result = run_chem_scitoolkit_operation("dft.charge.bader", **forwarded)
    result["density_integral_gate"] = gate
    if isinstance(result.get("result"), dict):
        result["result"]["density_integral_gate"] = gate
    return result


def _spin_channel(parsed: Mapping[str, Any], record: Mapping[str, Any]) -> str:
    raw = _metadata_value(record, ("spin", "spin_channel"))
    if raw is None:
        raw = parsed.get("spin_channel")
    token = str(raw or "unknown").strip().casefold()
    if token in {"alpha", "up", "spin_up"}:
        return "alpha"
    if token in {"beta", "down", "spin_down"}:
        return "beta"
    if token in {"unpolarized", "nonpolarized", "non-polarized", "none", "unknown", ""}:
        return "unpolarized"
    raise ValueError(f"unsupported PDOS spin-channel metadata: {raw!r}")


def _group_label(parsed: Mapping[str, Any], record: Mapping[str, Any]) -> str:
    raw = _metadata_value(record, ("group_label", "fragment_label", "projection_group"))
    if raw is not None:
        return str(raw)
    scope = parsed.get("scope") or {}
    kind = scope.get("kind_name")
    if kind:
        return str(kind)
    list_index = scope.get("list_index")
    if list_index is not None:
        return f"scope_list_{list_index}"
    return "unlabeled"


def _is_d_projection(label: str) -> bool:
    token = re.sub(r"\s+", "", str(label).casefold())
    token = token.replace("²", "2")
    if token in {"d", "dxy", "dyz", "dz2", "dxz", "dx2-y2", "dx2y2"}:
        return True
    return bool(re.fullmatch(r"d(?:[_-]?[a-z0-9]+)", token))


def _pdos_scope(parsed: Mapping[str, Any], record: Mapping[str, Any]) -> dict[str, Any]:
    scope = dict(parsed.get("scope") or {})
    explicit = _metadata_value(record, ("scope", "pdos_scope", "orbital_scope"))
    if isinstance(explicit, Mapping):
        scope.update({str(key): value for key, value in explicit.items()})
    elif explicit is not None:
        scope["label"] = str(explicit)
    return scope


def _scope_matches(actual: Mapping[str, Any], requested: Any) -> bool:
    if requested is None:
        return True
    if isinstance(requested, str):
        token = requested.strip().casefold()
        return token in {
            str(actual.get("type") or "").casefold(),
            str(actual.get("kind_name") or "").casefold(),
            str(actual.get("list_index") or "").casefold(),
            str(actual.get("label") or "").casefold(),
            str(actual.get("group_label") or "").casefold(),
            json.dumps(actual, sort_keys=True, ensure_ascii=False).casefold(),
        }
    if isinstance(requested, Mapping):
        return all(actual.get(str(key)) == value for key, value in requested.items())
    raise ValueError("scope selector must be a string or a mapping of exact scope fields")


def _center_metrics(energy: Any, density: Any) -> dict[str, float | None]:
    import numpy as np

    x = np.asarray(energy, dtype=float)
    y = np.asarray(density, dtype=float)
    if x.ndim != 1 or y.shape != x.shape or len(x) < 2:
        raise ValueError("PDOS integration requires matching one-dimensional energy and density arrays")
    area = float(_trapezoid(y, x))
    if not math.isfinite(area) or area <= 1.0e-14:
        return {
            "center_ev": None,
            "width_ev": None,
            "occupation_e": 0.0,
            "integrated_d_states": area,
        }
    first = float(_trapezoid(x * y, x))
    center = first / area
    variance = max(0.0, float(_trapezoid(((x - center) ** 2) * y, x) / area))
    occupied_mask = x <= 0.0
    occupation = (
        float(_trapezoid(y[occupied_mask], x[occupied_mask]))
        if int(np.count_nonzero(occupied_mask)) >= 2
        else 0.0
    )
    return {
        "center_ev": center,
        "width_ev": math.sqrt(variance),
        "occupation_e": occupation,
        "integrated_d_states": area,
    }


def run_d_band_center(**parameters: Any) -> dict[str, Any]:
    """Integrate state-resolved or curve-form CP2K d-PDOS with explicit spin handling."""
    import numpy as np

    root = Path(parameters.get("project_root", "")).expanduser().resolve()
    if not root.is_dir():
        raise NotADirectoryError(root)
    raw_ids = parameters.get("artifact_ids") or parameters.get("input_artifact_ids")
    if isinstance(raw_ids, str):
        raw_ids = [raw_ids]
    if not isinstance(raw_ids, Sequence) or isinstance(raw_ids, (str, bytes)) or not raw_ids:
        one = parameters.get("artifact_id") or parameters.get("input_artifact_id")
        raw_ids = [one] if one else []
    source_ids, records, paths = _resolve_inputs(root, [str(item) for item in raw_ids])
    sigma = float(parameters.get("sigma_ev", 0.1))
    grid_step = float(parameters.get("grid_step_ev", 0.01))
    lower = parameters.get("e_min_ev")
    upper = parameters.get("e_max_ev")
    if not math.isfinite(sigma) or sigma <= 0 or not math.isfinite(grid_step) or grid_step <= 0:
        raise ValueError("sigma_ev and grid_step_ev must be finite and greater than zero")
    if (lower is None) != (upper is None):
        raise ValueError("e_min_ev and e_max_ev must either both be supplied or both be omitted")
    if lower is not None:
        lower, upper = float(lower), float(upper)
        if not math.isfinite(lower) or not math.isfinite(upper) or lower >= upper:
            raise ValueError("energy window must be finite and e_min_ev < e_max_ev")

    from .cp2k_pdos import parse_cp2k_pdos
    from .dft_pdos_plot import _resolve_calculation_family

    parsed_inputs: list[dict[str, Any]] = []
    lineage_ids = list(source_ids)
    for artifact_id, record, path in zip(source_ids, records, paths):
        if record.get("format_id") != "cp2k_pdos":
            raise ValueError(f"Artifact {artifact_id} is not registered as cp2k_pdos")
        family, evidence, linked_input = _resolve_calculation_family(
            root, dict(record), path, parameters.get("calculation_family")
        )
        if family != "ground_state_dft":
            raise ValueError(
                f"Artifact {artifact_id} task family is {family} ({str(family).upper()}); "
                "only verified ground-state Kohn-Sham PDOS can define a d-band center"
            )
        parsed = parse_cp2k_pdos(
            path,
            calculation_family=family,
            task_family_evidence=evidence,
        )
        if parsed.get("source_sha256", "").lower() != str(record.get("sha256", "")).lower():
            raise ValueError(f"PDOS Artifact SHA-256 changed while parsing: {artifact_id}")
        if parsed.get("energy_values_ev") is None:
            raise ValueError(f"PDOS Artifact {artifact_id} has no verified energy axis in eV")
        reference = str(parsed.get("energy_reference") or "unknown")
        if reference == "E_minus_Efermi":
            fermi = 0.0
            relative_energy = np.asarray(parsed["energy_values_ev"], dtype=float)
        else:
            fermi_record = parsed.get("fermi_energy")
            fermi_value = fermi_record.get("value_ev") if isinstance(fermi_record, Mapping) else None
            if fermi_value is None or not math.isfinite(float(fermi_value)):
                raise ValueError(
                    f"PDOS Artifact {artifact_id} does not provide a verified Fermi energy for alignment"
                )
            fermi = float(fermi_value)
            relative_energy = np.asarray(parsed["energy_values_ev"], dtype=float) - fermi
        if relative_energy.ndim != 1 or len(relative_energy) < 2 or not np.isfinite(relative_energy).all():
            raise ValueError(f"PDOS Artifact {artifact_id} contains an invalid energy axis")
        channel = _spin_channel(parsed, record)
        group = _group_label(parsed, record)
        scope = _pdos_scope(parsed, record)
        if not _scope_matches(scope, parameters.get("scope")):
            continue
        if parameters.get("group_label") is not None and group != str(parameters["group_label"]):
            continue
        projections = [
            item for item in parsed.get("projections", [])
            if not item.get("is_kind_total") and _is_d_projection(str(item.get("column_label") or ""))
        ]
        # Prefer resolved d components over an aggregate "d" column when both
        # representations are present; otherwise the same states would be double-counted.
        if any(str(item.get("column_label") or "").strip().casefold() != "d" for item in projections):
            projections = [
                item for item in projections
                if str(item.get("column_label") or "").strip().casefold() != "d"
            ]
        if not projections:
            raise ValueError(
                f"PDOS Artifact {artifact_id} has no explicit d-orbital projection columns"
            )
        parsed_inputs.append({
            "artifact_id": artifact_id,
            "sha256": str(record["sha256"]).lower(),
            "path": path,
            "parsed": parsed,
            "energy_ev": relative_energy,
            "spin": channel,
            "group_label": group,
            "scope": scope,
            "projections": projections,
            "fermi_energy_ev": fermi,
            "calculation_family_evidence": evidence,
        })
        if linked_input and linked_input not in lineage_ids:
            lineage_ids.append(str(linked_input))
    if not parsed_inputs:
        raise ValueError("no PDOS Artifacts matched the requested group_label/scope filters")
    selected_spins = {item["spin"] for item in parsed_inputs}
    if "unpolarized" in selected_spins and len(selected_spins) > 1:
        raise ValueError(
            "unpolarized PDOS cannot be aggregated with alpha/beta spin-resolved inputs"
        )

    if lower is None:
        min_energy = min(float(np.min(item["energy_ev"])) for item in parsed_inputs)
        max_energy = max(float(np.max(item["energy_ev"])) for item in parsed_inputs)
        lower = min_energy - (6.0 * sigma if any(
            item["parsed"]["format_variant"] == "state_resolved" for item in parsed_inputs
        ) else 0.0)
        upper = max_energy + (6.0 * sigma if any(
            item["parsed"]["format_variant"] == "state_resolved" for item in parsed_inputs
        ) else 0.0)
    lower, upper = float(lower), float(upper)
    grid_count = int(math.floor((upper - lower) / grid_step)) + 1
    if grid_count < 3 or grid_count > 2_000_000:
        raise ValueError("requested PDOS energy grid must contain 3 to 2,000,000 points")
    energy_grid = lower + np.arange(grid_count, dtype=float) * grid_step
    if energy_grid[-1] < upper - grid_step * 1.0e-6:
        energy_grid = np.append(energy_grid, upper)

    gaussian_norm = 1.0 / (sigma * math.sqrt(2.0 * math.pi))
    series: list[dict[str, Any]] = []
    spin_density: dict[str, Any] = {}
    spin_occupation_exact: dict[str, float] = {}
    for item in parsed_inputs:
        variant = item["parsed"]["format_variant"]
        energy = item["energy_ev"]
        for projection in item["projections"]:
            label = str(projection["column_label"])
            weights = np.asarray(projection["values"], dtype=float)
            if weights.shape != energy.shape or not np.isfinite(weights).all():
                raise ValueError(
                    f"PDOS projection {label!r} in {item['artifact_id']} has invalid values"
                )
            if np.any(weights < -1.0e-12):
                raise ValueError(
                    f"PDOS projection {label!r} in {item['artifact_id']} contains negative d-DOS weights"
                )
            curve = np.zeros_like(energy_grid)
            exact_occupation = 0.0
            if variant == "state_resolved":
                state_records = item["parsed"].get("state_records") or []
                if len(state_records) != len(energy):
                    raise ValueError("state-resolved PDOS energy and occupation records are inconsistent")
                for state_index, state in enumerate(state_records):
                    center = float(energy[state_index])
                    weight = max(0.0, float(weights[state_index]))
                    if weight == 0.0:
                        continue
                    displacement = (energy_grid - center) / sigma
                    curve += weight * gaussian_norm * np.exp(-0.5 * displacement * displacement)
                    occupation = float(state.get("occupation") or 0.0)
                    if not math.isfinite(occupation) or occupation < 0:
                        raise ValueError("state-resolved PDOS contains an invalid occupation")
                    exact_occupation += weight * occupation
                if lower is not None and upper is not None:
                    exact_occupation = sum(
                        max(0.0, float(weights[index])) * float(state.get("occupation") or 0.0)
                        for index, state in enumerate(state_records)
                        if lower <= float(energy[index]) <= upper
                    )
            elif variant == "broadened_curve":
                if str(projection.get("projection_unit") or "") != "states/eV":
                    raise ValueError(
                        f"broadened PDOS projection {label!r} has no verified states/eV unit"
                    )
                curve = np.interp(
                    energy_grid,
                    energy,
                    weights,
                    left=0.0,
                    right=0.0,
                )
            else:
                raise ValueError(f"unsupported CP2K PDOS layout: {variant!r}")
            if not np.isfinite(curve).all() or np.any(curve < -1.0e-12):
                raise ValueError("broadened d-PDOS contains non-finite or negative density values")
            series.append({
                "artifact_id": item["artifact_id"],
                "group_label": item["group_label"],
                "scope": item["scope"],
                "spin": item["spin"],
                "projection": label,
                "values": curve,
            })
            spin_density.setdefault(item["spin"], np.zeros_like(energy_grid))
            spin_density[item["spin"]] += curve
            spin_occupation_exact[item["spin"]] = (
                spin_occupation_exact.get(item["spin"], 0.0) + exact_occupation
            )

    if not series:
        raise ValueError("no d-projected PDOS series were broadened")
    total_density = np.sum(list(spin_density.values()), axis=0)
    metrics = {
        key: _center_metrics(energy_grid, value)
        for key, value in spin_density.items()
    }
    total_metrics = _center_metrics(energy_grid, total_density)
    alpha_metrics = metrics.get("alpha", {"center_ev": None, "width_ev": None, "occupation_e": None})
    beta_metrics = metrics.get("beta", {"center_ev": None, "width_ev": None, "occupation_e": None})
    unpolarized_metrics = metrics.get("unpolarized", {"center_ev": None, "width_ev": None, "occupation_e": None})

    output_dir = root / "data" / "derived" / "dft_pdos_d_band_center" / uuid.uuid4().hex[:12]
    output_dir.mkdir(parents=True, exist_ok=False)
    csv_path = output_dir / "pdos_broadened.csv"
    json_path = output_dir / "d_band_center.json"
    column_names = ["energy_minus_EF_ev"]
    used = set(column_names)
    source_column_map: list[dict[str, Any]] = []
    for index, item in enumerate(series, start=1):
        stem = re.sub(
            r"[^A-Za-z0-9_.-]+",
            "_",
            f"{item['group_label']}_{item['spin']}_{item['projection']}_{item['artifact_id']}",
        ).strip("_") or f"d_projection_{index}"
        column = stem
        suffix = 2
        while column in used:
            column = f"{stem}_{suffix}"
            suffix += 1
        used.add(column)
        column_names.append(column)
        source_column_map.append({
            "column": column,
            "artifact_id": item["artifact_id"],
            "group_label": item["group_label"],
            "scope": item["scope"],
            "spin": item["spin"],
            "projection": item["projection"],
            "unit": "states/eV",
        })
    csv_rows = []
    for row_index, energy_value in enumerate(energy_grid):
        csv_rows.append(
            [float(energy_value)] + [
                float(item["values"][row_index]) for item in series
            ]
        )
    _write_csv(csv_path, column_names, csv_rows)

    source_hashes = {
        item["artifact_id"]: item["sha256"]
        for item in parsed_inputs
    }
    source_sha_by_id = {
        item["artifact_id"]: item["sha256"]
        for item in parsed_inputs
    }
    csv_sha = _sha256(csv_path)
    result_payload = {
        "schema_version": "1.0.0",
        "operation_id": "dft.pdos.d_band_center",
        "operation_version": OPERATION_VERSION,
        "status": "completed",
        "energy_reference": "E_minus_Efermi",
        "energy_window_ev": [lower, upper],
        "sigma_ev": sigma,
        "grid_step_ev": grid_step,
        "spin_channels": sorted(spin_density),
        "d_band_center_alpha_ev": alpha_metrics.get("center_ev"),
        "d_band_center_beta_ev": beta_metrics.get("center_ev"),
        "d_band_center_unpolarized_ev": unpolarized_metrics.get("center_ev"),
        "d_band_center_total_ev": total_metrics.get("center_ev"),
        "d_band_width_alpha_ev": alpha_metrics.get("width_ev"),
        "d_band_width_beta_ev": beta_metrics.get("width_ev"),
        "d_band_width_total_ev": total_metrics.get("width_ev"),
        "d_band_occupation_alpha_e": spin_occupation_exact.get("alpha", alpha_metrics.get("occupation_e")),
        "d_band_occupation_beta_e": spin_occupation_exact.get("beta", beta_metrics.get("occupation_e")),
        "d_band_occupation_unpolarized_e": spin_occupation_exact.get(
            "unpolarized", unpolarized_metrics.get("occupation_e")
        ),
        "d_band_occupation_total_e": sum(
            spin_occupation_exact.values()
        ) if any(item["parsed"]["format_variant"] == "state_resolved" for item in parsed_inputs)
        else total_metrics.get("occupation_e"),
        "integrated_d_states_total": total_metrics.get("integrated_d_states"),
        "group_labels": sorted({item["group_label"] for item in parsed_inputs}),
        "scope_filter": parameters.get("scope"),
        "source_column_map": source_column_map,
        "source_artifacts": [
            {
                "artifact_id": item["artifact_id"],
                "sha256": item["sha256"],
                "spin": item["spin"],
                "group_label": item["group_label"],
                "scope": item["scope"],
                "format_variant": item["parsed"]["format_variant"],
                "fermi_energy_ev": item["fermi_energy_ev"],
                "calculation_family_evidence": item["calculation_family_evidence"],
            }
            for item in parsed_inputs
        ],
        "derived_file_sha256": {"pdos_broadened.csv": csv_sha},
        "integration": (
            "Gaussian-normalized broadening for state-resolved Löwdin projections; "
            "trapezoidal first and second moments on the exported common eV grid"
        ),
        "occupation_semantics": (
            "state-resolved: sum of d-projection weights times CP2K occupations within "
            "the requested energy window; broadened curves: integrated d-PDOS below E_F"
        ),
        "limitations": [
            "Only explicitly identified d-orbital projections are integrated; total and non-d projections are excluded.",
            "Energy axes require ground-state task-family evidence and a verified Fermi reference.",
            "The output is a projected d-band descriptor and depends on the supplied CP2K projection scope.",
        ],
    }
    _write_json(json_path, result_payload)
    json_sha = _sha256(json_path)

    descriptors = [
        _register_output(
            root, csv_path, lineage_ids, "dft.pdos.d_band_center",
            format_id="csv_table",
            provenance={"energy_reference": "E_minus_Efermi", "sigma_ev": sigma, "source_column_map": source_column_map},
        ),
        _register_output(
            root, json_path, lineage_ids, "dft.pdos.d_band_center",
            format_id="json_records",
            provenance={"source_sha256": source_hashes, "pdos_broadened_sha256": csv_sha},
        ),
    ]
    analysis = create_dft_analysis_run_from_project(
        project_root=str(root),
        input_artifact_ids=lineage_ids,
        output_artifacts=descriptors,
        operation_id="dft.pdos.d_band_center",
        operation_version=OPERATION_VERSION,
        parameters={
            "artifact_ids": source_ids,
            "sigma_ev": sigma,
            "grid_step_ev": grid_step,
            "e_min_ev": lower,
            "e_max_ev": upper,
            "group_label": parameters.get("group_label"),
            "scope": parameters.get("scope"),
        },
        software={
            "data-analysis": "0.3.0",
            "numpy": str(np.__version__),
        },
        parser_id="data_analysis.cp2k_pdos.parse_cp2k_pdos",
        parser_version="1.1.1",
        status="completed",
        qc_status="passed",
        units={
            "energy": "eV",
            "density_of_states": "states/eV",
            "d_band_center": "eV relative to E_F",
            "d_band_width": "eV",
            "d_band_occupation": "electron",
        },
        assumptions=[
            "Each PDOS Artifact has verified ground-state calculation-family evidence.",
            "Energy alignment uses explicit CP2K Fermi metadata or an explicitly Fermi-zeroed curve.",
            "No d projection, spin channel or scope is inferred from chemical-system names.",
        ],
    )
    result_payload["derived_file_sha256"]["d_band_center.json"] = json_sha
    result_payload["analysis_run_id"] = analysis["analysis_run"]["analysis_run_id"]
    result_payload["analysis_run_path"] = analysis["record_path"]
    return {
        "status": "completed",
        "operation_id": "dft.pdos.d_band_center",
        "operation_version": OPERATION_VERSION,
        "result": result_payload,
        "outputs": descriptors,
        "output_artifacts": descriptors,
        "analysis_run_id": analysis["analysis_run"]["analysis_run_id"],
        "analysis_run_path": analysis["record_path"],
        "evidence": {
            "source_artifact_ids": source_ids,
            "source_sha256": source_sha_by_id,
            "derived_artifact_ids": [item["artifact_id"] for item in descriptors],
            "derived_sha256": [csv_sha, json_sha],
        },
    }


# ---------------------------------------------------------------------------
# Frozen-geometry Fukui analysis and CP2K GTH Molden audit
# ---------------------------------------------------------------------------

_FUKUI_STATE_KEYS = ("neutral_n", "cation_n_minus_1", "anion_n_plus_1")


def _handoff_payload(parameters: Mapping[str, Any]) -> Mapping[str, Any]:
    value = parameters.get("electronic_properties_handoff") or parameters.get("handoff_manifest")
    return value if isinstance(value, Mapping) else parameters


def _fukui_state_entries(parameters: Mapping[str, Any]) -> dict[str, Mapping[str, Any]]:
    handoff = _handoff_payload(parameters)
    raw = handoff.get("fukui_states")
    entries = dict(raw) if isinstance(raw, Mapping) else {}
    aliases = {
        "neutral_n": ("neutral_n_artifact_id", "neutral_artifact_id"),
        "cation_n_minus_1": ("cation_n_minus_1_artifact_id", "cation_artifact_id"),
        "anion_n_plus_1": ("anion_n_plus_1_artifact_id", "anion_artifact_id"),
    }
    for key, names in aliases.items():
        if key not in entries:
            for name in names:
                if parameters.get(name):
                    entries[key] = {"artifact_id": parameters[name]}
                    break
    if not entries:
        raw_ids = parameters.get("artifact_ids") or parameters.get("input_artifact_ids")
        if isinstance(raw_ids, Mapping):
            entries = dict(raw_ids)
    normalized: dict[str, Mapping[str, Any]] = {}
    for key in _FUKUI_STATE_KEYS:
        item = entries.get(key)
        if isinstance(item, str) and item.strip():
            normalized[key] = {"artifact_id": item}
        elif isinstance(item, Mapping):
            normalized[key] = item
    return normalized


def _state_artifact_id(entry: Mapping[str, Any]) -> str | None:
    value = entry.get("artifact_id") or entry.get("artifactId")
    return str(value).strip() if value else None


def _boundary_charge_warnings(
    entries: Mapping[str, Mapping[str, Any]],
    records_by_state: Mapping[str, Mapping[str, Any]],
    threshold: float,
) -> list[dict[str, Any]]:
    if not math.isfinite(threshold) or threshold < 0:
        raise ValueError("boundary_charge_leakage_threshold must be finite and non-negative")
    warnings: list[dict[str, Any]] = []
    keys = ("r_space_total_charge_abs", "boundary_charge_leakage", "total_charge_abs")
    for state, record in records_by_state.items():
        raw = _metadata_value(record, keys)
        if raw is None:
            raw = _metadata_value(entries.get(state, {}), keys)
        if raw is None:
            continue
        try:
            value = abs(float(raw))
        except (TypeError, ValueError):
            warnings.append({
                "state": state,
                "metric": "r_space_total_charge_abs",
                "observed_value": str(raw),
                "warning": "boundary leakage metadata is present but is not numeric",
            })
            continue
        if not math.isfinite(value):
            warnings.append({
                "state": state,
                "metric": "r_space_total_charge_abs",
                "observed_value": str(raw),
                "warning": "boundary leakage metadata is non-finite",
            })
        elif value > threshold:
            warnings.append({
                "state": state,
                "metric": "r_space_total_charge_abs",
                "observed_value_e": value,
                "threshold_e": threshold,
                "warning": "non-periodic boundary charge leakage exceeds the declared threshold",
            })
    return warnings


def _run_fukui_cube_analysis(
    parameters: Mapping[str, Any],
    entries: Mapping[str, Mapping[str, Any]],
) -> dict[str, Any] | None:
    import numpy as np

    root = Path(parameters["project_root"]).expanduser().resolve()
    state_ids: dict[str, str] = {}
    for state, entry in entries.items():
        candidate = entry.get("cube_artifact_id") or _state_artifact_id(entry)
        if not candidate:
            continue
        record = load_artifact_record(root, str(candidate))
        if record.get("format_id") == "gaussian_cube":
            state_ids[state] = str(candidate)
        elif entry.get("cube_artifact_id"):
            raise ValueError(f"{state}.cube_artifact_id must reference a registered gaussian_cube Artifact")
    if not state_ids:
        return None
    if "neutral_n" not in state_ids:
        raise ValueError("Cube Fukui analysis requires fukui_states.neutral_n")
    if not ({"cation_n_minus_1", "anion_n_plus_1"} & set(state_ids)):
        raise ValueError("Cube Fukui analysis requires neutral_n plus N-1 and/or N+1")
    ordered_states = [key for key in _FUKUI_STATE_KEYS if key in state_ids]
    source_ids = [str(state_ids[key]) for key in ordered_states]
    if len(set(source_ids)) != len(source_ids):
        raise ValueError("each Fukui state must reference a distinct registered Artifact")
    source_ids, records, paths = _resolve_inputs(Path(parameters["project_root"]).expanduser().resolve(), source_ids)
    records_by_state = dict(zip(ordered_states, records))
    parsed_by_state: dict[str, tuple[Any, dict[str, Any], float]] = {}
    for state, artifact_id, record, path in zip(ordered_states, source_ids, records, paths):
        if record.get("format_id") != "gaussian_cube":
            raise ValueError(f"{state} must reference a registered gaussian_cube Artifact")
        parsed_by_state[state] = _parse_density(artifact_id, record, path, parameters)
    tolerance = float(parameters.get("tolerance", 1.0e-8))
    grid = _validate_identical_grids(
        [parsed_by_state[state][1] for state in ordered_states],
        tolerance=tolerance,
    )
    arrays: dict[str, Any] = {}
    for state in ordered_states:
        values, _metadata, scale = parsed_by_state[state]
        arrays[state] = np.asarray(values, dtype=float) * scale
        if not np.isfinite(arrays[state]).all():
            raise ValueError(f"{state} electron-density Cube contains non-finite values")
    voxel_vectors = np.asarray(grid["voxel_vectors_angstrom"], dtype=float)
    voxel_volume = abs(float(np.linalg.det(voxel_vectors)))
    if not math.isfinite(voxel_volume) or voxel_volume <= 0:
        raise ValueError("Fukui Cube grid does not define a positive finite voxel volume")

    fields: dict[str, Any] = {}
    if "anion_n_plus_1" in arrays:
        fields["fukui_plus.cube"] = arrays["anion_n_plus_1"] - arrays["neutral_n"]
    if "cation_n_minus_1" in arrays:
        fields["fukui_minus.cube"] = arrays["neutral_n"] - arrays["cation_n_minus_1"]
    if "fukui_plus.cube" in fields and "fukui_minus.cube" in fields:
        fields["fukui_zero.cube"] = 0.5 * (
            fields["fukui_plus.cube"] + fields["fukui_minus.cube"]
        )

    output_dir = (
        Path(parameters["project_root"]).expanduser().resolve()
        / "data" / "derived" / "dft_fukui_analysis" / uuid.uuid4().hex[:12]
    )
    output_dir.mkdir(parents=True, exist_ok=False)
    descriptors: list[dict[str, Any]] = []
    integrals: dict[str, float] = {}
    for filename, values in fields.items():
        output_path = output_dir / filename
        _write_gaussian_cube(paths[0], output_path, values)
        integrals[filename.removesuffix(".cube")] = float(
            np.sum(values, dtype=np.float64) * voxel_volume
        )
        descriptors.append(_register_output(
            Path(parameters["project_root"]).expanduser().resolve(),
            output_path,
            source_ids,
            "dft.fukui.analysis",
            format_id="gaussian_cube",
            provenance={
                "field_quantity": "fukui_function",
                "field_unit": "e/angstrom^3",
                "fukui_definition": filename.removesuffix(".cube"),
                "grid_validation": grid,
            },
        ))
    boundary_warnings = _boundary_charge_warnings(
        entries,
        records_by_state,
        float(parameters.get("boundary_charge_leakage_threshold", 1.0e-3)),
    )
    source_records = [
        {
            "state": state,
            "artifact_id": artifact_id,
            "sha256": str(record.get("sha256", "")).lower(),
        }
        for state, artifact_id, record in zip(ordered_states, source_ids, records)
    ]
    summary_path = output_dir / "fukui_cube_summary.json"
    summary = {
        "schema_version": "1.0.0",
        "operation_id": "dft.fukui.analysis",
        "operation_version": OPERATION_VERSION,
        "status": "completed",
        "mode": "real_space_cube",
        "formulas": {
            "fukui_plus": "rho_N+1 - rho_N",
            "fukui_minus": "rho_N - rho_N-1",
            "fukui_zero": "0.5 * (fukui_plus + fukui_minus)",
        },
        "integrated_fukui_e": integrals,
        "voxel_volume_angstrom3": voxel_volume,
        "grid_validation": grid,
        "boundary_charge_leakage_warnings": boundary_warnings,
        "source_artifacts": source_records,
        "derived_file_sha256": {
            item["relative_path"].split("/")[-1]: item["sha256"] for item in descriptors
        },
        "limitations": [
            "No grid interpolation, regridding, atom remapping or density-unit inference is performed.",
            "Fukui functions are evaluated on the supplied frozen geometry; geometry identity must be established upstream.",
        ],
    }
    _write_json(summary_path, summary)
    summary_descriptor = _register_output(
        Path(parameters["project_root"]).expanduser().resolve(),
        summary_path,
        source_ids,
        "dft.fukui.analysis",
        format_id="json_records",
        provenance={"source_artifacts": source_records, "derived_file_sha256": summary["derived_file_sha256"]},
    )
    descriptors.append(summary_descriptor)
    analysis = create_dft_analysis_run_from_project(
        project_root=str(Path(parameters["project_root"]).expanduser().resolve()),
        input_artifact_ids=source_ids,
        output_artifacts=descriptors,
        operation_id="dft.fukui.analysis",
        operation_version=OPERATION_VERSION,
        parameters={
            "mode": "real_space_cube",
            "tolerance": tolerance,
            "boundary_charge_leakage_threshold": float(
                parameters.get("boundary_charge_leakage_threshold", 1.0e-3)
            ),
        },
        software={"data-analysis": "0.3.0", "numpy": str(np.__version__)},
        status="completed",
        qc_status="passed_with_warnings" if boundary_warnings else "passed",
        units={"density": "e/angstrom^3", "integrated_fukui": "e"},
        warnings=[item["warning"] for item in boundary_warnings],
        assumptions=[
            "All supplied state Artifacts explicitly declare field_quantity=electron_density.",
            "All supplied state Cubes share the same frozen grid and geometry.",
        ],
    )
    summary["analysis_run_id"] = analysis["analysis_run"]["analysis_run_id"]
    summary["analysis_run_path"] = analysis["record_path"]
    return {
        "mode": "real_space_cube",
        "result": summary,
        "outputs": descriptors,
        "output_artifacts": descriptors,
        "analysis_run_id": analysis["analysis_run"]["analysis_run_id"],
        "analysis_run_path": analysis["record_path"],
    }


def _charge_table_rows(state: Mapping[str, Any], state_name: str) -> list[dict[str, Any]]:
    raw = (
        state.get("atom_charges")
        or state.get("charges")
        or state.get("population_table")
        or state.get("hirshfeld_charges")
    )
    if isinstance(raw, Mapping):
        if isinstance(raw.get("rows"), Sequence):
            raw = raw["rows"]
        else:
            raw = [
                {"atom_index": key, "net_charge": value}
                for key, value in raw.items()
            ]
    if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes)) or not raw:
        raise ValueError(f"{state_name} requires a non-empty atom_charges table")
    rows: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, Mapping):
            raise ValueError(f"{state_name} charge-table rows must be mappings")
        index = item.get("atom_index", item.get("index", item.get("atom")))
        element = item.get("element", item.get("symbol"))
        charge = item.get("net_charge", item.get("charge", item.get("hirshfeld_charge")))
        try:
            atom_index = int(index)
            net_charge = float(charge)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"{state_name} has an invalid atom index or net charge") from exc
        if atom_index < 1 or not isinstance(element, str) or not element.strip():
            raise ValueError(f"{state_name} rows require a positive atom_index and element")
        if not math.isfinite(net_charge):
            raise ValueError(f"{state_name} contains a non-finite net charge")
        rows.append({
            "atom_index": atom_index,
            "element": element[0].upper() + element[1:].lower(),
            "net_charge": net_charge,
        })
    rows.sort(key=lambda row: row["atom_index"])
    indices = [row["atom_index"] for row in rows]
    if len(indices) != len(set(indices)):
        raise ValueError(f"{state_name} contains duplicate atom indices")
    return rows


def _run_condensed_fukui_analysis(
    parameters: Mapping[str, Any],
    entries: Mapping[str, Mapping[str, Any]],
) -> dict[str, Any] | None:
    handoff = _handoff_payload(parameters)
    states = handoff.get("fukui_states")
    if not isinstance(states, Mapping):
        return None
    raw_tables: dict[str, Mapping[str, Any]] = {}
    for state_name in _FUKUI_STATE_KEYS:
        value = states.get(state_name)
        if isinstance(value, Mapping) and any(
            key in value for key in ("atom_charges", "charges", "population_table", "hirshfeld_charges")
        ):
            raw_tables[state_name] = value
    if not raw_tables:
        return None
    if "neutral_n" not in raw_tables or not (
        {"cation_n_minus_1", "anion_n_plus_1"} & set(raw_tables)
    ):
        raise ValueError("condensed Fukui analysis requires neutral_n plus N-1 and/or N+1 charge tables")
    tables: dict[str, list[dict[str, Any]]] = {}
    source_ids: list[str] = []
    for state_name, state in raw_tables.items():
        method = str(state.get("population_method", state.get("method", ""))).strip().casefold()
        native_hirshfeld = "hirshfeld" in method and "cp2k" in method
        if not native_hirshfeld and state.get("validated") is not True:
            raise ValueError(
                f"{state_name} external population table must declare validated=true; "
                "CP2K native &HIRSHFELD tables must identify population_method=cp2k_hirshfeld"
            )
        tables[state_name] = _charge_table_rows(state, state_name)
        artifact_id = _state_artifact_id(state)
        if artifact_id:
            source_ids.append(artifact_id)
    shared_ids = parameters.get("input_artifact_ids") or parameters.get("source_artifact_ids") or []
    if isinstance(shared_ids, str):
        shared_ids = [shared_ids]
    if isinstance(shared_ids, Sequence) and not isinstance(shared_ids, (str, bytes)):
        source_ids.extend(str(value) for value in shared_ids)
    source_ids = list(dict.fromkeys(source_ids))
    if not source_ids:
        raise ValueError("condensed Fukui charge tables require registered source_artifact_ids for provenance")
    root = Path(parameters["project_root"]).expanduser().resolve()
    source_ids, source_records, _source_paths = _resolve_inputs(root, source_ids)

    reference_state = tables["neutral_n"]
    reference_identity = [(row["atom_index"], row["element"]) for row in reference_state]
    for state_name, rows in tables.items():
        identity = [(row["atom_index"], row["element"]) for row in rows]
        if identity != reference_identity:
            raise ValueError(
                f"{state_name} atom indices/elements differ from neutral_n; condensed Fukui is blocked"
            )
    by_state = {
        state_name: {row["atom_index"]: row["net_charge"] for row in rows}
        for state_name, rows in tables.items()
    }
    output_rows: list[dict[str, Any]] = []
    for atom in reference_state:
        index = atom["atom_index"]
        q_neutral = by_state["neutral_n"][index]
        f_plus = (
            q_neutral - by_state["anion_n_plus_1"][index]
            if "anion_n_plus_1" in by_state else None
        )
        f_minus = (
            by_state["cation_n_minus_1"][index] - q_neutral
            if "cation_n_minus_1" in by_state else None
        )
        f_zero = 0.5 * (f_plus + f_minus) if f_plus is not None and f_minus is not None else None
        output_rows.append({
            "atom_index": index,
            "element": atom["element"],
            "q_neutral_n": q_neutral,
            "q_cation_n_minus_1": by_state.get("cation_n_minus_1", {}).get(index),
            "q_anion_n_plus_1": by_state.get("anion_n_plus_1", {}).get(index),
            "fukui_plus": f_plus,
            "fukui_minus": f_minus,
            "fukui_zero": f_zero,
        })

    output_dir = root / "data" / "derived" / "dft_fukui_condensed" / uuid.uuid4().hex[:12]
    output_dir.mkdir(parents=True, exist_ok=False)
    csv_path = output_dir / "condensed_fukui.csv"
    summary_path = output_dir / "fukui_summary.json"
    columns = (
        "atom_index", "element", "q_neutral_n", "q_cation_n_minus_1",
        "q_anion_n_plus_1", "fukui_plus", "fukui_minus", "fukui_zero",
    )
    _write_csv(csv_path, columns, [
        tuple(row[column] for column in columns) for row in output_rows
    ])
    top_plus = sorted(
        (row for row in output_rows if row["fukui_plus"] is not None),
        key=lambda row: (-row["fukui_plus"], row["atom_index"]),
    )
    top_minus = sorted(
        (row for row in output_rows if row["fukui_minus"] is not None),
        key=lambda row: (-row["fukui_minus"], row["atom_index"]),
    )
    source_hashes = {
        artifact_id: str(record.get("sha256", "")).lower()
        for artifact_id, record in zip(source_ids, source_records)
    }
    summary = {
        "schema_version": "1.0.0",
        "operation_id": "dft.fukui.analysis",
        "operation_version": OPERATION_VERSION,
        "status": "completed",
        "mode": "condensed_atomic_charges",
        "charge_sign_convention": "net_charge_q = Z - N_elec",
        "formulas": {
            "fukui_plus": "q_k(N) - q_k(N+1)",
            "fukui_minus": "q_k(N-1) - q_k(N)",
            "fukui_zero": "0.5 * (fukui_plus + fukui_minus)",
        },
        "atom_count": len(output_rows),
        "top_fukui_plus_sites": top_plus,
        "top_fukui_minus_sites": top_minus,
        "source_artifacts": [
            {"artifact_id": item, "sha256": source_hashes[item]} for item in source_ids
        ],
        "derived_file_sha256": {
            "condensed_fukui.csv": _sha256(csv_path),
        },
        "limitations": [
            "Atom identity is matched by exact atom_index and element sequence; no remapping is attempted.",
            "External populations are accepted only when their state record declares validated=true.",
        ],
    }
    _write_json(summary_path, summary)
    descriptors = [
        _register_output(
            root, csv_path, source_ids, "dft.fukui.analysis",
            format_id="csv_table",
            provenance={"charge_sign_convention": "net_charge_q = Z - N_elec"},
        ),
        _register_output(
            root, summary_path, source_ids, "dft.fukui.analysis",
            format_id="json_records",
            provenance={"source_sha256": source_hashes},
        ),
    ]
    analysis = create_dft_analysis_run_from_project(
        project_root=str(root),
        input_artifact_ids=source_ids,
        output_artifacts=descriptors,
        operation_id="dft.fukui.analysis",
        operation_version=OPERATION_VERSION,
        parameters={"mode": "condensed_atomic_charges"},
        software={"data-analysis": "0.3.0"},
        status="completed",
        qc_status="passed",
        units={"atomic_charge": "e", "condensed_fukui": "dimensionless"},
        assumptions=[
            "Atomic charges use the explicit net-charge convention q=Z-N_elec.",
            "All states share exactly the same atom indices and element sequence.",
        ],
    )
    summary["analysis_run_id"] = analysis["analysis_run"]["analysis_run_id"]
    summary["analysis_run_path"] = analysis["record_path"]
    return {
        "mode": "condensed_atomic_charges",
        "result": summary,
        "outputs": descriptors,
        "output_artifacts": descriptors,
        "analysis_run_id": analysis["analysis_run"]["analysis_run_id"],
        "analysis_run_path": analysis["record_path"],
    }


def run_fukui_analysis(**parameters: Any) -> dict[str, Any]:
    """Calculate real-space and/or condensed Fukui functions from frozen N±1 states."""
    if not parameters.get("project_root"):
        raise ValueError("dft.fukui.analysis requires project_root")
    entries = _fukui_state_entries(parameters)
    cube_result = _run_fukui_cube_analysis(parameters, entries)
    condensed_result = _run_condensed_fukui_analysis(parameters, entries)
    if cube_result is None and condensed_result is None:
        raise ValueError(
            "dft.fukui.analysis requires registered state Cube Artifacts or validated "
            "condensed charge tables under fukui_states"
        )
    results = [item for item in (cube_result, condensed_result) if item is not None]
    outputs = [artifact for item in results for artifact in item["output_artifacts"]]
    return {
        "status": "completed",
        "operation_id": "dft.fukui.analysis",
        "operation_version": OPERATION_VERSION,
        "result": {item["mode"]: item["result"] for item in results},
        "outputs": outputs,
        "output_artifacts": outputs,
        "analysis_run_ids": [item["analysis_run_id"] for item in results],
    }


_MOLDEN_PERIODIC_SYMBOLS = (
    "H He Li Be B C N O F Ne Na Mg Al Si P S Cl Ar K Ca Sc Ti V Cr Mn Fe Co Ni "
    "Cu Zn Ga Ge As Se Br Kr Rb Sr Y Zr Nb Mo Tc Ru Rh Pd Ag Cd In Sn Sb Te I Xe "
    "Cs Ba La Ce Pr Nd Pm Sm Eu Gd Tb Dy Ho Er Tm Yb Lu Hf Ta W Re Os Ir Pt Au Hg "
    "Tl Pb Bi Po At Rn Fr Ra Ac Th Pa U Np Pu Am Cm Bk Cf Es Fm Md No Lr Rf Db Sg "
    "Bh Hs Mt Ds Rg Cn Nh Fl Mc Lv Ts Og"
).split()
_MOLDEN_ATOMIC_NUMBERS = {symbol: index for index, symbol in enumerate(_MOLDEN_PERIODIC_SYMBOLS, start=1)}


def _molden_numeric_charge(token: str) -> float:
    value = token.strip()
    if value.casefold().startswith("q"):
        value = value[1:]
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("Molden atom nuclear/effective charge must be finite")
    return number


def _effective_charge_map(value: Any) -> dict[str, float]:
    result: dict[str, float] = {}
    if isinstance(value, Mapping):
        for key, item in value.items():
            if isinstance(item, Mapping):
                item = item.get("effective_core_charge", item.get("q", item.get("charge")))
            if item is not None:
                symbol = str(key)
                result[symbol[0].upper() + symbol[1:].lower()] = _molden_numeric_charge(str(item))
    elif isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
        for item in value:
            if not isinstance(item, Mapping):
                continue
            symbol = item.get("element", item.get("symbol"))
            charge = item.get("effective_core_charge", item.get("q", item.get("charge")))
            if symbol and charge is not None:
                key = str(symbol)
                result[key[0].upper() + key[1:].lower()] = _molden_numeric_charge(str(charge))
    return result


def validate_cp2k_gth_molden(
    path: str | Path,
    *,
    effective_core_charges: Any = None,
    pseudopotential_family: str = "GTH",
    expected_total_valence_electrons: float | None = None,
    molecular_charge: float = 0.0,
    electron_count_tolerance: float = 0.05,
) -> dict[str, Any]:
    """Pure-Python audit of CP2K Molden atom charges and MO occupation conservation."""
    molden_path = Path(path)
    if not molden_path.is_file() or molden_path.is_symlink():
        raise FileNotFoundError(f"Molden input is not a regular file: {molden_path}")
    if not math.isfinite(float(molecular_charge)):
        raise ValueError("molecular_charge must be finite")
    if not math.isfinite(float(electron_count_tolerance)) or electron_count_tolerance < 0:
        raise ValueError("electron_count_tolerance must be finite and non-negative")
    text = molden_path.read_text(encoding="utf-8", errors="replace")
    lines = text.splitlines()
    section = ""
    atoms: list[dict[str, Any]] = []
    occupations: list[float] = []
    for line in lines:
        stripped = line.strip()
        section_match = re.match(r"^\[([^\]]+)\]", stripped)
        if section_match:
            section = section_match.group(1).strip().casefold()
            continue
        if section == "atoms":
            tokens = stripped.split()
            if len(tokens) < 6 or stripped.startswith(("#", ";")):
                continue
            symbol_token = tokens[0]
            symbol = symbol_token[0].upper() + symbol_token[1:].lower()
            if symbol not in _MOLDEN_ATOMIC_NUMBERS:
                raise ValueError(f"unrecognized element symbol in Molden [Atoms]: {symbol_token!r}")
            try:
                atom_index = int(tokens[1])
                q_column = _molden_numeric_charge(tokens[2])
                coordinates = [float(item) for item in tokens[3:6]]
            except (TypeError, ValueError) as exc:
                raise ValueError(f"invalid CP2K Molden [Atoms] record: {stripped!r}") from exc
            if atom_index < 1 or not all(math.isfinite(item) for item in coordinates):
                raise ValueError(f"invalid CP2K Molden atom index/coordinates: {stripped!r}")
            atoms.append({
                "atom_index": atom_index,
                "element": symbol,
                "molden_q_column": q_column,
            })
        elif section == "mo":
            match = re.match(r"^\s*Occup\s*=\s*([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[Ee][+-]?\d+)?)", line, re.I)
            if match:
                value = float(match.group(1))
                if not math.isfinite(value) or value < -1.0e-10:
                    raise ValueError("Molden [MO] contains an invalid occupation")
                occupations.append(max(0.0, value))
    if not atoms:
        raise ValueError("CP2K Molden file contains no parseable [Atoms] records")
    if len({atom["atom_index"] for atom in atoms}) != len(atoms):
        raise ValueError("CP2K Molden [Atoms] contains duplicate atom indices")
    atoms.sort(key=lambda item: item["atom_index"])
    q_map = _effective_charge_map(effective_core_charges)
    family = str(pseudopotential_family or "").strip()
    is_gth_family = "gth" in family.casefold()
    mismatches: list[dict[str, Any]] = []
    risks: list[dict[str, Any]] = []
    effective_values: list[float] = []
    any_valence_only = False
    for atom in atoms:
        symbol = atom["element"]
        atomic_number = float(_MOLDEN_ATOMIC_NUMBERS[symbol])
        q_value = float(atom["molden_q_column"])
        expected_q = q_map.get(symbol)
        if expected_q is None and is_gth_family:
            mismatches.append({
                "atom_index": atom["atom_index"],
                "element": symbol,
                "observed_q": q_value,
                "expected_gth_q": None,
                "error": "effective_core_charges has no entry for this element",
            })
            risks.append({
                "atom_index": atom["atom_index"],
                "element": symbol,
                "warning": "GTH effective core charge is missing for this element; no charge-column reconciliation is possible",
            })
        elif expected_q is not None and abs(q_value - expected_q) > 1.0e-3:
            mismatches.append({
                "atom_index": atom["atom_index"],
                "element": symbol,
                "observed_q": q_value,
                "expected_gth_q": expected_q,
            })
            if abs(q_value - atomic_number) <= 1.0e-3 and abs(expected_q - atomic_number) > 1.0e-3:
                risks.append({
                    "atom_index": atom["atom_index"],
                    "element": symbol,
                    "warning": "atomic number appears in the Molden q column where GTH effective core charge was expected",
                })
        effective_values.append(expected_q if expected_q is not None else q_value)
        if q_value < atomic_number - 1.0e-3:
            any_valence_only = True
    if is_gth_family and not q_map:
        risks.append({
            "warning": "effective_core_charges metadata is missing; Molden q values cannot be cross-checked against the handoff contract",
        })
    gth_valence_only = bool(is_gth_family and any_valence_only)
    occupied_electrons = float(sum(occupations)) if occupations else None
    if expected_total_valence_electrons is None and effective_values:
        expected_total_valence_electrons = sum(effective_values) - float(molecular_charge)
    expected = (
        float(expected_total_valence_electrons)
        if expected_total_valence_electrons is not None else None
    )
    if expected is not None and (not math.isfinite(expected) or expected < 0):
        raise ValueError("expected_total_valence_electrons must be finite and non-negative")
    mismatch: bool | None = None
    difference: float | None = None
    if occupied_electrons is not None and expected is not None:
        difference = occupied_electrons - expected
        mismatch = abs(difference) > float(electron_count_tolerance)
    if gth_valence_only:
        trust = "UNVERIFIED_GTH_VALENCE_ONLY"
        recommended = "CP2K_NATIVE_HIRSHFELD"
        reliability = "UNVERIFIED_GTH_VALENCE_ONLY"
    elif mismatches:
        trust = "ELEMENT_OR_EFFECTIVE_CHARGE_MISMATCH"
        recommended = "CP2K_NATIVE_HIRSHFELD"
        reliability = "ELEMENT_CLASSIFICATION_UNVERIFIED"
    else:
        trust = "NOT_APPLICABLE"
        recommended = "METHOD_SPECIFIC_VALIDATION_REQUIRED"
        reliability = "MOLDEN_ATOM_CHARGES_RECONCILED"
    return {
        "schema_version": "1.0.0",
        "molden_sha256": _sha256(molden_path),
        "pseudopotential_family": family,
        "gth_valence_only": gth_valence_only,
        "atom_count": len(atoms),
        "atoms": atoms,
        "effective_core_charges": q_map,
        "effective_charge_mismatches": mismatches,
        "element_classification_risks": risks,
        "mo_occupied_electrons": occupied_electrons,
        "expected_total_valence_electrons": expected,
        "electron_count_difference_e": difference,
        "electron_count_tolerance_e": float(electron_count_tolerance),
        "electron_count_mismatch": mismatch,
        "charge_population_reliability": reliability,
        "recommended_primary_charge_method": recommended,
        "cm5_adch_trust_status": trust,
        "status": "blocked" if mismatches or mismatch is True else "audited",
        "limitations": [
            "Molden [Atoms] q values are interpreted as the CP2K GTH effective valence charges when the handoff metadata reconciles them.",
            "MO occupation conservation is checked only when [MO] Occup records are present.",
            "A GTH valence-only wavefunction does not establish CM5/ADCH free-atom reference-density reliability.",
        ],
    }


def _run_multiwfn_bond_order(
    molden_path: Path,
    method: str,
    executable: str,
    timeout_seconds: float,
) -> dict[str, Any]:
    """Run one pinned Multiwfn menu through the repository's verified runner."""
    sequences = {
        "mayer": ["9", "1", "n", "0"],
        "fuzzy": ["9", "7", "n", "0"],
    }
    if method not in sequences:
        raise ValueError(f"unsupported Multiwfn bond-order method: {method!r}")
    from .chem_scitoolkit_operations import _load_chem_scitoolkit

    modules = _load_chem_scitoolkit()
    runner = modules["multiwfn"].MultiwfnRunner(executable or None)
    if not runner.executable_path:
        return {
            "status": "unavailable",
            "returncode": None,
            "stdout": "",
            "stderr": "Multiwfn executable was not found by the pinned Multiwfn runner",
        }
    result = runner.run_commands(
        input_file=molden_path,
        commands=sequences[method],
        timeout_sec=max(1, int(math.ceil(timeout_seconds))),
    )
    return {
        "status": result.get("status", "error"),
        "returncode": result.get("returncode"),
        "stdout": result.get("stdout") or "",
        "stderr": result.get("stderr") or result.get("message") or "",
        "executable_path": str(runner.executable_path),
    }


def parse_multiwfn_bond_order_output(output: str) -> list[dict[str, Any]]:
    """Parse a primary bond-order table, preferring open-shell Alpha/Beta/Total rows."""
    number = r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[Ee][+-]?\d+)?"
    pattern = re.compile(
        r"^\s*(?:#\s*)?(?:\d+\s*:\s*)?"
        r"(?P<atom_i>\d+)\s*\(\s*(?P<element_i>[A-Za-z]{1,2})\s*\)\s*"
        r"(?P<atom_j>\d+)\s*\(\s*(?P<element_j>[A-Za-z]{1,2})\s*\)\s*"
        rf"(?:Alpha\s*:\s*(?P<alpha>{number})\s+"
        rf"Beta\s*:\s*(?P<beta>{number})\s+"
        rf"Total\s*:\s*(?P<total>{number})|(?P<value>{number}))\s*$",
        re.MULTILINE | re.IGNORECASE,
    )
    primary_output = output
    matched_rows = list(pattern.finditer(output))
    first_open_shell = next(
        (match.start() for match in matched_rows if match.group("total") is not None),
        None,
    )
    if first_open_shell is not None:
        mixed_marker = re.search(
            r"mixed\s+alpha\s*&\s*beta",
            output[first_open_shell:],
            flags=re.IGNORECASE,
        )
        if mixed_marker is not None:
            # Multiwfn 3.8 dev can append a second, total-only summary table
            # for the same atom pairs. It is not the authoritative spin-resolved
            # table and must not be merged into the primary open-shell result.
            primary_output = output[:first_open_shell + mixed_marker.start()]

    parsed: dict[tuple[int, int], dict[str, Any]] = {}
    for match in pattern.finditer(primary_output):
        atom_i = int(match.group("atom_i"))
        atom_j = int(match.group("atom_j"))
        if atom_i < 1 or atom_j < 1 or atom_i == atom_j:
            raise ValueError("Multiwfn emitted an invalid bond-order atom pair")
        element_i = match.group("element_i").capitalize()
        element_j = match.group("element_j").capitalize()
        if match.group("total") is not None:
            alpha = float(match.group("alpha"))
            beta = float(match.group("beta"))
            total = float(match.group("total"))
            value = total
            values = (alpha, beta, total)
        else:
            value = float(match.group("value"))
            values = (value,)
        if not all(math.isfinite(item) for item in values):
            raise ValueError("Multiwfn emitted a non-finite bond-order value")
        if atom_i > atom_j:
            atom_i, atom_j = atom_j, atom_i
            element_i, element_j = element_j, element_i
        key = (atom_i, atom_j)
        row = {
            "atom_i": atom_i,
            "element_i": element_i,
            "atom_j": atom_j,
            "element_j": element_j,
            "bond_order": value,
        }
        if match.group("total") is not None:
            row.update({
                "alpha_bond_order": alpha,
                "beta_bond_order": beta,
                "total_bond_order": total,
            })
        if key in parsed and parsed[key] != row:
            raise ValueError(f"Multiwfn output contains conflicting duplicate bond pair {key}")
        parsed[key] = row
    if not parsed:
        raise ValueError("no pairwise Mayer/Fuzzy bond-order rows were found in Multiwfn output")
    return [parsed[key] for key in sorted(parsed)]

def _normalize_requested_atom_pairs(value: Any) -> set[tuple[int, int]] | None:
    if value is None:
        return None
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)):
        raise ValueError("atom_pairs must be a sequence of two-index pairs")
    result: set[tuple[int, int]] = set()
    for pair in value:
        if not isinstance(pair, Sequence) or isinstance(pair, (str, bytes)) or len(pair) != 2:
            raise ValueError("each atom_pairs entry must contain exactly two atom indices")
        try:
            first, second = int(pair[0]), int(pair[1])
        except (TypeError, ValueError) as exc:
            raise ValueError("atom_pairs indices must be integers") from exc
        if first < 1 or second < 1 or first == second:
            raise ValueError("atom_pairs indices must be distinct positive integers")
        result.add(tuple(sorted((first, second))))
    if not result:
        raise ValueError("atom_pairs cannot be empty when supplied")
    return result


def _validate_optional_multiwfn_charge_table(
    rows: Any,
    *,
    method: str,
    molden_audit: Mapping[str, Any],
    expected_total_charge: float,
    tolerance: float = 0.05,
) -> dict[str, Any]:
    if not isinstance(rows, Sequence) or isinstance(rows, (str, bytes)) or not rows:
        raise ValueError(f"{method} charge output requires a non-empty validated atom table")
    atom_elements = {
        int(item["atom_index"]): str(item["element"])
        for item in molden_audit["atoms"]
    }
    total = 0.0
    checked = 0
    for row in rows:
        if not isinstance(row, Mapping):
            raise ValueError(f"{method} charge table rows must be mappings")
        index = int(row.get("atom_index", row.get("index", 0)))
        element = str(row.get("element", row.get("symbol", ""))).capitalize()
        charge = float(row.get("net_charge", row.get("charge")))
        if index not in atom_elements or atom_elements[index] != element:
            raise ValueError(
                f"{method} element/atom-index classification mismatch at atom {index}: "
                f"{element!r} != {atom_elements.get(index)!r}"
            )
        if not math.isfinite(charge):
            raise ValueError(f"{method} contains a non-finite atomic charge")
        total += charge
        checked += 1
    if checked != len(atom_elements):
        raise ValueError(f"{method} charge table atom count does not match the Molden [Atoms] section")
    deviation = total - expected_total_charge
    if abs(deviation) > tolerance:
        raise ValueError(
            f"{method} total charge conservation failed: deviation={deviation:.6g} e "
            f"exceeds {tolerance:.6g} e"
        )
    return {
        "method": method,
        "atom_count": checked,
        "sum_net_charge_e": total,
        "expected_total_charge_e": expected_total_charge,
        "total_charge_deviation_e": deviation,
        "tolerance_e": tolerance,
        "charge_conservation": "passed",
    }


def run_multiwfn_bond_order(**parameters: Any) -> dict[str, Any]:
    """Run Multiwfn Mayer and Fuzzy bond orders after auditing the registered Molden input."""
    import shutil

    if not parameters.get("project_root"):
        raise ValueError("dft.multiwfn.bond_order requires project_root")
    root = Path(parameters["project_root"]).expanduser().resolve()
    handoff = _handoff_payload(parameters)
    molden_meta = parameters.get("molden")
    if not isinstance(molden_meta, Mapping):
        molden_meta = handoff.get("molden") if isinstance(handoff.get("molden"), Mapping) else {}
    artifact_id = (
        parameters.get("molden_artifact_id")
        or molden_meta.get("artifact_id")
        or parameters.get("artifact_id")
    )
    if not artifact_id:
        raw_ids = parameters.get("artifact_ids") or parameters.get("input_artifact_ids")
        if isinstance(raw_ids, Sequence) and not isinstance(raw_ids, (str, bytes)) and len(raw_ids) == 1:
            artifact_id = raw_ids[0]
    if not artifact_id:
        declared_path = molden_meta.get("path")
        declared_sha = molden_meta.get("sha256")
        if not declared_path or not declared_sha:
            raise ValueError(
                "dft.multiwfn.bond_order requires a registered Molden Artifact ID or "
                "handoff molden.path and molden.sha256"
            )
        candidate_path = Path(str(declared_path)).expanduser()
        if not candidate_path.is_absolute():
            candidate_path = root / candidate_path
        if not candidate_path.is_file() or candidate_path.is_symlink():
            raise FileNotFoundError("handoff molden.path is not a regular local file")
        if _sha256(candidate_path).casefold() != str(declared_sha).casefold():
            raise ValueError("handoff molden.sha256 does not match molden.path")
        from .register import register_inputs
        registered = register_inputs(
            root,
            candidate_path,
            source_class="computational_output",
            format_id="molden",
            provenance={
                "pseudopotential_family": molden_meta.get("pseudopotential_family"),
                "effective_core_charges": molden_meta.get("effective_core_charges"),
                "molden_sha256": str(declared_sha).casefold(),
            },
        )
        artifact_id = registered["artifact_ids"][0]
    source_ids, records, paths = _resolve_inputs(root, [str(artifact_id)])
    record, molden_path = records[0], paths[0]
    if record.get("format_id") not in {"molden", "cp2k_molden"} and molden_path.suffix.casefold() != ".molden":
        raise ValueError("bond-order input must be registered as Molden or have a .molden suffix")
    actual_sha = _sha256(molden_path)
    declared_sha = molden_meta.get("sha256") or _metadata_value(record, ("molden_sha256", "sha256"))
    if declared_sha and str(declared_sha).casefold() != actual_sha.casefold():
        raise ValueError("electronic_properties_handoff.molden.sha256 does not match the registered Molden bytes")
    declared_path = molden_meta.get("path")
    if declared_path:
        original_path = Path(str(declared_path)).expanduser()
        if not original_path.is_absolute():
            original_path = root / original_path
        if original_path.is_file() and _sha256(original_path).casefold() != actual_sha.casefold():
            raise ValueError("handoff molden.path and registered Molden Artifact identify different bytes")
    artifact_sha = str(record.get("sha256", "")).casefold()
    if artifact_sha != actual_sha.casefold():
        raise ValueError("registered Molden Artifact SHA-256 changed before Multiwfn execution")

    effective_core_charges = (
        molden_meta.get("effective_core_charges")
        or _metadata_value(record, ("effective_core_charges",))
    )
    pseudopotential_family = (
        molden_meta.get("pseudopotential_family")
        or _metadata_value(record, ("pseudopotential_family",))
    )
    if not pseudopotential_family or "gth" not in str(pseudopotential_family).casefold():
        raise ValueError("CP2K GTH bond-order analysis requires molden.pseudopotential_family identifying GTH")
    if not isinstance(effective_core_charges, (Mapping, Sequence)) or isinstance(
        effective_core_charges, (str, bytes)
    ) or not effective_core_charges:
        raise ValueError("CP2K GTH bond-order analysis requires molden.effective_core_charges")
    molden_audit = validate_cp2k_gth_molden(
        molden_path,
        effective_core_charges=effective_core_charges,
        pseudopotential_family=str(pseudopotential_family),
        expected_total_valence_electrons=parameters.get("expected_total_valence_electrons"),
        molecular_charge=float(parameters.get("molecular_charge", 0.0)),
        electron_count_tolerance=float(parameters.get("electron_count_tolerance", 0.05)),
    )
    if molden_audit["effective_charge_mismatches"]:
        raise ValueError(
            "CP2K GTH Molden q column does not match effective_core_charges; "
            "element classification risk blocks Multiwfn"
        )
    if molden_audit["electron_count_mismatch"] is None:
        raise ValueError("Molden [MO] Occup data or expected valence-electron count is unavailable")
    if molden_audit["electron_count_mismatch"] is True:
        raise ValueError(
            "Molden electron_count_mismatch: MO Occup sum differs from expected valence electrons"
        )
    if any("atomic number appears" in item.get("warning", "") for item in molden_audit["element_classification_risks"]):
        raise ValueError("Molden [Atoms] q column appears to contain atomic numbers instead of GTH q values")

    requested_charge_methods = parameters.get("charge_analysis_methods") or []
    if isinstance(requested_charge_methods, str):
        requested_charge_methods = [requested_charge_methods]
    requested_charge_methods = {
        str(item).strip().casefold() for item in requested_charge_methods
    }
    if parameters.get("request_cm5") is True:
        requested_charge_methods.add("cm5")
    if parameters.get("request_adch") is True:
        requested_charge_methods.add("adch")
    charge_checks: dict[str, Any] = {}
    if requested_charge_methods & {"cm5", "adch"}:
        total_charge = parameters.get("expected_total_charge", parameters.get("molecular_charge"))
        if total_charge is None:
            raise ValueError("CM5/ADCH audit requires an explicit expected_total_charge")
        for method in sorted(requested_charge_methods & {"cm5", "adch"}):
            charge_rows = parameters.get(f"{method}_charges")
            if charge_rows is not None:
                charge_checks[method] = _validate_optional_multiwfn_charge_table(
                    charge_rows,
                    method=method.upper(),
                    molden_audit=molden_audit,
                    expected_total_charge=float(total_charge),
                    tolerance=float(parameters.get("charge_conservation_tolerance", 0.05)),
                )
            else:
                charge_checks[method] = {
                    "status": "not_generated_by_bond_order_operation",
                    "trust_status": molden_audit["cm5_adch_trust_status"],
                }

    executable = parameters.get("multiwfn_path") or shutil.which("Multiwfn") or shutil.which("multiwfn")
    timeout_seconds = float(parameters.get("timeout_seconds", 300.0))
    if not math.isfinite(timeout_seconds) or timeout_seconds <= 0:
        raise ValueError("timeout_seconds must be finite and greater than zero")
    output_dir = root / "data" / "derived" / "dft_multiwfn_bond_order" / uuid.uuid4().hex[:12]
    output_dir.mkdir(parents=True, exist_ok=False)
    work_input = output_dir / molden_path.name
    shutil.copy2(molden_path, work_input)

    parsed_methods: dict[str, list[dict[str, Any]]] = {}
    for method in ("mayer", "fuzzy"):
        executed = _run_multiwfn_bond_order(
            work_input, method, str(executable or ""), timeout_seconds
        )
        message = str(executed.get("stderr") or "")
        if executed.get("status") == "unavailable":
            return {
                "status": "unavailable",
                "operation_id": "dft.multiwfn.bond_order",
                "reason": "multiwfn_executable_unavailable",
                "message": message or "Multiwfn executable was not found; Molden preflight completed without running bond-order analysis.",
                "molden_audit": molden_audit,
            }
        if executed.get("status") != "success" or executed.get("returncode", 0) != 0:
            raise RuntimeError(
                message or f"Multiwfn {method} bond-order calculation failed: {executed.get('status')}"
            )
        stdout = str(executed.get("stdout") or "")
        parsed_methods[method] = parse_multiwfn_bond_order_output(stdout)

    method_maps = {
        method: {
            (row["atom_i"], row["atom_j"]): row
            for row in rows
        }
        for method, rows in parsed_methods.items()
    }
    requested_pairs = _normalize_requested_atom_pairs(parameters.get("atom_pairs"))
    if requested_pairs is not None:
        missing = {
            method: sorted(requested_pairs - set(method_maps[method]))
            for method in method_maps
        }
        if any(missing.values()):
            raise ValueError(f"requested atom pairs are missing from Multiwfn output: {missing}")
        selected_pairs = requested_pairs
    else:
        threshold = float(parameters.get("bond_order_threshold", 0.05))
        if not math.isfinite(threshold) or threshold < 0:
            raise ValueError("bond_order_threshold must be finite and non-negative")
        selected_pairs = {
            pair
            for pair in set(method_maps["mayer"]) | set(method_maps["fuzzy"])
            if max(
                abs(method_maps["mayer"].get(pair, {}).get("bond_order", 0.0)),
                abs(method_maps["fuzzy"].get(pair, {}).get("bond_order", 0.0)),
            ) >= threshold
        }
    if not selected_pairs:
        raise ValueError("no Mayer/Fuzzy atom pairs satisfy the requested selection")
    rows: list[dict[str, Any]] = []
    for atom_i, atom_j in sorted(selected_pairs):
        mayer = method_maps["mayer"].get((atom_i, atom_j))
        fuzzy = method_maps["fuzzy"].get((atom_i, atom_j))
        reference = mayer or fuzzy
        if mayer and fuzzy and (
            mayer["element_i"] != fuzzy["element_i"]
            or mayer["element_j"] != fuzzy["element_j"]
        ):
            raise ValueError(f"Multiwfn element labels disagree for bond pair {(atom_i, atom_j)}")
        rows.append({
            "atom_i": atom_i,
            "element_i": reference["element_i"],
            "atom_j": atom_j,
            "element_j": reference["element_j"],
            "mayer_bond_order": mayer["bond_order"] if mayer else None,
            "fuzzy_bond_order": fuzzy["bond_order"] if fuzzy else None,
        })

    csv_path = output_dir / "bond_orders.csv"
    summary_path = output_dir / "bond_orders_summary.json"
    columns = (
        "atom_i", "element_i", "atom_j", "element_j",
        "mayer_bond_order", "fuzzy_bond_order",
    )
    _write_csv(csv_path, columns, [tuple(row[column] for column in columns) for row in rows])
    summary = {
        "schema_version": "1.0.0",
        "operation_id": "dft.multiwfn.bond_order",
        "operation_version": OPERATION_VERSION,
        "status": "completed",
        "methods": ["Mayer", "Fuzzy"],
        "selected_pair_count": len(rows),
        "selection": {
            "atom_pairs": sorted([list(pair) for pair in requested_pairs]) if requested_pairs is not None else None,
            "bond_order_threshold": parameters.get("bond_order_threshold", 0.05),
        },
        "source_molden": {
            "artifact_id": source_ids[0],
            "sha256": actual_sha,
            "pseudopotential_family": pseudopotential_family,
        },
        "gth_molden_preflight": molden_audit,
        "cm5_adch_charge_checks": charge_checks,
        "charge_population_reliability": molden_audit["charge_population_reliability"],
        "recommended_primary_charge_method": molden_audit["recommended_primary_charge_method"],
        "cm5_adch_trust_status": molden_audit["cm5_adch_trust_status"],
        "derived_file_sha256": {"bond_orders.csv": _sha256(csv_path)},
        "limitations": [
            "Mayer and Fuzzy bond orders are reported from Multiwfn stdout; no charge population is inferred from bond-order values.",
            "CM5/ADCH results are not generated by this operation; supplied charge tables are checked only for atom identity and total-charge conservation.",
            "GTH valence-only Molden data leaves CM5/ADCH reliability unverified; CP2K native &HIRSHFELD is the recommended primary charge method.",
        ],
    }
    _write_json(summary_path, summary)
    descriptors = [
        _register_output(
            root, csv_path, source_ids, "dft.multiwfn.bond_order",
            format_id="csv_table",
            provenance={"source_molden_sha256": actual_sha, "methods": ["Mayer", "Fuzzy"]},
        ),
        _register_output(
            root, summary_path, source_ids, "dft.multiwfn.bond_order",
            format_id="json_records",
            provenance={"source_molden_sha256": actual_sha, "gth_molden_preflight": molden_audit},
        ),
    ]
    analysis = create_dft_analysis_run_from_project(
        project_root=str(root),
        input_artifact_ids=source_ids,
        output_artifacts=descriptors,
        operation_id="dft.multiwfn.bond_order",
        operation_version=OPERATION_VERSION,
        parameters={
            "atom_pairs": parameters.get("atom_pairs"),
            "bond_order_threshold": parameters.get("bond_order_threshold", 0.05),
            "charge_analysis_methods": sorted(requested_charge_methods),
        },
        software={"data-analysis": "0.3.0", "Multiwfn": str(
            parameters.get("multiwfn_path") or executable or "resolved_by_pinned_runner"
        )},
        status="completed",
        qc_status="passed_with_warnings" if molden_audit["gth_valence_only"] else "passed",
        warnings=(
            ["CM5/ADCH trust is unverified for GTH valence-only Molden data."]
            if molden_audit["gth_valence_only"] else []
        ),
        units={"bond_order": "dimensionless", "charge": "e"},
        assumptions=[
            "The Molden Artifact is hash-verified and was produced from the declared pseudopotential family.",
            "Mayer and Fuzzy menu outputs were parsed independently and matched by atom-index pair.",
        ],
    )
    summary["analysis_run_id"] = analysis["analysis_run"]["analysis_run_id"]
    summary["analysis_run_path"] = analysis["record_path"]
    return {
        "status": "completed",
        "operation_id": "dft.multiwfn.bond_order",
        "operation_version": OPERATION_VERSION,
        "result": summary,
        "outputs": descriptors,
        "output_artifacts": descriptors,
        "analysis_run_id": analysis["analysis_run"]["analysis_run_id"],
        "analysis_run_path": analysis["record_path"],
        "evidence": {
            "source_artifact_ids": source_ids,
            "source_sha256": [actual_sha],
            "derived_artifact_ids": [item["artifact_id"] for item in descriptors],
            "derived_sha256": [item["sha256"] for item in descriptors],
        },
    }
