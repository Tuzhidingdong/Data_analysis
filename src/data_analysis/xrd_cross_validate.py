"""Deterministic cross-engine comparison for XRD refinement reports."""
from __future__ import annotations

import csv
import hashlib
import json
import math
import re
from pathlib import Path
from typing import Any, Mapping

_CELL_KEYS = ("a", "b", "c", "alpha", "beta", "gamma")
_CIF_CELL_TAGS = {
    "_cell_length_a": "a",
    "_cell_length_b": "b",
    "_cell_length_c": "c",
    "_cell_angle_alpha": "alpha",
    "_cell_angle_beta": "beta",
    "_cell_angle_gamma": "gamma",
}


def _reject_constant(value: str) -> None:
    raise ValueError(f"non-standard JSON numeric constant is forbidden: {value}")


def _canonical_json(value: Mapping[str, Any]) -> bytes:
    return json.dumps(
        value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _read_input(source: Any, label: str) -> tuple[dict[str, Any], Path | None, str]:
    if isinstance(source, Mapping):
        report = dict(source)
        if not report:
            raise ValueError(f"{label} report must not be empty")
        return report, None, hashlib.sha256(_canonical_json(report)).hexdigest()

    path = Path(source).expanduser().resolve(strict=True)
    if path.is_dir():
        report_path = path / "refinement_report.json"
        if not report_path.is_file():
            raise FileNotFoundError(f"{label} directory has no refinement_report.json")
        root = path
    elif path.is_file():
        report_path = path
        root = path.parent
    else:
        raise ValueError(f"{label} input must be a report mapping, file, or directory")

    with report_path.open(encoding="utf-8") as stream:
        report = json.load(stream, parse_constant=_reject_constant)
    if not isinstance(report, dict):
        raise ValueError(f"{label} refinement report must contain a JSON object")
    return report, root, _sha256(report_path)


def _safe_artifact(root: Path | None, report: Mapping[str, Any], key: str) -> Path | None:
    if root is None:
        return None
    artifacts = report.get("artifacts") or {}
    record = artifacts.get(key)
    raw = record.get("path") if isinstance(record, Mapping) else record
    if not raw:
        return None
    candidate = Path(str(raw))
    if candidate.is_absolute():
        resolved = candidate.resolve()
    else:
        resolved = (root / candidate).resolve()
    if not resolved.is_relative_to(root.resolve()):
        raise ValueError(f"report artifact {key} escapes its input directory")
    return resolved if resolved.is_file() else None


def _as_finite(value: Any, field: str) -> float | None:
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field} must be numeric") from exc
    if not math.isfinite(number):
        raise ValueError(f"{field} must be finite")
    return number


def _cif_cells(path: Path | None) -> dict[str, list[float]]:
    """Read six unit-cell values from ordinary CIF data blocks."""
    if path is None:
        return {}
    blocks: dict[str, dict[str, float]] = {}
    current = ""
    try:
        lines = path.read_text(encoding="utf-8", errors="strict").splitlines()
    except OSError:
        return {}
    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.lower().startswith("data_"):
            current = stripped[5:].strip() or f"block_{len(blocks) + 1}"
            blocks.setdefault(current, {})
            continue
        if not current:
            continue
        parts = stripped.split()
        if len(parts) < 2:
            continue
        key = parts[0].lower()
        if key not in _CIF_CELL_TAGS:
            continue
        token = parts[1].strip("'\"")
        match = re.match(r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[Ee][+-]?\d+)?", token)
        if match:
            blocks[current][_CIF_CELL_TAGS[key]] = float(match.group(0))

    result: dict[str, list[float]] = {}
    for block_name, values in blocks.items():
        if all(key in values for key in _CELL_KEYS):
            result[block_name] = [values[key] for key in _CELL_KEYS]
    return result


def _normalise_phase_name(value: Any) -> str:
    return str(value or "").strip().casefold()


