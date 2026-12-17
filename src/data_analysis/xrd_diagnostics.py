"""Deterministic, engine-independent scientific QC for powder refinements."""
from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any, Mapping, Sequence


def _as_float_list(values: Sequence[Any], name: str) -> list[float]:
    try:
        result = [float(value) for value in values]
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be a numeric sequence") from exc
    if any(not math.isfinite(value) for value in result):
        raise ValueError(f"{name} contains non-finite values")
    return result


def _median(values: Sequence[float]) -> float:
    ordered = sorted(values)
    if not ordered:
        return 0.0
    mid = len(ordered) // 2
    return ordered[mid] if len(ordered) % 2 else (ordered[mid - 1] + ordered[mid]) / 2.0


def _diagnostic(level: str, code: str, message: str, **details: Any) -> dict[str, Any]:
    return {"severity": level, "code": code, "message": message, **details}


def diagnose_refinement(
    *,
    y_obs: Sequence[Any] | None = None,
    y_calc: Sequence[Any] | None = None,
    y_diff: Sequence[Any] | None = None,
    cells_before: Mapping[str, Sequence[Any]] | None = None,
    cells_after: Mapping[str, Sequence[Any]] | None = None,
    parameters: Mapping[str, Any] | None = None,
    parameter_correlations: Mapping[str, Any] | Sequence[Sequence[Any]] | None = None,
    parameter_names: Sequence[str] | None = None,
    instrument_profile_calibrated: bool = False,
    march_dollase: Mapping[str, float] | Sequence[float] | float | None = None,
    residual_asymmetry: bool = False,
    converged: bool = False,
    output_dir: str | Path | None = None,
    peak_sigma_threshold: float = 4.0,
    cell_shift_threshold: float = 0.03,
    correlation_threshold: float = 0.90,
) -> dict[str, Any]:
    """Inspect fit residuals and physical/refinement risks without GSAS-II.

    A converged least-squares fit is never interpreted as a scientific QC pass.
    """
    if peak_sigma_threshold <= 0 or cell_shift_threshold <= 0 or not 0 < correlation_threshold <= 1:
        raise ValueError("diagnostic thresholds must be positive and correlation threshold <= 1")
    findings: list[dict[str, Any]] = []
    residuals: list[float] = []
    if y_diff is not None:
        residuals = _as_float_list(y_diff, "y_diff")
    elif y_obs is not None and y_calc is not None:
        observed = _as_float_list(y_obs, "y_obs")
        calculated = _as_float_list(y_calc, "y_calc")
        if len(observed) != len(calculated):
            raise ValueError("y_obs and y_calc lengths differ")
        residuals = [obs - calc for obs, calc in zip(observed, calculated)]
    if residuals:
        center = _median(residuals)
        mad = _median([abs(value - center) for value in residuals])
        noise_sigma = 1.4826 * mad
        if noise_sigma <= 1e-12:
            deviations = [value - center for value in residuals]
            noise_sigma = math.sqrt(sum(value * value for value in deviations) / max(1, len(deviations)))
        threshold = center + peak_sigma_threshold * max(noise_sigma, 1e-12)
        peaks = [
            index for index in range(1, len(residuals) - 1)
            if residuals[index] > threshold
            and residuals[index] >= residuals[index - 1]
            and residuals[index] > residuals[index + 1]
        ]
        if peaks:
            findings.append(_diagnostic(
                "warning", "positive_residual_peaks",
                "Significant local positive residual peaks may indicate a missing phase or an incorrect model.",
                point_indices=peaks, noise_sigma=noise_sigma, threshold=threshold,
            ))
        else:
            findings.append(_diagnostic(
                "info", "residual_peak_screen_clear",
                "No local positive residual peak exceeded the configured noise threshold.",
                noise_sigma=noise_sigma, threshold=threshold,
            ))

    if cells_before and cells_after:
        for phase_name, after_values in cells_after.items():
            after = _as_float_list(after_values, f"cells_after[{phase_name}]")
            before_raw = cells_before.get(phase_name)
            if before_raw is None:
                findings.append(_diagnostic("warning", "cell_reference_missing", "No starting cell was supplied for comparison.", phase_name=phase_name))
                continue
            before = _as_float_list(before_raw, f"cells_before[{phase_name}]")
            for index, value in enumerate(after[:6]):
                parameter = ("a", "b", "c", "alpha", "beta", "gamma")[index]
                if not math.isfinite(value) or value <= 0 or (index >= 3 and value >= 180):
                    findings.append(_diagnostic("error", "nonphysical_cell", "Refined unit-cell parameter is non-physical.", phase_name=phase_name, parameter=parameter, value=value))
                elif index < min(len(before), 6) and before[index] != 0:
                    relative = abs(value - before[index]) / abs(before[index])
                    if relative > cell_shift_threshold:
                        findings.append(_diagnostic("warning", "large_cell_shift", "Refined cell parameter shifted beyond the configured threshold.", phase_name=phase_name, parameter=parameter, relative_shift=relative, before=before[index], after=value))

    for name, value in (parameters or {}).items():
        normalized_name = str(name).casefold().replace(" ", "")
        if normalized_name in {"biso", "b_iso", "uiso", "u_iso"} or "biso" in normalized_name:
            try:
                number = float(value)
            except (TypeError, ValueError):
                continue
            if number < 0:
                findings.append(_diagnostic("error", "negative_biso", "Negative isotropic displacement parameter is non-physical.", parameter=str(name), value=number))

    if parameter_correlations is not None:
        if isinstance(parameter_correlations, Mapping):
            pairs: list[tuple[str, str, float]] = []
            for first, row in parameter_correlations.items():
                if isinstance(row, Mapping):
                    for second, corr in row.items():
                        if str(first) < str(second):
                            pairs.append((str(first), str(second), float(corr)))
        else:
            matrix = [list(row) for row in parameter_correlations]
            names = list(parameter_names or [f"p{i}" for i in range(len(matrix))])
            if len(names) != len(matrix) or any(len(row) != len(matrix) for row in matrix):
                raise ValueError("parameter correlation matrix must be square and match parameter_names")
            pairs = [(names[i], names[j], float(matrix[i][j])) for i in range(len(matrix)) for j in range(i + 1, len(matrix))]
        for first, second, correlation in pairs:
            if math.isfinite(correlation) and abs(correlation) > correlation_threshold:
                findings.append(_diagnostic(
                    "warning", "strong_parameter_correlation",
                    "Refinement parameters are strongly correlated and may be poorly identifiable.",
                    parameter_1=first, parameter_2=second, correlation=correlation,
                ))

    if not instrument_profile_calibrated:
        findings.append(_diagnostic(
            "warning", "instrument_profile_not_calibrated",
            "Instrument profile is not calibrated: absolute crystallite-size and microstrain outputs are prohibited; only qualitative relative trends may be discussed.",
            absolute_crystallite_size_permitted=False,
            absolute_microstrain_permitted=False,
        ))

    march_values: list[tuple[str, float]] = []
    if isinstance(march_dollase, Mapping):
        march_values = [(str(name), float(value)) for name, value in march_dollase.items()]
    elif isinstance(march_dollase, Sequence) and not isinstance(march_dollase, (str, bytes)):
        march_values = [(str(index), float(value)) for index, value in enumerate(march_dollase)]
    elif march_dollase is not None:
        march_values = [("phase", float(march_dollase))]
    for phase_name, value in march_values:
        if math.isfinite(value) and abs(value - 1.0) > 0.10:
            findings.append(_diagnostic(
                "warning", "preferred_orientation_risk",
                "March-Dollase parameter is meaningfully different from 1.0; preferred orientation may bias quantitative phase analysis.",
                phase_name=phase_name, march_dollase=value, qpa_bias_risk=True,
            ))
    if residual_asymmetry:
        findings.append(_diagnostic(
            "warning", "asymmetric_residual_risk",
            "Residual asymmetry may be consistent with preferred orientation or a profile/model mismatch; review QPA bias.",
            qpa_bias_risk=True,
        ))

    if any(item["severity"] == "error" for item in findings):
        diagnostic_status = "failed"
    elif any(item["severity"] == "warning" for item in findings):
        diagnostic_status = "review_required"
    else:
        diagnostic_status = "clear"
    report = {
        "schema_version": "1.0.0",
        "operation": "xrd.refinement_diagnostics",
        "converged": bool(converged),
        "diagnostic_status": diagnostic_status,
        "scientific_qc": "not_assessed",
        "convergence_is_not_scientific_validation": True,
        "finding_count": len(findings),
        "findings": findings,
        "instrument_profile_calibrated": bool(instrument_profile_calibrated),
        "absolute_crystallite_size_permitted": bool(instrument_profile_calibrated),
        "absolute_microstrain_permitted": bool(instrument_profile_calibrated),
    }
    if output_dir is not None:
        target = Path(output_dir).expanduser().resolve()
        target.mkdir(parents=True, exist_ok=True)
        path = target / "refinement_diagnostics.json"
        with path.open("x", encoding="utf-8", newline="\n") as stream:
            json.dump(report, stream, ensure_ascii=False, indent=2, allow_nan=False)
            stream.write("\n")
        report["report_path"] = str(path)
    return report
