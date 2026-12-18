"""Headless, isolated GSAS-II scripting adapter for powder-profile refinement.

GSAS-II is optional and is imported only when an engine run is requested. The
adapter deliberately writes every GSAS-II project, backup and bridge artifact
under ``output_dir/refinement``.
"""
from __future__ import annotations

import csv
import importlib
import json
import math
import os
import subprocess
import shutil
import sys
import threading
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from .protocols import build_blocked_result

BLOCKED_EXTRA = "xrd-gsas2"
_PROFILE_COLUMNS = ("two_theta_deg", "y_obs", "y_calc", "y_bkg", "y_diff")
_PROCESS_ISOLATION_LOCK = threading.RLock()


def blocked_result(reason: str = "GSAS-II scripting interface is unavailable") -> dict[str, Any]:
    """Return the shared machine-readable optional-engine BLOCKED payload."""
    return build_blocked_result("gsas2", "GSAS-II", BLOCKED_EXTRA, reason)


_CELL_PARAMETER_ALIASES = (
    ("length_a", ("lengtha", "a")),
    ("length_b", ("lengthb", "b")),
    ("length_c", ("lengthc", "c")),
    ("angle_alpha", ("anglealpha", "alpha")),
    ("angle_beta", ("anglebeta", "beta")),
    ("angle_gamma", ("anglegamma", "gamma")),
)
_POLARIZ_WARNING = (
    "Histogram Instrument Parameters do not contain Polariz.; GSAS-II 5.11.2 "
    "may skip its initial objective-function evaluation and produce an all-zero "
    "y_calc. Check that the .instprm contains Polariz. (for example Polariz.:0.7) "
    "and inspect project.lst. The adapter does not modify the .instprm file."
)
_ZERO_PROFILE_ERROR = (
    "GSAS-II calculated profile y_calc is entirely zero; refusing to report "
    "refinement as completed. Check that the .instprm contains required "
    "parameters such as Polariz. (for example Polariz.:0.7) and inspect project.lst."
)


def _normalize_cell(raw_cell: Any) -> list[float]:
    """Normalize GSAS-II cell output (mapping or sequence) to six finite floats."""
    if isinstance(raw_cell, Mapping):
        normalized = {
            "".join(character for character in str(key).casefold() if character.isalnum()): value
            for key, value in raw_cell.items()
        }
        raw_values: list[Any] = []
        for field, aliases in _CELL_PARAMETER_ALIASES:
            matches = [normalized[key] for key in aliases if key in normalized]
            if not matches:
                raise ValueError(
                    f"GSAS-II cell mapping is missing required parameter {field!r}"
                )
            raw_values.append(matches[0])
    elif isinstance(raw_cell, Sequence) and not isinstance(raw_cell, (str, bytes, bytearray)):
        if len(raw_cell) < 6:
            raise ValueError("GSAS-II cell sequence must contain at least six parameters")
        raw_values = list(raw_cell[:6])
    else:
        raise ValueError("GSAS-II cell must be a mapping or a sequence of six parameters")

    values: list[float] = []
    for field, value in zip(
        ("length_a", "length_b", "length_c", "angle_alpha", "angle_beta", "angle_gamma"),
        raw_values,
    ):
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError(f"GSAS-II cell parameter {field!r} is not numeric") from exc
        if not math.isfinite(number):
            raise ValueError(f"GSAS-II cell parameter {field!r} must be finite")
        values.append(number)
    return values


def _validate_calculated_profile(profile: Mapping[str, Sequence[float]]) -> None:
    """Reject an all-zero calculated profile before a caller can report success."""
    y_calc = profile.get("y_calc", [])
    y_obs = profile.get("y_obs", [])
    if not y_calc or max(abs(float(value)) for value in y_calc) == 0.0:
        if any(float(value) != 0.0 for value in y_obs):
            raise RuntimeError(
                _ZERO_PROFILE_ERROR.replace(
                    "is entirely zero",
                    "is entirely zero while y_obs contains non-zero observations",
                )
            )
        raise RuntimeError(_ZERO_PROFILE_ERROR)


def _has_polariz_parameter(instrument_parameters: Mapping[str, Any]) -> bool:
    return any(
        "".join(character for character in str(key).casefold() if character.isalnum())
        == "polariz"
        for key in instrument_parameters
    )


def _get_inst_param_value(inst_dict: Mapping[str, Any], key: str, default: Any = None) -> Any:
    """Read a scalar from either legacy [value, refine] or current GSAS-II rows.

    GSAS-II 5.11.x stores [initial_value, current_value, refine_flag].
    Always use the current value at index 1 for that shape, never its flag.
    """
    item = inst_dict.get(key, default)
    if isinstance(item, (list, tuple)):
        if len(item) >= 3:
            return item[1]
        if len(item) == 2:
            return item[0]
        if len(item) == 1:
            return item[0]
        return default
    return item


def _set_inst_param_value(
    inst_dict: dict[str, Any], key: str, value: Any, refine: bool | None = None
) -> None:
    """Update an instrument scalar without discarding GSAS-II's row fields."""
    existing = inst_dict.get(key)
    if isinstance(existing, (list, tuple)) and len(existing) >= 3:
        updated = list(existing)
        updated[0] = value
        updated[1] = value
        if refine is not None:
            updated[2] = bool(refine)
    elif isinstance(existing, (list, tuple)) and len(existing) == 2:
        updated = list(existing)
        updated[0] = value
        if refine is not None:
            updated[1] = bool(refine)
    else:
        updated = [value, value, bool(refine) if refine is not None else False]
    inst_dict[key] = updated


def _sample_parameter_row(histogram: Any) -> dict[str, Any]:
    sample_parameters = histogram.data.get("Sample Parameters")
    if isinstance(sample_parameters, Mapping):
        return sample_parameters
    if isinstance(sample_parameters, Sequence) and not isinstance(
        sample_parameters, (str, bytes, bytearray)
    ):
        for row in sample_parameters:
            if isinstance(row, dict):
                return row
    if sample_parameters is None:
        histogram.data["Sample Parameters"] = {}
        return histogram.data["Sample Parameters"]
    raise ValueError("GSAS-II histogram has no editable Sample Parameters row")


def _sample_parameter_value(histogram: Any, key: str, default: Any = None) -> Any:
    row = _sample_parameter_row(histogram)
    item = row.get(key, default)
    if isinstance(item, (list, tuple)):
        return item[0] if item else default
    return item


def _set_sample_parameter_value(histogram: Any, key: str, value: float) -> None:
    """Set a sample-position seed without discarding legacy/current row flags."""
    row = _sample_parameter_row(histogram)
    existing = row.get(key)
    if isinstance(existing, (list, tuple)) and len(existing) >= 3:
        updated = list(existing)
        updated[0] = value
        updated[1] = value
    elif isinstance(existing, (list, tuple)) and len(existing) == 2:
        updated = list(existing)
        updated[0] = value
    elif isinstance(existing, (list, tuple)) and len(existing) == 1:
        updated = [value]
    else:
        updated = [value, False]
    row[key] = updated


def _set_sample_parameter_refinement(
    histogram: Any, key: str, refine: bool
) -> None:
    """Lock/unlock a sample parameter while preserving its stored value."""
    row = _sample_parameter_row(histogram)
    existing = row.get(key, 0.0)
    if isinstance(existing, (list, tuple)) and len(existing) >= 3:
        updated = list(existing)
        updated[2] = bool(refine)
    elif isinstance(existing, (list, tuple)) and len(existing) == 2:
        updated = list(existing)
        updated[1] = bool(refine)
    elif isinstance(existing, (list, tuple)) and len(existing) == 1:
        updated = [existing[0], bool(refine)]
    else:
        updated = [existing, bool(refine)]
    row[key] = updated