def _extract_qpa(report: Mapping[str, Any], root: Path | None) -> dict[str, float]:
    qpa: Any = report.get("qpa")
    if not isinstance(qpa, Mapping):
        qpa = None
    if qpa is None:
        qpa_path = _safe_artifact(root, report, "qpa_report_json")
        if qpa_path is not None:
            with qpa_path.open(encoding="utf-8") as stream:
                qpa = json.load(stream, parse_constant=_reject_constant)
    if isinstance(qpa, Mapping):
        rows = qpa.get("phases", [])
    else:
        rows = []

    phases = report.get("phases", [])
    phase_by_name = {
        _normalise_phase_name(item.get("phase_name") or item.get("name")): item
        for item in phases
        if isinstance(item, Mapping)
    }
    if not rows and phases:
        rows = phases

    result: dict[str, float] = {}
    for row in rows or []:
        if not isinstance(row, Mapping):
            continue
        name = row.get("phase_name") or row.get("name")
        if not name:
            continue
        if row.get("weight_percent") is not None:
            value = _as_finite(row["weight_percent"], f"{name}.weight_percent")
        elif row.get("weight_fraction_percent") is not None:
            value = _as_finite(
                row["weight_fraction_percent"], f"{name}.weight_fraction_percent"
            )
        else:
            raw = row.get("weight_fraction")
            value = _as_finite(raw, f"{name}.weight_fraction")
            if value is not None:
                source_engine = str(report.get("engine", "")).casefold()
                # rietx API stores mass fractions in [0, 1]; the GSAS-II QPA
                # sidecar stores the normalized values in percent units.
                if source_engine == "rietx":
                    value *= 100.0
        if value is not None:
            result[_normalise_phase_name(name)] = value

    # An engine report may carry its QPA rows inline under phases while the
    # sidecar carries no data (for example a Pawley/Le Bail run).
    for name, row in phase_by_name.items():
        if name in result or row.get("weight_percent") is None:
            continue
        result[name] = float(_as_finite(row["weight_percent"], f"{name}.weight_percent"))
    return result


def _extract_cells(report: Mapping[str, Any], root: Path | None) -> dict[str, list[float]]:
    result: dict[str, list[float]] = {}
    phases = report.get("phases", [])
    for phase in phases or []:
        if not isinstance(phase, Mapping):
            continue
        name = _normalise_phase_name(phase.get("phase_name") or phase.get("name"))
        cell = phase.get("cell")
        if name and cell is not None:
            if len(cell) != 6:
                raise ValueError(f"{name} cell must contain six values")
            result[name] = [
                float(_as_finite(value, f"{name}.cell")) for value in cell
            ]

    cells_after = report.get("cells_after")
    if isinstance(cells_after, Mapping):
        for name, cell in cells_after.items():
            key = _normalise_phase_name(name)
            if key and key not in result:
                if len(cell) != 6:
                    raise ValueError(f"{name} cell must contain six values")
                result[key] = [
                    float(_as_finite(value, f"{name}.cell")) for value in cell
                ]

    if result:
        return result

    cif_path = _safe_artifact(root, report, "refined_structure_cif")
    if cif_path is None and root is not None:
        # GSAS-II's combined CIF is conventionally located in refinement/.
        candidate = root / "refinement" / "refined_structure.cif"
        if candidate.is_file():
            cif_path = candidate
    parsed = _cif_cells(cif_path)
    if not parsed:
        return {}

    qpa_names = [
        _normalise_phase_name(row.get("phase_name") or row.get("name"))
        for row in (report.get("phases", []) or [])
        if isinstance(row, Mapping)
    ]
    if not qpa_names:
        qpa_names = list(_extract_qpa(report, root))
    for name in qpa_names:
        if name in parsed:
            result[name] = parsed[name]
    if not result and len(parsed) == 1 and len(qpa_names) == 1:
        result[qpa_names[0]] = next(iter(parsed.values()))
    elif not result and qpa_names and len(parsed) == len(qpa_names):
        for name, cell in zip(qpa_names, parsed.values()):
            result[name] = cell
    return result


def _diagnostics_available(report: Mapping[str, Any], root: Path | None) -> bool:
    if report.get("diagnostics") is not None or report.get("findings") is not None:
        return True
    path = _safe_artifact(root, report, "refinement_diagnostics_json")
    return path is not None and path.is_file()


def _extract_diagnostics(report: Mapping[str, Any], root: Path | None) -> set[str]:
    raw: Any = report.get("diagnostics")
    if raw is None:
        raw = report.get("findings")
    if raw is None:
        diag_path = _safe_artifact(root, report, "refinement_diagnostics_json")
        if diag_path is not None:
            with diag_path.open(encoding="utf-8") as stream:
                raw = json.load(stream, parse_constant=_reject_constant)
    if isinstance(raw, Mapping):
        raw = raw.get("findings", raw.get("diagnostics", []))
    codes: set[str] = set()
    for item in raw or []:
        if not isinstance(item, Mapping):
            continue
        severity = str(item.get("severity", item.get("level", "info"))).lower()
        if severity in {"warning", "error"}:
            code = str(item.get("code", "UNKNOWN")).strip()
            if code:
                codes.add(code)
    return codes


