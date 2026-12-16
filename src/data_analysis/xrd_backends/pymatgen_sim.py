"""Optional pymatgen backend for theoretical powder XRD and peak matching."""

from __future__ import annotations

import hashlib
import importlib.metadata
import math
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any


def _blocked() -> dict[str, str]:
    return {
        "status": "BLOCKED",
        "reason_code": "tool_unavailable",
        "dependency": "pymatgen",
        "install_extra": "materials",
        "reason": "pymatgen is required for theoretical XRD simulation",
    }


def _finite_positive(value: object, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite positive number")
    number = float(value)
    if not math.isfinite(number) or number <= 0:
        raise ValueError(f"{name} must be a finite positive number")
    return number


def _finite_nonnegative(value: object, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite non-negative number")
    number = float(value)
    if not math.isfinite(number) or number < 0:
        raise ValueError(f"{name} must be a finite non-negative number")
    return number


def _angle_range(value: object) -> tuple[float, float]:
    if not isinstance(value, (tuple, list)) or len(value) != 2:
        raise ValueError("two_theta_range must contain exactly two numeric bounds")
    low, high = value
    if any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(float(v))
           for v in (low, high)):
        raise ValueError("two_theta_range bounds must be finite numbers")
    result = float(low), float(high)
    if result[0] < 0 or result[1] > 180 or result[0] >= result[1]:
        raise ValueError("two_theta_range must satisfy 0 <= lower < upper <= 180 degrees")
    return result


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _version() -> str | None:
    try:
        return importlib.metadata.version("pymatgen")
    except importlib.metadata.PackageNotFoundError:
        return None


def simulate_pattern(
    cif_path: str | Path,
    *,
    wavelength_angstrom: float | None = None,
    two_theta_range: tuple[float, float] = (5.0, 90.0),
    symprec: float = 0.01,
) -> dict[str, Any]:
    """Simulate a CIF pattern; wavelength must be explicitly supplied by caller."""
    wavelength = _finite_positive(wavelength_angstrom, "wavelength_angstrom")
    angle_range = _angle_range(two_theta_range)
    symmetry_tolerance = _finite_nonnegative(symprec, "symprec")
    source = Path(cif_path).expanduser().resolve(strict=True)
    if not source.is_file() or source.suffix.lower() != ".cif":
        raise ValueError("cif_path must refer to an existing .cif file")
    source_hash = _sha256(source)

    try:
        from pymatgen.core import Structure
        from pymatgen.analysis.diffraction.xrd import XRDCalculator
    except (ImportError, ModuleNotFoundError):
        return _blocked()

    structure = Structure.from_file(str(source))
    calculator = XRDCalculator(wavelength=wavelength, symprec=symmetry_tolerance)
    pattern = calculator.get_pattern(structure, two_theta_range=angle_range)
    max_intensity = max((float(item) for item in pattern.y), default=0.0)
    peaks: list[dict[str, Any]] = []
    for index, (angle, intensity, spacing) in enumerate(
        zip(pattern.x, pattern.y, pattern.d_hkls, strict=True)
    ):
        hkls = [
            {
                "hkl": [int(v) for v in entry.get("hkl", ())],
                "multiplicity": int(entry.get("multiplicity", 1)),
            }
            for entry in pattern.hkls[index]
        ]
        raw_intensity = float(intensity)
        peaks.append({
            "two_theta_deg": float(angle),
            "d_spacing_angstrom": float(spacing),
            "relative_intensity": 100.0 * raw_intensity / max_intensity if max_intensity else 0.0,
            "hkls": hkls,
        })

    lattice = structure.lattice
    return {
        "status": "completed",
        "engine": "pymatgen",
        "wavelength_angstrom": wavelength,
        "two_theta_range_deg": list(angle_range),
        "cif_sha256": source_hash,
        "pymatgen_version": _version(),
        "structure": {
            "formula": structure.composition.reduced_formula,
            "a": float(lattice.a),
            "b": float(lattice.b),
            "c": float(lattice.c),
            "alpha": float(lattice.alpha),
            "beta": float(lattice.beta),
            "gamma": float(lattice.gamma),
            "volume": float(lattice.volume),
        },
        "peak_count": len(peaks),
        "peaks": peaks,
        "limitations": [
            "Theoretical intensities depend on structure, wavelength, and calculator settings.",
            "A simulated pattern is a candidate reference, not experimental phase confirmation.",
        ],
    }


def _angle(peak: Mapping[str, Any], label: str) -> float:
    for key in ("two_theta_deg", "x_position", "two_theta"):
        if key in peak:
            value = peak[key]
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)):
                raise ValueError(f"{label} peak {key} must be a finite number")
            return float(value)
    raise ValueError(f"{label} peak must contain a two-theta position")