def _reflection_angles(value: Any) -> list[float]:
    """Extract GSAS-II powder reflection 2theta positions (RefList column 5)."""
    angles: list[float] = []
    if isinstance(value, Mapping):
        direct_keys = ("two_theta_deg", "position", "pos", "positions", "peaks")
        for key in direct_keys:
            if key in value:
                angles.extend(_reflection_angles(value[key]))
        if not any(key in value for key in direct_keys):
            for key in ("RefList", "reflist", "reflections", "Reflection List"):
                if key in value:
                    angles.extend(_reflection_angles(value[key]))
            if not angles:
                for nested in value.values():
                    angles.extend(_reflection_angles(nested))
    elif isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        if len(value) >= 6 and not any(
            isinstance(item, (Mapping, list, tuple)) for item in value
        ):
            try:
                angles.append(float(value[5]))
            except (TypeError, ValueError, OverflowError):
                pass
        else:
            for row in value:
                if isinstance(row, Mapping):
                    for key in ("two_theta_deg", "position", "pos", "two_theta"):
                        if key in row:
                            try:
                                angles.append(float(row[key]))
                            except (TypeError, ValueError, OverflowError):
                                pass
                            break
                else:
                    angles.extend(_reflection_angles(row))
    return [number for number in angles if math.isfinite(number)]