def _extract_metric(report: Mapping[str, Any], metric: str) -> float | None:
    statistics = report.get("statistics") or {}
    if isinstance(statistics, Mapping):
        if metric == "rwp":
            for key in ("rwp_percent", "r_wp_percent", "rwp_pct"):
                if statistics.get(key) is not None:
                    return _as_finite(statistics[key], f"statistics.{key}")
            for key in ("rwp_fraction", "rwp", "r_wp"):
                if statistics.get(key) is not None:
                    value = _as_finite(statistics[key], f"statistics.{key}")
                    if str(report.get("engine", "")).casefold() == "rietx":
                        return value * 100.0
                    return value
        else:
            for key in ("gof", "GoF", "goodness_of_fit"):
                if statistics.get(key) is not None:
                    return _as_finite(statistics[key], f"statistics.{key}")

    stages = report.get("stages") or []
    if stages:
        final = stages[-1]
        if isinstance(final, Mapping):
            if metric == "rwp":
                for key in ("rwp_percent", "r_wp_percent", "rwp_pct"):
                    if final.get(key) is not None:
                        return _as_finite(final[key], f"stages[-1].{key}")
                for key in ("rwp_fraction",):
                    if final.get(key) is not None:
                        value = _as_finite(final[key], f"stages[-1].{key}")
                        return value * 100.0
                if final.get("r_wp") is not None:
                    return _as_finite(final["r_wp"], "stages[-1].r_wp")
            else:
                for key in ("gof", "GoF", "goodness_of_fit"):
                    if final.get(key) is not None:
                        return _as_finite(final[key], f"stages[-1].{key}")
    return None


def _load_side(
    source: Any, label: str
) -> tuple[dict[str, Any], Path | None, dict[str, str]]:
    report, root, digest = _read_input(source, label)
    hashes = {"refinement_report": digest}
    artifacts = report.get("artifacts") or {}
    if isinstance(artifacts, Mapping):
        for key in sorted(artifacts):
            path = _safe_artifact(root, report, str(key))
            if path is not None and path.is_file():
                hashes[str(key)] = _sha256(path)
    return report, root, hashes


