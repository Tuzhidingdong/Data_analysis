"""Registry-backed MD operations that delegate scientific algorithms to maintained libraries."""
from __future__ import annotations

import hashlib
import importlib.metadata
import importlib.util
import json
import math
import re
import uuid
from pathlib import Path
from typing import Any, Mapping, Sequence

from . import __version__ as DATA_ANALYSIS_VERSION
from .analysis_run_store import create_analysis_run_from_project
from .dft_provenance import persist_dft_analysis_run
from .artifact_store import register_derived_artifact, resolve_artifact_path
from .inventory import detect_format, sha256_file
from .md_readers import CHEM_SCI_TOOLKIT_SOURCE_SHA, md_reader_capabilities
from .cp2k_md_metadata import CP2KMetadataError, resolve_cp2k_md_metadata

_REGISTRY_DIR = Path(__file__).resolve().parents[2] / "registries"
_OPERATION_VERSION = "1.0.0"
_ALLOWED_MSD_TYPES = {"xyz", "xy", "yz", "xz", "x", "y", "z"}


class MDBlocker(RuntimeError):
    """A typed, fail-closed blocker for an MD operation."""

    def __init__(self, code: str, message: str, *, details: Mapping[str, Any] | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = dict(details or {})


def _load_operations_registry() -> dict[str, Any]:
    path = _REGISTRY_DIR / "operations.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict) or not isinstance(payload.get("operations"), list):
        raise ValueError(f"invalid operation registry: {path}")
    return payload


def _distribution_version(name: str) -> str:
    try:
        return importlib.metadata.version(name)
    except importlib.metadata.PackageNotFoundError:
        return "not-installed"


def _module_available(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ModuleNotFoundError, ValueError):
        return False


def _canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _required_metadata(operation_id: str) -> list[str]:
    if operation_id in {"md.rdf", "md.msd"}:
        return ["pbc", "cell", "units", "topology"]
    return []


def _required_parameters(operation_id: str) -> list[str]:
    if operation_id == "md.rdf":
        return ["trajectory_artifact_id", "trajectory_role", "selection_a", "selection_b", "range_angstrom"]
    if operation_id == "md.msd":
        return ["trajectory_artifact_id", "trajectory_role", "selection", "msd_type", "time_step_ps", "coordinates_unwrapped"]
    return []


def _registered_input_descriptors(
    project_root: Path,
    supplied: Sequence[Mapping[str, Any]],
    *,
    require_path: bool,
) -> list[dict[str, Any]]:
    if not isinstance(supplied, Sequence) or isinstance(supplied, (str, bytes)) or not supplied:
        raise MDBlocker("INVALID_INPUT_ARTIFACTS", "input_artifacts must be a non-empty sequence of descriptors")
    result: list[dict[str, Any]] = []
    seen: set[str] = set()
    for raw in supplied:
        if not isinstance(raw, Mapping):
            raise MDBlocker("INVALID_INPUT_ARTIFACTS", "each input_artifacts item must be a mapping")
        artifact_id = raw.get("artifact_id")
        if not isinstance(artifact_id, str) or not artifact_id.strip() or artifact_id in seen:
            raise MDBlocker("INVALID_INPUT_ARTIFACTS", "each input requires a unique registered artifact_id")
        seen.add(artifact_id)
        try:
            authoritative_path = resolve_artifact_path(project_root, artifact_id).resolve(strict=True)
            record_path = project_root / "registry" / "artifacts" / f"{artifact_id}.json"
            record = json.loads(record_path.read_text(encoding="utf-8"))
        except (FileNotFoundError, ValueError, OSError, json.JSONDecodeError) as exc:
            raise MDBlocker("ARTIFACT_INTEGRITY_FAILURE", f"cannot resolve registered Artifact {artifact_id}: {exc}") from exc
        if not isinstance(record, dict) or record.get("artifact_id") != artifact_id:
            raise MDBlocker("ARTIFACT_INTEGRITY_FAILURE", f"registered Artifact identity mismatch: {artifact_id}")
        digest = raw.get("sha256")
        registered_digest = record.get("sha256")
        if not isinstance(digest, str) or not re.fullmatch(r"[a-fA-F0-9]{64}", digest):
            raise MDBlocker("ARTIFACT_HASH_REQUIRED", f"input Artifact {artifact_id} requires a SHA-256")
        if not isinstance(registered_digest, str) or digest.lower() != registered_digest.lower():
            raise MDBlocker("ARTIFACT_HASH_MISMATCH", f"supplied SHA-256 does not match registered Artifact {artifact_id}")
        actual_digest = sha256_file(authoritative_path)
        if actual_digest.lower() != digest.lower():
            raise MDBlocker("ARTIFACT_INTEGRITY_FAILURE", f"registered bytes do not match supplied SHA-256: {artifact_id}")
        format_id = raw.get("format_id")
        if not isinstance(format_id, str) or not format_id.strip():
            raise MDBlocker("ARTIFACT_FORMAT_REQUIRED", f"input Artifact {artifact_id} requires an explicit format_id")
        if format_id != record.get("format_id"):
            raise MDBlocker(
                "ARTIFACT_FORMAT_MISMATCH",
                f"supplied format_id {format_id!r} does not match registered format_id {record.get('format_id')!r} for {artifact_id}",
            )
        role = raw.get("role")
        if not isinstance(role, str) or not role.strip():
            raise MDBlocker("ARTIFACT_ROLE_REQUIRED", f"input Artifact {artifact_id} requires an explicit semantic role")
        registered_semantic_role = record.get("semantic_role")
        registered_role = record.get("role") or record.get("artifact_role")
        if registered_semantic_role is not None and str(registered_semantic_role) != role:
            raise MDBlocker("ARTIFACT_ROLE_MISMATCH", f"supplied semantic role does not match registered role for {artifact_id}")
        if registered_semantic_role is None and registered_role in {
            "structure", "optimized_structure", "cp2k_input", "cp2k_output",
            "restart", "energy", "energy_trajectory", "position_trajectory",
            "force_trajectory", "stdout", "stderr",
        } and str(registered_role) != role:
            raise MDBlocker("ARTIFACT_ROLE_MISMATCH", f"supplied semantic role does not match registered role for {artifact_id}")
        direction = raw.get("direction")
        if direction is not None and direction not in {"input", "output"}:
            raise MDBlocker("ARTIFACT_DIRECTION_MISMATCH", f"invalid direction for {artifact_id}")
        if registered_role in {"input", "output"} and direction is not None and registered_role != direction:
            raise MDBlocker("ARTIFACT_DIRECTION_MISMATCH", f"registered direction-like role conflicts with manifest for {artifact_id}")
        registered_direction = record.get("direction")
        if registered_direction is not None and direction is not None and registered_direction != direction:
            raise MDBlocker("ARTIFACT_DIRECTION_MISMATCH", f"registered direction differs from manifest for {artifact_id}")
        actual_size = authoritative_path.stat().st_size
        supplied_size = raw.get("size_bytes")
        registered_size = record.get("size_bytes")
        if supplied_size is not None and (type(supplied_size) is not int or supplied_size != actual_size):
            raise MDBlocker("ARTIFACT_SIZE_MISMATCH", f"manifest size differs from registered bytes for {artifact_id}")
        if registered_size is not None and registered_size != actual_size:
            raise MDBlocker("ARTIFACT_SIZE_MISMATCH", f"registry size differs from registered bytes for {artifact_id}")
        supplied_parents = raw.get("parent_artifact_ids")
        registered_parents = record.get("parent_artifact_ids")
        if supplied_parents is not None and registered_parents is not None and sorted(supplied_parents) != sorted(registered_parents):
            raise MDBlocker("ARTIFACT_LINEAGE_MISMATCH", f"registered parent Artifact IDs differ from manifest for {artifact_id}")
        if require_path and not isinstance(raw.get("path"), (str, Path)):
            raise MDBlocker("ARTIFACT_PATH_REQUIRED", f"input Artifact {artifact_id} requires the consumer-resolved path")
        supplied_path = raw.get("path")
        if supplied_path is not None:
            candidate = Path(supplied_path).expanduser()
            if not candidate.is_absolute():
                candidate = project_root / candidate
            try:
                candidate = candidate.resolve(strict=True)
            except (FileNotFoundError, OSError) as exc:
                raise MDBlocker("ARTIFACT_PATH_MISMATCH", f"supplied path for {artifact_id} cannot be resolved") from exc
            if candidate != authoritative_path:
                raise MDBlocker(
                    "ARTIFACT_PATH_MISMATCH",
                    f"supplied path for {artifact_id} differs from the path resolved by the registered Artifact ID",
                )
        record_provenance = record.get("provenance") if isinstance(record.get("provenance"), Mapping) else {}
        result.append({
            "artifact_id": artifact_id,
            "sha256": actual_digest,
            "format_id": format_id,
            "role": role,
            "path": str(authoritative_path),
            "parent_artifact_ids": list(record.get("parent_artifact_ids", [])),
            "job_reference": raw.get("job_reference"),
            "record_provenance": dict(record_provenance),
            "direction": raw.get("direction"),
            "size_bytes": actual_size,
        })
    return result


def _cell_matrix_matches(left: Sequence[Sequence[float]], right: Sequence[Sequence[float]]) -> bool:
    """Compare raw cell vectors without deriving geometry from them."""
    try:
        import numpy as np
    except ImportError as exc:
        raise MDBlocker("OPTIONAL_TOOL_UNAVAILABLE", "NumPy is required by the installed ASE cell API") from exc
    return bool(np.allclose(np.asarray(left, dtype=float), np.asarray(right, dtype=float), rtol=1e-6, atol=1e-5))


def _cell_dimensions_from_metadata(value: Any) -> tuple[str, list[float], str]:
    """Validate cell orientation with ASE's public Cell.standard_form API."""
    mode = "constant"
    raw = value
    if isinstance(value, Mapping):
        mode = str(value.get("mode", "constant"))
        raw = (
            value.get("dimensions_angstrom")
            or value.get("cell_dimensions_angstrom")
            or value.get("vectors_angstrom")
            or value.get("matrix_angstrom")
            or value.get("vectors")
        )
    if mode != "constant":
        raise MDBlocker("VARIABLE_CELL_UNSUPPORTED", "MD post-processing currently requires an explicitly constant cell")
    if not isinstance(raw, (list, tuple)):
        raise MDBlocker("CELL_METADATA_REQUIRED", "metadata.cell must provide six dimensions or a 3x3 cell-vector matrix")

    if len(raw) == 6 and all(not isinstance(item, (list, tuple)) for item in raw):
        try:
            dimensions = [float(item) for item in raw]
        except (TypeError, ValueError, OverflowError) as exc:
            raise MDBlocker("INVALID_CELL", "metadata.cell dimensions must be six valid numeric cell parameters") from exc
        if not all(math.isfinite(item) for item in dimensions):
            raise MDBlocker("INVALID_CELL", "metadata.cell dimensions must be finite")
        input_form = "six_dimensions_canonical_frame"
    elif len(raw) == 3 and all(isinstance(row, (list, tuple)) and len(row) == 3 for row in raw):
        try:
            import numpy as np
            from ase.cell import Cell
        except (ImportError, ModuleNotFoundError) as exc:
            raise MDBlocker("OPTIONAL_TOOL_UNAVAILABLE", "ASE Cell.standard_form API is required to validate a 3x3 cell orientation") from exc
        try:
            cell = Cell(raw)
        except (TypeError, ValueError, OverflowError) as exc:
            raise MDBlocker("INVALID_CELL", "metadata.cell vectors must form a valid ASE Cell") from exc
        if not np.isfinite(cell.array).all() or np.any(cell.lengths() <= 0):
            raise MDBlocker("INVALID_CELL", "metadata.cell vectors must be finite and have positive lengths")
        try:
            standard_cell, _ = cell.standard_form(form="lower")
        except AttributeError as exc:
            raise MDBlocker(
                "OPTIONAL_TOOL_UNAVAILABLE",
                "installed ASE does not expose Cell.standard_form(form='lower'); upgrade the existing ASE md extra",
            ) from exc
        except ValueError as exc:
            raise MDBlocker("INVALID_CELL", f"ASE could not standardize the supplied cell: {exc}") from exc
        if np.any(np.diag(standard_cell.array) <= 0):
            raise MDBlocker("INVALID_CELL", "metadata.cell must define a right-handed cell supported by MDAnalysis")
        if not _cell_matrix_matches(cell.array, standard_cell.array):
            raise MDBlocker(
                "NONCANONICAL_CELL_ORIENTATION_UNSUPPORTED",
                "ASE Cell.standard_form('lower') identifies a noncanonical Cartesian orientation; "
                "this adapter does not rotate coordinates, so RDF/MSD is blocked before analysis",
            )
        dimensions = [float(item) for item in cell.cellpar()]
        input_form = "three_by_three_vectors_angstrom_canonical_frame"
    else:
        raise MDBlocker("INVALID_CELL", "metadata.cell must be six [a,b,c,alpha,beta,gamma] values or a 3x3 cell-vector matrix")

    if not all(math.isfinite(item) for item in dimensions):
        raise MDBlocker("INVALID_CELL", "metadata.cell dimensions must be finite")
    return mode, dimensions, input_form


def _set_metadata_parameter(effective: dict[str, Any], name: str, value: Any) -> None:
    if name in effective and _canonical(effective[name]) != _canonical(value):
        raise MDBlocker(
            "METADATA_PARAMETER_CONFLICT",
            f"source metadata conflicts with operation parameter {name!r}; no value was silently overwritten",
            details={
                "field": name,
                "operation_parameter_value": effective[name],
                "source_metadata_value": value,
            },
        )
    effective[name] = value


def _merge_source_metadata(
    operation_id: str,
    parameters: Mapping[str, Any],
    metadata: Mapping[str, Any],
    descriptors: Sequence[Mapping[str, str]],
) -> dict[str, Any]:
    """Normalize only documented metadata fields; preserve the original mapping separately."""
    effective = dict(parameters)
    direct_fields = (
        "trajectory_artifact_id", "trajectory_role", "position_unit", "cell_mode",
        "cell_dimensions_angstrom", "pbc", "topology_mode", "topology_artifact_id",
        "topology_atom_mapping", "time_step_ps", "coordinates_unwrapped",
    )
    for field in direct_fields:
        if field in metadata:
            _set_metadata_parameter(effective, field, metadata[field])

    if "pbc" in metadata:
        if not isinstance(metadata["pbc"], (list, tuple)):
            raise MDBlocker("UNSUPPORTED_PBC", "metadata.pbc must be a three-item boolean sequence")
        _set_metadata_parameter(effective, "pbc", list(metadata["pbc"]))

    if "cell" in metadata:
        mode, dimensions, cell_input_form = _cell_dimensions_from_metadata(metadata["cell"])
        _set_metadata_parameter(effective, "cell_mode", mode)
        _set_metadata_parameter(effective, "cell_dimensions_angstrom", dimensions)
        effective["_cell_input_form"] = cell_input_form
    elif "cell_dimensions_angstrom" in effective:
        # Legacy callers may explicitly provide canonical six cell dimensions
        # without the newer cell_mode field. The declared dimensions themselves
        # establish a constant cell; no geometry is inferred or rotated.
        if "cell_mode" not in effective:
            _set_metadata_parameter(effective, "cell_mode", "constant")
        effective["_cell_input_form"] = "six_dimensions_canonical_frame"

    units = metadata.get("units")
    if units is not None:
        if not isinstance(units, Mapping):
            raise MDBlocker("UNITS_REQUIRED", "metadata.units must be a mapping")
        length_unit = units.get("length", units.get("position", units.get("distance")))
        if length_unit is not None:
            _set_metadata_parameter(effective, "position_unit", length_unit)
        if operation_id == "md.msd" and units.get("time") not in (None, "ps", "picosecond", "picoseconds"):
            raise MDBlocker("UNSUPPORTED_TIME_UNITS", "md.msd time_step_ps requires source metadata units.time='ps'")

    topology = metadata.get("topology")
    if topology is not None:
        if not isinstance(topology, Mapping):
            raise MDBlocker("TOPOLOGY_REQUIRED", "metadata.topology must be an explicit mapping")
        mode = topology.get("mode")
        if mode is None and topology.get("atom_order") in {
            "source trajectory order", "trajectory order", "xyz atom labels", "trajectory labels"
        }:
            mode = "xyz_atom_labels"
        if mode is not None:
            _set_metadata_parameter(effective, "topology_mode", mode)
        if topology.get("artifact_id") is not None:
            _set_metadata_parameter(effective, "topology_artifact_id", topology["artifact_id"])
        if topology.get("atom_mapping") is not None:
            _set_metadata_parameter(effective, "topology_atom_mapping", topology["atom_mapping"])
        if topology.get("atom_count") is not None:
            try:
                atom_count = int(topology["atom_count"])
            except (TypeError, ValueError) as exc:
                raise MDBlocker("INVALID_TOPOLOGY", "metadata.topology.atom_count must be an integer") from exc
            if atom_count <= 0:
                raise MDBlocker("INVALID_TOPOLOGY", "metadata.topology.atom_count must be positive")
            _set_metadata_parameter(effective, "_expected_topology_atom_count", atom_count)

    time_basis = metadata.get("time_basis")
    if time_basis is not None:
        if not isinstance(time_basis, Mapping):
            raise MDBlocker("TIME_BASIS_REQUIRED", "metadata.time_basis must be an explicit mapping")
        step = time_basis.get("time_step_ps", time_basis.get("timestep_ps"))
        if step is not None:
            _set_metadata_parameter(effective, "time_step_ps", step)
        unit = time_basis.get("unit")
        if unit is not None and unit != "ps":
            raise MDBlocker("UNSUPPORTED_TIME_UNITS", "metadata.time_basis.unit must be 'ps'")

    wrapping = metadata.get("coordinate_wrapping")
    if wrapping is not None:
        if isinstance(wrapping, Mapping):
            unwrapped = wrapping.get("coordinates_unwrapped")
        elif wrapping == "unwrapped":
            unwrapped = True
        elif wrapping == "wrapped":
            unwrapped = False
        else:
            unwrapped = None
        if not isinstance(unwrapped, bool):
            raise MDBlocker("COORDINATE_WRAPPING_UNSPECIFIED", "metadata.coordinate_wrapping must explicitly declare wrapped/unwrapped coordinates")
        _set_metadata_parameter(effective, "coordinates_unwrapped", unwrapped)

    trajectory_id = effective.get("trajectory_artifact_id")
    if trajectory_id is None:
        candidates = [item for item in descriptors if item.get("role") in {"trajectory", "position_trajectory", "positions"}]
        if len(candidates) == 1:
            effective["trajectory_artifact_id"] = candidates[0]["artifact_id"]
        elif len(candidates) > 1:
            raise MDBlocker("AMBIGUOUS_TRAJECTORY_ARTIFACT", "more than one input Artifact has a trajectory role")
    if effective.get("topology_mode") == "separate_artifact" and not effective.get("topology_artifact_id"):
        candidates = [item for item in descriptors if item.get("role") in {"topology", "structure_topology"}]
        if len(candidates) == 1:
            effective["topology_artifact_id"] = candidates[0]["artifact_id"]
        elif len(candidates) > 1:
            raise MDBlocker("AMBIGUOUS_TOPOLOGY_ARTIFACT", "more than one input Artifact has a topology role")
    return effective


def _request_fingerprint(
    operation_id: str,
    descriptors: Sequence[Mapping[str, Any]],
    supplied_parameters: Mapping[str, Any],
    effective_parameters: Mapping[str, Any],
    metadata: Mapping[str, Any],
    pipeline_task_id: str | None,
    idempotency_key: str | None,
    upstream_job_reference: str | None,
    cp2k_md_context: Mapping[str, Any] | None = None,
) -> str:
    payload = {
        "operation_id": operation_id,
        "operation_version": _OPERATION_VERSION,
        "input_artifacts": [
            {key: item[key] for key in ("artifact_id", "sha256", "format_id", "role")}
            for item in descriptors
        ],
        "supplied_parameters": dict(supplied_parameters),
        "effective_parameters": dict(effective_parameters),
        "source_metadata": dict(metadata),
        "pipeline_task_id": pipeline_task_id,
        "idempotency_key": idempotency_key,
        "upstream_job_reference": upstream_job_reference,
        "cp2k_md_parser": (
            dict(cp2k_md_context.get("parser", {}))
            if isinstance(cp2k_md_context, Mapping) else None
        ),
    }
    return hashlib.sha256(_canonical(payload).encode("utf-8")).hexdigest()


def _find_idempotent_analysis_run(
    project_root: Path,
    pipeline_task_id: str,
    idempotency_key: str,
    fingerprint: str,
) -> Path | None:
    run_dir = project_root / "registry" / "analysis_runs"
    if not run_dir.is_dir():
        return None
    matches: list[Path] = []
    for path in run_dir.glob("*.json"):
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(record, dict):
            continue
        provenance = record.get("md_provenance", {})
        if not isinstance(provenance, Mapping):
            continue
        if (
            record.get("pipeline_task_id", provenance.get("pipeline_task_id")) == pipeline_task_id
            and record.get("idempotency_key", provenance.get("idempotency_key")) == idempotency_key
        ):
            matches.append(path)
    if not matches:
        return None
    if len(matches) != 1:
        raise MDBlocker("IDEMPOTENCY_RECORD_AMBIGUOUS", "multiple Analysis Runs claim the same Pipeline task/idempotency key")
    record = json.loads(matches[0].read_text(encoding="utf-8"))
    provenance = record.get("md_provenance", {})
    if provenance.get("request_fingerprint") != fingerprint:
        raise MDBlocker(
            "IDEMPOTENCY_CONFLICT",
            "the Pipeline task/idempotency key already exists with different inputs, parameters or source metadata",
        )
    return matches[0]


def _restore_idempotent_result(project_root: Path, record_path: Path) -> dict[str, Any]:
    from .evidence import build_evidence_package

    run = json.loads(record_path.read_text(encoding="utf-8"))
    output_artifacts: list[dict[str, Any]] = []
    result_data: dict[str, Any] = {}
    for artifact_id in run.get("output_artifact_ids", []):
        path = resolve_artifact_path(project_root, artifact_id)
        record = json.loads((project_root / "registry" / "artifacts" / f"{artifact_id}.json").read_text(encoding="utf-8"))
        actual_sha = sha256_file(path)
        expected_sha = run.get("output_hashes", {}).get(artifact_id)
        if not isinstance(expected_sha, str) or actual_sha.lower() != expected_sha.lower():
            raise MDBlocker("IDEMPOTENCY_OUTPUT_INTEGRITY_FAILURE", f"prior output Artifact SHA-256 mismatch: {artifact_id}")
        output_artifacts.append({
            "artifact_id": artifact_id,
            "sha256": actual_sha,
            "format_id": record.get("format_id"),
            "role": "derived_output",
        })
        if record.get("format_id") == "json_records":
            result_data = json.loads(path.read_text(encoding="utf-8"))
    package = build_evidence_package(
        md_analysis_runs=[record_path],
        question=f"MD post-processing evidence for {run.get('operation_id')}",
    )
    return {
        "status": "completed",
        "operation_id": run["operation_id"],
        "operation_version": run["operation_version"],
        "result": result_data,
        "output_artifacts": output_artifacts,
        "analysis_run_id": run["analysis_run_id"],
        "analysis_run_record": run,
        "analysis_run": run,
        "analysis_run_record_path": str(record_path),
        "evidence_package_id": package["evidence_package_id"],
        "evidence_package": package,
        "warnings": list(run.get("warnings", [])),
        "idempotent_reuse": True,
    }


def _chem_scitoolkit_source_state(
    capabilities: Mapping[str, Any] | None = None,
) -> tuple[bool, str | None, str, Mapping[str, Any]]:
    """Consume B1's verified public capability result without repeating its PEP 610 check."""
    if capabilities is None:
        capabilities = md_reader_capabilities()
    actual_sha = capabilities.get("chem_scitoolkit_source_sha")
    verified = (
        capabilities.get("chem_scitoolkit_source_verified") is True
        and isinstance(actual_sha, str)
        and bool(actual_sha.strip())
    )
    if verified:
        return True, actual_sha, "", capabilities

    readers = capabilities.get("readers", [])
    energy_reader = next(
        (
            item for item in readers
            if isinstance(item, Mapping) and item.get("reader_id") == "chem-scitoolkit-cp2k-energy"
        ),
        {},
    )
    reason = str(
        energy_reader.get("availability_reason")
        or "B1 md_reader_capabilities() did not verify the installed chem-scitoolkit source"
    )
    if "installed unknown" in reason.lower():
        reason = (
            "PEP 610 direct_url.json does not contain a verifiable Git vcs_info.commit_id; "
            + reason
        )
    return False, None, reason, capabilities


def _load_diffusion_fitter(
    capabilities: Mapping[str, Any] | None = None,
):
    verified, actual_sha, reason, _ = _chem_scitoolkit_source_state(capabilities)
    if not verified or actual_sha is None:
        raise MDBlocker(
            "DIFFUSION_FITTER_UNAVAILABLE",
            f"exact-pinned chem-scitoolkit diffusion fitter source is not verified: {reason}",
        )
    try:
        from my_sci_toolkit.md.analysis import calculate_diffusion_coefficient
    except (ImportError, ModuleNotFoundError) as exc:
        raise MDBlocker("DIFFUSION_FITTER_UNAVAILABLE", "verified chem-scitoolkit diffusion fitter module is unavailable") from exc
    return calculate_diffusion_coefficient


def _load_mdanalysis():
    try:
        import MDAnalysis as mda
        from MDAnalysis.analysis.msd import EinsteinMSD
        from MDAnalysis.analysis.rdf import InterRDF
        from MDAnalysis.transformations.nojump import NoJump
    except (ImportError, ModuleNotFoundError) as exc:
        raise MDBlocker(
            "OPTIONAL_TOOL_UNAVAILABLE",
            "MDAnalysis is not installed; install the Data_analysis md extra before running RDF/MSD",
        ) from exc
    return mda, InterRDF, EinsteinMSD, NoJump


def _list_md_operations(reader_capabilities: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Build operation availability from one B1 public capability snapshot."""
    registry = _load_operations_registry()
    mda_available = bool(reader_capabilities.get("mdanalysis_available"))
    ase_available = bool(reader_capabilities.get("xyz_streaming_available"))
    source_verified, source_sha, source_reason, _ = _chem_scitoolkit_source_state(reader_capabilities)
    fitter_module_available = _module_available("my_sci_toolkit.md.analysis")
    fitter_available = fitter_module_available and source_verified and source_sha is not None
    energy_reader_available = bool(reader_capabilities.get("cp2k_energy_available"))
    result = []
    for operation in registry["operations"]:
        if not str(operation.get("operation_id", "")).startswith("md."):
            continue
        item = dict(operation)
        operation_id = str(item.get("operation_id"))
        item["operation_version"] = str(item.get("version") or _OPERATION_VERSION)
        item["required_metadata"] = []
        item["legacy_required_metadata"] = _required_metadata(operation_id)
        item["required_job_artifacts"] = [
            "same-Job registered CP2K input Artifact",
            "same-Job registered position XYZ trajectory Artifact",
        ]
        item["required_parameters"] = _required_parameters(operation_id)
        available = mda_available and ase_available and (fitter_available if operation_id == "md.msd" else True)
        item["available"] = available
        item["availability_status"] = "available" if available else "unavailable"
        item["availability"] = {
            "MDAnalysis": mda_available,
            "ASE": ase_available,
            "chem_scitoolkit_diffusion_fit": fitter_available if operation_id == "md.msd" else None,
            "chem_scitoolkit_source_verified": source_verified if operation_id == "md.msd" else None,
            "chem_scitoolkit_energy_reader": energy_reader_available,
        }
        item["availability_reason"] = (
            "MDAnalysis and ASE are importable" if mda_available and ase_available
            else "MDAnalysis or ASE optional dependency is not installed"
        )
        if operation_id == "md.msd" and not fitter_available:
            missing_reason = source_reason if not source_verified else "my_sci_toolkit.md.analysis is not importable"
            item["availability_reason"] += f"; chem-scitoolkit diffusion fitter is unavailable: {missing_reason}"
        result.append(item)
    return result


def list_md_operations() -> list[dict[str, Any]]:
    """List registry-backed MD operations using B1's reader capability API."""
    return _list_md_operations(md_reader_capabilities())


def get_md_operation(operation_id: str) -> dict[str, Any]:
    """Return one registered MD operation by stable operation ID."""
    for operation in list_md_operations():
        if operation.get("operation_id") == operation_id:
            return operation
    raise KeyError(f"unknown MD operation: {operation_id}")


def md_capabilities(format_id: str | None = None) -> dict[str, Any]:
    """Return MD capabilities from one B1 public reader-capability snapshot."""
    reader_capabilities = md_reader_capabilities()
    operations = _list_md_operations(reader_capabilities)
    readers = reader_capabilities.get("readers", [])
    source_verified, source_sha, source_reason, _ = _chem_scitoolkit_source_state(reader_capabilities)
    summary = {
        "operations": operations,
        "readers": readers,
        "data_analysis_version": DATA_ANALYSIS_VERSION,
        "mdanalysis_version": _distribution_version("MDAnalysis"),
        "chem_scitoolkit_version": _distribution_version("chem-scitoolkit"),
        "chem_scitoolkit_expected_source_sha": reader_capabilities.get(
            "chem_scitoolkit_expected_source_sha", CHEM_SCI_TOOLKIT_SOURCE_SHA
        ),
        "chem_scitoolkit_source_sha": source_sha,
        "chem_scitoolkit_source_verified": source_verified,
        "chem_scitoolkit_source_availability_reason": source_reason or None,
        "limitations": [
            "Only fixed-topology multi-frame XYZ position trajectories are accepted by RDF/MSD.",
            "Cell and full PBC must be established by registered CP2K Job Artifacts or explicit caller metadata; ordinary XYZ alone does not contain a unit cell.",
            "3x3 cell vectors and embedded extxyz cells must use the MDAnalysis canonical Cartesian frame; no coordinate rotation is performed.",
            "Legacy calls without job_artifacts require caller-supplied topology, units, cell/PBC and time basis.",
            "Job-scoped calls parse only the registered Artifacts explicitly supplied from one upstream Job Record.",
            "Coordinate wrapping is never inferred; MSD still requires an explicit coordinates_unwrapped declaration.",
        ],
    }
    if format_id is None:
        return summary
    if not isinstance(format_id, str) or not format_id.strip():
        return {
            "format_id": format_id,
            "supported": False,
            "available": False,
            "status": "unsupported",
            "reader_available": False,
            "required_metadata": [],
            "reason": "format_id must be a non-empty registered format identifier",
        }

    ase_available = bool(reader_capabilities.get("xyz_streaming_available"))
    mda_available = bool(reader_capabilities.get("mdanalysis_available"))
    energy_reader_available = bool(reader_capabilities.get("cp2k_energy_available"))
    if format_id == "xyz_trajectory":
        operation_availability = {
            item["operation_id"]: {
                "available": bool(item.get("available")),
                "status": item.get("availability_status"),
                "required_metadata": list(item.get("required_metadata", [])),
                "required_parameters": list(item.get("required_parameters", [])),
            }
            for item in operations
        }
        available = ase_available and mda_available
        return {
            "format_id": format_id,
            "supported": True,
            "available": available,
            "status": "available" if available else "unavailable",
            "reader_id": "ase-xyz",
            "reader_available": ase_available,
            "analysis_tool_available": mda_available,
            "required_metadata": [],
            "legacy_required_metadata": ["pbc", "cell", "units", "topology"],
            "required_job_artifacts": [
                "same-Job registered CP2K input Artifact",
                "same-Job registered position XYZ trajectory Artifact",
            ],
            "supplementary_job_artifacts": [
                "CP2K .out, .restart and .ener Artifacts are parsed when registered for the same Job",
            ],
            "operation_availability": operation_availability,
            "limitations": [
                "Multi-frame XYZ positions only; force-role XYZ is not an RDF/MSD coordinate trajectory.",
                "3x3 cell vectors must be in the MDAnalysis canonical Cartesian frame.",
            ],
        }
    if format_id == "cp2k_energy_trajectory":
        return {
            "format_id": format_id,
            "supported": False,
            "available": energy_reader_available,
            "status": "unsupported_for_rdf_msd" if energy_reader_available else "reader_unavailable_and_unsupported_for_rdf_msd",
            "reader_id": "chem-scitoolkit-cp2k-energy",
            "reader_available": energy_reader_available,
            "parsing_supported": energy_reader_available,
            "analysis_tool_available": False,
            "usable_for_operations": [],
            "required_metadata": [],
            "availability_reason": next(
                (
                    str(item.get("availability_reason"))
                    for item in reader_capabilities.get("readers", [])
                    if isinstance(item, Mapping)
                    and item.get("reader_id") == "chem-scitoolkit-cp2k-energy"
                ),
                source_reason,
            ) if not energy_reader_available else None,
            "limitations": ["CP2K .ener is a scalar energy/time series, not an XYZ coordinate trajectory for RDF/MSD."],
        }
    if format_id == "xyz":
        return {
            "format_id": format_id,
            "supported": False,
            "available": ase_available,
            "status": "unsupported_for_rdf_msd",
            "reader_id": "ase-xyz",
            "reader_available": ase_available,
            "required_metadata": [],
            "reason": "single-frame XYZ is not promoted to a multi-frame MD trajectory",
        }
    return {
        "format_id": format_id,
        "supported": False,
        "available": False,
        "status": "unsupported",
        "reader_available": False,
        "required_metadata": [],
        "reason": "format_id is not a registered input format for the Data_analysis MD dispatcher",
    }


def _require_string(parameters: Mapping[str, Any], name: str) -> str:
    value = parameters.get(name)
    if not isinstance(value, str) or not value.strip():
        raise MDBlocker("MISSING_METADATA", f"required explicit parameter is missing: {name}")
    return value.strip()


def _cell(parameters: Mapping[str, Any]) -> tuple[list[float], list[float]]:
    if parameters.get("cell_mode") != "constant":
        raise MDBlocker("CELL_METADATA_REQUIRED", "cell_mode='constant' must be explicitly declared")
    pbc = parameters.get("pbc")
    if (not isinstance(pbc, (list, tuple)) or len(pbc) != 3
            or any(type(value) is not bool for value in pbc)
            or list(pbc) != [True, True, True]):
        raise MDBlocker("UNSUPPORTED_PBC", "this MD adapter currently requires explicit boolean pbc=[true,true,true]")
    raw = parameters.get("cell_dimensions_angstrom")
    if not isinstance(raw, (list, tuple)) or len(raw) != 6:
        raise MDBlocker(
            "CELL_METADATA_REQUIRED",
            "cell_dimensions_angstrom must explicitly provide [a,b,c,alpha,beta,gamma]",
        )
    try:
        box = [float(value) for value in raw]
    except (TypeError, ValueError) as exc:
        raise MDBlocker("INVALID_CELL", "cell dimensions must be six finite numeric values") from exc
    if not all(math.isfinite(value) for value in box):
        raise MDBlocker("INVALID_CELL", "cell dimensions must be finite")
    a, b, c, alpha, beta, gamma = box
    if min(a, b, c) <= 0 or not all(0 < angle < 180 for angle in (alpha, beta, gamma)):
        raise MDBlocker("INVALID_CELL", "cell lengths must be positive and angles must lie between 0 and 180 degrees")
    ar, br, gr = (math.radians(value) for value in (alpha, beta, gamma))
    metric = 1 + 2 * math.cos(ar) * math.cos(br) * math.cos(gr) - math.cos(ar) ** 2 - math.cos(br) ** 2 - math.cos(gr) ** 2
    if metric <= 0:
        raise MDBlocker("INVALID_CELL", "cell angles do not define a valid three-dimensional cell")
    volume = a * b * c * math.sqrt(metric)
    sin_alpha, sin_beta, sin_gamma = math.sin(ar), math.sin(br), math.sin(gr)
    heights = [
        volume / (b * c * sin_alpha),
        volume / (a * c * sin_beta),
        volume / (a * b * sin_gamma),
    ]
    if not all(math.isfinite(value) and value > 0 for value in heights):
        raise MDBlocker("INVALID_CELL", "cell geometry is singular")
    return box, heights


def _frame_window(parameters: Mapping[str, Any], n_frames: int) -> tuple[int, int, int, int]:
    try:
        start = int(parameters.get("start", 0))
        stop = int(parameters.get("stop", n_frames))
        step = int(parameters.get("step", 1))
        max_frames = int(parameters.get("max_frames", 10000))
    except (TypeError, ValueError) as exc:
        raise MDBlocker("INVALID_PARAMETERS", "frame window values must be integers") from exc
    if start < 0 or stop <= start or step < 1 or stop > n_frames:
        raise MDBlocker("INVALID_FRAME_WINDOW", "frame window must satisfy 0 <= start < stop <= n_frames and step >= 1")
    used = len(range(start, stop, step))
    if used > max_frames:
        raise MDBlocker("RESOURCE_LIMIT", f"requested frame count {used} exceeds max_frames={max_frames}")
    return start, stop, step, used


def _artifact_paths(project_root: Path, artifact_ids: Sequence[str]) -> dict[str, Path]:
    paths: dict[str, Path] = {}
    for artifact_id in artifact_ids:
        try:
            paths[artifact_id] = resolve_artifact_path(project_root, artifact_id)
        except (FileNotFoundError, ValueError) as exc:
            raise MDBlocker("ARTIFACT_INTEGRITY_FAILURE", f"cannot resolve verified Artifact {artifact_id}: {exc}") from exc
    return paths



def _validate_xyz_atom_mapping(
    path: Path, declared_cell: Sequence[float], declared_pbc: Sequence[bool]
) -> int:
    """Use the B1 streaming reader for coordinate safety and ASE for raw cell vectors."""
    from .md_readers import MDReaderUnavailable, iter_cp2k_xyz_frames
    try:
        from ase.io import iread
    except (ImportError, ModuleNotFoundError) as exc:
        raise MDBlocker("OPTIONAL_TOOL_UNAVAILABLE", "ASE is required to validate XYZ frame and cell metadata") from exc

    frame_count = 0
    frames_with_cell = 0
    reference_dimensions = None
    reference_vectors = None
    declared_tolerances = [max(1e-4, abs(float(value)) * 1e-5) for value in declared_cell]
    try:
        # Keep B1's registered XYZ reader checks: role, stable labels, finite
        # coordinates and valid per-frame arrays. It exposes dimensions but not
        # the underlying 3x3 vector basis, which is checked in the second pass.
        for frame_number, frame in enumerate(
            iter_cp2k_xyz_frames(path, trajectory_role="positions", value_unit="angstrom")
        ):
            frame_count += 1
            # B1's public ASE-backed reader already validates stable atom labels/order,
            # finite coordinate data and frame decoding. The dispatcher adds only
            # comparisons against the caller's declared cell and PBC metadata.
            current_dimensions = frame.get("cell_dimensions_angstrom")
            if current_dimensions is None:
                continue
            frames_with_cell += 1
            if frame.get("pbc") != list(declared_pbc):
                raise MDBlocker(
                    "PBC_METADATA_MISMATCH",
                    f"embedded XYZ PBC at frame {frame_number} differs from the explicitly supplied PBC",
                )
            if reference_dimensions is None:
                reference_dimensions = list(current_dimensions)
                if any(
                    abs(actual - supplied) > tolerance
                    for actual, supplied, tolerance in zip(
                        current_dimensions, declared_cell, declared_tolerances
                    )
                ):
                    raise MDBlocker(
                        "CELL_METADATA_MISMATCH",
                        f"embedded XYZ cell at frame {frame_number} differs from the explicitly supplied cell dimensions",
                    )
            else:
                tolerance = [
                    max(1e-4, abs(value) * 1e-5)
                    for value in reference_dimensions
                ]
                if any(
                    abs(actual - expected) > allowed
                    for actual, expected, allowed in zip(
                        current_dimensions, reference_dimensions, tolerance
                    )
                ):
                    raise MDBlocker(
                        "VARIABLE_CELL_UNSUPPORTED",
                        f"embedded XYZ cell changes at frame {frame_number}; this adapter supports constant cells only",
                    )
                if any(
                    abs(actual - supplied) > allowed
                    for actual, supplied, allowed in zip(
                        current_dimensions, declared_cell, declared_tolerances
                    )
                ):
                    raise MDBlocker(
                        "CELL_METADATA_MISMATCH",
                        f"embedded XYZ cell at frame {frame_number} differs from the explicitly supplied cell dimensions",
                    )

        if frame_count < 2:
            raise MDBlocker("INSUFFICIENT_TRAJECTORY_FRAMES", "at least two stable XYZ frames are required")
        if frames_with_cell not in {0, frame_count}:
            raise MDBlocker(
                "INCOMPLETE_CELL_METADATA",
                "extended-XYZ cell metadata is present in only some frames",
            )

        # B1's public frame-reader result exposes cell lengths/angles and PBC,
        # not the original 3x3 row-vector basis. This ASE pass therefore checks
        # a distinct contract (canonical Cartesian orientation and constant raw
        # vectors); it does not reimplement XYZ decoding or coordinate analysis.
        raw_frame_count = 0
        raw_frames_with_cell = 0
        for atoms in iread(str(path), index=":"):
            raw_frame_count += 1
            vectors = atoms.cell.array.tolist()
            has_cell = any(
                abs(float(component)) > 1e-12
                for row in vectors for component in row
            )
            if not has_cell:
                continue
            raw_frames_with_cell += 1
            _, current_dimensions, _ = _cell_dimensions_from_metadata(
                {"vectors_angstrom": vectors}
            )
            if reference_vectors is None:
                reference_vectors = [[float(value) for value in row] for row in vectors]
            elif not _cell_matrix_matches(vectors, reference_vectors):
                raise MDBlocker(
                    "VARIABLE_CELL_UNSUPPORTED",
                    f"embedded XYZ cell vectors change at frame {raw_frame_count - 1}; this adapter supports constant cells only",
                )
            # The first streaming pass checked all six values and PBC. The raw
            # matrix pass independently enforces the canonical Cartesian basis.
            if reference_dimensions is not None and any(
                abs(actual - expected) > tolerance
                for actual, expected, tolerance in zip(
                    current_dimensions,
                    reference_dimensions,
                    [max(1e-4, abs(value) * 1e-5) for value in reference_dimensions],
                )
            ):
                raise MDBlocker(
                    "VARIABLE_CELL_UNSUPPORTED",
                    f"embedded XYZ cell dimensions change at frame {raw_frame_count - 1}",
                )
        if raw_frame_count != frame_count or raw_frames_with_cell != frames_with_cell:
            raise MDBlocker(
                "XYZ_TOPOLOGY_OR_FRAME_INVALID",
                "ASE raw-cell pass did not read the same number of frames/cell declarations as the validated trajectory pass",
            )
    except MDBlocker:
        raise
    except MDReaderUnavailable as exc:
        raise MDBlocker("OPTIONAL_TOOL_UNAVAILABLE", str(exc)) from exc
    except Exception as exc:
        raise MDBlocker("XYZ_TOPOLOGY_OR_FRAME_INVALID", f"ASE XYZ frame validation failed: {exc}") from exc
    return frame_count


def _universe(
    mda: Any,
    trajectory_path: Path,
    topology_path: Path | None,
    topology_mode: str,
    time_step_ps: float,
    element_order: Sequence[str] | None = None,
):
    if topology_mode == "xyz_atom_labels":
        universe = mda.Universe(str(trajectory_path), format="XYZ", dt=time_step_ps)
        if element_order is not None:
            labels = [str(value) for value in element_order]
            raw_atom_count = getattr(universe.atoms, "n_atoms", None)
            atom_count = int(raw_atom_count if raw_atom_count is not None else len(universe.atoms))
            if len(labels) != atom_count:
                raise MDBlocker(
                    "ELEMENT_TOPOLOGY_MISMATCH",
                    f"verified CP2K/XYZ element-order length {len(labels)} does not match MDAnalysis atom count {atom_count}",
                )
            try:
                existing = list(universe.atoms.elements)
            except Exception:
                try:
                    universe.add_TopologyAttr("elements", labels)
                except Exception as exc:
                    raise MDBlocker(
                        "ELEMENT_TOPOLOGY_UNAVAILABLE",
                        f"MDAnalysis could not attach the verified XYZ element labels to its elements topology attribute: {exc}",
                    ) from exc
            else:
                if existing != labels:
                    raise MDBlocker(
                        "ELEMENT_TOPOLOGY_CONFLICT",
                        "MDAnalysis XYZ element topology disagrees with the CP2K/XYZ verified element order",
                    )
        return universe
    if topology_mode == "separate_artifact" and topology_path is not None:
        return mda.Universe(str(topology_path), str(trajectory_path), dt=time_step_ps)
    raise MDBlocker(
        "TOPOLOGY_REQUIRED",
        "declare topology_mode='xyz_atom_labels' or supply topology_artifact_id with topology_mode='separate_artifact'",
    )


def _save_publication_plot(x: Sequence[float], y: Sequence[float], *, xlabel: str, ylabel: str, title: str, path: Path) -> None:
    """Use chem-scitoolkit's existing publication style and export API."""
    try:
        import matplotlib.pyplot as plt
        from my_sci_toolkit.io.export import save_publication_figure
        from my_sci_toolkit.viz.style import apply_style, get_figure_dimensions
    except (ImportError, ModuleNotFoundError) as exc:
        raise MDBlocker("PLOT_TOOL_UNAVAILABLE", "chem-scitoolkit publication plotting API is unavailable") from exc
    apply_style(theme="nature")
    width, height = get_figure_dimensions(columns="single", aspect_ratio=0.75)
    figure, axis = plt.subplots(figsize=(width, height), constrained_layout=True)
    axis.plot(x, y)
    axis.set_xlabel(xlabel)
    axis.set_ylabel(ylabel)
    axis.set_title(title)
    save_publication_figure(figure, path, dpi=600)
    plt.close(figure)


def _write_json(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(
        json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n",
        encoding="utf-8",
    )
    temporary.replace(path)


def _run_operation(
    *,
    project_root: Path,
    operation_id: str,
    input_artifact_ids: Sequence[str],
    parameters: Mapping[str, Any],
    input_roles: Mapping[str, str] | None = None,
    supplied_parameters: Mapping[str, Any] | None = None,
    source_metadata: Mapping[str, Any] | None = None,
    pipeline_task_id: str | None = None,
    idempotency_key: str | None = None,
    upstream_job_reference: str | None = None,
    request_fingerprint: str | None = None,
    cp2k_md_context: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    if operation_id not in {"md.rdf", "md.msd"}:
        raise MDBlocker("UNSUPPORTED_OPERATION", f"operation is not implemented: {operation_id}")
    if not input_artifact_ids or len(set(input_artifact_ids)) != len(input_artifact_ids):
        raise MDBlocker("INVALID_INPUT_ARTIFACTS", "one or more unique input_artifact_ids are required")
    paths = _artifact_paths(project_root, input_artifact_ids)
    input_roles = dict(input_roles or {})
    source_metadata = dict(source_metadata or {})
    supplied_parameters = dict(supplied_parameters or parameters)
    initial_hashes = {artifact_id: sha256_file(path) for artifact_id, path in paths.items()}
    if pipeline_task_id is not None and idempotency_key is not None and request_fingerprint is not None:
        previous = _find_idempotent_analysis_run(
            project_root, pipeline_task_id, idempotency_key, request_fingerprint
        )
        if previous is not None:
            return _restore_idempotent_result(project_root, previous)
    trajectory_id = _require_string(parameters, "trajectory_artifact_id")
    if trajectory_id not in paths:
        raise MDBlocker("INVALID_INPUT_ARTIFACTS", "trajectory_artifact_id must be included in input_artifact_ids")
    trajectory_path = paths[trajectory_id]
    detection = detect_format(trajectory_path)
    if detection.get("format_id") != "xyz_trajectory":
        raise MDBlocker(
            "UNSUPPORTED_TRAJECTORY_FORMAT",
            f"expected content-validated multi-frame XYZ, detected {detection.get('format_id')}",
        )
    trajectory_role = parameters.get("trajectory_role")
    if not isinstance(trajectory_role, str) or not trajectory_role.strip():
        raise MDBlocker("TRAJECTORY_ROLE_REQUIRED", "trajectory_role='positions' must be explicitly supplied")
    if trajectory_role != "positions":
        raise MDBlocker("UNSUPPORTED_TRAJECTORY_ROLE", "RDF/MSD require a position trajectory; force trajectories are reader-only inputs")
    topology_mode = parameters.get("topology_mode")
    if not isinstance(topology_mode, str) or not topology_mode.strip():
        raise MDBlocker(
            "TOPOLOGY_REQUIRED",
            "topology_mode must explicitly declare xyz_atom_labels or a separate topology Artifact",
        )
    topology_path = None
    if topology_mode == "separate_artifact":
        topology_id = _require_string(parameters, "topology_artifact_id")
        if topology_id not in paths:
            raise MDBlocker("TOPOLOGY_REQUIRED", "topology_artifact_id must be included in input_artifact_ids")
        topology_path = paths[topology_id]
        if parameters.get("topology_atom_mapping") != "identity_verified":
            raise MDBlocker(
                "ATOM_MAPPING_REQUIRED",
                "separate topology requires topology_atom_mapping='identity_verified' after an external atom-order check",
            )
    elif topology_mode != "xyz_atom_labels":
        raise MDBlocker("TOPOLOGY_REQUIRED", "topology_mode must be xyz_atom_labels or separate_artifact")
    position_unit = parameters.get("position_unit")
    if not isinstance(position_unit, str) or not position_unit.strip():
        raise MDBlocker("UNITS_REQUIRED", "position_unit='angstrom' must be explicitly supplied")
    if position_unit.lower() not in {"angstrom", "angstroms", "å"}:
        raise MDBlocker("UNSUPPORTED_UNITS", "MDAnalysis XYZ coordinates are Angstrom; explicit position_unit='angstrom' is required")
    box, cell_heights = _cell(parameters)
    cell_input_form = str(
        parameters.get("_cell_input_form") or "six_dimensions_canonical_frame"
    )

    time_step = parameters.get("time_step_ps")
    if operation_id == "md.msd":
        try:
            time_step = float(time_step)
        except (TypeError, ValueError) as exc:
            raise MDBlocker("TIME_BASIS_REQUIRED", "md.msd requires an explicit positive time_step_ps") from exc
        if not math.isfinite(time_step) or time_step <= 0:
            raise MDBlocker("TIME_BASIS_REQUIRED", "time_step_ps must be a finite positive value")
    else:
        time_step = 1.0 if time_step is None else float(time_step)
        if not math.isfinite(time_step) or time_step <= 0:
            raise MDBlocker("INVALID_PARAMETERS", "time_step_ps, when supplied, must be finite and positive")

    validated_n_frames = _validate_xyz_atom_mapping(trajectory_path, box, parameters["pbc"])
    diffusion_fit_source_sha = None
    if operation_id == "md.msd":
        source_verified, diffusion_fit_source_sha, source_reason, fitter_capabilities = _chem_scitoolkit_source_state()
        if not source_verified or diffusion_fit_source_sha is None:
            raise MDBlocker(
                "DIFFUSION_FITTER_UNAVAILABLE",
                f"exact-pinned chem-scitoolkit source verification failed before MDAnalysis import: {source_reason}",
            )
        if not _module_available("my_sci_toolkit.md.analysis"):
            raise MDBlocker(
                "DIFFUSION_FITTER_UNAVAILABLE",
                "verified chem-scitoolkit source is installed but my_sci_toolkit.md.analysis is not importable",
            )
    mda, InterRDF, EinsteinMSD, NoJump = _load_mdanalysis()
    try:
        universe = _universe(
            mda,
            trajectory_path,
            topology_path,
            topology_mode,
            time_step,
            element_order=(
                cp2k_md_context.get("element_order")
                if isinstance(cp2k_md_context, Mapping) else None
            ),
        )
    except MDBlocker:
        raise
    except Exception as exc:
        raise MDBlocker("TOPOLOGY_OR_TRAJECTORY_UNREADABLE", f"MDAnalysis could not create a Universe: {exc}") from exc
    n_frames = len(universe.trajectory)
    raw_topology_atom_count = getattr(universe.atoms, "n_atoms", None)
    topology_atom_count = int(raw_topology_atom_count if raw_topology_atom_count is not None else len(universe.atoms))
    expected_atom_count = parameters.get("_expected_topology_atom_count")
    if expected_atom_count is not None and topology_atom_count != int(expected_atom_count):
        raise MDBlocker(
            "TOPOLOGY_ATOM_COUNT_MISMATCH",
            f"declared topology atom_count={expected_atom_count} but loaded topology has {topology_atom_count} atoms",
        )
    if topology_atom_count <= 0:
        raise MDBlocker("INVALID_TOPOLOGY", "topology contains no atoms")
    if n_frames != validated_n_frames:
        raise MDBlocker(
            "TRAJECTORY_FRAME_COUNT_MISMATCH",
            f"ASE validated {validated_n_frames} frames but MDAnalysis loaded {n_frames}",
        )
    start, stop, step, n_used = _frame_window(parameters, n_frames)
    if topology_mode == "separate_artifact":
        first_ts = universe.trajectory[0]
        if int(first_ts.n_atoms) != topology_atom_count:
            raise MDBlocker("ATOM_MAPPING_MISMATCH", "separate topology atom count differs from the XYZ trajectory")
    effective_time_step_ps = time_step * step

    def set_constant_cell(timestep):
        timestep.dimensions = box
        return timestep

    transformations = [set_constant_cell]
    warnings = [
        "Cell and full three-dimensional PBC were resolved from registered Job Artifacts and/or explicit caller metadata; embedded extended-XYZ cell/PBC metadata was cross-checked when present.",
        "Successful parsing/analysis does not constitute scientific quality control or interpretation.",
    ]

    if operation_id == "md.rdf":
        selection_a = _require_string(parameters, "selection_a")
        selection_b = _require_string(parameters, "selection_b")
        try:
            nbins = int(parameters.get("nbins", 100))
            radial_range = [float(value) for value in parameters.get("range_angstrom", [])]
        except (TypeError, ValueError) as exc:
            raise MDBlocker("INVALID_PARAMETERS", "nbins and range_angstrom must be numeric") from exc
        if nbins < 2 or nbins > 5000 or len(radial_range) != 2:
            raise MDBlocker("INVALID_PARAMETERS", "nbins must be 2..5000 and range_angstrom must contain [r_min,r_max]")
        r_min, r_max = radial_range
        if not all(math.isfinite(value) for value in radial_range) or r_min < 0 or r_max <= r_min:
            raise MDBlocker("INVALID_PARAMETERS", "range_angstrom must be finite with 0 <= r_min < r_max")
        if r_max > min(cell_heights) / 2:
            raise MDBlocker(
                "RDF_CUTOFF_EXCEEDS_CELL",
                f"r_max={r_max} Å exceeds half the shortest cell height ({min(cell_heights)/2:.6g} Å)",
            )
        universe.trajectory.add_transformations(set_constant_cell)
        try:
            group_a = universe.select_atoms(selection_a)
            group_b = universe.select_atoms(selection_b)
        except Exception as exc:
            raise MDBlocker("INVALID_ATOM_SELECTION", f"MDAnalysis selection failed: {exc}") from exc
        if len(group_a) == 0 or len(group_b) == 0:
            raise MDBlocker("EMPTY_ATOM_SELECTION", "both RDF selections must match at least one atom")
        indices_a = [int(value) for value in group_a.indices]
        indices_b = [int(value) for value in group_b.indices]
        shared_indices = set(indices_a).intersection(indices_b)
        if shared_indices and indices_a != indices_b:
            raise MDBlocker(
                "OVERLAPPING_RDF_SELECTIONS_UNSUPPORTED",
                "partially overlapping RDF selections cannot be safely self-pair-excluded by the maintained adapter",
            )
        exclusion_block = (1, 1) if indices_a == indices_b else None
        self_pair_policy = (
            "exclude_identical_index_pairs" if exclusion_block else "no_shared_atom_pairs"
        )
        try:
            analysis = InterRDF(
                group_a, group_b, nbins=nbins, range=(r_min, r_max),
                norm="rdf", exclusion_block=exclusion_block,
            )
            analysis.run(start=start, stop=stop, step=step)
            bins = [float(value) for value in analysis.results.bins]
            values = [float(value) for value in analysis.results.rdf]
        except Exception as exc:
            raise MDBlocker("RDF_ANALYSIS_FAILED", f"MDAnalysis InterRDF failed: {exc}") from exc
        if not bins or len(bins) != len(values) or not all(math.isfinite(x) for x in bins + values):
            raise MDBlocker("INVALID_ANALYSIS_RESULT", "InterRDF returned empty, mismatched or non-finite arrays")
        output_data = {
            "schema_version": "1.0.0",
            "result_type": "radial_distribution_function",
            "operation_id": operation_id,
            "distance_angstrom": bins,
            "rdf": values,
            "selection_a": selection_a,
            "selection_b": selection_b,
            "n_frames": n_used,
            "normalization": "MDAnalysis InterRDF norm='rdf'",
            "self_pair_policy": self_pair_policy,
            "units": {"distance": "angstrom", "rdf": "dimensionless"},
        }
        selection_record = {
            "selection_a": selection_a,
            "selection_b": selection_b,
            "selection_a_n_atoms": int(len(group_a)),
            "selection_b_n_atoms": int(len(group_b)),
            "selection_a_indices_sha256": hashlib.sha256(group_a.indices.tobytes()).hexdigest(),
            "selection_b_indices_sha256": hashlib.sha256(group_b.indices.tobytes()).hexdigest(),
            "self_pair_policy": self_pair_policy,
        }
        if len(group_a) <= 10000 and len(group_b) <= 10000:
            selection_record["selection_a_atom_indices_zero_based"] = [int(value) for value in group_a.indices]
            selection_record["selection_b_atom_indices_zero_based"] = [int(value) for value in group_b.indices]
        plot_x, plot_y = bins, values
        plot_x_label, plot_y_label, plot_title = "Distance (Å)", "g(r)", "Radial distribution function"
        units = output_data["units"]
    else:
        selection = _require_string(parameters, "selection")
        msd_type = _require_string(parameters, "msd_type")
        if msd_type not in _ALLOWED_MSD_TYPES:
            raise MDBlocker("INVALID_PARAMETERS", f"msd_type must be one of {sorted(_ALLOWED_MSD_TYPES)}")
        coordinates_unwrapped = parameters.get("coordinates_unwrapped")
        if not isinstance(coordinates_unwrapped, bool):
            raise MDBlocker(
                "COORDINATE_WRAPPING_UNSPECIFIED",
                "coordinates_unwrapped must explicitly state whether the input positions are already no-jump/unwrapped",
            )
        if not coordinates_unwrapped:
            if step != 1 or start != 0:
                raise MDBlocker("INVALID_FRAME_WINDOW", "NoJump unwrapping requires start=0 and step=1 to inspect adjacent saved frames")
            transformations.append(NoJump())
        universe.trajectory.add_transformations(*transformations)
        try:
            selected = universe.select_atoms(selection)
        except Exception as exc:
            raise MDBlocker("INVALID_ATOM_SELECTION", f"MDAnalysis selection failed: {exc}") from exc
        if len(selected) == 0:
            raise MDBlocker("EMPTY_ATOM_SELECTION", "MSD selection must match at least one atom")
        try:
            max_memory_mb = float(parameters.get("max_coordinate_memory_mb", 256))
            max_frames = int(parameters.get("max_frames", 2000))
        except (TypeError, ValueError) as exc:
            raise MDBlocker("INVALID_PARAMETERS", "memory and frame limits must be numeric") from exc
        if not math.isfinite(max_memory_mb) or max_memory_mb <= 0 or max_frames < 2:
            raise MDBlocker("INVALID_PARAMETERS", "max_coordinate_memory_mb and max_frames must be positive")
        if n_used > max_frames:
            raise MDBlocker("RESOURCE_LIMIT", f"MSD frame count {n_used} exceeds max_frames={max_frames}")
        # Conservative allowance for coordinate, per-particle MSD and working arrays.
        estimated_bytes = n_used * len(selected) * 3 * 8 * 4
        if estimated_bytes > max_memory_mb * 1024 * 1024:
            raise MDBlocker(
                "RESOURCE_LIMIT",
                f"estimated MSD working memory {estimated_bytes} bytes exceeds {max_memory_mb:g} MiB",
            )
        fft = parameters.get("fft", False)
        if not isinstance(fft, bool):
            raise MDBlocker("INVALID_PARAMETERS", "fft must be boolean")
        if fft and not _module_available("tidynamics"):
            raise MDBlocker("OPTIONAL_TOOL_UNAVAILABLE", "fft=True requires the optional tidynamics package")
        try:
            analysis = EinsteinMSD(universe, select=selection, msd_type=msd_type, fft=fft)
            analysis.run(start=start, stop=stop, step=step)
            msd_values = [float(value) for value in analysis.results.timeseries]
        except Exception as exc:
            raise MDBlocker("MSD_ANALYSIS_FAILED", f"MDAnalysis EinsteinMSD failed: {exc}") from exc
        if len(msd_values) < 4 or not all(math.isfinite(value) for value in msd_values):
            raise MDBlocker("INVALID_ANALYSIS_RESULT", "EinsteinMSD returned fewer than four finite lag-time points")
        times_ps = [index * effective_time_step_ps for index in range(len(msd_values))]
        fit_fraction = parameters.get("fit_range_fraction", [0.2, 0.8])
        try:
            fit_fraction = tuple(float(value) for value in fit_fraction)
        except (TypeError, ValueError) as exc:
            raise MDBlocker("INVALID_PARAMETERS", "fit_range_fraction must contain two numeric fractions") from exc
        if len(fit_fraction) != 2 or not (0 <= fit_fraction[0] < fit_fraction[1] <= 1):
            raise MDBlocker("INVALID_PARAMETERS", "fit_range_fraction must satisfy 0 <= start < end <= 1")
        fit_start = int(len(times_ps) * fit_fraction[0])
        fit_stop = int(len(times_ps) * fit_fraction[1])
        if fit_stop - fit_start < 3:
            raise MDBlocker("INSUFFICIENT_FIT_POINTS", "diffusion fit range must contain at least three lag-time points")
        try:
            calculate_diffusion_coefficient = _load_diffusion_fitter(fitter_capabilities)
            dimension = len(msd_type)
            diffusion, fit_r2 = calculate_diffusion_coefficient(
                times_ps, msd_values, dim=dimension, fit_range_fraction=fit_fraction
            )
        except MDBlocker:
            raise
        except Exception as exc:
            raise MDBlocker("DIFFUSION_FIT_FAILED", f"chem-scitoolkit diffusion fit failed: {exc}") from exc
        if not math.isfinite(float(diffusion)) or not math.isfinite(float(fit_r2)):
            raise MDBlocker("INVALID_DIFFUSION_RESULT", "diffusion fitter returned non-finite values")
        output_data = {
            "schema_version": "1.0.0",
            "result_type": "mean_squared_displacement",
            "operation_id": operation_id,
            "time_ps": times_ps,
            "msd_angstrom2": msd_values,
            "diffusion_coefficient_1e_minus9_m2_s": float(diffusion),
            "diffusion_fit_r2": float(fit_r2),
            "fit_range_fraction": list(fit_fraction),
            "msd_type": msd_type,
            "selection": selection,
            "n_selected_atoms": int(len(selected)),
            "n_frames": n_used,
            "coordinates_unwrapped": coordinates_unwrapped,
            "units": {
                "time": "ps",
                "msd": "angstrom^2",
                "diffusion_coefficient": "10^-9 m^2/s",
            },
        }
        indices = selected.indices
        selection_record = {
            "selection": selection,
            "n_selected_atoms": int(len(selected)),
            "selected_indices_sha256": hashlib.sha256(indices.tobytes()).hexdigest(),
        }
        if len(indices) <= 10000:
            selection_record["selected_atom_indices_zero_based"] = [int(value) for value in indices]
        plot_x, plot_y = times_ps, msd_values
        plot_x_label, plot_y_label, plot_title = "Time (ps)", "MSD (Å²)", "Mean squared displacement"
        units = output_data["units"]
        if not coordinates_unwrapped:
            warnings.append(
                "MDAnalysis NoJump was applied; validity assumes saved frames are frequent enough to resolve boundary crossings."
            )

    source_records = []
    for artifact_id in input_artifact_ids:
        record_path = project_root / "registry" / "artifacts" / f"{artifact_id}.json"
        record = json.loads(record_path.read_text(encoding="utf-8"))
        source_records.append({
            "artifact_id": artifact_id,
            "sha256": sha256_file(paths[artifact_id]),
            "format_id": record.get("format_id"),
            "role": input_roles.get(artifact_id, "input"),
            "stored_relative_path": record.get("stored_relative_path") or record.get("relative_path"),
        })

    output_dir = project_root / "data" / "derived" / "md"
    output_dir.mkdir(parents=True, exist_ok=True)
    token = uuid.uuid4().hex[:12]
    plot_path = None
    chem_source_verified = False
    chem_source_sha = None
    chem_source_reason = "publication plot was not requested"
    source_data_descriptor = None
    if parameters.get("generate_plot", True):
        chem_source_verified, chem_source_sha, chem_source_reason, _ = _chem_scitoolkit_source_state()
        candidate_plot = output_dir / f"{operation_id.replace('.', '-')}-{token}.png"
        try:
            _save_publication_plot(
                plot_x, plot_y, xlabel=plot_x_label, ylabel=plot_y_label,
                title=plot_title, path=candidate_plot,
            )
            plot_path = candidate_plot
        except MDBlocker as exc:
            warnings.append(str(exc))
        except Exception as exc:
            warnings.append(f"publication figure not generated: {exc}")

    for artifact_id, path in paths.items():
        if sha256_file(path) != initial_hashes[artifact_id]:
            raise MDBlocker("ARTIFACT_CHANGED_DURING_ANALYSIS", f"source Artifact changed during processing: {artifact_id}")
    for source_record in source_records:
        source_record["sha256"] = initial_hashes[source_record["artifact_id"]]
    output_data["warnings"] = list(warnings)

    json_path = output_dir / f"{operation_id.replace('.', '-')}-{token}.json"
    _write_json(json_path, output_data)
    output_artifacts = [
        register_derived_artifact(
            project_root,
            json_path,
            source_artifact_ids=list(input_artifact_ids),
            format_id="json_records",
            source_class="computational_output",
            parser_id="data_analysis.md_operations",
            parser_version=DATA_ANALYSIS_VERSION,
            parse_status="parsed",
            parse_assurance="structurally_validated",
            provenance={
                "operation_id": operation_id,
                "operation_version": _OPERATION_VERSION,
                "source_artifact_ids": list(input_artifact_ids),
                "pipeline_task_id": pipeline_task_id,
                "idempotency_key": idempotency_key,
                "request_fingerprint": request_fingerprint,
                "pipeline_job_analysis": source_metadata.get("pipeline_job_analysis"),
            },
            limitations=["Numerical output only; scientific QC and interpretation are not included."],
        )
    ]
    if plot_path is not None and plot_path.is_file():
        output_artifacts.append(
            register_derived_artifact(
                project_root,
                plot_path,
                source_artifact_ids=list(input_artifact_ids),
                format_id="png_image",
                source_class="manuscript_asset",
                parser_id="chem-scitoolkit.viz",
                parser_version=_distribution_version("chem-scitoolkit"),
                parse_status="parsed",
                parse_assurance="not_applicable",
                provenance={
                    "operation_id": operation_id,
                    "style_api": "my_sci_toolkit.viz.style.apply_style",
                    "export_api": "my_sci_toolkit.io.export.save_publication_figure",
                    "dpi": 600,
                    "chem_scitoolkit_source_sha": chem_source_sha if chem_source_verified else None,
                    "chem_scitoolkit_source_verified": chem_source_verified,
                    "pipeline_task_id": pipeline_task_id,
                    "idempotency_key": idempotency_key,
                    "request_fingerprint": request_fingerprint,
                    "pipeline_job_analysis": source_metadata.get("pipeline_job_analysis"),
                },
            )
        )
        # The Source Data is built from the exact unmodified X/Y sequences supplied
        # to _save_publication_plot above; no recomputation or data-windowing occurs.
        from .figure_source_data import artifact_summary, write_source_data_csv

        if operation_id == "md.rdf":
            source_columns = {
                "distance_angstrom": list(plot_x),
                "radial_distribution_function": list(plot_y),
            }
            source_units = {
                "distance_angstrom": "angstrom",
                "radial_distribution_function": "1",
            }
        else:
            source_columns = {
                "time_ps": list(plot_x),
                "msd_angstrom2": list(plot_y),
            }
            source_units = {"time_ps": "ps", "msd_angstrom2": "angstrom^2"}
        source_data_path = plot_path.with_name(f"{plot_path.stem}_source_data.csv")
        source_data_descriptor = write_source_data_csv(
            project_root,
            source_data_path,
            columns=source_columns,
            units=source_units,
            source_artifact_ids=list(input_artifact_ids),
            operation_id=operation_id,
            operation_version=_OPERATION_VERSION,
            provenance={
                "figure_path": plot_path.relative_to(project_root).as_posix(),
                "plot_x_label": plot_x_label,
                "plot_y_label": plot_y_label,
                "plot_title": plot_title,
                "plot_api": "chem-scitoolkit.my_sci_toolkit.io.export.save_publication_figure",
                "chem_scitoolkit_source_sha": chem_source_sha if chem_source_verified else None,
            },
        )
        output_artifacts.append(source_data_descriptor)
        output_data["source_data_artifact_id"] = source_data_descriptor["artifact_id"]
        output_data["source_data_sha256"] = source_data_descriptor["sha256"]

    mda_version = _distribution_version("MDAnalysis")
    ase_version = _distribution_version("ase")
    chem_version = _distribution_version("chem-scitoolkit")
    parameters_record = dict(parameters)
    parameters_record.pop("_expected_topology_atom_count", None)
    parameters_record.pop("_cell_input_form", None)
    md_provenance = {
        "source_artifacts": source_records,
        "cp2k_md_context": dict(cp2k_md_context) if cp2k_md_context is not None else None,
        "trajectory_artifact_id": trajectory_id,
        "topology_mode": topology_mode,
        "topology_artifact_id": parameters.get("topology_artifact_id"),
        "parser": {"name": "MDAnalysis XYZReader", "version": mda_version},
        "analysis_library": {"name": "MDAnalysis", "version": mda_version},
        "cell_validation_library": {
            "name": "ASE ase.cell.Cell.standard_form(form='lower')",
            "version": ase_version,
            "coordinate_rotation": "not_applied; noncanonical cell orientations are blocked",
        },
        "diffusion_fit_library": (
            {
                "name": "chem-scitoolkit.my_sci_toolkit.md.analysis.calculate_diffusion_coefficient",
                "version": chem_version,
                "source_sha": diffusion_fit_source_sha,
                "source_verified": diffusion_fit_source_sha is not None,
            }
            if operation_id == "md.msd" else None
        ),
        "plot_library": (
            {
                "name": "chem-scitoolkit.my_sci_toolkit.viz.style and my_sci_toolkit.io.export",
                "version": chem_version,
                "source_sha": chem_source_sha if chem_source_verified else None,
                "source_verified": chem_source_verified,
                "source_verification_reason": None if chem_source_verified else chem_source_reason,
            }
            if plot_path is not None else None
        ),
        "operation_id": operation_id,
        "operation_version": _OPERATION_VERSION,
        "selections_and_atom_mapping": selection_record,
        "units": units,
        "time_step_ps": effective_time_step_ps if operation_id == "md.msd" else parameters.get("time_step_ps"),
        "source_frame_time_step_ps": time_step if operation_id == "md.msd" else parameters.get("time_step_ps"),
        "frame_stride": step,
        "cell_dimensions_angstrom": box,
        "cell_mode": "constant",
        "cell_input_form": cell_input_form,
        "cell_orientation_handling": "canonical_frame_required_no_coordinate_rotation",
        "pbc": [True, True, True],
        "parameters": dict(parameters),
        "source_metadata": dict(source_metadata),
        "pipeline_task_id": pipeline_task_id,
        "idempotency_key": idempotency_key,
        "upstream_job_reference": upstream_job_reference,
        "job_reference": dict(source_metadata.get("pipeline_job_analysis", {}).get("job_reference", {}))
            if isinstance(source_metadata.get("pipeline_job_analysis"), Mapping) else None,
        "request_fingerprint": request_fingerprint,
        "qc_status": "not_assessed",
        "warnings": warnings,
        "limitations": [
            "Only constant-cell, fully periodic XYZ trajectories are supported by this adapter.",
            "3x3 and embedded cell vectors must match the MDAnalysis canonical Cartesian basis; no coordinate rotation is performed.",
            "Six cell dimensions declare that coordinates are already in the MDAnalysis canonical Cartesian frame.",
            "XYZ coordinate values are interpreted as Angstrom only after the registered CP2K trajectory unit or an explicit caller declaration establishes Angstrom.",
            "No scientific quality-control decision or mechanistic interpretation is made.",
        ],
    }
    created = create_analysis_run_from_project(
        project_root=project_root,
        input_artifact_ids=list(input_artifact_ids),
        output_artifacts=output_artifacts,
        operation_id=operation_id,
        operation_version=_OPERATION_VERSION,
        parameters=parameters_record,
        software={
            "Data_analysis": DATA_ANALYSIS_VERSION,
            "MDAnalysis": mda_version,
            "ASE": ase_version,
            "chem-scitoolkit": chem_version,
        },
        md_provenance=md_provenance,
        warnings=warnings,
        assumptions=[],
        status="completed",
        persist=False,
    )
    analysis_run = created["analysis_run"]
    analysis_run["qc_status"] = "not_assessed"
    analysis_run["metadata"] = dict(source_metadata)
    analysis_run["pipeline_task_id"] = pipeline_task_id
    analysis_run["idempotency_key"] = idempotency_key
    analysis_run["upstream_job_reference"] = upstream_job_reference
    record_path = persist_dft_analysis_run(str(project_root), analysis_run)
    analysis_run = json.loads(Path(record_path).read_text(encoding="utf-8"))

    from .evidence import build_evidence_package
    evidence_package = build_evidence_package(
        md_analysis_runs=[record_path],
        question=f"MD post-processing evidence for {operation_id}",
    )
    return {
        "status": "completed",
        "operation_id": operation_id,
        "operation_version": _OPERATION_VERSION,
        "result": output_data,
        "output_artifacts": output_artifacts,
        "outputs": [
            artifact_summary(item) if plot_path is not None and item.get("artifact_id") == source_data_descriptor.get("artifact_id")
            else {"artifact_id": item.get("artifact_id"), "sha256": item.get("sha256"), "path": item.get("relative_path") or item.get("stored_relative_path")}
            for item in output_artifacts
        ],
        "evidence": (
            {
                "source_data_artifact_id": source_data_descriptor["artifact_id"],
                "source_data_sha256": source_data_descriptor["sha256"],
                "figure_artifact_id": next(item["artifact_id"] for item in output_artifacts if item.get("format_id") == "png_image"),
            }
            if plot_path is not None and source_data_descriptor is not None else {}
        ),
        "plot_path": str(plot_path) if plot_path else None,
        "analysis_run_id": analysis_run["analysis_run_id"],
        "analysis_run_record": analysis_run,
        "analysis_run": analysis_run,
        "analysis_run_record_path": record_path,
        "evidence_package_id": evidence_package["evidence_package_id"],
        "evidence_package": evidence_package,
        "warnings": warnings,
        "library_versions": {
            "Data_analysis": DATA_ANALYSIS_VERSION,
            "MDAnalysis": mda_version,
            "ASE": ase_version,
            "chem-scitoolkit": chem_version,
        },
    }


def run_md_operation(
    operation_id: str,
    *,
    project_root: str | Path,
    input_artifacts: Sequence[Mapping[str, Any]] | None = None,
    input_artifact_ids: Sequence[str] | None = None,
    parameters: Mapping[str, Any] | None = None,
    metadata: Mapping[str, Any] | None = None,
    pipeline_task_id: str | None = None,
    idempotency_key: str | None = None,
    upstream_job_reference: str | None = None,
    job_artifacts: Sequence[Mapping[str, Any]] | None = None,
    job_reference: Mapping[str, Any] | None = None,
    selected_input_artifact_ids: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Run a registered MD operation using either the legacy or Pipeline public contract.

    Legacy compatibility:
        run_md_operation(operation_id=..., project_root=..., input_artifact_ids=[...],
                         parameters={...})

    Pipeline contract:
        run_md_operation(operation_id, project_root=..., input_artifacts=[...],
                         job_artifacts=[...], parameters={...}, metadata={...},
                         pipeline_task_id=..., idempotency_key=...,
                         upstream_job_reference=...)

    job_artifacts is the explicit Artifact list from one upstream Job Record.
    Every item must include job_reference matching upstream_job_reference,
    plus its registered Artifact ID, SHA-256, format, semantic role and resolved path.
    No directory scan or filename-based association is performed.

    Input paths are re-resolved by registered Artifact ID. Caller-supplied paths,
    hashes, formats and roles are verified before any operation is dispatched.
    """
    try:
        if not isinstance(operation_id, str) or not operation_id.strip():
            raise MDBlocker("INVALID_OPERATION", "operation_id must be a non-empty registered operation ID")
        root = Path(project_root).expanduser().resolve(strict=True)
        if not root.is_dir():
            raise MDBlocker("INVALID_PROJECT_ROOT", "project_root must be an existing directory")
        if not isinstance(parameters, Mapping):
            raise MDBlocker("INVALID_PARAMETERS", "parameters must be a mapping")
        if metadata is None:
            metadata = {}
        if not isinstance(metadata, Mapping):
            raise MDBlocker("INVALID_METADATA", "metadata must be a mapping")
        if (input_artifacts is None) == (input_artifact_ids is None):
            raise MDBlocker(
                "INVALID_INPUT_ARTIFACTS",
                "supply exactly one of input_artifacts (Pipeline API) or input_artifact_ids (legacy API)",
            )

        supplied_parameters = dict(parameters)
        source_metadata = dict(metadata)
        cp2k_md_context = None

        if input_artifacts is not None:
            selected_descriptors = _registered_input_descriptors(
                root, input_artifacts, require_path=True
            )
        else:
            if not isinstance(input_artifact_ids, Sequence) or isinstance(input_artifact_ids, (str, bytes)) or not input_artifact_ids:
                raise MDBlocker("INVALID_INPUT_ARTIFACTS", "input_artifact_ids must be a non-empty sequence")
            if len(set(input_artifact_ids)) != len(input_artifact_ids):
                raise MDBlocker("INVALID_INPUT_ARTIFACTS", "input_artifact_ids must be unique")
            if job_artifacts is not None:
                # The Job Record supplies authoritative descriptor roles and paths;
                # only verify legacy IDs are members of that set below.
                selected_descriptors = [{"artifact_id": artifact_id} for artifact_id in input_artifact_ids]
            else:
                legacy_descriptors = []
                for artifact_id in input_artifact_ids:
                    try:
                        path = resolve_artifact_path(root, artifact_id)
                        record = json.loads(
                            (root / "registry" / "artifacts" / f"{artifact_id}.json").read_text(encoding="utf-8")
                        )
                    except (FileNotFoundError, ValueError, OSError, json.JSONDecodeError) as exc:
                        raise MDBlocker(
                            "ARTIFACT_INTEGRITY_FAILURE",
                            f"cannot resolve registered Artifact {artifact_id}: {exc}",
                        ) from exc
                    legacy_descriptors.append({
                        "artifact_id": artifact_id,
                        "sha256": record.get("sha256"),
                        "format_id": record.get("format_id"),
                        "role": "input",
                        "path": str(path),
                    })
                selected_descriptors = _registered_input_descriptors(
                    root, legacy_descriptors, require_path=False
                )

        if job_artifacts is not None:
            if not isinstance(upstream_job_reference, str) or not upstream_job_reference.strip():
                raise MDBlocker(
                    "CP2K_JOB_REFERENCE_REQUIRED",
                    "job_artifacts requires a non-empty upstream_job_reference",
                )
            if not isinstance(job_artifacts, Sequence) or isinstance(job_artifacts, (str, bytes)) or not job_artifacts:
                raise MDBlocker(
                    "CP2K_JOB_ARTIFACTS_REQUIRED",
                    "job_artifacts must be the non-empty Artifact list from one Pipeline Job Record",
                )
            resolver_job_reference = upstream_job_reference
            if job_reference is not None:
                if not isinstance(job_reference, Mapping) or not job_reference:
                    raise MDBlocker("CP2K_JOB_REFERENCE_REQUIRED", "job_reference must be the complete Pipeline Job reference object")
                resolver_job_reference = job_reference.get("scheduler_job_id")
                if not isinstance(resolver_job_reference, str) or not resolver_job_reference.strip():
                    raise MDBlocker("CP2K_JOB_REFERENCE_REQUIRED", "job_reference.scheduler_job_id is required")
                if upstream_job_reference not in (None, resolver_job_reference):
                    raise MDBlocker("CP2K_JOB_ARTIFACT_CROSS_JOB", "upstream_job_reference differs from job_reference.scheduler_job_id")
            for index, raw in enumerate(job_artifacts):
                if not isinstance(raw, Mapping):
                    raise MDBlocker(
                        "INVALID_JOB_ARTIFACT_DESCRIPTOR",
                        f"job_artifacts[{index}] must be a mapping",
                    )
                declared_job = raw.get("job_reference", raw.get("upstream_job_reference"))
                expected_job = dict(job_reference) if job_reference is not None else upstream_job_reference
                if declared_job != expected_job:
                    raise MDBlocker(
                        "CP2K_JOB_ARTIFACT_CROSS_JOB",
                        f"job_artifacts[{index}] is not explicitly associated with the complete upstream Job reference",
                    )
            verified_job_descriptors = _registered_input_descriptors(
                root, job_artifacts, require_path=True
            )
            job_by_id = {
                item["artifact_id"]: item for item in verified_job_descriptors
            }
            for selected in selected_descriptors:
                associated = job_by_id.get(selected["artifact_id"])
                if associated is None:
                    raise MDBlocker(
                        "CP2K_INPUT_NOT_IN_JOB",
                        f"selected input Artifact {selected['artifact_id']} is not present in the supplied Job Record",
                    )
                for field in ("sha256", "format_id", "path"):
                    if field in selected and selected[field] != associated[field]:
                        raise MDBlocker(
                            "CP2K_JOB_ARTIFACT_IDENTITY_CONFLICT",
                            f"selected input Artifact {selected['artifact_id']} has a different {field} from the Job Record",
                        )
                if input_artifacts is not None and selected["role"] != associated["role"]:
                    raise MDBlocker(
                        "CP2K_JOB_ARTIFACT_ROLE_CONFLICT",
                        f"selected input Artifact {selected['artifact_id']} has a different role from the Job Record",
                    )
            # Retain only the source Artifacts actually used by the resolver.
            # In particular, a same-Job force XYZ is integrity-checked as part
            # of the supplied Job set but is not a calculation input or parent
            # of the RDF/MSD result.
            descriptors = verified_job_descriptors
            declared_wrapping = supplied_parameters.get(
                "coordinates_unwrapped", source_metadata.get("coordinates_unwrapped")
            )
            if not isinstance(declared_wrapping, bool):
                wrapping = source_metadata.get("coordinate_wrapping")
                if isinstance(wrapping, Mapping):
                    declared_wrapping = wrapping.get("coordinates_unwrapped")
                elif wrapping == "unwrapped":
                    declared_wrapping = True
                elif wrapping == "wrapped":
                    declared_wrapping = False
                else:
                    declared_wrapping = None
            resolver_descriptors = descriptors
            if selected_input_artifact_ids is not None:
                selected_ids = list(selected_input_artifact_ids)
                if not selected_ids or len(set(selected_ids)) != len(selected_ids):
                    raise MDBlocker("INVALID_INPUT_ARTIFACTS", "selected_input_artifact_ids must be unique and non-empty")
                selected_by_id = {item["artifact_id"]: item for item in verified_job_descriptors}
                if not set(selected_ids).issubset(selected_by_id):
                    raise MDBlocker("CP2K_INPUT_NOT_IN_JOB", "selected inputs are not all members of the supplied Job manifest")
                resolver_descriptors = [selected_by_id[item] for item in selected_ids]
            try:
                cp2k_md_context = resolve_cp2k_md_metadata(
                    root,
                    resolver_descriptors,
                    trajectory_artifact_id=(
                        supplied_parameters.get("trajectory_artifact_id")
                        or source_metadata.get("trajectory_artifact_id")
                    ),
                    upstream_job_reference=resolver_job_reference,
                    operation_id=operation_id,
                    coordinates_unwrapped=declared_wrapping if isinstance(declared_wrapping, bool) else None,
                    conversion_artifacts=verified_job_descriptors,
                )
            except CP2KMetadataError as exc:
                raise MDBlocker(exc.code, exc.message, details=exc.details) from exc
            used_source_ids = {
                item["artifact_id"] for item in cp2k_md_context.get("sources", [])
                if isinstance(item, Mapping) and isinstance(item.get("artifact_id"), str)
            }
            descriptors = [
                item for item in verified_job_descriptors
                if item["artifact_id"] in used_source_ids
            ]
            effective_parameters = _merge_source_metadata(
                operation_id,
                supplied_parameters,
                cp2k_md_context.get("operation_metadata", {}),
                descriptors,
            )
            # Explicit caller metadata is accepted only if it agrees with the
            # registered CP2K evidence. Conflicts are rejected.
            effective_parameters = _merge_source_metadata(
                operation_id, effective_parameters, source_metadata, descriptors
            )
        else:
            descriptors = selected_descriptors
            effective_parameters = _merge_source_metadata(
                operation_id, supplied_parameters, source_metadata, descriptors
            )

        ids = [item["artifact_id"] for item in descriptors]
        roles = {item["artifact_id"]: item["role"] for item in descriptors}

        has_pipeline_identity = pipeline_task_id is not None or idempotency_key is not None
        if has_pipeline_identity:
            if (
                not isinstance(pipeline_task_id, str) or not pipeline_task_id.strip()
                or not isinstance(idempotency_key, str) or not idempotency_key.strip()
            ):
                raise MDBlocker(
                    "IDEMPOTENCY_IDENTITY_REQUIRED",
                    "pipeline_task_id and idempotency_key must either both be non-empty strings or both be omitted",
                )
        elif pipeline_task_id is not None or idempotency_key is not None:
            raise MDBlocker("IDEMPOTENCY_IDENTITY_REQUIRED", "incomplete Pipeline idempotency identity")
        if upstream_job_reference is not None and not isinstance(upstream_job_reference, str):
            raise MDBlocker("INVALID_UPSTREAM_JOB_REFERENCE", "upstream_job_reference must be a string or None")

        fingerprint = None
        if has_pipeline_identity:
            fingerprint = _request_fingerprint(
                operation_id,
                descriptors,
                supplied_parameters,
                effective_parameters,
                source_metadata,
                pipeline_task_id,
                idempotency_key,
                upstream_job_reference,
                cp2k_md_context=cp2k_md_context,
            )

        return _run_operation(
            project_root=root,
            operation_id=operation_id,
            input_artifact_ids=ids,
            parameters=effective_parameters,
            input_roles=roles,
            supplied_parameters=supplied_parameters,
            source_metadata=source_metadata,
            pipeline_task_id=pipeline_task_id,
            idempotency_key=idempotency_key,
            upstream_job_reference=upstream_job_reference,
            request_fingerprint=fingerprint,
            cp2k_md_context=cp2k_md_context,
        )
    except MDBlocker as exc:
        status = (
            "tool_unavailable"
            if exc.code in {"OPTIONAL_TOOL_UNAVAILABLE", "DIFFUSION_FITTER_UNAVAILABLE"}
            else "unsupported_format"
            if exc.code == "UNSUPPORTED_TRAJECTORY_FORMAT"
            else "unsupported_operation"
            if exc.code == "UNSUPPORTED_OPERATION"
            else "blocked"
        )
        blocker = {"code": exc.code, "message": exc.message}
        if exc.details:
            blocker["details"] = exc.details
        return {
            "status": status,
            "operation_id": operation_id,
            "blocker": blocker,
            "output_artifacts": [],
            "analysis_run_id": None,
            "evidence_package": None,
            "evidence_package_id": None,
            "qc_status": "not_assessed",
        }
    except (FileNotFoundError, ValueError, TypeError, KeyError, OSError, json.JSONDecodeError) as exc:
        return {
            "status": "blocked",
            "operation_id": operation_id,
            "blocker": {"code": "INVALID_INPUT_OR_ARTIFACT", "message": str(exc)},
            "output_artifacts": [],
            "analysis_run_id": None,
            "evidence_package": None,
            "evidence_package_id": None,
            "qc_status": "not_assessed",
        }
