"""ORCA/LAMMPS post-processing and publication figures for Pipeline consumers.

This module deliberately composes the existing engine readers, MD dispatcher,
figure style/export engine, Source Data writer and hash-backed figure Manifest.
It does not guess engine identity, scientific units, topology or missing data.
"""
from __future__ import annotations

import csv
import hashlib
import json
import math
import re
import uuid
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from .engine_results import EngineResultError, parse_engine_result
from .figure_manifest import build_figure_manifest, write_json_atomic
from .figure_plotting import (
    configure_legend,
    create_fixed_figure,
    export_figure,
    resolve_figure_width,
    style_axes,
)
from .figure_source_data import artifact_summary, write_source_data_csv
from .figure_style import default_style_path, load_style_profile, publication_style

_OPERATION_VERSION = "1.0.0"
_NUMBER = r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[EeDd][-+]?\d+)?"
_CYCLE = re.compile(
    r"^\s*\**\s*GEOMETRY OPTIMIZATION CYCLE\s+(\d+)\s*\**\s*$", re.I
)
_ENERGY = re.compile(rf"FINAL SINGLE POINT ENERGY\s+({_NUMBER})", re.I)
_MAX_GRADIENT = re.compile(
    rf"(?:MAX(?:IMUM)?\.?\s+GRADIENT|MAX\.?\s+GRAD)\s*[:=]?\s*({_NUMBER})",
    re.I,
)
_LAMMPS_VERSION = re.compile(r"^\s*LAMMPS\s*\(([^)]+)\)", re.I)


class EnginePostprocessError(ValueError):
    """Invalid engine post-processing request or source data."""