def compare_refinement_runs(
    primary_report_or_dir: Any,
    secondary_report_or_dir: Any,
    output_dir: str | Path,
    *,
    cell_rel_tolerance: float = 0.005,
    qpa_abs_tolerance_pct: float = 3.0,
    rwp_diff_threshold: float = 3.0,
) -> dict[str, Any]:
    """Compare two reports without rerunning either refinement engine.

    Cell deviations are absolute relative differences; QPA deviations and Rwp
    differences are in percentage points. Diagnostic comparison uses warning
    and error codes only. This is an agreement screen, never a scientific QC pass.
    """
    thresholds = {
        "cell_rel_tolerance": float(cell_rel_tolerance),
        "qpa_abs_tolerance_pct": float(qpa_abs_tolerance_pct),
        "rwp_diff_threshold": float(rwp_diff_threshold),
    }
    if any(not math.isfinite(value) or value < 0 for value in thresholds.values()):
        raise ValueError("cross-validation tolerances must be finite and non-negative")

    target = Path(output_dir).expanduser().resolve()
    if target.exists():
        if not target.is_dir():
            raise NotADirectoryError(f"cross-validation output path is not a directory: {target}")
        if any(target.iterdir()):
            raise FileExistsError(f"refusing to overwrite non-empty output directory: {target}")

    primary, primary_root, primary_hashes = _load_side(
        primary_report_or_dir, "primary"
    )
    secondary, secondary_root, secondary_hashes = _load_side(
        secondary_report_or_dir, "secondary"
    )

    primary_cells = _extract_cells(primary, primary_root)
    secondary_cells = _extract_cells(secondary, secondary_root)
    primary_qpa = _extract_qpa(primary, primary_root)
    secondary_qpa = _extract_qpa(secondary, secondary_root)
    primary_diagnostics_available = _diagnostics_available(primary, primary_root)
    secondary_diagnostics_available = _diagnostics_available(secondary, secondary_root)
    primary_diagnostics = _extract_diagnostics(primary, primary_root)
    secondary_diagnostics = _extract_diagnostics(secondary, secondary_root)
    rows: list[dict[str, Any]] = []
    discrepancies: list[dict[str, Any]] = []
    if not primary_diagnostics_available or not secondary_diagnostics_available:
        discrepancies.append({
            "code": "diagnostic_comparison_unavailable",
            "primary_available": primary_diagnostics_available,
            "secondary_available": secondary_diagnostics_available,
            "message": "Both refinements must provide diagnostic records to compare warning/error codes.",
        })

    def add_row(
        comparison: str,
        phase_name: str,
        parameter: str,
        primary_value: float | None,
        secondary_value: float | None,
        difference: float | None,
        tolerance: float | None,
        status: str,
    ) -> None:
        rows.append({
            "comparison": comparison,
            "phase_name": phase_name,
            "parameter": parameter,
            "primary_value": primary_value,
            "secondary_value": secondary_value,
            "difference": difference,
            "tolerance": tolerance,
            "status": status,
        })

    all_cell_phases = sorted(set(primary_cells) | set(secondary_cells))
    if not primary_cells or not secondary_cells:
        discrepancies.append({
            "code": "cell_comparison_unavailable",
            "primary_has_cells": bool(primary_cells),
            "secondary_has_cells": bool(secondary_cells),
            "message": "Both refinements must provide comparable unit-cell parameters.",
        })
    for phase in all_cell_phases:
        if phase not in primary_cells or phase not in secondary_cells:
            missing_side = "primary" if phase not in primary_cells else "secondary"
            discrepancy = {
                "code": "phase_cell_missing",
                "phase_name": phase,
                "missing_from": missing_side,
                "message": "A matched phase has no six-parameter unit cell on one side.",
            }
            discrepancies.append(discrepancy)
            add_row("cell", phase, "all", None, None, None, thresholds["cell_rel_tolerance"], "discrepancy")
            continue
        left, right = primary_cells[phase], secondary_cells[phase]
        for index, parameter in enumerate(_CELL_KEYS):
            if left[index] == 0.0:
                difference = 0.0 if right[index] == 0.0 else None
                mismatch = right[index] != 0.0
            else:
                difference = abs(left[index] - right[index]) / abs(left[index])
                mismatch = difference > thresholds["cell_rel_tolerance"]
            status = "discrepancy" if mismatch else "consistent"
            add_row(
                "cell", phase, parameter, left[index], right[index], difference,
                thresholds["cell_rel_tolerance"], status,
            )
            if status == "discrepancy":
                discrepancies.append({
                    "code": "cell_parameter_mismatch",
                    "phase_name": phase,
                    "parameter": parameter,
                    "primary_value": left[index],
                    "secondary_value": right[index],
                    "relative_difference": difference,
                    "tolerance": thresholds["cell_rel_tolerance"],
                })

    all_qpa_phases = sorted(set(primary_qpa) | set(secondary_qpa))
    if not primary_qpa or not secondary_qpa:
        discrepancies.append({
            "code": "qpa_comparison_unavailable",
            "primary_has_qpa": bool(primary_qpa),
            "secondary_has_qpa": bool(secondary_qpa),
            "message": "Both refinements must provide comparable phase mass fractions.",
        })
    for phase in all_qpa_phases:
        if phase not in primary_qpa or phase not in secondary_qpa:
            missing_side = "primary" if phase not in primary_qpa else "secondary"
            discrepancies.append({
                "code": "phase_qpa_missing",
                "phase_name": phase,
                "missing_from": missing_side,
                "message": "A phase has a QPA weight fraction on only one side.",
            })
            add_row("qpa", phase, "weight_percent", primary_qpa.get(phase), secondary_qpa.get(phase), None,
                    thresholds["qpa_abs_tolerance_pct"], "discrepancy")
            continue
        difference = abs(primary_qpa[phase] - secondary_qpa[phase])
        status = (
            "discrepancy" if difference > thresholds["qpa_abs_tolerance_pct"]
            else "consistent"
        )
        add_row(
            "qpa", phase, "weight_percent", primary_qpa[phase], secondary_qpa[phase],
            difference, thresholds["qpa_abs_tolerance_pct"], status,
        )
        if status == "discrepancy":
            discrepancies.append({
                "code": "qpa_weight_fraction_mismatch",
                "phase_name": phase,
                "primary_weight_percent": primary_qpa[phase],
                "secondary_weight_percent": secondary_qpa[phase],
                "absolute_difference_percentage_points": difference,
                "tolerance_percentage_points": thresholds["qpa_abs_tolerance_pct"],
            })

    metric_values: dict[str, dict[str, float | None]] = {}
    for metric in ("rwp", "gof"):
        left = _extract_metric(primary, metric)
        right = _extract_metric(secondary, metric)
        difference = None if left is None or right is None else abs(left - right)
        metric_values[metric] = {
            "primary": left,
            "secondary": right,
            "absolute_difference": difference,
        }
        threshold = thresholds["rwp_diff_threshold"] if metric == "rwp" else None
        status = "not_comparable" if difference is None else (
            "discrepancy" if threshold is not None and difference > threshold else "consistent"
        )
        add_row(
            "fit_metric", "", metric, left, right, difference, threshold, status
        )
        if metric == "rwp" and status == "discrepancy":
            discrepancies.append({
                "code": "rwp_difference_exceeded",
                "primary_rwp_percent": left,
                "secondary_rwp_percent": right,
                "absolute_difference_percentage_points": difference,
                "threshold_percentage_points": threshold,
            })
        elif difference is None:
            discrepancies.append({
                "code": f"{metric}_comparison_unavailable",
                "primary_present": left is not None,
                "secondary_present": right is not None,
                "message": f"Both refinements must report {metric.upper()} to compare fit metrics.",
            })

    overlap = sorted(primary_diagnostics & secondary_diagnostics)
    primary_only = sorted(primary_diagnostics - secondary_diagnostics)
    secondary_only = sorted(secondary_diagnostics - primary_diagnostics)
    for code in primary_only:
        discrepancies.append({
            "code": "diagnostic_code_primary_only",
            "diagnostic_code": code,
            "message": "Warning/error diagnostic was emitted only by the primary engine.",
        })
    for code in secondary_only:
        discrepancies.append({
            "code": "diagnostic_code_secondary_only",
            "diagnostic_code": code,
            "message": "Warning/error diagnostic was emitted only by the secondary engine.",
        })
    add_row(
        "diagnostics", "", "warning_error_codes", float(len(overlap)),
        float(len(primary_only) + len(secondary_only)),
        float(len(primary_only) + len(secondary_only)), 0.0,
        "consistent" if not primary_only and not secondary_only else "discrepancy",
    )

    target.mkdir(parents=True, exist_ok=True)
    report = {
        "schema_version": "1.0.0",
        "operation": "xrd.cross_validate_refinements",
        "status": "completed",
        "primary_engine": primary.get("engine"),
        "secondary_engine": secondary.get("engine"),
        "inputs_sha256": {
            "primary": primary_hashes,
            "secondary": secondary_hashes,
        },
        "tolerances": thresholds,
        "cell_comparison": {
            "phase_count": len(all_cell_phases),
            "comparable_phase_count": sum(
                1 for name in all_cell_phases
                if name in primary_cells and name in secondary_cells
            ),
        },
        "qpa_comparison": {
            "phase_count": len(all_qpa_phases),
            "metric": "weight_percent",
            "unit": "percentage_points",
        },
        "fit_metrics": metric_values,
        "diagnostic_comparison": {
            "primary_available": primary_diagnostics_available,
            "secondary_available": secondary_diagnostics_available,
            "primary_warning_error_codes": sorted(primary_diagnostics),
            "secondary_warning_error_codes": sorted(secondary_diagnostics),
            "overlap": overlap,
            "primary_only": primary_only,
            "secondary_only": secondary_only,
        },
        "agreement_status": (
            "discrepancy_review_required" if discrepancies else "consistent"
        ),
        "discrepancies": discrepancies,
        "scientific_qc": "not_assessed",
        "limitations": [
            "Agreement is limited to the reported cells, crystalline QPA fractions, fit statistics and diagnostic codes.",
            "Rwp and GoF are fit descriptors, not independent proof of model correctness.",
            "Crystalline-only QPA does not quantify amorphous content without an appropriate internal standard.",
            "Cross-engine agreement never changes scientific_qc from not_assessed.",
        ],
    }
    report_path = target / "cross_validation_report.json"
    summary_path = target / "cross_validation_summary.csv"
    columns = (
        "comparison", "phase_name", "parameter", "primary_value",
        "secondary_value", "difference", "tolerance", "status",
    )
    with summary_path.open("x", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=columns, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)

    report["artifacts"] = {
        "cross_validation_summary_csv": {
            "path": summary_path.name,
            "sha256": _sha256(summary_path),
        },
    }
    with report_path.open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write("\n")
    return {
        "status": "completed",
        "output_dir": str(target),
        "report": report,
        "report_path": str(report_path),
        "summary_path": str(summary_path),
    }


__all__ = ["compare_refinement_runs"]
