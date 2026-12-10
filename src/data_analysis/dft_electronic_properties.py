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
    area = float(np.trapz(y, x))
    if not math.isfinite(area) or area <= 1.0e-14:
        return {
            "center_ev": None,
            "width_ev": None,
            "occupation_e": 0.0,
            "integrated_d_states": area,
        }
    first = float(np.trapz(x * y, x))
    center = first / area
    variance = max(0.0, float(np.trapz(((x - center) ** 2) * y, x) / area))
    occupied_mask = x <= 0.0
    occupation = (
        float(np.trapz(y[occupied_mask], x[occupied_mask]))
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
