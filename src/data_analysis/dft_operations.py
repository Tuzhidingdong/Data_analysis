"""Registry-backed DFT operations with a deliberately small stable surface."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .dft_provenance import (
    create_dft_analysis_run,
    create_dft_analysis_run_from_project,
    persist_dft_analysis_run,
    package_normalized_dft_result,
)
from .dft_readers import read_dft_file, list_dft_readers
from .chem_scitoolkit_operations import (
    attach_cube_slice_source_data,
    attach_scf_source_data,
    run_chem_scitoolkit_operation,
)

_REGISTRY_DIR = Path(__file__).resolve().parents[2] / "registries"


def list_dft_operations() -> list[dict[str, Any]]:
    """Return DFT operations declared in operations.json."""
    payload = json.loads((_REGISTRY_DIR / "operations.json").read_text(encoding="utf-8"))
    prefixes = ("dft.", "md.cp2k.", "md.diffusion.", "viz.panel.")
    return [item for item in payload.get("operations", []) if str(item.get("operation_id", "")).startswith(prefixes)]


def get_dft_operation(operation_id: str) -> dict[str, Any] | None:
    return next((item for item in list_dft_operations() if item.get("operation_id") == operation_id), None)


def run_dft_operation(operation_id: str, **parameters: Any) -> dict[str, Any]:
    """Invoke a supported registered DFT operation and preserve explicit failure states."""
    descriptor = get_dft_operation(operation_id)
    if descriptor is None:
        return {"status": "unsupported_operation", "operation_id": operation_id,
                "error": f"operation {operation_id!r} is not registered"}
    if descriptor.get("status") != "implemented":
        return {"status": "operation_unavailable", "operation_id": operation_id,
                "error": f"operation is registered with status {descriptor.get('status')!r}"}
    if operation_id == "dft.scf.convergence.plot":
        from .cp2k_scf import plot_scf_convergence
        result = plot_scf_convergence(**parameters)
        if result.get("status") in {"completed", "completed_with_warnings"}:
            result = attach_scf_source_data(parameters["project_root"], result)
        return result
    if operation_id == "dft.cube.read":
        from .cp2k_cube import read_cube_artifact
        return read_cube_artifact(**parameters)
    if operation_id == "dft.cube.slice.plot":
        from .dft_cube_slice import plot_cube_slice
        result = plot_cube_slice(**parameters)
        if result.get("status") in {"completed", "completed_with_warnings"}:
            result = attach_cube_slice_source_data(parameters["project_root"], result, parameters)
        return result
    if operation_id == "dft.cube.cdd":
        from .dft_electronic_properties import run_cube_cdd
        return run_cube_cdd(**parameters)
    if operation_id == "dft.fukui.analysis":
        from .dft_electronic_properties import run_fukui_analysis
        return run_fukui_analysis(**parameters)
    if operation_id == "dft.multiwfn.bond_order":
        from .dft_electronic_properties import run_multiwfn_bond_order
        return run_multiwfn_bond_order(**parameters)
    if operation_id == "dft.pdos.d_band_center":
        from .dft_electronic_properties import run_d_band_center
        return run_d_band_center(**parameters)
    if operation_id == "dft.charge.bader":
        from .dft_electronic_properties import run_bader_with_density_gate
        return run_bader_with_density_gate(**parameters)
    if operation_id == "dft.pdos.plot":
        return run_chem_scitoolkit_operation(operation_id, **parameters)
    if operation_id.startswith("dft.plot."):
        from .dft_publication_plots import run_publication_plot
        return run_publication_plot(operation_id, **parameters)
    if operation_id.startswith((
        "dft.charge.", "dft.cube.diff", "dft.vacuum.", "dft.vibrations.",
        "dft.thermochemistry.", "dft.multiwfn.", "md.cp2k.", "md.diffusion.", "viz.panel.",
    )):
        return run_chem_scitoolkit_operation(operation_id, **parameters)
    if operation_id == "dft.artifact.read":
        result = read_dft_file(**parameters)
        return {**result, "operation_id": operation_id, "operation_version": "1.0.0"}
    if operation_id == "dft.provenance.package":
        if "project_root" in parameters and "input_artifact_ids" in parameters:
            package_parameters = dict(parameters)
            package_parameters.setdefault("operation_id", operation_id)
            record = create_dft_analysis_run_from_project(**package_parameters)
        else:
            record = {"analysis_run": create_dft_analysis_run(**parameters), "record_path": None}
        return {"status": "completed", "operation_id": operation_id,
                "operation_version": "1.0.0", **record}
    if operation_id == "dft.normalized_result.package":
        result = package_normalized_dft_result(**parameters)
        return {"status": "completed", "operation_id": operation_id,
                "operation_version": "1.0.0", "result": result}
    if operation_id == "dft.analysis_run.persist":
        record_path = persist_dft_analysis_run(**parameters)
        return {"status": "completed", "operation_id": operation_id,
                "operation_version": "1.0.0", "record_path": str(record_path)}
    return {"status": "operation_unavailable", "operation_id": operation_id,
            "error": "registry entry has no dispatcher implementation"}


def dft_capabilities(format_id: str | None = None) -> dict[str, Any]:
    """Report operation registrations and reader availability for the requested format."""
    return {
        "operations": list_dft_operations(),
        "readers": list_dft_readers(format_id),
    }