def _spacing(peak: Mapping[str, Any]) -> float | None:
    value = peak.get("d_spacing_angstrom")
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)) or float(value) <= 0:
        raise ValueError("d_spacing_angstrom must be a finite positive number")
    return float(value)


def match_experimental_peaks(
    exp_peaks: Sequence[Mapping[str, Any]],
    calc_peaks: Sequence[Mapping[str, Any]] | Mapping[str, Any],
    *,
    two_theta_tolerance_deg: float = 0.15,
    d_rel_tolerance: float | None = None,
) -> dict[str, Any]:
    """Match calculated peaks one-to-one and retain unassigned experimental peaks."""
    tolerance = _finite_nonnegative(two_theta_tolerance_deg, "two_theta_tolerance_deg")
    if d_rel_tolerance is not None:
        relative_tolerance = _finite_nonnegative(d_rel_tolerance, "d_rel_tolerance")
    else:
        relative_tolerance = None
    calculated = calc_peaks.get("peaks", ()) if isinstance(calc_peaks, Mapping) else calc_peaks
    if isinstance(exp_peaks, (str, bytes)) or isinstance(calculated, (str, bytes)):
        raise ValueError("peak collections must be sequences of mappings")
    experimental = list(exp_peaks)
    theoretical = list(calculated)
    if any(not isinstance(peak, Mapping) for peak in experimental + theoretical):
        raise ValueError("every peak must be a mapping")

    exp_angles = [_angle(peak, "experimental") for peak in experimental]
    calc_angles = [_angle(peak, "calculated") for peak in theoretical]
    exp_d = [_spacing(peak) for peak in experimental]
    calc_d = [_spacing(peak) for peak in theoretical]
    candidates = []
    for ci, ca in enumerate(calc_angles):
        for ei, ea in enumerate(exp_angles):
            delta = ea - ca
            if abs(delta) > tolerance:
                continue
            if relative_tolerance is not None:
                if exp_d[ei] is None or calc_d[ci] is None:
                    continue
                if abs(exp_d[ei] - calc_d[ci]) / calc_d[ci] > relative_tolerance:
                    continue
            candidates.append((abs(delta), ci, ei, delta))

    used_calc: set[int] = set()
    used_exp: set[int] = set()
    chosen: dict[int, tuple[int, float]] = {}
    for _, ci, ei, delta in sorted(candidates):
        if ci not in used_calc and ei not in used_exp:
            used_calc.add(ci)
            used_exp.add(ei)
            chosen[ci] = (ei, delta)

    matches = []
    for ci, peak in enumerate(theoretical):
        if ci not in chosen:
            matches.append({
                "match_status": "unmatched",
                "matched": False,
                "calculated_peak": dict(peak),
                "experimental_peak": None,
                "delta_two_theta_deg": None,
            })
        else:
            ei, delta = chosen[ci]
            matches.append({
                "match_status": "matched",
                "matched": True,
                "calculated_peak": dict(peak),
                "experimental_peak": dict(experimental[ei]),
                "delta_two_theta_deg": delta,
            })
    coverage = len(used_calc) / len(theoretical) if theoretical else 0.0
    unmatched = [dict(peak) for i, peak in enumerate(experimental) if i not in used_exp]
    return {
        "status": "completed",
        "match_status": "candidate_match_only",
        "interpretation": "Peak agreement is screening evidence only; it does not confirm a material phase.",
        "two_theta_tolerance_deg": tolerance,
        "d_rel_tolerance": relative_tolerance,
        "theoretical_peak_count": len(theoretical),
        "matched_theoretical_peak_count": len(used_calc),
        "unmatched_theoretical_peak_count": len(theoretical) - len(used_calc),
        "coverage": coverage,
        "coverage_percent": coverage * 100.0,
        "matches": matches,
        "unmatched_peaks": unmatched,
    }


__all__ = ["match_experimental_peaks", "simulate_pattern"]
