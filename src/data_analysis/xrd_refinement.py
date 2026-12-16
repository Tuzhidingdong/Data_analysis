"""Staged GSAS-II Rietveld/Le Bail/Pawley refinement orchestration."""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from .xrd_backends.gsas2_adapter import run_gsas2_refinement
from .xrd_diagnostics import diagnose_refinement
from .xrd_qpa import quantitative_phase_analysis

METHODS = {"rietveld", "le_bail", "pawley"}
PROFILE_MODES = {"fast", "balanced", "high_accuracy"}


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _stages(profile_mode: str, method: str, preferred_orientation: bool) -> list[dict[str, Any]]:
    scale_bg: dict[str, Any] = {
        "stage_name": "scale_background",
        "Background": {"type": "chebyschev-1", "no. coeffs": 6, "refine": True},
    }
    if method != "pawley":
        # Refine per-phase HAP scales (the quantities consumed by ComputeMassFracs),
        # rather than a second independent histogram-level scale parameter.
        scale_bg["hap"] = {"Scale": True}
    lattice = {
        "stage_name": "zero_displacement_lattice",
        "Instrument Parameters": ["Zero"],
        # Geometry-specific sample displacement is injected after validation.
        "cell": True,
    }
    if profile_mode == "fast":
        return [scale_bg, lattice]
    stages = [scale_bg, lattice]
    stages.append({
        "stage_name": "profile_broadening",
        "Instrument Parameters": ["U", "V", "W", "X", "Y"],
    })
    if profile_mode == "high_accuracy":
        stages.append({
            "stage_name": "sample_size_microstrain",
            "hap": {
                "Size": {"type": "isotropic", "refine": True},
                "Mustrain": {"type": "isotropic", "refine": True},
            },
        })
    stages.append({
        "stage_name": "isotropic_displacement_and_texture",
        "uiso": method == "rietveld",
        "preferred_orientation": bool(preferred_orientation),
    })
    return stages


def _validate_call(
    *, method: str, profile_mode: str, wavelength_angstrom: float | None,
    geometry: str | None, instrument_profile_path: str | Path | None,
) -> tuple[float, str, str | None]:
    if method not in METHODS:
        raise ValueError(f"method must be one of {sorted(METHODS)}")
    if profile_mode not in PROFILE_MODES:
        raise ValueError(f"profile_mode must be one of {sorted(PROFILE_MODES)}")
    if wavelength_angstrom is None:
        raise ValueError("wavelength_angstrom must be explicitly supplied; no Cu K-alpha default is used")
    wavelength = float(wavelength_angstrom)
    if not math.isfinite(wavelength) or wavelength <= 0:
        raise ValueError("wavelength_angstrom must be a finite positive number")
    if geometry is None or not str(geometry).strip():
        raise ValueError("geometry must be explicitly supplied")
    normalized_geometry = str(geometry).strip().lower().replace("-", "_").replace(" ", "_")
    if normalized_geometry not in {"bragg_brentano", "debye_scherrer", "transmission"}:
        raise ValueError("geometry must be bragg_brentano, debye_scherrer, or transmission")
    instrument = None
    if instrument_profile_path is not None:
        instrument = Path(instrument_profile_path).expanduser().resolve(strict=True)
        if instrument.suffix.lower() != ".instprm" or not instrument.is_file():
            raise ValueError("instrument_profile_path must be an existing .instprm file")
    if profile_mode == "high_accuracy" and instrument is None:
        raise ValueError("high_accuracy profile_mode requires instrument_profile_path (.instprm)")
    return wavelength, normalized_geometry, str(instrument) if instrument else None