def _write_bragg_positions(
    g2: Any,
    histogram: Any,
    phases: Sequence[tuple[Mapping[str, Any], Any]],
    profile: Mapping[str, Sequence[float]],
    target: Path,
    wavelength_angstrom: float,
    geometry: str,
    warnings: list[str] | None = None,
) -> dict[str, list[float]]:
    """Export observed-range Bragg positions using GSAS-II's refined RefList."""
    x_values = [float(value) for value in profile.get("two_theta_deg", [])]
    if not x_values:
        positions = {record["phase_name"]: [] for record, _ in phases}
    else:
        low, high = min(x_values), max(x_values)
        reflection_lists: Any = getattr(histogram, "data", {}).get("Reflection Lists", {})
        reflections_method = getattr(histogram, "reflections", None)
        if callable(reflections_method):
            try:
                reflection_lists = reflections_method()
            except Exception:
                pass
        positions = {}
        for record, phase in phases:
            phase_name = str(record["phase_name"])
            phase_reflections = (
                reflection_lists.get(phase_name)
                if isinstance(reflection_lists, Mapping)
                else None
            )
            angles: list[float] = []
            if isinstance(phase_reflections, Mapping):
                reflection_rows = phase_reflections.get("RefList")
                position_index = 6 if phase_reflections.get("Super", False) else 5
                if reflection_rows is not None:
                    for row in reflection_rows:
                        try:
                            angle = float(row[position_index])
                        except (IndexError, KeyError, TypeError, ValueError, OverflowError):
                            continue
                        if math.isfinite(angle) and low <= angle <= high:
                            angles.append(angle)
            elif phase_reflections is not None:
                angles = _reflection_angles(phase_reflections)
                angles = [angle for angle in angles if low <= angle <= high]

            if not angles:
                # Older GSAS-II versions may not expose populated RefList data.
                # Reconstruct from the refined cell and apply GSAS-II's documented
                # geometry-specific sample-position correction in micrometres.
                try:
                    general = phase.data.get("General", {})
                    space_group = general.get("SGData", {}).get("SpGrp")
                    cell = _normalize_cell(phase.get_cell())
                    theta_max = math.radians(min(179.0, max(0.1, high)) / 2.0)
                    d_min = wavelength_angstrom / (2.0 * math.sin(theta_max))
                    generated = g2.GenerateReflections(space_group, cell, dmin=d_min)
                    radius = float(
                        _sample_parameter_value(histogram, "Gonio. radius", 0.0) or 0.0
                    )
                    shift_key = "Shift" if geometry == "Bragg-Brentano" else "DisplaceX"
                    displacement_x = float(
                        _sample_parameter_value(histogram, shift_key, 0.0) or 0.0
                    )
                    displacement_y = float(
                        _sample_parameter_value(histogram, "DisplaceY", 0.0) or 0.0
                    )
                    if (displacement_x or displacement_y) and radius <= 0:
                        warning = (
                            f"Could not apply {shift_key} to fallback Bragg positions "
                            "because Sample Parameters Gonio. radius is missing or non-positive."
                        )
                        if warnings is not None and warning not in warnings:
                            warnings.append(warning)
                        generated = []
                    const = 0.09 / (math.pi * radius) if radius > 0 else 0.0
                    instrument = getattr(histogram, "data", {}).get(
                        "Instrument Parameters", [{}]
                    )[0]
                    zero = _get_inst_param_value(instrument, "Zero", 0.0)
                    zero = float(zero or 0.0)
                    for reflection in generated:
                        d_spacing = float(reflection[3])
                        if d_spacing <= 0:
                            continue
                        argument = wavelength_angstrom / (2.0 * d_spacing)
                        if not 0 < argument <= 1:
                            continue
                        angle = math.degrees(2.0 * math.asin(argument))
                        if radius > 0 and geometry == "Bragg-Brentano":
                            angle -= const * 4.0 * displacement_x * math.cos(
                                math.radians(angle / 2.0)
                            )
                        elif radius > 0:
                            angle -= 2.0 * const * (
                                displacement_x * math.cos(math.radians(angle))
                                + displacement_y * math.sin(math.radians(angle))
                            )
                        angle += zero
                        if low <= angle <= high:
                            angles.append(angle)
                except Exception:
                    angles = []
            positions[phase_name] = sorted({round(float(angle), 8) for angle in angles})
    with target.open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(positions, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write("\n")
    return positions


def _check_empty_output(output_dir: Path) -> Path:
    """Validate output location without creating directories or files."""
    if output_dir.exists():
        if not output_dir.is_dir():
            raise NotADirectoryError(f"refinement output path is not a directory: {output_dir}")
        if any(output_dir.iterdir()):
            raise FileExistsError(f"refusing to overwrite non-empty output directory: {output_dir}")
    return output_dir / "refinement"


def _resolve_scriptable(gsas2_path: str | Path | None = None) -> Any:
    """Import GSASIIscriptable lazily, optionally prepending an installation root."""
    if gsas2_path is not None:
        root = Path(gsas2_path).expanduser().resolve(strict=True)
        package_root = root.parent if root.name == "GSASII" else root
        if str(package_root) not in sys.path:
            sys.path.insert(0, str(package_root))
    return importlib.import_module("GSASII.GSASIIscriptable")


def _normalise_phase_items(phases: Sequence[str | Path | Mapping[str, Any]]) -> list[dict[str, str]]:
    normalized: list[dict[str, str]] = []
    if isinstance(phases, (str, Path)):
        phases = [phases]
    if not phases:
        raise ValueError("at least one CIF phase is required")
    for index, item in enumerate(phases):
        if isinstance(item, Mapping):
            cif = Path(str(item.get("cif_path", ""))).expanduser().resolve(strict=True)
            name = str(item.get("phase_name") or item.get("name") or cif.stem)
        else:
            cif = Path(item).expanduser().resolve(strict=True)
            name = cif.stem
        if not cif.is_file() or cif.suffix.lower() != ".cif":
            raise ValueError(f"phase {index} must reference an existing CIF file")
        if not name.strip() or Path(name).name != name or name in {".", ".."} or "\\" in name:
            raise ValueError("phase_name must be a non-empty filename-safe label without path separators")
        normalized.append({"phase_name": name, "cif_path": str(cif)})
    if len({item["phase_name"] for item in normalized}) != len(normalized):
        raise ValueError("phase_name values must be unique")
    return normalized


def _validate_request(request: Mapping[str, Any]) -> dict[str, Any]:
    profile = Path(str(request["observed_profile_path"])).expanduser().resolve(strict=True)
    if not profile.is_file():
        raise ValueError("observed_profile_path must be a file")
    wavelength = float(request["wavelength_angstrom"])
    if not math.isfinite(wavelength) or wavelength <= 0:
        raise ValueError("wavelength_angstrom must be a finite positive number")
    geometry = str(request["geometry"]).strip().lower().replace("-", "_").replace(" ", "_")
    geometry_map = {
        "bragg_brentano": "Bragg-Brentano",
        "debye_scherrer": "Debye-Scherrer",
        "transmission": "Debye-Scherrer",
    }
    if geometry not in geometry_map:
        raise ValueError("geometry must be bragg_brentano or debye_scherrer")
    instrument = request.get("instrument_profile_path")
    if instrument is not None:
        instrument = Path(str(instrument)).expanduser().resolve(strict=True)
        if not instrument.is_file() or instrument.suffix.lower() != ".instprm":
            raise ValueError("instrument_profile_path must reference an existing .instprm file")
    return {
        **dict(request),
        "observed_profile_path": str(profile),
        "phases": _normalise_phase_items(request["phases"]),
        "wavelength_angstrom": wavelength,
        "geometry": geometry_map[geometry],
        "instrument_profile_path": str(instrument) if instrument else None,
    }


def _extract_metrics(histogram: Any, project: Any = None) -> dict[str, Any]:
    residuals = getattr(histogram, "residuals", {}) or {}
    if callable(residuals):
        residuals = residuals()
    if not isinstance(residuals, Mapping):
        residuals = {}
    def first(*keys: str) -> float | None:
        for key in keys:
            value = residuals.get(key)
            try:
                value = float(value)
            except (TypeError, ValueError):
                continue
            if math.isfinite(value):
                return value
        return None
    covariance_data: Mapping[str, Any] = {}
    try:
        covariance_data = project["Covariance"]["data"] if project is not None else {}
    except (KeyError, TypeError, AttributeError):
        covariance_data = {}
    refinement_values = covariance_data.get("Rvals", {}) if isinstance(covariance_data, Mapping) else {}
    if not isinstance(refinement_values, Mapping):
        refinement_values = {}

    def from_refinement(*keys: str) -> float | None:
        for key in keys:
            try:
                value = float(refinement_values[key])
            except (KeyError, TypeError, ValueError):
                continue
            if math.isfinite(value):
                return value
        return None

    # Current GSAS-II stores wR (reported as Rwp in percentage units) and GOF
    # in Covariance/Rvals, while the histogram residual accessor exposes wR.
    rwp = first("Rwp", "Rwp (%)", "wR")
    if rwp is None:
        rwp = from_refinement("Rwp")
    gof = first("GOF", "GoF", "S")
    if gof is None:
        gof = from_refinement("GOF")
    rexp = first("Rexp", "Rexp (%)")
    if rexp is None:
        rexp = from_refinement("Rexp")
    if rexp is None and rwp is not None and gof not in (None, 0.0):
        # Derive conventional Rexp from GSAS-II GOF, accounting for any
        # restraint terms included in the reported degrees of freedom.
        try:
            n_obs = float(refinement_values["Nobs"])
            n_vars = float(refinement_values["Nvars"])
            restraints = float(refinement_values.get("RestraintTerms", 0.0))
            numerator = n_obs - n_vars
            denominator = n_obs + restraints - n_vars
            factor = math.sqrt(numerator / denominator) if numerator > 0 and denominator > 0 else 1.0
        except (KeyError, TypeError, ValueError, ZeroDivisionError):
            factor = 1.0
        rexp = (rwp / gof) * factor
    return {"r_wp": rwp, "r_exp": rexp, "gof": gof}


def _write_calculated_profile(histogram: Any, target: Path) -> dict[str, list[float]]:
    arrays = {
        "two_theta_deg": histogram.getdata("X"),
        "y_obs": histogram.getdata("Yobs"),
        "y_calc": histogram.getdata("Ycalc"),
        "y_bkg": histogram.getdata("Background"),
        "y_diff": histogram.getdata("Residual"),
    }
    normalized: dict[str, list[float]] = {}
    lengths = set()
    for key, values in arrays.items():
        items = [float(value) for value in values]
        if any(not math.isfinite(value) for value in items):
            raise ValueError(f"GSAS-II returned non-finite values in {key}")
        normalized[key] = items
        lengths.add(len(items))
    if len(lengths) != 1 or not next(iter(lengths), 0):
        raise ValueError("GSAS-II profile arrays are empty or have inconsistent lengths")
    with target.open("x", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(_PROFILE_COLUMNS)
        writer.writerows(zip(*(normalized[key] for key in _PROFILE_COLUMNS)))
    return normalized


def _correlation_payload(project: Any, histogram: Any) -> tuple[list[str], dict[str, dict[str, float]]]:
    """Convert the latest GSAS-II covariance matrix to parameter correlations."""
    try:
        # GSASIIscriptable exposes project-wide get_VaryList() and
        # get_Covariance(varList); neither method accepts a histogram argument.
        names = list(project.get_VaryList() or [])
        covariance_result = project.get_Covariance(tuple(names)) if names else None
    except (AttributeError, TypeError, ValueError):
        return [], {}
    if not covariance_result or len(covariance_result) < 2:
        return names, {}
    covariance = covariance_result[1]
    correlations: dict[str, dict[str, float]] = {}
    try:
        for i, first in enumerate(names):
            correlations[first] = {}
            for j, second in enumerate(names):
                if i == j:
                    continue
                denominator = math.sqrt(float(covariance[i][i]) * float(covariance[j][j]))
                if denominator > 0:
                    value = float(covariance[i][j]) / denominator
                    if math.isfinite(value):
                        correlations[first][second] = value
    except (IndexError, TypeError, ValueError, OverflowError):
        return names, {}
    return names, correlations


def _prepare_pawley_reflections(g2: Any, phase: Any) -> None:
    """Create the same Pawley reflection rows as GSAS-II's Pawley Create action."""
    from GSASII import GSASIIspc

    general = phase.data.get("General", {})
    general["doPawley"] = True
    existing = phase.data.get("Pawley ref")
    if existing:
        return
    symmetry = general.get("SGData", {})
    space_group = symmetry.get("SpGrp")
    if not space_group:
        raise ValueError("Pawley refinement requires a valid GSAS-II space-group symbol")
    cell = _normalize_cell(phase.get_cell())
    d_min = float(general.get("Pawley dmin", 1.0))
    d_max = float(general.get("Pawley dmax", 100.0))
    if not (math.isfinite(d_min) and math.isfinite(d_max) and 0 < d_min < d_max):
        raise ValueError("GSAS-II Pawley d-spacing bounds must satisfy 0 < dmin < dmax")
    generated = g2.GenerateReflections(space_group, cell, dmin=d_min)
    reflections = []
    for h, k, l_index, d_spacing in generated:
        if float(d_spacing) > d_max:
            continue
        extinct, multiplicity = GSASIIspc.GenHKLf([h, k, l_index], symmetry)[:2]
        if not extinct:
            reflections.append([
                int(h), int(k), int(l_index), int(multiplicity) * 2,
                float(d_spacing), False, 100.0, 1.0,
            ])
    reflections.sort(key=lambda row: row[4], reverse=True)
    if not reflections:
        raise ValueError(
            "GSAS-II generated no Pawley reflections within the configured d-spacing bounds"
        )
    phase.data["Pawley ref"] = reflections


def _phase_parameters(phases: Sequence[tuple[Mapping[str, Any], Any]]) -> dict[str, float]:
    """Report isotropic Uiso as Biso using B = 8*pi^2*U (Angstrom squared)."""
    parameters: dict[str, float] = {}
    for phase_record, phase in phases:
        for atom in phase.atoms():
            try:
                adp = atom.ADP
                if isinstance(adp, (int, float)):
                    parameters[f"Biso:{phase_record['phase_name']}:{atom.label}"] = 8.0 * math.pi**2 * float(adp)
            except (AttributeError, TypeError, ValueError):
                continue
    return parameters


def _march_dollase_values(phases: Sequence[tuple[Mapping[str, Any], Any]], histogram: Any) -> dict[str, float]:
    values: dict[str, float] = {}
    for phase_record, phase in phases:
        try:
            hap = phase.data.get("Histograms", {}).get(histogram.name, {})
            preferred = hap.get("Pref.Ori.") if isinstance(hap, Mapping) else None
            # GSAS-II stores [model, March-Dollase value, refine flag, axis, ...].
            # Spherical-harmonic coefficients are intentionally not misread as MD.
            if (isinstance(preferred, (list, tuple)) and len(preferred) > 1
                    and preferred[0] == "MD"):
                value = float(preferred[1])
                if math.isfinite(value):
                    values[phase_record["phase_name"]] = value
        except (AttributeError, TypeError, ValueError):
            continue
    return values


def _run_with_scriptable(g2: Any, request: Mapping[str, Any], refinement_dir: Path) -> dict[str, Any]:
    """Execute a genuine GSASIIscriptable project/refinement using its public API."""
    project_path = refinement_dir / "project.gpx"
    project = g2.G2Project(newgpx=str(project_path))
    histogram = project.add_powder_histogram(
        request["observed_profile_path"], request.get("instrument_profile_path")
    )
    # The geometry and wavelength are caller-owned inputs; never infer Cu K-alpha.
    histogram.setHistEntryValue(["Sample Parameters", "Type"], request["geometry"])
    instrument_parameters = histogram.data.get("Instrument Parameters", [None])[0]
    if not isinstance(instrument_parameters, dict):
        raise ValueError("GSAS-II histogram has no editable instrument parameter dictionary")
    _set_inst_param_value(
        instrument_parameters, "Lam", request["wavelength_angstrom"]
    )
    adapter_warnings: list[str] = []
    if not _has_polariz_parameter(instrument_parameters):
        adapter_warnings.append(_POLARIZ_WARNING)
    stored_wavelength = _get_inst_param_value(instrument_parameters, "Lam")
    if stored_wavelength is None or not math.isclose(
        float(stored_wavelength), request["wavelength_angstrom"], rel_tol=0.0, abs_tol=1e-12
    ):
        raise ValueError("GSAS-II did not retain the requested instrument wavelength")

    if request.get("initial_shift") is not None:
        sample_key = "Shift" if request["geometry"] == "Bragg-Brentano" else "DisplaceX"
        _set_sample_parameter_value(histogram, sample_key, float(request["initial_shift"]))

    phases = []
    for phase_record in request["phases"]:
        phase = project.add_phase(
            phase_record["cif_path"], phasename=phase_record["phase_name"],
            histograms=[histogram], fmthint="CIF",
        )
        phases.append((phase_record, phase))

    cells_before = {
        item["phase_name"]: _normalize_cell(phase.get_cell())
        for item, phase in phases
    }
    method = request["method"]
    # Explicitly clear pre-existing instrument flags not requested by this
    # refinement plan; omission from set_refinements is not a reliable lock.
    requested_instrument_parameters = {
        str(name)
        for stage in request.get("stages", [])
        for name in stage.get("Instrument Parameters", [])
    }
    for parameter_name in ("Zero", "U", "V", "W", "X", "Y", "Z"):
        if parameter_name not in requested_instrument_parameters:
            current_value = _get_inst_param_value(
                instrument_parameters, parameter_name
            )
            if current_value is not None:
                _set_inst_param_value(
                    instrument_parameters, parameter_name, current_value, refine=False
                )
    requested_sample_parameters = {
        str(name).casefold()
        for stage in request.get("stages", [])
        for name in stage.get("Sample Parameters", [])
    }
    for parameter_name in ("Shift", "DisplaceX", "DisplaceY"):
        if parameter_name.casefold() not in requested_sample_parameters:
            _set_sample_parameter_refinement(histogram, parameter_name, False)
    if not any(stage.get("cell") for stage in request.get("stages", [])):
        for _, phase in phases:
            phase.set_refinements({"Cell": False})

    method = request["method"]
    if method == "rietveld":
        # HAP scale factors encode the relative phase fractions used by QPA.
        # Clear the duplicate histogram scale so the two scale families cannot
        # become perfectly collinear.
        for _, phase in phases:
            phase.set_HAP_refinements({"Scale": True})
        histogram.clear_refinements({"Sample Parameters": ["Scale"]})
    if method == "le_bail":
        for _, phase in phases:
            phase.set_refinements({"LeBail": True})
    elif method == "pawley":
        # Pawley mode is phase-level in GSAS-II and cannot refine histogram scale
        # simultaneously with Pawley reflection intensities.
        for _, phase in phases:
            _prepare_pawley_reflections(g2, phase)
        histogram.clear_refinements({"Sample Parameters": ["Scale"]})

    stage_results: list[dict[str, Any]] = []
    for stage in request["stages"]:
        set_parameters: dict[str, Any] = {}
        if "Sample Parameters" in stage:
            sample_parameters = list(stage["Sample Parameters"])
            if method == "rietveld":
                filtered_parameters = [
                    value for value in sample_parameters
                    if str(value).strip().casefold() != "scale"
                ]
                if len(filtered_parameters) != len(sample_parameters):
                    warning = (
                        "Rietveld histogram-level Sample Parameters Scale was "
                        "removed; phase HAP Scale remains the QPA scale."
                    )
                    if warning not in adapter_warnings:
                        adapter_warnings.append(warning)
                sample_parameters = filtered_parameters
            if sample_parameters:
                set_parameters["Sample Parameters"] = sample_parameters
        if "Background" in stage:
            set_parameters["Background"] = stage["Background"]
        if "Instrument Parameters" in stage:
            set_parameters["Instrument Parameters"] = list(stage["Instrument Parameters"])
        if set_parameters:
            histogram.set_refinements(set_parameters)
        if stage.get("cell"):
            for _, phase in phases:
                phase.set_refinements({"Cell": True})
        if stage.get("uiso"):
            for _, phase in phases:
                atom_flags = {atom.label: "U" for atom in phase.atoms()}
                if atom_flags:
                    phase.set_refinements({"Atoms": atom_flags})
        if stage.get("hap"):
            for _, phase in phases:
                phase.set_HAP_refinements(stage["hap"])
        if stage.get("preferred_orientation"):
            for _, phase in phases:
                phase.set_HAP_refinements({"Pref.Ori.": True})
                phase.HAPvalue("PO", 1)
        project.do_refinements([{}])
        metrics = _extract_metrics(histogram, project)
        try:
            refinement_values = project["Covariance"]["data"].get("Rvals", {})
        except (KeyError, TypeError, AttributeError):
            refinement_values = {}
        converged = bool(refinement_values.get("converged", False)) if isinstance(refinement_values, Mapping) else False
        stage_results.append({
            "stage_name": stage["stage_name"],
            **metrics,
            "converged": converged,
        })
        project.save()

    cif_exports: list[dict[str, str]] = []
    for phase_record, phase in phases:
        cif_path = refinement_dir / f"{phase_record['phase_name']}_refined.cif"
        phase.export_CIF(str(cif_path))
        cif_exports.append({"phase_name": phase_record["phase_name"], "cif_path": str(cif_path)})
    if len(cif_exports) == 1:
        # Stable convenience filename requested by the task.
        convenience = refinement_dir / "refined_structure.cif"
        cif_exports[0]["cif_path"] = str(refinement_dir / f"{cif_exports[0]['phase_name']}_refined.cif")
        (refinement_dir / f"{cif_exports[0]['phase_name']}_refined.cif").replace(convenience)
        cif_exports[0]["cif_path"] = str(convenience)

    profile = _write_calculated_profile(histogram, refinement_dir / "calculated_profile.csv")
    _validate_calculated_profile(profile)
    bragg_positions_path = refinement_dir / "bragg_positions.json"
    bragg_positions = _write_bragg_positions(
        g2, histogram, phases, profile, bragg_positions_path,
        float(request["wavelength_angstrom"]), str(request["geometry"]), adapter_warnings,
    )
    if adapter_warnings and stage_results:
        stage_results[0]["warnings"] = list(adapter_warnings)
    mass_fractions = {}
    if method == "rietveld":
        try:
            mass_fractions = histogram.ComputeMassFracs()
        except Exception:
            mass_fractions = {}
    phase_results = []
    for phase_record, phase in phases:
        weight, esd = (mass_fractions or {}).get(phase_record["phase_name"], (None, None))
        cif_match = next(item["cif_path"] for item in cif_exports if item["phase_name"] == phase_record["phase_name"])
        phase_results.append({
            "phase_name": phase_record["phase_name"],
            "weight_fraction": weight,
            "weight_fraction_esd": esd,
            "cif_path": cif_match,
            "space_group": phase.data.get("General", {}).get("SGData", {}).get("SpGrp"),
            "cell": _normalize_cell(phase.get_cell()),
        })
    variable_names, parameter_correlations = _correlation_payload(project, histogram)
    parameters = _phase_parameters(phases)
    march_dollase = _march_dollase_values(phases, histogram)
    project.save(str(project_path))
    return {
        "stage_results": stage_results,
        "profile": profile,
        "phase_fractions": phase_results,
        "project_path": str(project_path),
        "cells_before": cells_before,
        "cells_after": {item["phase_name"]: item.get("cell") for item in phase_results},
        "parameter_names": variable_names,
        "parameter_correlations": parameter_correlations,
        "parameters": parameters,
        "march_dollase": march_dollase,
        "bragg_positions": bragg_positions,
        "bragg_positions_json_path": str(bragg_positions_path),
        "warnings": adapter_warnings,
        "method": method,
        "engine": "gsas2",
    }


_SUBPROCESS_SCRIPT = r'''import json, math, sys
from collections.abc import Mapping, Sequence
from pathlib import Path
sys.path.insert(0, str(Path.cwd()))
request = json.load(sys.stdin)

def _get_inst_param_value(inst_dict, key, default=None):
    item = inst_dict.get(key, default)
    if isinstance(item, (list, tuple)):
        if len(item) >= 3: return item[1]
        if len(item) == 2: return item[0]
        if len(item) == 1: return item[0]
        return default
    return item

def _set_inst_param_value(inst_dict, key, value, refine=None):
    existing = inst_dict.get(key)
    if isinstance(existing, (list, tuple)) and len(existing) >= 3:
        updated = list(existing); updated[0] = value; updated[1] = value
        if refine is not None: updated[2] = bool(refine)
    elif isinstance(existing, (list, tuple)) and len(existing) == 2:
        updated = list(existing); updated[0] = value
        if refine is not None: updated[1] = bool(refine)
    else:
        updated = [value, value, bool(refine) if refine is not None else False]
    inst_dict[key] = updated

def _sample_parameter_row(hist):
    sample_parameters = hist.data.get("Sample Parameters")
    if isinstance(sample_parameters, dict):
        return sample_parameters
    if isinstance(sample_parameters, (list, tuple)):
        for row in sample_parameters:
            if isinstance(row, dict):
                return row
    if sample_parameters is None:
        hist.data["Sample Parameters"] = {}
        return hist.data["Sample Parameters"]
    raise RuntimeError("No editable GSAS-II Sample Parameters row")

def _sample_parameter_value(hist, key, default=None):
    item = _sample_parameter_row(hist).get(key, default)
    if isinstance(item, (list, tuple)):
        return item[0] if item else default
    return item

def _set_sample_parameter_value(hist, key, value):
    row = _sample_parameter_row(hist)
    existing = row.get(key)
    if isinstance(existing, (list, tuple)) and len(existing) >= 3:
        updated = list(existing); updated[0] = value; updated[1] = value
    elif isinstance(existing, (list, tuple)) and len(existing) == 2:
        updated = list(existing); updated[0] = value
    elif isinstance(existing, (list, tuple)) and len(existing) == 1:
        updated = [value]
    else:
        updated = [value, False]
    row[key] = updated

_CELL_PARAMETER_ALIASES = (
    ("length_a", ("lengtha", "a")),
    ("length_b", ("lengthb", "b")),
    ("length_c", ("lengthc", "c")),
    ("angle_alpha", ("anglealpha", "alpha")),
    ("angle_beta", ("anglebeta", "beta")),
    ("angle_gamma", ("anglegamma", "gamma")),
)

def _normalize_cell(raw_cell):
    if isinstance(raw_cell, Mapping):
        normalized = {
            "".join(character for character in str(key).casefold() if character.isalnum()): value
            for key, value in raw_cell.items()
        }
        raw_values = []
        for field, aliases in _CELL_PARAMETER_ALIASES:
            matches = [normalized[key] for key in aliases if key in normalized]
            if not matches:
                raise ValueError("GSAS-II cell mapping is missing required parameter {!r}".format(field))
            raw_values.append(matches[0])
    elif isinstance(raw_cell, Sequence) and not isinstance(raw_cell, (str, bytes, bytearray)):
        if len(raw_cell) < 6:
            raise ValueError("GSAS-II cell sequence must contain at least six parameters")
        raw_values = list(raw_cell[:6])
    else:
        raise ValueError("GSAS-II cell must be a mapping or a sequence of six parameters")
    values = []
    for field, value in zip(
        ("length_a", "length_b", "length_c", "angle_alpha", "angle_beta", "angle_gamma"),
        raw_values,
    ):
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError("GSAS-II cell parameter {!r} is not numeric".format(field)) from exc
        if not math.isfinite(number):
            raise ValueError("GSAS-II cell parameter {!r} must be finite".format(field))
        values.append(number)
    return values

_POLARIZ_WARNING = (
    "Histogram Instrument Parameters do not contain Polariz.; GSAS-II 5.11.2 "
    "may skip its initial objective-function evaluation and produce an all-zero "
    "y_calc. Check that the .instprm contains Polariz. (for example Polariz.:0.7) "
    "and inspect project.lst. The adapter does not modify the .instprm file."
)
_ZERO_PROFILE_ERROR = (
    "GSAS-II calculated profile y_calc is entirely zero; refusing to report "
    "refinement as completed. Check that the .instprm contains required "
    "parameters such as Polariz. (for example Polariz.:0.7) and inspect project.lst."
)

def _set_sample_parameter_refinement(hist, key, refine):
    row = _sample_parameter_row(hist)
    existing = row.get(key, 0.0)
    if isinstance(existing, (list, tuple)) and len(existing) >= 3:
        updated = list(existing); updated[2] = bool(refine)
    elif isinstance(existing, (list, tuple)) and len(existing) == 2:
        updated = list(existing); updated[1] = bool(refine)
    elif isinstance(existing, (list, tuple)) and len(existing) == 1:
        updated = [existing[0], bool(refine)]
    else:
        updated = [existing, bool(refine)]
    row[key] = updated

def _reflection_angles(value):
    angles = []
    if isinstance(value, dict):
        direct_keys = ("two_theta_deg", "position", "pos", "positions", "peaks")
        for key in direct_keys:
            if key in value: angles.extend(_reflection_angles(value[key]))
        if not any(key in value for key in direct_keys):
            for key in ("RefList", "reflist", "reflections", "Reflection List"):
                if key in value: angles.extend(_reflection_angles(value[key]))
            if not angles:
                for nested in value.values(): angles.extend(_reflection_angles(nested))
    elif isinstance(value, (list, tuple)):
        if len(value) >= 6 and not any(isinstance(item, (dict, list, tuple)) for item in value):
            try: angles.append(float(value[5]))
            except (TypeError, ValueError, OverflowError): pass
        else:
            for row in value:
                if isinstance(row, dict):
                    for key in ("two_theta_deg", "position", "pos", "two_theta"):
                        if key in row:
                            try: angles.append(float(row[key]))
                            except (TypeError, ValueError, OverflowError): pass
                            break
                else:
                    angles.extend(_reflection_angles(row))
    return [value for value in angles if math.isfinite(value)]

def _build_bragg_positions(g2, hist, phases, profile, warnings):
    x_values = profile.get("two_theta_deg", [])
    if not x_values:
        return {rec["phase_name"]: [] for rec, _ in phases}
    low, high = min(x_values), max(x_values)
    reflection_lists = hist.data.get("Reflection Lists", {})
    reflections_method = getattr(hist, "reflections", None)
    if callable(reflections_method):
        try:
            reflection_lists = reflections_method()
        except Exception:
            pass
    ip = hist.data.get("Instrument Parameters", [{}])[0]
    try:
        zero = float(_get_inst_param_value(ip, "Zero", 0.0) or 0.0)
    except (TypeError, ValueError, OverflowError):
        zero = 0.0
    output = {}
    for rec, phase in phases:
        name = rec["phase_name"]
        phase_reflections = reflection_lists.get(name) if isinstance(reflection_lists, dict) else None
        angles = []
        if isinstance(phase_reflections, dict):
            ref_rows = phase_reflections.get("RefList")
            position_index = 6 if phase_reflections.get("Super", False) else 5
            if ref_rows is not None:
                for row in ref_rows:
                    try: angle = float(row[position_index])
                    except (IndexError, KeyError, TypeError, ValueError, OverflowError): continue
                    if math.isfinite(angle) and low <= angle <= high: angles.append(angle)
        elif phase_reflections is not None:
            angles = [a for a in _reflection_angles(phase_reflections) if low <= a <= high]
        if not angles:
            try:
                sg = phase.data.get("General", {}).get("SGData", {}).get("SpGrp")
                cell = _normalize_cell(phase.get_cell())
                theta_max = math.radians(min(179.0, max(0.1, high)) / 2.0)
                d_min = request["wavelength_angstrom"] / (2.0 * math.sin(theta_max))
                generated = g2.GenerateReflections(sg, cell, dmin=d_min)
                radius = float(_sample_parameter_value(hist, "Gonio. radius", 0.0) or 0.0)
                shift_key = "Shift" if request["geometry"] == "Bragg-Brentano" else "DisplaceX"
                dx = float(_sample_parameter_value(hist, shift_key, 0.0) or 0.0)
                dy = float(_sample_parameter_value(hist, "DisplaceY", 0.0) or 0.0)
                if (dx or dy) and radius <= 0:
                    warning = (
                        "Could not apply {} to fallback Bragg positions because "
                        "Sample Parameters Gonio. radius is missing or non-positive."
                    ).format(shift_key)
                    if warning not in warnings: warnings.append(warning)
                    generated = []
                const = 0.09 / (math.pi * radius) if radius > 0 else 0.0
                for reflection in generated:
                    d = float(reflection[3])
                    if d <= 0: continue
                    arg = request["wavelength_angstrom"] / (2.0 * d)
                    if not 0 < arg <= 1: continue
                    angle = math.degrees(2.0 * math.asin(arg))
                    if radius > 0 and request["geometry"] == "Bragg-Brentano":
                        angle -= const * 4.0 * dx * math.cos(math.radians(angle / 2.0))
                    elif radius > 0:
                        angle -= 2.0 * const * (
                            dx * math.cos(math.radians(angle))
                            + dy * math.sin(math.radians(angle))
                        )
                    angle += zero
                    if low <= angle <= high: angles.append(angle)
            except Exception:
                angles = []
        output[name] = sorted({round(float(a), 8) for a in angles})
    return output

root = request.get("gsas2_path")
if root:
    p = Path(root).resolve()
    sys.path.insert(0, str(p.parent if p.name == "GSASII" else p))
from GSASII import GSASIIscriptable as g2, GSASIIspc
out = Path(request["refinement_dir"])
project_path = out / "project.gpx"
project = g2.G2Project(newgpx=str(project_path))
hist = project.add_powder_histogram(request["observed_profile_path"], request.get("instrument_profile_path"))
hist.setHistEntryValue(["Sample Parameters", "Type"], request["geometry"])
ip = hist.data.get("Instrument Parameters", [None])[0]
if not isinstance(ip, dict): raise RuntimeError("No GSAS-II instrument parameter dictionary")
_set_inst_param_value(ip, "Lam", request["wavelength_angstrom"])
warnings = []
if not any("".join(c for c in str(key).casefold() if c.isalnum()) == "polariz" for key in ip):
    warnings.append(_POLARIZ_WARNING)
stored_wavelength = _get_inst_param_value(ip, "Lam")
if stored_wavelength is None or not math.isclose(float(stored_wavelength), request["wavelength_angstrom"], rel_tol=0.0, abs_tol=1e-12):
    raise RuntimeError("GSAS-II did not retain the requested instrument wavelength")
if request.get("initial_shift") is not None:
    sample_key = "Shift" if request["geometry"] == "Bragg-Brentano" else "DisplaceX"
    _set_sample_parameter_value(hist, sample_key, float(request["initial_shift"]))
phases=[]
for rec in request["phases"]:
    phases.append((rec, project.add_phase(rec["cif_path"], phasename=rec["phase_name"], histograms=[hist], fmthint="CIF")))
cells_before={rec["phase_name"]:_normalize_cell(phase.get_cell()) for rec,phase in phases}
requested_instrument_parameters = {
    str(name) for stage in request.get("stages", [])
    for name in stage.get("Instrument Parameters", [])
}
for parameter_name in ("Zero", "U", "V", "W", "X", "Y", "Z"):
    if parameter_name not in requested_instrument_parameters:
        current_value = _get_inst_param_value(ip, parameter_name)
        if current_value is not None:
            _set_inst_param_value(ip, parameter_name, current_value, refine=False)
requested_sample_parameters = {
    str(name).casefold() for stage in request.get("stages", [])
    for name in stage.get("Sample Parameters", [])
}
for parameter_name in ("Shift", "DisplaceX", "DisplaceY"):
    if parameter_name.casefold() not in requested_sample_parameters:
        _set_sample_parameter_refinement(hist, parameter_name, False)
if not any(stage.get("cell") for stage in request.get("stages", [])):
    for rec, phase in phases:
        phase.set_refinements({"Cell": False})
if request["method"] == "rietveld":
    for rec, phase in phases: phase.set_HAP_refinements({"Scale":True})
    hist.clear_refinements({"Sample Parameters": ["Scale"]})
if request["method"] == "le_bail":
    for rec, phase in phases: phase.set_refinements({"LeBail": True})
elif request["method"] == "pawley":
    for rec, phase in phases:
        general=phase.data.get("General",{}); general["doPawley"]=True
        if not phase.data.get("Pawley ref"):
            symmetry=general.get("SGData",{}); sg=symmetry.get("SpGrp")
            if not sg: raise RuntimeError("Pawley refinement requires a valid space group")
            dmin=float(general.get("Pawley dmin",1.0)); dmax=float(general.get("Pawley dmax",100.0))
            if not (math.isfinite(dmin) and math.isfinite(dmax) and 0<dmin<dmax): raise RuntimeError("Invalid Pawley d-spacing bounds")
            refs=[]
            for h,k,l,d in g2.GenerateReflections(sg,_normalize_cell(phase.get_cell()),dmin=dmin):
                if d>dmax: continue
                extinct,mul=GSASIIspc.GenHKLf([h,k,l],symmetry)[:2]
                if not extinct: refs.append([int(h),int(k),int(l),int(mul)*2,float(d),False,100.0,1.0])
            refs.sort(key=lambda row:row[4],reverse=True)
            if not refs: raise RuntimeError("No Pawley reflections generated within configured d bounds")
            phase.data["Pawley ref"]=refs
    hist.clear_refinements({"Sample Parameters": ["Scale"]})
stages=[]
for stage in request["stages"]:
    pars={}
    for key in ("Sample Parameters", "Background", "Instrument Parameters"):
        if key in stage:
            values = list(stage[key]) if key == "Sample Parameters" else stage[key]
            if key == "Sample Parameters" and request["method"] == "rietveld":
                filtered = [value for value in values if str(value).strip().casefold() != "scale"]
                if len(filtered) != len(values):
                    warning = (
                        "Rietveld histogram-level Sample Parameters Scale was "
                        "removed; phase HAP Scale remains the QPA scale."
                    )
                    if warning not in warnings: warnings.append(warning)
                values = filtered
            if key != "Sample Parameters" or values: pars[key] = values
    if pars: hist.set_refinements(pars)
    if stage.get("hap"):
        for rec, phase in phases: phase.set_HAP_refinements(stage["hap"])
    if stage.get("cell"):
        for rec, phase in phases: phase.set_refinements({"Cell": True})
    if stage.get("uiso"):
        for rec, phase in phases:
            atoms={atom.label:"U" for atom in phase.atoms()}
            if atoms: phase.set_refinements({"Atoms":atoms})
    if stage.get("preferred_orientation"):
        for rec, phase in phases:
            phase.set_HAP_refinements({"Pref.Ori.":True}); phase.HAPvalue("PO", 1)
    project.do_refinements([{}]); project.save()
    r = getattr(hist, "residuals", {}) or {}
    if callable(r): r = r()
    def val(*names):
        for n in names:
            try:
                v=float(r.get(n))
                if math.isfinite(v): return v
            except Exception: pass
        return None
    try: rv=project["Covariance"]["data"].get("Rvals",{})
    except Exception: rv={}
    rw=val("Rwp","Rwp (%)","wR")
    if rw is None:
        try: rw=float(rv.get("Rwp"))
        except (TypeError,ValueError): rw=None
    re=val("Rexp","Rexp (%)")
    try: gof=val("GOF","GoF","S") or float(rv.get("GOF"))
    except (TypeError,ValueError): gof=val("GOF","GoF","S")
    if re is None and rw is not None and gof not in (None,0):
        try:
            nobs=float(rv["Nobs"]); nvars=float(rv["Nvars"])
            restraints=float(rv.get("RestraintTerms",0.0))
            numerator=nobs-nvars; denominator=nobs+restraints-nvars
            factor=math.sqrt(numerator/denominator) if numerator>0 and denominator>0 else 1.0
        except (KeyError,TypeError,ValueError,ZeroDivisionError):
            factor=1.0
        re=(rw/gof)*factor
    stages.append({"stage_name":stage["stage_name"],"r_wp":rw,"r_exp":re,"gof":gof,"converged":bool(rv.get("converged",False))})
phase_rows=[]; mass={}
if request["method"] == "rietveld":
    try: mass=hist.ComputeMassFracs()
    except Exception: mass={}
for rec, phase in phases:
    cif=out / (rec["phase_name"]+"_refined.cif"); phase.export_CIF(str(cif))
    w,e=mass.get(rec["phase_name"],(None,None))
    phase_rows.append({"phase_name":rec["phase_name"],"weight_fraction":w,"weight_fraction_esd":e,"cif_path":str(cif),"space_group":phase.data.get("General",{}).get("SGData",{}).get("SpGrp"),"cell":_normalize_cell(phase.get_cell())})
if len(phase_rows)==1:
    src=Path(phase_rows[0]["cif_path"]); dst=out/"refined_structure.cif"; src.replace(dst); phase_rows[0]["cif_path"]=str(dst)
profile={k:[float(x) for x in hist.getdata(v)] for k,v in (("two_theta_deg","X"),("y_obs","Yobs"),("y_calc","Ycalc"),("y_bkg","Background"),("y_diff","Residual"))}
profile_lengths = {len(values) for values in profile.values()}
if len(profile_lengths) != 1 or not next(iter(profile_lengths), 0):
    raise RuntimeError("GSAS-II profile arrays are empty or have inconsistent lengths")
if any(not math.isfinite(float(value)) for values in profile.values() for value in values):
    raise RuntimeError("GSAS-II profile contains non-finite values")
with (out/"calculated_profile.csv").open("x",newline="",encoding="utf-8") as f:
    import csv
    w=csv.writer(f); cols=["two_theta_deg","y_obs","y_calc","y_bkg","y_diff"]; w.writerow(cols); w.writerows(zip(*(profile[k] for k in cols)))
if not profile["y_calc"] or max(abs(value) for value in profile["y_calc"]) == 0.0:
    message = _ZERO_PROFILE_ERROR
    if any(value != 0.0 for value in profile["y_obs"]):
        message = message.replace("is entirely zero", "is entirely zero while y_obs contains non-zero observations")
    raise RuntimeError(message)
if warnings and stages:
    stages[0]["warnings"] = list(warnings)
bragg_positions = _build_bragg_positions(g2, hist, phases, profile, warnings)
bragg_positions_path = out / "bragg_positions.json"
with bragg_positions_path.open("x", encoding="utf-8", newline="\n") as stream:
    json.dump(bragg_positions, stream, ensure_ascii=False, indent=2, allow_nan=False)
    stream.write("\n")
project.save(str(project_path))
try:
    vnames=list(project.get_VaryList() or []); cv=project.get_Covariance(tuple(vnames)) if vnames else None
    cm=cv[1] if cv and len(cv)>1 else None; correlations={}
    if cm is not None:
        for i,a in enumerate(vnames):
            correlations[a]={}
            for j,b in enumerate(vnames):
                if i!=j:
                    den=math.sqrt(float(cm[i][i])*float(cm[j][j]))
                    if den>0: correlations[a][b]=float(cm[i][j])/den
except Exception:
    vnames=[]; correlations={}
parameters={}
for rec,phase in phases:
    for atom in phase.atoms():
        try:
            adp=atom.ADP
            if isinstance(adp,(int,float)): parameters["Biso:"+rec["phase_name"]+":"+atom.label]=8.0*math.pi**2*float(adp)
        except Exception: pass
march={}
for rec,phase in phases:
    try:
        pref=phase.data.get("Histograms",{}).get(hist.name,{}).get("Pref.Ori.")
        if isinstance(pref,(list,tuple)) and len(pref)>1 and pref[0]=="MD":
            value=float(pref[1])
            if math.isfinite(value): march[rec["phase_name"]]=value
    except Exception: pass
print(json.dumps({"stage_results":stages,"phase_fractions":phase_rows,"project_path":str(project_path),"cells_before":cells_before,"cells_after":{x["phase_name"]:x.get("cell") for x in phase_rows},"parameter_names":vnames,"parameter_correlations":correlations,"parameters":parameters,"march_dollase":march,"bragg_positions":bragg_positions,"bragg_positions_json_path":str(bragg_positions_path),"warnings":warnings,"method":request["method"],"engine":"gsas2"}))
'''


def _run_direct_isolated(g2: Any, request: Mapping[str, Any], refinement_dir: Path) -> dict[str, Any]:
    """Run in a private working and temporary directory, restoring globals after."""
    import tempfile

    with _PROCESS_ISOLATION_LOCK:
        previous_cwd = Path.cwd()
        env_keys = ("TMPDIR", "TEMP", "TMP")
        previous_env = {key: os.environ.get(key) for key in env_keys}
        previous_tempdir = tempfile.tempdir
        try:
            os.chdir(refinement_dir)
            for key in env_keys:
                os.environ[key] = str(refinement_dir)
            tempfile.tempdir = str(refinement_dir)
            return _run_with_scriptable(g2, request, refinement_dir)
        finally:
            os.chdir(previous_cwd)
            tempfile.tempdir = previous_tempdir
            for key, value in previous_env.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value


def run_gsas2_refinement(
    request: Mapping[str, Any],
    output_dir: str | Path,
    *,
    gsas2_path: str | Path | None = None,
    gsas2_python: str | Path | None = None,
    runner: Callable[[Mapping[str, Any], Path], Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Run GSAS-II without leaving output directories when the backend is blocked.

    Output-path checks and backend probes are read-only. The refinement
    directory is created only after a runner or GSAS-II runtime is available.
    """
    target = Path(output_dir).expanduser().resolve()
    refinement_dir = _check_empty_output(target)
    normalized = _validate_request(request)
    normalized["gsas2_path"] = str(gsas2_path) if gsas2_path else None
    normalized["refinement_dir"] = str(refinement_dir)

    if runner is not None:
        refinement_dir.mkdir(parents=True, exist_ok=False)
        result = dict(runner(normalized, refinement_dir))
    elif gsas2_python is not None:
        executable = Path(gsas2_python).expanduser()
        bridge_executable = (
            str(executable.resolve())
            if executable.is_absolute() or executable.parent != Path(".")
            else shutil.which(str(gsas2_python)) or str(gsas2_python)
        )
        bridge_unavailable: str | None = None
        if (executable.is_absolute() or executable.parent != Path(".")) and not executable.is_file():
            bridge_unavailable = f"configured gsas2_python does not exist: {executable}"
        else:
            try:
                probe = subprocess.run(
                    [
                        bridge_executable,
                        "-c",
                        (
                            "import os, sys; from pathlib import Path; "
                            "root = os.environ.get('GSAS2_PATH'); "
                            "package_root = Path(root).resolve() if root else None; "
                            "package_root = (package_root.parent if package_root and "
                            "package_root.name == 'GSASII' else package_root); "
                            "sys.path.insert(0, str(package_root)) if package_root else None; "
                            "import GSASII.GSASIIscriptable"
                        ),
                    ],
                    capture_output=True,
                    text=True,
                    cwd=Path.cwd(),
                    check=False,
                    env={
                        **os.environ,
                        "PYTHONDONTWRITEBYTECODE": "1",
                        "GSAS2_PATH": str(gsas2_path) if gsas2_path else "",
                    },
                )
            except OSError as exc:
                bridge_unavailable = str(exc)
            else:
                if probe.returncode != 0:
                    bridge_unavailable = probe.stderr.strip() or "GSAS-II import probe failed"

        if bridge_unavailable is not None:
            try:
                g2 = _resolve_scriptable(gsas2_path)
            except (ImportError, ModuleNotFoundError, OSError) as exc:
                return blocked_result(
                    "subprocess bridge unavailable "
                    f"({bridge_unavailable}); current interpreter unavailable ({exc})"
                )
            refinement_dir.mkdir(parents=True, exist_ok=False)
            result = _run_direct_isolated(g2, normalized, refinement_dir)
        else:
            refinement_dir.mkdir(parents=True, exist_ok=False)
            completed = subprocess.run(
                [bridge_executable, "-c", _SUBPROCESS_SCRIPT],
                input=json.dumps(normalized, ensure_ascii=False),
                text=True,
                capture_output=True,
                cwd=refinement_dir,
                check=False,
                env={
                    **os.environ,
                    "TMPDIR": str(refinement_dir),
                    "TEMP": str(refinement_dir),
                    "TMP": str(refinement_dir),
                },
            )
            if completed.returncode != 0:
                raise RuntimeError(f"GSAS-II subprocess failed: {completed.stderr.strip()}")
            try:
                result = json.loads(completed.stdout.strip().splitlines()[-1])
            except (ValueError, IndexError) as exc:
                raise RuntimeError("GSAS-II subprocess did not return valid JSON") from exc
    else:
        try:
            g2 = _resolve_scriptable(gsas2_path)
        except (ImportError, ModuleNotFoundError, OSError) as exc:
            return blocked_result(str(exc))
        refinement_dir.mkdir(parents=True, exist_ok=False)
        # GSAS-II sidecars and temporary files are confined with the project.
        result = _run_direct_isolated(g2, normalized, refinement_dir)

    result.setdefault("engine", "gsas2")
    result.setdefault("project_path", str(refinement_dir / "project.gpx"))
    result.setdefault("profile_path", str(refinement_dir / "calculated_profile.csv"))
    result.setdefault("refinement_dir", str(refinement_dir))
    return result