def _metadata(summary: str | Path | Mapping[str, Any] | None) -> dict[str, Any]:
    if summary is None:
        return {}
    if isinstance(summary, Mapping):
        return dict(summary)
    payload = json.loads(Path(summary).read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise EnginePostprocessError("structured summary must be a JSON object")
    return payload


def _write_csv(path: Path, header: Sequence[str], rows: Sequence[Sequence[Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(header)
        writer.writerows(rows)


def _orca_optimization_trace(path: Path) -> list[dict[str, Any]]:
    """Associate each ORCA energy/gradient with its explicit optimization cycle."""
    cycles: dict[int, dict[str, Any]] = {}
    current: int | None = None
    for line_number, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
        cycle_match = _CYCLE.fullmatch(line)
        if cycle_match:
            current = int(cycle_match.group(1))
            cycles.setdefault(current, {"cycle": current, "source_line": line_number})
            continue
        if current is None:
            continue
        energy_match = _ENERGY.search(line)
        if energy_match:
            cycles[current]["energy_hartree"] = float(
                energy_match.group(1).replace("D", "E").replace("d", "e")
            )
            cycles[current]["energy_source_line"] = line_number
        gradient_match = _MAX_GRADIENT.search(line)
        if gradient_match:
            cycles[current]["maximum_gradient_hartree_per_bohr"] = float(
                gradient_match.group(1).replace("D", "E").replace("d", "e")
            )
            cycles[current]["gradient_source_line"] = line_number
    return [cycles[key] for key in sorted(cycles)]


def _orca_thermochemistry(path: Path, metadata: Mapping[str, Any]) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    supplied = metadata.get("thermochemistry")
    units = metadata.get("thermochemistry_units", {})
    if isinstance(supplied, Mapping):
        for quantity, item in supplied.items():
            if isinstance(item, Mapping) and "value" in item:
                value = item.get("value")
                unit = item.get("unit") or (units.get(quantity) if isinstance(units, Mapping) else None)
                source_line = item.get("source_line")
            else:
                value = item
                unit = units.get(quantity) if isinstance(units, Mapping) else None
                source_line = None
            if isinstance(value, (int, float)) and math.isfinite(float(value)):
                records.append({
                    "quantity": str(quantity),
                    "value": float(value),
                    "unit": str(unit or "not_declared"),
                    "source_line": source_line,
                    "source": "structured_summary",
                })
    if records:
        return records

    patterns = (
        ("gibbs_free_energy", re.compile(rf"^\s*Final Gibbs free energy\s*[:=]?\s*({_NUMBER})", re.I), "hartree"),
        ("enthalpy", re.compile(rf"^\s*Final Enthalpy\s*[:=]?\s*({_NUMBER})", re.I), "hartree"),
        ("entropy", re.compile(rf"^\s*Final entropy\s*[:=]?\s*({_NUMBER})", re.I), "source units"),
    )
    for line_number, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
        for quantity, pattern, unit in patterns:
            match = pattern.search(line)
            if match:
                records.append({
                    "quantity": quantity,
                    "value": float(match.group(1).replace("D", "E").replace("d", "e")),
                    "unit": unit,
                    "source_line": line_number,
                    "source": "orca_output",
                })
    return records


def _analyze_orca(path: Path, parsed: dict[str, Any], metadata: Mapping[str, Any]) -> dict[str, Any]:
    optimization_trace = _orca_optimization_trace(path)
    thermochemistry = _orca_thermochemistry(path, metadata)
    frequencies = list(parsed.get("frequency_records", []))
    result = {
        "schema_version": "1.0.0",
        "engine_name": "orca",
        "task_types": list(parsed.get("task_types", [])),
        "converged": parsed.get("converged"),
        "terminated_normally": parsed.get("terminated_normally"),
        "total_energy_hartree": parsed.get("total_energy_hartree"),
        "energy_records": list(parsed.get("energy_records", [])),
        "thermochemistry": thermochemistry,
        "optimization_trace": optimization_trace,
        "frequencies": frequencies,
        "imaginary_frequency_count": parsed.get("imaginary_frequency_count"),
        "imaginary_frequency_check": parsed.get("imaginary_frequency_check"),
        "source": dict(parsed.get("source", {})),
        "producer_fields": dict(parsed.get("producer_fields", {})),
    }
    rows: list[list[Any]] = []
    for item in result["energy_records"]:
        rows.append(["energy", ",".join(result["task_types"]), "total_energy", item["energy_hartree"],
                     "hartree", item["line"], "observed"])
    for item in thermochemistry:
        rows.append(["thermochemistry", ",".join(result["task_types"]), item["quantity"],
                     item["value"], item["unit"], item.get("source_line"), "observed"])
    for index, item in enumerate(frequencies, 1):
        rows.append(["frequency", "FREQ", f"mode_{index}", item["frequency_cm-1"],
                     "cm-1", item["line"], "imaginary" if item["frequency_cm-1"] < 0 else "real"])
    if not frequencies:
        rows.append(["frequency_summary", "FREQ", "frequency_data", "", "cm-1", "", "not_available"])
    rows.append(["frequency_summary", "FREQ", "imaginary_frequency_count",
                 result["imaginary_frequency_count"], "count", "", result["imaginary_frequency_check"]])
    return result, rows


def _second_half(values: Sequence[float]) -> dict[str, float | int]:
    tail = list(values[len(values) // 2:])
    if not tail:
        return {"count": 0, "mean": math.nan, "standard_deviation": math.nan}
    mean = sum(tail) / len(tail)
    variance = sum((value - mean) ** 2 for value in tail) / len(tail)
    return {
        "count": len(tail),
        "mean": mean,
        "standard_deviation": math.sqrt(variance),
    }


def _analyze_lammps(path: Path, parsed: dict[str, Any], metadata: Mapping[str, Any]) -> tuple[dict[str, Any], list[list[Any]]]:
    text = path.read_text(encoding="utf-8", errors="replace")
    version_match = next(
        (match for line in text.splitlines() if (match := _LAMMPS_VERSION.search(line))),
        None,
    )
    lammps_version = str(
        metadata.get("lammps_version")
        or metadata.get("engine_version")
        or (version_match.group(1) if version_match else "not_declared")
    )
    thermo = parsed["thermo"]
    stats = dict(parsed.get("statistics", {}))
    for name, values in thermo.items():
        if name == "Step":
            continue
        existing = dict(stats.get(name) or {})
        tail = _second_half(values)
        existing.update({
            "second_half_count": tail["count"],
            "second_half_mean": tail["mean"] if tail["count"] else None,
            "second_half_standard_deviation": tail["standard_deviation"] if tail["count"] else None,
        })
        stats[name] = existing
    result = {
        "schema_version": "1.0.0",
        "engine_name": "lammps",
        "lammps_version": lammps_version,
        "ensemble": parsed.get("ensemble"),
        "step_count": parsed.get("step_count"),
        "step_start": parsed.get("step_start"),
        "step_end": parsed.get("step_end"),
        "thermo_columns": list(parsed.get("thermo_columns", [])),
        "thermo": thermo,
        "statistics": stats,
        "provenance": dict(parsed.get("provenance", {})),
        "trajectory_status": "trajectory_provided" if metadata.get("trajectory") else "trajectory_not_provided",
        "source": dict(parsed.get("source", {})),
    }
    rows: list[list[Any]] = []
    headers = ["Step", *[name for name in result["thermo_columns"] if name != "Step"]]
    for index, step in enumerate(thermo["Step"]):
        rows.append([int(step), *[thermo[name][index] for name in headers[1:]]])
    return result, rows


def analyze_engine_results(
    engine_name: str,
    output_path: str | Path,
    output_dir: str | Path,
    summary: str | Path | Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Parse one explicit ORCA/LAMMPS output and write normalized JSON + CSV tables."""
    if not isinstance(engine_name, str) or engine_name.strip().lower() not in {"orca", "lammps"}:
        raise EngineResultError(f"unsupported engine_name: {engine_name!r}")
    engine = engine_name.strip().lower()
    source = Path(output_path).expanduser().resolve(strict=True)
    metadata = _metadata(summary)
    parsed = parse_engine_result(engine, source, metadata)
    target = Path(output_dir).expanduser().resolve()
    target.mkdir(parents=True, exist_ok=True)
    json_path = target / f"{engine}_postprocess.json"
    csv_path = target / f"{engine}_postprocess.csv"
    if json_path.exists() or csv_path.exists():
        raise FileExistsError("refusing to overwrite existing engine post-processing outputs")
    if engine == "orca":
        result, rows = _analyze_orca(source, parsed, metadata)
        header = ["record_type", "task_type", "quantity", "value", "unit", "source_line", "status"]
    else:
        result, rows = _analyze_lammps(source, parsed, metadata)
        header = ["Step", *[name for name in result["thermo_columns"] if name != "Step"]]
    _write_csv(csv_path, header, rows)
    json_path.write_text(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
                         encoding="utf-8")
    return {
        "status": "parsed",
        "engine_name": engine,
        "analysis_json": str(json_path),
        "analysis_csv": str(csv_path),
        "summary": result,
    }


def _register_figure_outputs(
    project_root: Path,
    source_artifact_ids: Sequence[str],
    output_records: Mapping[str, Mapping[str, Any]],
    manifest_path: Path,
    preflight_path: Path,
) -> list[dict[str, Any]]:
    from .artifact_store import register_derived_artifact

    artifacts: list[dict[str, Any]] = []
    for extension, record in output_records.items():
        artifacts.append(register_derived_artifact(
            project_root, record["path"], source_artifact_ids=source_artifact_ids,
            source_class="manuscript_asset", parser_id="data_analysis.engine_postprocess",
            parser_version=_OPERATION_VERSION,
            provenance={"figure_extension": extension, "sha256": record.get("sha256")},
            parse_status="parsed", parse_assurance="structurally_validated",
        ))
    for path, role in ((manifest_path, "figure_manifest"), (preflight_path, "figure_preflight")):
        artifacts.append(register_derived_artifact(
            project_root, path, source_artifact_ids=source_artifact_ids,
            format_id="json_records", source_class="computational_output",
            parser_id="data_analysis.engine_postprocess", parser_version=_OPERATION_VERSION,
            provenance={"record_type": role}, parse_status="parsed",
            parse_assurance="structurally_validated",
        ))
    return artifacts


def _render_figure(
    *,
    engine_name: str,
    operation_id: str,
    source_path: Path,
    project_root: Path,
    source_artifact_ids: Sequence[str],
    source_columns: Mapping[str, Sequence[Any]],
    source_units: Mapping[str, str],
    axis_metadata: list[dict[str, Any]],
    width_class: str,
    width_reason: str | None,
    height_cm: float,
    panel_count: int,
    series_count: int,
    title: str,
    export_mode: str,
    draw: Callable[[list[Any]], None],
) -> dict[str, Any]:
    from .figure_preflight import preflight_figure, write_preflight_report

    if not source_artifact_ids:
        raise EnginePostprocessError("plot requires registered source_artifact_ids")
    root = project_root.expanduser().resolve(strict=True)
    if not root.is_dir():
        raise EnginePostprocessError("project_root must be an existing project directory")
    figure_id = f"FIG-{engine_name.upper()}-{uuid.uuid4().hex[:12].upper()}"
    figure_dir = root / "data" / "derived" / "engine_postprocess" / "figures" / figure_id
    figure_dir.mkdir(parents=True, exist_ok=False)
    source_data_path = figure_dir / "source_data.csv"
    source_data = write_source_data_csv(
        root, source_data_path, columns=source_columns, units=source_units,
        source_artifact_ids=source_artifact_ids, operation_id=operation_id,
        operation_version=_OPERATION_VERSION,
        provenance={"engine_name": engine_name, "figure_id": figure_id},
    )
    profile_path = default_style_path()
    profile = load_style_profile(profile_path)
    width_decision = resolve_figure_width(
        profile, width_class=width_class, series_count=max(1, series_count),
        panel_count=max(1, panel_count), legend_mode="inside",
        axis_labels=[item[axis]["label"] for item in axis_metadata for axis in ("x", "y")],
        selection_reason=width_reason,
    )
    with publication_style(profile) as font_info:
        fig, axes_array = create_fixed_figure(
            width_decision["width_cm"], height_cm, profile, nrows=panel_count,
            ncols=1, sharex=panel_count > 1, squeeze=False,
            width_decision=width_decision if width_decision["width_class"] == "full" else None,
        )
        axes = [axes_array[index][0] for index in range(panel_count)]
        try:
            draw(axes)
            style_axes(axes, profile)
            configure_legend(axes, "inside", profile)
            outputs = export_figure(fig, figure_dir / "figure", profile, mode=export_mode)
            preflight = preflight_figure(
                fig, axes, outputs, profile, axis_metadata=axis_metadata,
                font_info=font_info, export_mode=export_mode,
            )
            preflight_path = figure_dir / "preflight_report.json"
            write_preflight_report(preflight_path, preflight)
            manifest_path = figure_dir / "figure_manifest.json"
            manifest = build_figure_manifest(
                figure_id=figure_id, operation_id=operation_id,
                operation_version=_OPERATION_VERSION, source_path=source_path,
                dataset_id=source_artifact_ids[0],
                analysis_run_id=f"ENGINE-{engine_name.upper()}-{uuid.uuid4().hex[:12].upper()}",
                plot_plan={
                    "plot_type": operation_id,
                    "title": title,
                    "width_class": width_decision["width_class"],
                    "width_selection_reason": width_decision["selection_reason"],
                    "legend_mode": "inside",
                },
                axis_metadata=axis_metadata, style_profile=profile,
                style_profile_path=profile_path,
                figure_size_cm=(width_decision["width_cm"], height_cm),
                export_mode=export_mode, outputs=outputs,
                preflight_report=preflight, font_info=font_info,
            )
            manifest["source_data"] = artifact_summary(source_data)
            manifest["source_data"]["columns"] = list(source_columns)
            write_json_atomic(manifest_path, manifest)
            registered = _register_figure_outputs(
                root, source_artifact_ids, outputs, manifest_path, preflight_path,
            )
        finally:
            import matplotlib.pyplot as plt
            plt.close(fig)
    return {
        "figure_id": figure_id,
        "status": preflight["status"],
        "figure_outputs": outputs,
        "source_data": artifact_summary(source_data),
        "manifest_path": str(manifest_path),
        "manifest_sha256": hashlib.sha256(manifest_path.read_bytes()).hexdigest(),
        "preflight_report_path": str(preflight_path),
        "preflight": preflight,
        "registered_artifacts": [
            {"artifact_id": item.get("artifact_id"), "sha256": item.get("sha256"),
             "path": item.get("relative_path") or item.get("stored_relative_path")}
            for item in registered
        ],
    }


def _axis(label_x: str, unit_x: str, label_y: str, unit_y: str) -> dict[str, Any]:
    return {
        "x": {"label": label_x, "unit": unit_x},
        "y": {"label": label_y, "unit": unit_y},
    }


def _unit_labels(metadata: Mapping[str, Any]) -> dict[str, str]:
    declared = metadata.get("units")
    if isinstance(declared, Mapping):
        return {str(key): str(value) for key, value in declared.items()}
    styles = {
        "metal": {"Temp": "K", "PotEng": "eV", "TotEng": "eV", "Press": "bar"},
        "real": {"Temp": "K", "PotEng": "kcal/mol", "TotEng": "kcal/mol", "Press": "atm"},
        "si": {"Temp": "K", "PotEng": "J", "TotEng": "J", "Press": "Pa"},
        "cgs": {"Temp": "K", "PotEng": "erg", "TotEng": "erg", "Press": "dyne/cm^2"},
        "electron": {"Temp": "K", "PotEng": "hartree", "TotEng": "hartree", "Press": "Pa"},
    }
    return styles.get(str(declared).lower(), {}) if declared else {}


def _read_precomputed_curve(
    spec: Any,
    *,
    x_candidates: Sequence[str],
    y_candidates: Sequence[str],
) -> tuple[list[float], list[float], str, str] | None:
    if not spec:
        return None
    if isinstance(spec, Mapping):
        path = Path(str(spec.get("path", ""))).expanduser()
        x_name = spec.get("x_column")
        y_name = spec.get("y_column")
    else:
        path = Path(str(spec)).expanduser()
        x_name = y_name = None
    if not path.is_file():
        raise EnginePostprocessError(f"precomputed curve file not found: {path}")
    if path.suffix.lower() == ".json":
        payload = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(payload, Mapping):
            raise EnginePostprocessError("precomputed curve JSON must be an object")
        x_key = x_name or next((key for key in x_candidates if key in payload), None)
        y_key = y_name or next((key for key in y_candidates if key in payload), None)
        if not x_key or not y_key:
            raise EnginePostprocessError("precomputed curve JSON has no recognized x/y arrays")
        x_values, y_values = payload[x_key], payload[y_key]
    else:
        lines = [line for line in path.read_text(encoding="utf-8", errors="replace").splitlines()
                 if line.strip() and not line.lstrip().startswith("#")]
        if not lines:
            raise EnginePostprocessError("precomputed curve table is empty")
        delimiter = "," if "," in lines[0] else None
        header = next(csv.reader([lines[0]], delimiter=delimiter or " ", skipinitialspace=True))
        header = [item.strip() for item in header if item.strip()]
        records = []
        for line in lines[1:]:
            fields = next(csv.reader([line], delimiter=delimiter or " ", skipinitialspace=True))
            fields = [item for item in fields if item]
            if len(fields) == len(header):
                records.append(dict(zip(header, fields)))
        x_key = x_name or next((key for key in x_candidates if key in header), None)
        y_key = y_name or next((key for key in y_candidates if key in header), None)
        if not x_key or not y_key:
            raise EnginePostprocessError("precomputed curve table has no recognized x/y columns")
        try:
            x_values = [float(row[x_key]) for row in records]
            y_values = [float(row[y_key]) for row in records]
        except (KeyError, TypeError, ValueError) as exc:
            raise EnginePostprocessError("precomputed curve table contains invalid numeric values") from exc
    try:
        x = [float(value) for value in x_values]
        y = [float(value) for value in y_values]
    except (TypeError, ValueError) as exc:
        raise EnginePostprocessError("precomputed curve x/y arrays must be numeric") from exc
    if len(x) < 2 or len(x) != len(y) or not all(math.isfinite(v) for v in x + y):
        raise EnginePostprocessError("precomputed curve requires at least two equal-length finite arrays")
    return x, y, str(x_key), str(y_key)


def _md_operation_curves(
    metadata: Mapping[str, Any],
    project_root: Path | None,
) -> tuple[dict[str, dict[str, Any]], str, list[str]]:
    curves: dict[str, dict[str, Any]] = {}
    warnings: list[str] = []
    trajectory = metadata.get("trajectory")
    if not isinstance(trajectory, Mapping):
        return curves, "trajectory_not_provided", warnings
    if project_root is None:
        return curves, "trajectory_provided_but_project_root_missing", [
            "md.rdf/md.msd require registered Artifact IDs and a project_root."
        ]
    from .md_operations import run_md_operation

    inputs = trajectory.get("input_artifacts")
    if not isinstance(inputs, Sequence) or isinstance(inputs, (str, bytes)) or not inputs:
        return curves, "trajectory_provided_but_artifacts_missing", [
            "trajectory.input_artifacts must contain registered Artifact descriptors."
        ]
    status = "trajectory_provided"
    for key, operation_id in (("rdf_parameters", "md.rdf"), ("msd_parameters", "md.msd")):
        parameters = trajectory.get(key)
        if not isinstance(parameters, Mapping):
            continue
        effective = dict(parameters)
        effective["generate_plot"] = False
        result = run_md_operation(
            operation_id, project_root=project_root, input_artifacts=inputs,
            parameters=effective, metadata=trajectory.get("metadata", {}),
            pipeline_task_id=trajectory.get("pipeline_task_id"),
            idempotency_key=trajectory.get("idempotency_key"),
            upstream_job_reference=trajectory.get("upstream_job_reference"),
        )
        if result.get("status") != "completed":
            warnings.append(
                f"{operation_id} was not run: {result.get('blocker', {}).get('message', result.get('status'))}"
            )
            status = "trajectory_provided_but_md_operation_blocked"
            continue
        data = result.get("result", {})
        if operation_id == "md.rdf":
            curves["rdf"] = {
                "x": list(data.get("distance_angstrom", [])),
                "y": list(data.get("rdf", [])),
                "x_label": "Distance", "x_unit": "angstrom",
                "y_label": "Radial distribution function", "y_unit": "dimensionless",
                "source": "md_operations.md.rdf",
            }
        else:
            curves["msd"] = {
                "x": list(data.get("time_ps", [])),
                "y": list(data.get("msd_angstrom2", [])),
                "x_label": "Time", "x_unit": "ps",
                "y_label": "Mean squared displacement", "y_unit": "angstrom^2",
                "source": "md_operations.md.msd",
            }
    return curves, status, warnings


def plot_engine_results(
    engine_name: str,
    output_path: str | Path,
    output_dir: str | Path,
    *,
    project_root: str | Path,
    source_artifact_ids: Sequence[str],
    summary: str | Path | Mapping[str, Any] | None = None,
    export_mode: str = "publication",
) -> dict[str, Any]:
    """Create engine-specific academic figures with registered Source Data and Manifest."""
    if not isinstance(engine_name, str) or engine_name.strip().lower() not in {"orca", "lammps"}:
        raise EngineResultError(f"unsupported engine_name: {engine_name!r}")
    engine = engine_name.strip().lower()
    metadata = _metadata(summary)
    parsed = analyze_engine_results(engine, output_path, output_dir, metadata)
    result = parsed["summary"]
    source = Path(output_path).expanduser().resolve(strict=True)
    root = Path(project_root).expanduser().resolve(strict=True)
    if not source_artifact_ids:
        raise EnginePostprocessError("plot requires registered source_artifact_ids")
    figures: list[dict[str, Any]] = []
    not_available: list[dict[str, str]] = []
    warnings: list[str] = []

    if engine == "orca":
        if "geometry_optimization" in result["task_types"]:
            trace = result["optimization_trace"]
            cycles = [int(item["cycle"]) for item in trace]
            energies = [item.get("energy_hartree") for item in trace]
            gradients = [item.get("maximum_gradient_hartree_per_bohr") for item in trace]
            if len(cycles) >= 1 and any(value is not None for value in energies + gradients):
                def draw_opt(axes: list[Any]) -> None:
                    if any(value is not None for value in energies):
                        points = [(x, y) for x, y in zip(cycles, energies) if y is not None]
                        axes[0].plot([p[0] for p in points], [p[1] for p in points],
                                     marker="o", label="Total energy")
                    else:
                        axes[0].text(0.5, 0.5, "Energy data not available",
                                     transform=axes[0].transAxes, ha="center")
                    if any(value is not None for value in gradients):
                        points = [(x, y) for x, y in zip(cycles, gradients) if y is not None]
                        axes[1].plot([p[0] for p in points], [p[1] for p in points],
                                     marker="o", label="Maximum gradient")
                    else:
                        axes[1].text(0.5, 0.5, "Maximum-gradient data not available",
                                     transform=axes[1].transAxes, ha="center")
                    axes[0].set_ylabel("Energy (hartree)")
                    axes[1].set_ylabel("Maximum gradient (hartree/bohr)")
                    axes[1].set_xlabel("Optimization cycle")
                    axes[0].set_title("ORCA geometry optimization convergence")
                figures.append(_render_figure(
                    engine_name=engine, operation_id="engine.orca.optimization.plot",
                    source_path=source, project_root=root, source_artifact_ids=source_artifact_ids,
                    source_columns={
                        "optimization_cycle": cycles,
                        "energy_hartree": energies,
                        "maximum_gradient_hartree_per_bohr": gradients,
                    },
                    source_units={"optimization_cycle": "count", "energy_hartree": "hartree",
                                  "maximum_gradient_hartree_per_bohr": "hartree/bohr"},
                    axis_metadata=[
                        _axis("Optimization cycle", "count", "Energy", "hartree"),
                        _axis("Optimization cycle", "count", "Maximum gradient", "hartree/bohr"),
                    ],
                    width_class="half", width_reason=None, height_cm=10.5, panel_count=2,
                    series_count=2, title="ORCA optimization convergence",
                    export_mode=export_mode, draw=draw_opt,
                ))
            else:
                not_available.append({"plot": "optimization_convergence", "status": "not_available",
                                      "reason": "no cycle-resolved energy or maximum-gradient records"})
        if "frequency" in result["task_types"]:
            frequencies = [float(item["frequency_cm-1"]) for item in result["frequencies"]]
            if frequencies:
                def draw_freq(axes: list[Any]) -> None:
                    positions = list(range(1, len(frequencies) + 1))
                    axes[0].axhline(0.0, color="black", linewidth=0.8)
                    axes[0].vlines(positions, [0.0] * len(frequencies), frequencies,
                                   linewidth=1.4, label="Normal-mode frequency")
                    axes[0].scatter(positions, frequencies, s=14)
                    axes[0].set_xlabel("Vibrational mode")
                    axes[0].set_ylabel("Frequency (cm$^{-1}$)")
                    axes[0].set_title(
                        "ORCA vibrational frequencies — imaginary check: "
                        + str(result["imaginary_frequency_check"])
                    )
                    axes[0].text(
                        0.02, 0.96,
                        f"Imaginary frequencies: {result['imaginary_frequency_count']}",
                        transform=axes[0].transAxes, va="top",
                    )
                figures.append(_render_figure(
                    engine_name=engine, operation_id="engine.orca.frequency.plot",
                    source_path=source, project_root=root, source_artifact_ids=source_artifact_ids,
                    source_columns={"mode": list(range(1, len(frequencies) + 1)),
                                    "frequency_cm-1": frequencies},
                    source_units={"mode": "count", "frequency_cm-1": "cm-1"},
                    axis_metadata=[_axis("Vibrational mode", "count", "Frequency", "cm-1")],
                    width_class="half", width_reason=None, height_cm=7.0, panel_count=1,
                    series_count=1, title="ORCA vibrational frequency spectrum",
                    export_mode=export_mode, draw=draw_freq,
                ))
            else:
                not_available.append({"plot": "vibrational_frequency_spectrum",
                                      "status": "not_available",
                                      "reason": "ORCA output contains no parsed vibrational frequency records"})
    else:
        thermo = result["thermo"]
        steps = [int(value) for value in thermo["Step"]]
        mapping = (
            ("Temp", "Temperature", "K"),
            ("PotEng", "Potential energy", "energy"),
            ("TotEng", "Total energy", "energy"),
            ("Press", "Pressure", "pressure"),
        )
        unit_overrides = _unit_labels(metadata)
        available = [(key, label, (
            unit_overrides.get(key) or ("source units" if unit == "energy" or unit == "pressure" else unit)
        )) for key, label, unit in mapping if key in thermo]
        if available:
            source_columns: dict[str, Sequence[Any]] = {"Step": steps}
            source_units: dict[str, str] = {"Step": "step"}
            stats = result["statistics"]
            for key, _, unit in available:
                values = list(thermo[key])
                stat = stats.get(key, {})
                mean = float(sum(values) / len(values))
                second = stat.get("second_half_mean")
                source_columns[key] = values
                source_columns[f"{key}_mean"] = [mean] * len(values)
                source_columns[f"{key}_second_half_mean"] = (
                    [float(second)] * len(values) if second is not None else [None] * len(values)
                )
                source_units[key] = unit
            figure_axis_meta = [
                _axis("Step", "step", label, unit) for _, label, unit in available
            ]
            def draw_thermo(axes: list[Any]) -> None:
                for axis, (key, label, unit) in zip(axes, available):
                    values = list(thermo[key])
                    stat = stats.get(key, {})
                    mean = float(sum(values) / len(values))
                    second_mean = stat.get("second_half_mean")
                    axis.plot(steps, values, marker="o", markersize=2.5, label=label)
                    axis.axhline(mean, linestyle="--", linewidth=0.9,
                                 label=f"Full-run mean = {mean:.5g}")
                    if second_mean is not None:
                        axis.axhline(float(second_mean), linestyle=":", linewidth=1.0,
                                     label=f"Second-half mean = {float(second_mean):.5g}")
                        spread = stat.get("second_half_standard_deviation")
                        if spread is not None:
                            axis.text(
                                0.99, 0.03,
                                f"Second half: mean={float(second_mean):.5g}, SD={float(spread):.3g}",
                                transform=axis.transAxes, ha="right", va="bottom", fontsize=7,
                            )
                    axis.set_ylabel(f"{label} ({unit})")
                    axis.set_title(label)
                axes[-1].set_xlabel("Step")
                axes[0].set_title("LAMMPS thermo convergence")
            figures.append(_render_figure(
                engine_name=engine, operation_id="engine.lammps.thermo.plot",
                source_path=source, project_root=root, source_artifact_ids=source_artifact_ids,
                source_columns=source_columns, source_units=source_units,
                axis_metadata=figure_axis_meta, width_class="full",
                width_reason="four independently scaled thermo quantities with stability statistics",
                height_cm=max(12.0, 3.1 * len(available)), panel_count=len(available),
                series_count=3, title="LAMMPS thermo convergence", export_mode=export_mode,
                draw=draw_thermo,
            ))
        else:
            not_available.append({"plot": "thermo_convergence", "status": "not_available",
                                  "reason": "thermo table has no Temperature, Potential Energy, Total Energy or Pressure columns"})

        md_curves, trajectory_status, md_warnings = _md_operation_curves(metadata, root)
        warnings.extend(md_warnings)
        for label, spec, x_candidates, y_candidates, x_label, x_unit, y_label, y_unit in (
            ("rdf", metadata.get("rdf_path"), ("distance_angstrom", "r", "Distance"),
             ("rdf", "g(r)", "radial_distribution_function"), "Distance", "angstrom",
             "Radial distribution function", "dimensionless"),
            ("msd", metadata.get("msd_path"), ("time_ps", "Time", "time"),
             ("msd_angstrom2", "msd", "MSD"), "Time", "ps",
             "Mean squared displacement", "angstrom^2"),
        ):
            curve = None
            try:
                precomputed = _read_precomputed_curve(
                    spec, x_candidates=x_candidates, y_candidates=y_candidates
                )
                if precomputed:
                    curve = {
                        "x": precomputed[0], "y": precomputed[1],
                        "x_label": x_label, "x_unit": x_unit,
                        "y_label": y_label, "y_unit": y_unit,
                        "source": str(spec.get("path") if isinstance(spec, Mapping) else spec),
                    }
            except EnginePostprocessError as exc:
                warnings.append(str(exc))
            curve = curve or md_curves.get(label)
            if curve:
                def draw_curve(axes: list[Any], current: Mapping[str, Any] = curve) -> None:
                    axes[0].plot(current["x"], current["y"], label=current["y_label"])
                    axes[0].set_xlabel(f'{current["x_label"]} ({current["x_unit"]})')
                    axes[0].set_ylabel(f'{current["y_label"]} ({current["y_unit"]})')
                    axes[0].set_title(f"LAMMPS {label.upper()} curve")
                figures.append(_render_figure(
                    engine_name=engine, operation_id=f"engine.lammps.{label}.plot",
                    source_path=source, project_root=root, source_artifact_ids=source_artifact_ids,
                    source_columns={"x": curve["x"], "y": curve["y"]},
                    source_units={"x": curve["x_unit"], "y": curve["y_unit"]},
                    axis_metadata=[_axis(curve["x_label"], curve["x_unit"],
                                         curve["y_label"], curve["y_unit"])],
                    width_class="half", width_reason=None, height_cm=7.0, panel_count=1,
                    series_count=1, title=f"LAMMPS {label.upper()} curve",
                    export_mode=export_mode, draw=draw_curve,
                ))
            else:
                not_available.append({
                    "plot": label.upper(), "status": "not_available",
                    "reason": "no precomputed curve table or successful md_operations result was supplied",
                })
        if any(item.get("plot") in {"RDF", "MSD"} for item in not_available) and (metadata.get("rdf_path") or metadata.get("msd_path")):
            trajectory_status = "precomputed_data_missing_or_invalid"
        elif metadata.get("rdf_path") or metadata.get("msd_path"):
            trajectory_status = "precomputed_data_provided"
        if trajectory_status == "trajectory_not_provided" and not md_curves:
            not_available.append({"plot": "trajectory_analysis", "status": "trajectory_not_provided",
                                  "reason": "no trajectory or precomputed RDF/MSD data was supplied"})
    return {
        "status": "completed" if figures else "not_available",
        "engine_name": engine,
        "analysis_json": parsed["analysis_json"],
        "analysis_csv": parsed["analysis_csv"],
        "figures": figures,
        "not_available": not_available,
        "trajectory_status": (
            trajectory_status if engine == "lammps" else "not_applicable"
        ),
        "warnings": warnings,
    }