def _read_profile(path: Path) -> dict[str, list[float]]:
    import csv
    with path.open(encoding="utf-8", newline="") as stream:
        rows = list(csv.DictReader(stream))
    required = ("two_theta_deg", "y_obs", "y_calc", "y_bkg", "y_diff")
    if not rows or any(key not in rows[0] for key in required):
        raise ValueError("calculated_profile.csv does not contain the required profile columns")
    profile = {key: [float(row[key]) for row in rows] for key in required}
    if any(not math.isfinite(value) for values in profile.values() for value in values):
        raise ValueError("calculated_profile.csv contains non-finite values")
    return profile


def refine_xrd(
    observed_profile_path: str | Path,
    phases: Sequence[str | Path | Mapping[str, Any]],
    output_dir: str | Path,
    *,
    wavelength_angstrom: float | None,
    geometry: str | None,
    method: str = "rietveld",
    profile_mode: str = "balanced",
    instrument_profile_path: str | Path | None = None,
    gsas2_path: str | Path | None = None,
    gsas2_python: str | Path | None = None,
    preferred_orientation: bool = False,
    instrument_profile_calibrated: bool = False,
    internal_standard: Mapping[str, Any] | None = None,
    march_dollase: Mapping[str, float] | None = None,
    residual_asymmetry: bool = False,
    runner: Callable[[Mapping[str, Any], Path], Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Run staged refinement and emit GPX, profile, QPA, and diagnostic reports.

    The output directory must be new or empty. All GSAS-II projects, .bak files,
    and bridge temporary material are confined to its ``refinement`` subfolder.
    """
    wavelength, geometry_name, instrument = _validate_call(
        method=method, profile_mode=profile_mode,
        wavelength_angstrom=wavelength_angstrom, geometry=geometry,
        instrument_profile_path=instrument_profile_path,
    )
    target = Path(output_dir).expanduser().resolve()
    if target.exists():
        if not target.is_dir():
            raise NotADirectoryError(f"refinement output path is not a directory: {target}")
        if any(target.iterdir()):
            raise FileExistsError(f"refusing to overwrite non-empty output directory: {target}")

    stages = _stages(profile_mode, method, preferred_orientation)
    for stage in stages:
        if stage.get("stage_name") == "zero_displacement_lattice":
            stage["Sample Parameters"] = ["Shift"] if geometry_name == "bragg_brentano" else ["DisplaceX"]

    request = {
        "observed_profile_path": str(Path(observed_profile_path).expanduser().resolve(strict=True)),
        "phases": phases,
        "wavelength_angstrom": wavelength,
        "geometry": geometry_name,
        "instrument_profile_path": instrument,
        "method": method,
        "profile_mode": profile_mode,
        "stages": stages,
    }
    engine_result = run_gsas2_refinement(
        request, target, gsas2_path=gsas2_path, gsas2_python=gsas2_python, runner=runner
    )
    if engine_result.get("status") == "BLOCKED":
        return engine_result

    refinement_dir = target / "refinement"
    project_path = Path(engine_result.get("project_path", refinement_dir / "project.gpx")).resolve()
    profile_path = Path(engine_result.get("profile_path", refinement_dir / "calculated_profile.csv")).resolve()
    if not project_path.is_file():
        raise RuntimeError("GSAS-II completed without producing a usable project.gpx")
    if not profile_path.is_file():
        profile_values = engine_result.get("profile")
        if not isinstance(profile_values, Mapping):
            raise RuntimeError("GSAS-II completed without calculated_profile.csv or profile arrays")
        import csv
        columns = ("two_theta_deg", "y_obs", "y_calc", "y_bkg", "y_diff")
        with profile_path.open("x", newline="", encoding="utf-8") as stream:
            writer = csv.writer(stream, lineterminator="\n")
            writer.writerow(columns)
            writer.writerows(zip(*(profile_values[key] for key in columns)))
    if not profile_path.resolve().is_relative_to(refinement_dir.resolve()):
        raise ValueError("calculated profile must be written under output_dir/refinement")
    if not project_path.resolve().is_relative_to(refinement_dir.resolve()):
        raise ValueError("project.gpx must be written under output_dir/refinement")
    profile = _read_profile(profile_path)

    phase_results = list(engine_result.get("phase_fractions") or [])
    for phase in phase_results:
        cif = Path(str(phase.get("cif_path", ""))).expanduser().resolve(strict=True)
        if not cif.is_relative_to(refinement_dir.resolve()):
            raise ValueError("refined CIF exports must be written under output_dir/refinement")
    if phase_results and not (refinement_dir / "refined_structure.cif").exists():
        # A multi-phase convenience CIF is a standards-compliant multi-data-block
        # file containing every per-phase export, not just the first phase.
        combined = "\n\n".join(
            Path(phase["cif_path"]).read_text(encoding="utf-8", errors="strict").rstrip()
            for phase in phase_results
        ) + "\n"
        (refinement_dir / "refined_structure.cif").write_text(
            combined, encoding="utf-8", newline="\n"
        )
    structure_path = refinement_dir / "refined_structure.cif"
    if not structure_path.is_file():
        raise RuntimeError("GSAS-II completed without exporting refined_structure.cif")

    qpa_report = quantitative_phase_analysis(phase_results, target, internal_standard=internal_standard, method=method)
    diagnostic_report = diagnose_refinement(
        y_diff=profile["y_diff"],
        cells_before=engine_result.get("cells_before"),
        cells_after=engine_result.get("cells_after"),
        parameters=engine_result.get("parameters"),
        parameter_correlations=engine_result.get("parameter_correlations"),
        parameter_names=engine_result.get("parameter_names"),
        instrument_profile_calibrated=instrument_profile_calibrated,
        march_dollase=engine_result.get("march_dollase") or march_dollase,
        residual_asymmetry=bool(engine_result.get("residual_asymmetry", residual_asymmetry)),
        converged=bool(engine_result.get("stage_results") and engine_result["stage_results"][-1].get("converged")),
        output_dir=target,
    )

    report_path = target / "refinement_report.json"
    report = {
        "schema_version": "1.0.0",
        "operation": "xrd.refinement",
        "status": "completed",
        "engine": "gsas2",
        "method": method,
        "profile_mode": profile_mode,
        "geometry": geometry_name,
        "wavelength_angstrom": wavelength,
        "instrument_profile_path": instrument,
        "instrument_profile_calibrated": bool(instrument_profile_calibrated),
        "stages": engine_result.get("stage_results", []),
        "converged": bool(engine_result.get("stage_results") and engine_result["stage_results"][-1].get("converged")),
        "diagnostic_status": diagnostic_report["diagnostic_status"],
        "scientific_qc": diagnostic_report["scientific_qc"],
        "qpa_status": qpa_report["status"],
        "qpa_normalization_basis": qpa_report["normalization_basis"],
        "artifacts": {},
        "warnings": [
            "Convergence is numerical only; scientific_qc remains not_assessed until human scientific review.",
            *qpa_report.get("warnings", []),
            *[item["message"] for item in diagnostic_report.get("findings", []) if item["severity"] != "info"],
        ],
    }
    output_files = {
        "project_gpx": project_path,
        "refined_structure_cif": structure_path,
        "calculated_profile_csv": profile_path,
        "phase_fractions_csv": target / "phase_fractions.csv",
        "qpa_report_json": target / "qpa_report.json",
        "refinement_diagnostics_json": target / "refinement_diagnostics.json",
    }
    for key, path in output_files.items():
        report["artifacts"][key] = {"path": str(path.relative_to(target)), "sha256": _sha256(path)}
    with report_path.open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write("\n")
    report["artifacts"]["refinement_report_json"] = {
        "path": report_path.name,
        "sha256": _sha256(report_path),
    }
    return {
        "status": "completed",
        "engine": "gsas2",
        "output_dir": str(target),
        "refinement_dir": str(refinement_dir),
        "report": report,
        "qpa": qpa_report,
        "diagnostics": diagnostic_report,
    }
