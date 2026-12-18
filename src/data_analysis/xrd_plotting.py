"""Publication-grade XRD and Rietveld profile visualisations.

The plotting layer consumes explicit profile arrays and candidate references. It never
refines a pattern, confirms a phase, or invents refinement statistics.
"""
from __future__ import annotations

import csv
import copy
import hashlib
import importlib
import json
import math
import platform
from pathlib import Path
from typing import Any, Mapping, Sequence

OPERATION_VERSION = "1.0.0"
DPI = 600
FONT_SIZE_PT = 8.0
PALETTE = (
    "#0072B2",  # blue
    "#E69F00",  # orange
    "#009E73",  # bluish green
    "#D55E00",  # vermilion
    "#56B4E9",  # sky blue
    "#CC79A7",  # reddish purple
    "#F0E442",  # yellow
    "#000000",
)
_RIETVELD_OUTPUTS = (
    "xrd_rietveld_fit.png",
    "xrd_rietveld_fit.svg",
    "source_data.csv",
    "figure_manifest.json",
)
_PHASE_OUTPUTS = (
    "xrd_phase_comparison.png",
    "xrd_phase_comparison.svg",
    "source_data.csv",
    "figure_manifest.json",
)
_PHASE_MATCH_TOLERANCE_DEG = 0.15


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _canonical_sha256(payload: Any) -> str:
    encoded = json.dumps(
        payload, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _finite(value: Any, name: str) -> float:
    if isinstance(value, bool):
        raise ValueError(f"{name} must be a finite number")
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError(f"{name} must be a finite number") from exc
    if not math.isfinite(number):
        raise ValueError(f"{name} must be finite; NaN and infinity are not accepted")
    return number


def _positive(value: Any, name: str) -> float:
    number = _finite(value, name)
    if number <= 0:
        raise ValueError(f"{name} must be greater than zero")
    return number


def _angle_range(value: Sequence[float] | None) -> tuple[float, float] | None:
    if value is None:
        return None
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)) or len(value) != 2:
        raise ValueError("two_theta_range must contain exactly two numeric bounds")
    low, high = (_finite(item, "two_theta_range bound") for item in value)
    if low < 0 or high > 180 or low >= high:
        raise ValueError("two_theta_range must satisfy 0 <= lower < upper <= 180 degrees")
    return low, high


def _load_matplotlib():
    """Load the optional plotting dependency without creating any output paths."""
    try:
        matplotlib = importlib.import_module("matplotlib")
        matplotlib.use("Agg", force=True)
        pyplot = importlib.import_module("matplotlib.pyplot")
    except (ImportError, ModuleNotFoundError):
        from .xrd_backends.protocols import build_blocked_result

        return None, build_blocked_result(
            "matplotlib",
            "matplotlib",
            "plotting",
            "XRD publication plotting requires matplotlib; install the plotting extra.",
        )
    return (matplotlib, pyplot), None


def _load_style():
    from .figure_style import load_style_profile, publication_style

    profile = copy.deepcopy(load_style_profile())
    profile["typography"]["body_pt"] = FONT_SIZE_PT
    profile["typography"]["tick_pt"] = FONT_SIZE_PT
    profile["typography"]["legend_pt"] = FONT_SIZE_PT
    # The task explicitly authorises DejaVu Sans in addition to the project profile's
    # Arial/Liberation Sans choices. The figure_style resolver still performs the
    # installed-font verification and applies settings inside a restoring rc_context.
    equivalents = list(profile["typography"].get("authorized_equivalents", []))
    if "DejaVu Sans" not in equivalents:
        equivalents.append("DejaVu Sans")
    profile["typography"]["authorized_equivalents"] = equivalents
    return profile, publication_style


def _output_preflight(output_dir: str | Path, names: Sequence[str]) -> Path:
    target = Path(output_dir).expanduser()
    if target.exists() and not target.is_dir():
        raise NotADirectoryError(f"output_dir is not a directory: {target}")
    collisions = [
        name for name in names if (target / name).exists() or (target / name).is_symlink()
    ]
    if collisions:
        raise FileExistsError(
            "refusing to overwrite existing XRD plot output(s): " + ", ".join(collisions)
        )
    return target.resolve()


def _range_mask(x_values: Sequence[float], bounds: tuple[float, float] | None) -> list[bool]:
    if bounds is None:
        return [True] * len(x_values)
    return [bounds[0] <= value <= bounds[1] for value in x_values]


def _read_rietveld_profile(path: Path) -> dict[str, list[float]]:
    required = ("two_theta_deg", "y_obs", "y_calc", "y_bkg", "y_diff")
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        if not reader.fieldnames or any(name not in reader.fieldnames for name in required):
            raise ValueError(
                "calculated_profile.csv must contain columns: " + ", ".join(required)
            )
        rows = list(reader)
    if len(rows) < 2:
        raise ValueError("calculated_profile.csv must contain at least two profile rows")
    profile = {
        name: [_finite(row[name], f"{name}[{index}]") for index, row in enumerate(rows)]
        for name in required
    }
    x_values = profile["two_theta_deg"]
    if any(right <= left for left, right in zip(x_values, x_values[1:])):
        raise ValueError("two_theta_deg must be strictly increasing")
    if any(value < 0 or value > 180 for value in x_values):
        raise ValueError("two_theta_deg values must lie between 0 and 180 degrees")
    return profile


def _read_report(path: str | Path | None) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    if path is None:
        return None, None
    source = Path(path).expanduser().resolve(strict=True)
    if not source.is_file():
        raise ValueError(f"refinement_report_json is not a regular file: {source}")
    try:
        payload = json.loads(source.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"cannot read refinement report JSON from {source}: {exc}") from exc
    if not isinstance(payload, dict):
        raise ValueError("refinement_report_json must contain a JSON object")
    return payload, {"path": str(source), "sha256": _sha256(source)}


def _metric_values(report: Mapping[str, Any] | None) -> list[tuple[str, str]]:
    if report is None:
        return []
    containers = [report]
    for key in ("fit_statistics", "refinement_metrics", "statistics", "metrics"):
        item = report.get(key)
        if isinstance(item, Mapping):
            containers.append(item)
    aliases = (
        ("Rwp", ("rwp", "Rwp", "R_wp", "rwp_pct", "Rwp_percent")),
        ("Rexp", ("rexp", "Rexp", "R_exp", "rexp_pct", "Rexp_percent")),
        ("GoF", ("gof", "GoF", "goodness_of_fit", "goodness_of_fit_index")),
    )
    found: list[tuple[str, str]] = []
    for label, keys in aliases:
        value = None
        selected_key = None
        for container in containers:
            for key in keys:
                if key in container and container[key] is not None:
                    value, selected_key = container[key], key
                    break
            if selected_key is not None:
                break
        if value is None:
            continue
        number = _finite(value, label)
        suffix = "%" if selected_key and ("pct" in selected_key.lower() or "percent" in selected_key.lower()) else ""
        found.append((label, f"{number:.4g}{suffix}"))
    return found


def _bragg_rows(value: Any, bounds: tuple[float, float] | None) -> list[dict[str, Any]]:
    if value is None:
        return []
    entries: list[tuple[str, Any]] = []
    if isinstance(value, Mapping):
        if any(key in value for key in ("phase_name", "phase", "positions", "peaks", "two_theta_deg")):
            entries.append((str(value.get("phase_name") or value.get("phase") or "Phase 1"), value))
        else:
            entries.extend((str(name), positions) for name, positions in value.items())
    elif isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
        entries.extend((f"Phase {index + 1}", item) for index, item in enumerate(value))
    else:
        raise ValueError("bragg_positions must be a phase mapping or a sequence")

    rows: list[dict[str, Any]] = []
    for phase_name, raw in entries:
        if isinstance(raw, Mapping):
            phase_name = str(raw.get("phase_name") or raw.get("phase") or phase_name).strip()
            positions = raw.get(
                "positions",
                raw.get("two_theta_deg", raw.get("positions_2theta_deg", raw.get("peaks"))),
            )
        else:
            positions = raw
        if not phase_name:
            raise ValueError("Bragg phase names must be non-empty")
        if positions is None:
            raise ValueError(f"Bragg positions are missing for phase {phase_name!r}")
        if isinstance(positions, (int, float)) and not isinstance(positions, bool):
            positions = [positions]
        if isinstance(positions, (str, bytes)) or not isinstance(positions, Sequence):
            raise ValueError(f"Bragg positions for {phase_name!r} must be a sequence")
        for index, item in enumerate(positions):
            if isinstance(item, Mapping):
                angle = item.get("two_theta_deg", item.get("x_position", item.get("two_theta")))
            else:
                angle = item
            number = _finite(angle, f"{phase_name} Bragg position {index}")
            if number < 0 or number > 180:
                raise ValueError("Bragg positions must lie between 0 and 180 degrees")
            if bounds is None or bounds[0] <= number <= bounds[1]:
                rows.append({"phase_name": phase_name, "two_theta_deg": number})
    return rows


def _csv_value(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("source_data.csv cannot contain NaN or infinity")
        return format(value, ".17g")
    return str(value)


def _write_source_csv(
    path: Path,
    headers: Sequence[str],
    rows: Sequence[Mapping[str, Any]],
    created: list[Path],
) -> None:
    with path.open("x", encoding="utf-8", newline="") as stream:
        created.append(path)
        writer = csv.DictWriter(stream, fieldnames=list(headers), lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow({key: _csv_value(row.get(key)) for key in headers})


def _save_figure(
    fig: Any, output_dir: Path, stem: str, pyplot: Any, created: list[Path]
) -> dict[str, dict[str, Any]]:
    records: dict[str, dict[str, Any]] = {}
    for extension in ("png", "svg"):
        path = output_dir / f"{stem}.{extension}"
        with path.open("xb") as stream:
            created.append(path)
            fig.savefig(
                stream,
                format=extension,
                dpi=DPI,
                facecolor="white",
                edgecolor="white",
                transparent=False,
            )
        records[extension] = {
            "path": str(path),
            "sha256": _sha256(path),
            "bytes": path.stat().st_size,
            "dpi": DPI if extension == "png" else None,
        }
    return records


def _manifest(
    *,
    figure_id: str,
    input_records: Sequence[Mapping[str, Any]],
    output_records: Mapping[str, Mapping[str, Any]],
    preset_name: str,
    x_range: tuple[float, float] | None,
    font_info: Mapping[str, Any],
    profile: Mapping[str, Any],
    figure_size_cm: tuple[float, float],
    wavelength_angstrom: float | None,
    warnings: Sequence[str] = (),
    assumptions: Sequence[str] = (),
    extra: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    from .figure_style import default_style_path

    style_path = default_style_path()
    manifest = {
        "schema_version": "1.0.0",
        "figure_id": figure_id,
        "operation_id": figure_id,
        "operation_version": OPERATION_VERSION,
        "preset_name": preset_name,
        "inputs": [dict(item) for item in input_records],
        "outputs": {key: dict(value) for key, value in output_records.items()},
        "axis_metadata": {
            "x": {"quantity": "Scattering angle 2theta", "unit": "degree", "label": "2θ (°)"},
            "y": {"quantity": "Diffraction intensity", "unit": "counts", "label": "Intensity (counts)"},
        },
        "display": {
            "two_theta_range_deg": list(x_range) if x_range is not None else None,
            "wavelength_angstrom": wavelength_angstrom,
            "transformations": [],
        },
        "style_profile": {
            "profile_id": profile["profile_id"],
            "profile_version": profile["profile_version"],
            "path": str(style_path),
            "sha256": _sha256(style_path),
        },
        "physical_canvas": {
            "width_cm": figure_size_cm[0],
            "height_cm": figure_size_cm[1],
            "background": "#FFFFFF",
            "layout_engine": profile["rendering"]["layout_engine"],
            "bbox_inches": None,
        },
        "typography": {
            "requested_font": font_info.get("requested_font"),
            "resolved_font": font_info.get("resolved_font"),
            "font_path": font_info.get("font_path"),
            "body_pt": FONT_SIZE_PT,
            "tick_pt": FONT_SIZE_PT,
            "legend_pt": FONT_SIZE_PT,
            "svg_fonttype": profile["rendering"]["svg_fonttype"],
        },
        "export": {
            "formats": ["png", "svg"],
            "png_dpi": DPI,
            "svg_is_vector": True,
            "white_background": True,
        },
        "software": {
            "python": platform.python_version(),
            "matplotlib": importlib.import_module("matplotlib").__version__,
        },
        "warnings": list(warnings),
        "assumptions": list(assumptions),
        "manifest_self_hash": {
            "recorded": False,
            "reason": "A manifest cannot contain its own SHA-256 without a recursive hash.",
        },
    }
    if extra:
        manifest.update(dict(extra))
    return manifest


def _write_manifest(path: Path, payload: Mapping[str, Any], created: list[Path]) -> None:
    with path.open("x", encoding="utf-8", newline="\n") as stream:
        created.append(path)
        json.dump(payload, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write("\n")


def _style_axes(axes: Sequence[Any], profile: Mapping[str, Any]) -> None:
    rendering = profile["rendering"]
    for axis in axes:
        axis.set_facecolor("#FFFFFF")
        axis.tick_params(
            axis="both",
            which="both",
            direction="out",
            width=float(rendering["tick_width_pt"]),
            labelsize=FONT_SIZE_PT,
        )
        for spine in axis.spines.values():
            spine.set_linewidth(float(rendering["axes_linewidth_pt"]))
        axis.grid(False)


def _load_bragg_positions(
    profile_path: Path,
    report_path: str | Path | None,
    *,
    explicit_path: str | Path | None = None,
) -> tuple[Any, Path | None]:
    """Load the explicit or conventional GSAS-II Bragg-position artifact."""
    candidates: list[Path] = []
    if explicit_path is not None:
        candidates.append(Path(explicit_path).expanduser().resolve(strict=True))
    else:
        candidates.append(profile_path.parent / "bragg_positions.json")
        if report_path is not None:
            candidates.append(
                Path(report_path).expanduser().resolve(strict=True).parent
                / "refinement" / "bragg_positions.json"
            )
    for candidate in dict.fromkeys(candidates):
        if candidate.is_file():
            with candidate.open(encoding="utf-8") as stream:
                return json.load(stream), candidate.resolve()
    return None, None


def plot_rietveld_fit(
    profile_csv: str | Path,
    output_dir: str | Path,
    *,
    refinement_report_json: str | Path | None = None,
    bragg_positions: Any = None,
    bragg_positions_json: str | Path | None = None,
    title: str | None = None,
    wavelength_angstrom: float | None = None,
    two_theta_range: tuple[float, float] | None = None,
) -> dict[str, Any]:
    """Render observed/calculated/background profiles, residuals and phase Bragg ticks."""
    mpl_result, blocked = _load_matplotlib()
    if blocked is not None:
        return blocked
    _, pyplot = mpl_result

    profile_path = Path(profile_csv).expanduser().resolve(strict=True)
    if not profile_path.is_file():
        raise ValueError(f"profile_csv is not a regular file: {profile_path}")
    source_hash = _sha256(profile_path)
    profile_data = _read_rietveld_profile(profile_path)
    report, report_record = _read_report(refinement_report_json)
    bounds = _angle_range(two_theta_range)
    if wavelength_angstrom is None and report is not None:
        wavelength_value = report.get("wavelength_angstrom")
        wavelength = _positive(wavelength_value, "report wavelength_angstrom") if wavelength_value is not None else None
    else:
        wavelength = _positive(wavelength_angstrom, "wavelength_angstrom") if wavelength_angstrom is not None else None
    if bragg_positions is not None and bragg_positions_json is not None:
        raise ValueError("provide bragg_positions or bragg_positions_json, not both")
    bragg_source_path: Path | None = None
    if bragg_positions_json is not None:
        bragg_positions, bragg_source_path = _load_bragg_positions(
            profile_path, refinement_report_json, explicit_path=bragg_positions_json
        )
    elif bragg_positions is None:
        bragg_positions, bragg_source_path = _load_bragg_positions(
            profile_path, refinement_report_json
        )
    bragg = _bragg_rows(bragg_positions, bounds)
    bragg_sha256 = (
        _sha256(bragg_source_path)
        if bragg_source_path is not None
        else _canonical_sha256(bragg_positions) if bragg_positions is not None else None
    )
    bragg_warnings = (
        [] if bragg else [
            "No Bragg positions were supplied or found beside the calculated profile/"
            "refinement report; the Bragg panel contains no phase ticks."
        ]
    )

    x_all = profile_data["two_theta_deg"]
    mask = _range_mask(x_all, bounds)
    if sum(mask) < 2:
        raise ValueError("two_theta_range leaves fewer than two profile observations")
    columns = {
        name: [value for value, keep in zip(values, mask) if keep]
        for name, values in profile_data.items()
    }
    x = columns["two_theta_deg"]
    residual = [obs - calc for obs, calc in zip(columns["y_obs"], columns["y_calc"])]
    output_dir_path = _output_preflight(output_dir, _RIETVELD_OUTPUTS)
    profile_style, publication_style = _load_style()
    width_cm = float(profile_style["canvas"]["width_cm"]["full"])
    height_cm = 11.0
    figure_size = (width_cm / 2.54, height_cm / 2.54)
    created: list[Path] = []
    fig = None
    try:
        with publication_style(profile_style) as font_info:
            fig = pyplot.figure(figsize=figure_size, layout="constrained", facecolor="white")
            grid = fig.add_gridspec(3, 1, height_ratios=(4.0, 0.55, 1.35), hspace=0.02)
            profile_ax = fig.add_subplot(grid[0])
            bragg_ax = fig.add_subplot(grid[1], sharex=profile_ax)
            residual_ax = fig.add_subplot(grid[2], sharex=profile_ax)
            profile_ax.scatter(
                x,
                columns["y_obs"],
                s=10,
                facecolors="none",
                edgecolors="#000000",
                linewidths=0.55,
                label="Observed",
                zorder=3,
            )
            profile_ax.plot(
                x, columns["y_calc"], color=PALETTE[0], linewidth=1.0, label="Calculated", zorder=2
            )
            profile_ax.plot(
                x, columns["y_bkg"], color="#666666", linewidth=0.8,
                linestyle="--", label="Background", zorder=1,
            )
            profile_ax.set_ylabel("Intensity (counts)")
            profile_ax.tick_params(labelbottom=False)
            profile_ax.legend(frameon=False, loc="upper left", ncol=3)
            metric_items = _metric_values(report)
            annotation_lines = [f"{label} = {value}" for label, value in metric_items]
            if wavelength is not None:
                annotation_lines.append(f"λ = {wavelength:.6g} Å")
            if annotation_lines:
                profile_ax.text(
                    0.99,
                    0.98,
                    "\n".join(annotation_lines),
                    transform=profile_ax.transAxes,
                    ha="right",
                    va="top",
                    fontsize=FONT_SIZE_PT,
                    bbox={"facecolor": "white", "edgecolor": "none", "alpha": 0.88, "pad": 2.0},
                )
            if title:
                profile_ax.set_title(str(title), loc="left", fontsize=FONT_SIZE_PT)
            bragg_ax.set_ylim(0.0, 1.0)
            bragg_ax.set_yticks([])
            bragg_ax.set_ylabel("Bragg", rotation=0, ha="right", va="center", labelpad=24)
            bragg_ax.spines["left"].set_visible(False)
            bragg_ax.spines["right"].set_visible(False)
            bragg_ax.spines["top"].set_visible(False)
            for phase_index, phase_name in enumerate(dict.fromkeys(row["phase_name"] for row in bragg)):
                positions = [
                    row["two_theta_deg"] for row in bragg if row["phase_name"] == phase_name
                ]
                bragg_ax.vlines(
                    positions,
                    0.05,
                    0.95,
                    color=PALETTE[phase_index % len(PALETTE)],
                    linewidth=0.8,
                    label=phase_name,
                )
            if bragg:
                bragg_ax.legend(
                    frameon=False,
                    loc="upper left",
                    ncol=min(4, len(set(r["phase_name"] for r in bragg))),
                    fontsize=FONT_SIZE_PT,
                )
            residual_ax.axhline(0.0, color="#555555", linewidth=0.6, linestyle=":")
            residual_ax.plot(x, residual, color=PALETTE[3], linewidth=0.75)
            residual_ax.set_ylabel("Obs. − calc.")
            residual_ax.set_xlabel("2θ (°)")
            if bounds is not None:
                residual_ax.set_xlim(*bounds)
            _style_axes((profile_ax, bragg_ax, residual_ax), profile_style)
            output_dir_path.mkdir(parents=True, exist_ok=True)
            figure_outputs = _save_figure(
                fig, output_dir_path, "xrd_rietveld_fit", pyplot, created
            )

            headers = (
                "record_type",
                "phase_name",
                "two_theta_deg [degree]",
                "y_obs [counts]",
                "y_calc [counts]",
                "y_bkg [counts]",
                "y_diff [counts]",
                "residual_obs_minus_calc [counts]",
                "bragg_tick_ymin [relative]",
                "bragg_tick_ymax [relative]",
            )
            source_rows: list[dict[str, Any]] = []
            for index, angle in enumerate(x):
                source_rows.append({
                    "record_type": "profile",
                    "phase_name": None,
                    "two_theta_deg [degree]": angle,
                    "y_obs [counts]": columns["y_obs"][index],
                    "y_calc [counts]": columns["y_calc"][index],
                    "y_bkg [counts]": columns["y_bkg"][index],
                    "y_diff [counts]": columns["y_diff"][index],
                    "residual_obs_minus_calc [counts]": residual[index],
                })
            for row in bragg:
                source_rows.append({
                    "record_type": "bragg_tick",
                    "phase_name": row["phase_name"],
                    "two_theta_deg [degree]": row["two_theta_deg"],
                    "bragg_tick_ymin [relative]": 0.05,
                    "bragg_tick_ymax [relative]": 0.95,
                })
            source_path = output_dir_path / "source_data.csv"
            _write_source_csv(source_path, headers, source_rows, created)
            input_records = [{"role": "profile_csv", "path": str(profile_path), "sha256": source_hash}]
            if report_record:
                input_records.append({"role": "refinement_report_json", **report_record})
            output_records = {
                **figure_outputs,
                "source_data_csv": {
                    "path": str(source_path),
                    "sha256": _sha256(source_path),
                    "bytes": source_path.stat().st_size,
                    "dpi": None,
                },
            }
            if bragg_positions is not None:
                input_records.append({
                    "role": "bragg_positions",
                    "path": str(bragg_source_path) if bragg_source_path else None,
                    "sha256": bragg_sha256,
                })
            output_manifest = _manifest(
                figure_id="xrd.rietveld.fit",
                input_records=input_records,
                output_records=output_records,
                preset_name="xrd_rietveld_fit",
                x_range=bounds,
                font_info=font_info,
                profile=profile_style,
                figure_size_cm=(width_cm, height_cm),
                wavelength_angstrom=wavelength,
                warnings=bragg_warnings,
                assumptions=[
                    "Residual is calculated exactly as Y_obs - Y_calc from the displayed profile arrays.",
                    "Bragg tick positions are read from the GSAS-II export when available and include refined position offsets.",
                ],
                extra={
                    "profile_columns": list(profile_data),
                    "bragg_tick_count": len(bragg),
                    "bragg_phases": list(dict.fromkeys(row["phase_name"] for row in bragg)),
                    "refinement_metrics": dict(metric_items),
                },
            )
            output_manifest["display"]["transformations"] = (
                [f"Crop profile to inclusive 2theta range {bounds[0]}..{bounds[1]} degree"]
                if bounds is not None else []
            ) + ["Calculate displayed residual as Y_obs - Y_calc"]
            manifest_path = output_dir_path / "figure_manifest.json"
            _write_manifest(manifest_path, output_manifest, created)
            if _sha256(profile_path) != source_hash:
                raise RuntimeError("profile_csv changed while the XRD figure was being rendered")
            if report_record and _sha256(Path(report_record["path"])) != report_record["sha256"]:
                raise RuntimeError("refinement_report_json changed while the XRD figure was being rendered")
    except Exception:
        for path in created:
            path.unlink(missing_ok=True)
        raise
    finally:
        if fig is not None:
            pyplot.close(fig)

    return {
        "status": "completed",
        "figure_id": "xrd.rietveld.fit",
        "figure_path": str(output_dir_path / "xrd_rietveld_fit.png"),
        "svg_path": str(output_dir_path / "xrd_rietveld_fit.svg"),
        "source_data_path": str(output_dir_path / "source_data.csv"),
        "manifest_path": str(output_dir_path / "figure_manifest.json"),
        "input_sha256": {
            "profile_csv": source_hash,
            **({"refinement_report_json": report_record["sha256"]} if report_record else {}),
            **({"bragg_positions": bragg_sha256} if bragg_sha256 else {}),
        },
        "output_sha256": {
            **{key: value["sha256"] for key, value in output_records.items()},
            "figure_manifest_json": _sha256(output_dir_path / "figure_manifest.json"),
        },
        "dpi": DPI,
        "bragg_tick_count": len(bragg),
        "warnings": bragg_warnings,
        "refinement_metrics": dict(metric_items),
    }


def _pattern_arrays(value: Any) -> tuple[list[float], list[float], list[dict[str, Any]]]:
    metadata: dict[str, Any] = {}
    if isinstance(value, Mapping):
        metadata = dict(value)
        if "x_values" in value and "y_values" in value:
            x_raw, y_raw = value["x_values"], value["y_values"]
        elif isinstance(value.get("scans"), list) and value["scans"]:
            if len(value["scans"]) != 1:
                raise ValueError("plot_phase_comparison accepts exactly one experimental scan")
            scan = value["scans"][0]
            if not isinstance(scan, Mapping):
                raise ValueError("pattern scans entries must be mappings")
            x_raw = scan.get("axis_values")
            y_raw = scan.get("signal_values")
        else:
            raise ValueError("pattern dictionary must contain x_values/y_values or one scans[] entry")
    else:
        path = Path(value).expanduser().resolve(strict=True)
        if not path.is_file():
            raise ValueError(f"pattern_path_or_dict is not a regular file: {path}")
        with path.open(encoding="utf-8-sig", newline="") as stream:
            text = stream.read()
        lines = [line.strip() for line in text.splitlines() if line.strip() and not line.lstrip().startswith("#")]
        if not lines:
            raise ValueError("experimental pattern file is empty")
        x_raw = []
        y_raw = []
        header = None
        first_tokens = [item.strip() for item in lines[0].replace(";", ",").split(",")]
        if len(first_tokens) < 2:
            first_tokens = lines[0].split()
        try:
            float(first_tokens[0])
            first_is_data = True
        except (ValueError, IndexError):
            first_is_data = False
            header = [item.split("[", 1)[0].strip().lower() for item in first_tokens]
        if first_is_data:
            row_lines = lines
            x_index, y_index = 0, 1
        else:
            aliases_x = ("two_theta_deg", "two_theta", "2theta", "x_values", "x_position", "angle_deg")
            aliases_y = ("y_obs", "signal_values", "intensity", "counts", "y_values", "intensity_counts")
            x_index = next((header.index(key) for key in aliases_x if key in header), None)
            y_index = next((header.index(key) for key in aliases_y if key in header), None)
            if x_index is None or y_index is None:
                raise ValueError("pattern CSV header must identify a two-theta and intensity column")
            row_lines = lines[1:]
        for line in row_lines:
            tokens = [item.strip() for item in line.replace(";", ",").split(",")]
            if len(tokens) < 2:
                tokens = line.split()
            if len(tokens) <= max(x_index, y_index):
                continue
            try:
                x_raw.append(float(tokens[x_index]))
                y_raw.append(float(tokens[y_index]))
            except ValueError:
                continue

    if not isinstance(x_raw, Sequence) or isinstance(x_raw, (str, bytes)):
        raise ValueError("experimental x positions must be a numeric sequence")
    if not isinstance(y_raw, Sequence) or isinstance(y_raw, (str, bytes)):
        raise ValueError("experimental intensities must be a numeric sequence")
    x = [_finite(item, f"experimental x[{index}]") for index, item in enumerate(x_raw)]
    y = [_finite(item, f"experimental y[{index}]") for index, item in enumerate(y_raw)]
    if len(x) < 3 or len(x) != len(y):
        raise ValueError("experimental pattern x/y arrays must have equal lengths of at least three")
    if any(right <= left for left, right in zip(x, x[1:])):
        raise ValueError("experimental two-theta positions must be strictly increasing")
    if any(value < 0 or value > 180 for value in x):
        raise ValueError("experimental two-theta positions must lie between 0 and 180 degrees")
    raw_unmatched = metadata.get("unmatched_peaks", [])
    unmatched: list[dict[str, Any]] = []
    if raw_unmatched is not None:
        if not isinstance(raw_unmatched, Sequence) or isinstance(raw_unmatched, (str, bytes)):
            raise ValueError("unmatched_peaks must be a sequence")
        for index, peak in enumerate(raw_unmatched):
            if isinstance(peak, Mapping):
                angle = peak.get("two_theta_deg", peak.get("x_position", peak.get("two_theta")))
                intensity = peak.get("intensity")
            else:
                angle, intensity = peak, None
            row = {"two_theta_deg": _finite(angle, f"unmatched_peaks[{index}]")}
            if intensity is not None:
                row["intensity"] = _finite(intensity, f"unmatched_peaks[{index}].intensity")
            unmatched.append(row)
    return x, y, unmatched


def _normalise_simulations(simulated_patterns: Any) -> list[dict[str, Any]]:
    if isinstance(simulated_patterns, Mapping):
        if "peaks" in simulated_patterns or "two_theta_deg" in simulated_patterns:
            items = [simulated_patterns]
        else:
            items = [
                ({"phase_name": name, **(dict(value) if isinstance(value, Mapping) else {"peaks": value})})
                for name, value in simulated_patterns.items()
            ]
    elif isinstance(simulated_patterns, Sequence) and not isinstance(simulated_patterns, (str, bytes)):
        items = list(simulated_patterns)
    else:
        raise ValueError("simulated_patterns must be a non-empty sequence or mapping")
    if not items:
        raise ValueError("at least one simulated candidate pattern is required")

    candidates: list[dict[str, Any]] = []
    for index, item in enumerate(items):
        if not isinstance(item, Mapping):
            raise ValueError(f"simulated_patterns[{index}] must be a mapping")
        name = str(
            item.get("phase_name")
            or item.get("name")
            or (item.get("structure").get("formula") if isinstance(item.get("structure"), Mapping) else None)
            or f"Candidate {index + 1}"
        ).strip()
        raw_peaks = item.get("peaks")
        if raw_peaks is None:
            positions = item.get("two_theta_deg", item.get("positions", item.get("x_values")))
            intensities = item.get("relative_intensity", item.get("intensities", item.get("y_values")))
            if positions is None:
                raise ValueError(f"simulated pattern {name!r} has no peak positions")
            if isinstance(positions, (str, bytes)) or not isinstance(positions, Sequence):
                raise ValueError(f"simulated peak positions for {name!r} must be a sequence")
            if intensities is None:
                raw_peaks = [{"two_theta_deg": angle, "relative_intensity": 1.0} for angle in positions]
            else:
                if len(positions) != len(intensities):
                    raise ValueError(f"simulated positions/intensities differ in length for {name!r}")
                raw_peaks = [
                    {"two_theta_deg": angle, "relative_intensity": intensity}
                    for angle, intensity in zip(positions, intensities)
                ]
        if not isinstance(raw_peaks, Sequence) or isinstance(raw_peaks, (str, bytes)):
            raise ValueError(f"simulated peaks for {name!r} must be a sequence")
        peaks = []
        for peak_index, peak in enumerate(raw_peaks):
            if not isinstance(peak, Mapping):
                raise ValueError(f"simulated peak {peak_index} for {name!r} must be a mapping")
            angle = peak.get("two_theta_deg", peak.get("x_position", peak.get("two_theta")))
            intensity = peak.get(
                "relative_intensity",
                peak.get("intensity", peak.get("relative_intensity_pct", 1.0)),
            )
            position = _finite(angle, f"{name} peak {peak_index} two_theta_deg")
            strength = _finite(intensity, f"{name} peak {peak_index} intensity")
            if not 0 <= position <= 180 or strength < 0:
                raise ValueError(f"simulated peak {peak_index} for {name!r} is outside valid bounds")
            peaks.append({"two_theta_deg": position, "relative_intensity": strength})
        if not peaks:
            raise ValueError(f"simulated candidate {name!r} contains no peaks")
        maximum = max(peak["relative_intensity"] for peak in peaks)
        if maximum <= 0:
            raise ValueError(f"simulated candidate {name!r} must contain a positive peak intensity")
        for peak in peaks:
            peak["normalised_height"] = peak["relative_intensity"] / maximum
        candidates.append({"phase_name": name, "peaks": peaks})
    if len({item["phase_name"] for item in candidates}) != len(candidates):
        raise ValueError("simulated candidate phase names must be unique")
    return candidates


def _interpolate(x: Sequence[float], y: Sequence[float], position: float) -> float:
    if position <= x[0]:
        return y[0]
    if position >= x[-1]:
        return y[-1]
    for index in range(1, len(x)):
        if x[index] >= position:
            fraction = (position - x[index - 1]) / (x[index] - x[index - 1])
            return y[index - 1] + fraction * (y[index] - y[index - 1])
    return y[-1]


def _find_unmatched_peaks(
    x: Sequence[float],
    y: Sequence[float],
    candidates: Sequence[Mapping[str, Any]],
    bounds: tuple[float, float] | None,
    explicit: Sequence[Mapping[str, Any]],
    min_prominence: float | None = None,
) -> list[dict[str, float]]:
    if explicit:
        output = []
        for peak in explicit:
            angle = peak["two_theta_deg"]
            if bounds is None or bounds[0] <= angle <= bounds[1]:
                output.append({
                    "two_theta_deg": angle,
                    "intensity": peak.get("intensity", _interpolate(x, y, angle)),
                })
        return output
    simulated = [
        peak["two_theta_deg"]
        for candidate in candidates
        for peak in candidate["peaks"]
    ]
    found = []
    for index in range(1, len(x) - 1):
        if y[index] > y[index - 1] and y[index] >= y[index + 1]:
            angle = x[index]
            if bounds is not None and not bounds[0] <= angle <= bounds[1]:
                continue
            if all(abs(angle - position) > _PHASE_MATCH_TOLERANCE_DEG for position in simulated):
                if min_prominence is not None:
                    peak_height = y[index]
                    left_minimum = peak_height
                    cursor = index - 1
                    while cursor >= 0:
                        left_minimum = min(left_minimum, y[cursor])
                        if y[cursor] > peak_height:
                            break
                        cursor -= 1
                    right_minimum = peak_height
                    cursor = index + 1
                    while cursor < len(y):
                        right_minimum = min(right_minimum, y[cursor])
                        if y[cursor] > peak_height:
                            break
                        cursor += 1
                    prominence = peak_height - max(left_minimum, right_minimum)
                    if prominence < min_prominence:
                        continue
                found.append({"two_theta_deg": angle, "intensity": y[index]})
    return found


def plot_phase_comparison(
    pattern_path_or_dict: str | Path | Mapping[str, Any],
    simulated_patterns: Any,
    output_dir: str | Path,
    *,
    wavelength_angstrom: float,
    title: str | None = None,
    two_theta_range: tuple[float, float] | None = None,
    min_prominence: float | None = None,
) -> dict[str, Any]:
    """Compare an observed pattern with candidate stick references without phase confirmation."""
    mpl_result, blocked = _load_matplotlib()
    if blocked is not None:
        return blocked
    _, pyplot = mpl_result

    wavelength = _positive(wavelength_angstrom, "wavelength_angstrom")
    if min_prominence is not None:
        min_prominence = _finite(min_prominence, "min_prominence")
        if min_prominence < 0:
            raise ValueError("min_prominence must be non-negative")
    bounds = _angle_range(two_theta_range)
    pattern_hash = (
        _sha256(Path(pattern_path_or_dict).expanduser().resolve(strict=True))
        if isinstance(pattern_path_or_dict, (str, Path))
        else _canonical_sha256(pattern_path_or_dict)
    )
    simulated_hash = _canonical_sha256(simulated_patterns)
    x_all, y_all, explicit_unmatched = _pattern_arrays(pattern_path_or_dict)
    candidates = _normalise_simulations(simulated_patterns)
    if isinstance(simulated_patterns, Mapping):
        raw_candidates = (
            [simulated_patterns]
            if "peaks" in simulated_patterns or "two_theta_deg" in simulated_patterns
            else list(simulated_patterns.values())
        )
    else:
        raw_candidates = list(simulated_patterns)
    for index, raw_candidate in enumerate(raw_candidates):
        if isinstance(raw_candidate, Mapping) and raw_candidate.get("wavelength_angstrom") is not None:
            candidate_wavelength = _positive(
                raw_candidate["wavelength_angstrom"], f"candidate[{index}] wavelength_angstrom"
            )
            if not math.isclose(candidate_wavelength, wavelength, rel_tol=1e-8, abs_tol=1e-10):
                raise ValueError(
                    f"simulated candidate {index} wavelength ({candidate_wavelength:g} Å) "
                    f"does not match requested comparison wavelength ({wavelength:g} Å)"
                )
    mask = _range_mask(x_all, bounds)
    if sum(mask) < 3:
        raise ValueError("two_theta_range leaves fewer than three experimental observations")
    x = [value for value, keep in zip(x_all, mask) if keep]
    y = [value for value, keep in zip(y_all, mask) if keep]
    unmatched = _find_unmatched_peaks(
        x, y, candidates, bounds, explicit_unmatched, min_prominence=min_prominence
    )
    for item in unmatched:
        if not 0 <= item["two_theta_deg"] <= 180:
            raise ValueError("unmatched peak positions must lie between 0 and 180 degrees")
    output_dir_path = _output_preflight(output_dir, _PHASE_OUTPUTS)
    profile_style, publication_style = _load_style()
    width_cm = float(profile_style["canvas"]["width_cm"]["full"])
    height_cm = max(8.0, 4.7 + 0.9 * len(candidates))
    figure_size = (width_cm / 2.54, height_cm / 2.54)
    created: list[Path] = []
    fig = None
    try:
        with publication_style(profile_style) as font_info:
            fig = pyplot.figure(figsize=figure_size, layout="constrained", facecolor="white")
            grid = fig.add_gridspec(2, 1, height_ratios=(2.2, max(1.2, 0.65 * len(candidates))))
            observed_ax = fig.add_subplot(grid[0])
            sticks_ax = fig.add_subplot(grid[1], sharex=observed_ax)
            observed_ax.plot(x, y, color="#000000", linewidth=0.85, label="Experimental")
            if unmatched:
                observed_ax.scatter(
                    [item["two_theta_deg"] for item in unmatched],
                    [item["intensity"] for item in unmatched],
                    marker="x",
                    s=28,
                    color=PALETTE[3],
                    linewidths=1.0,
                    label="Unmatched experimental peak",
                    zorder=4,
                )
            observed_ax.set_ylabel("Intensity (counts)")
            observed_ax.legend(frameon=False, loc="upper right")
            if title:
                observed_ax.set_title(str(title), loc="left", fontsize=FONT_SIZE_PT)
            if wavelength is not None:
                observed_ax.text(
                    0.01,
                    0.98,
                    f"λ = {wavelength:.6g} Å",
                    transform=observed_ax.transAxes,
                    ha="left",
                    va="top",
                    fontsize=FONT_SIZE_PT,
                    bbox={"facecolor": "white", "edgecolor": "none", "alpha": 0.88, "pad": 2.0},
                )
            sticks_ax.set_ylim(-0.1, len(candidates) + 0.05)
            sticks_ax.set_yticks([len(candidates) - index - 1 + 0.42 for index in range(len(candidates))])
            sticks_ax.set_yticklabels([candidate["phase_name"] for candidate in candidates])
            sticks_ax.set_xlabel("2θ (°)")
            sticks_ax.set_ylabel("Candidate references")
            for candidate_index, candidate in enumerate(candidates):
                baseline = float(len(candidates) - candidate_index - 1)
                color = PALETTE[candidate_index % len(PALETTE)]
                positions = [peak["two_theta_deg"] for peak in candidate["peaks"]]
                heights = [peak["normalised_height"] * 0.72 for peak in candidate["peaks"]]
                tops = [baseline + height for height in heights]
                sticks_ax.vlines(
                    positions,
                    baseline,
                    tops,
                    color=color,
                    linewidth=0.9,
                )
                sticks_ax.hlines(baseline, x[0], x[-1], color="#BBBBBB", linewidth=0.35)
            if bounds is not None:
                sticks_ax.set_xlim(*bounds)
            _style_axes((observed_ax, sticks_ax), profile_style)
            observed_ax.tick_params(labelbottom=False)
            sticks_ax.spines["top"].set_visible(False)
            output_dir_path.mkdir(parents=True, exist_ok=True)
            figure_outputs = _save_figure(
                fig, output_dir_path, "xrd_phase_comparison", pyplot, created
            )

            headers = (
                "record_type",
                "series_name",
                "phase_name",
                "two_theta_deg [degree]",
                "intensity [counts]",
                "relative_intensity [relative]",
                "normalised_stick_height [relative]",
                "stick_baseline [relative]",
                "stick_top [relative]",
                "baseline_endpoint [boolean]",
                "unmatched_peak [boolean]",
                "wavelength_angstrom [angstrom]",
            )
            rows: list[dict[str, Any]] = []
            for angle, intensity in zip(x, y):
                rows.append({
                    "record_type": "experimental",
                    "series_name": "Experimental",
                    "two_theta_deg [degree]": angle,
                    "intensity [counts]": intensity,
                    "wavelength_angstrom [angstrom]": wavelength,
                })
            for candidate in candidates:
                for peak in candidate["peaks"]:
                    rows.append({
                        "record_type": "candidate_stick",
                        "series_name": candidate["phase_name"],
                        "phase_name": candidate["phase_name"],
                        "two_theta_deg [degree]": peak["two_theta_deg"],
                        "relative_intensity [relative]": peak["relative_intensity"],
                        "normalised_stick_height [relative]": peak["normalised_height"] * 0.72,
                        "stick_baseline [relative]": float(len(candidates) - candidates.index(candidate) - 1),
                        "stick_top [relative]": float(len(candidates) - candidates.index(candidate) - 1) + peak["normalised_height"] * 0.72,
                        "wavelength_angstrom [angstrom]": wavelength,
                    })
            for candidate_index, candidate in enumerate(candidates):
                baseline = float(len(candidates) - candidate_index - 1)
                for endpoint in (x[0], x[-1]):
                    rows.append({
                        "record_type": "candidate_baseline",
                        "series_name": candidate["phase_name"],
                        "phase_name": candidate["phase_name"],
                        "two_theta_deg [degree]": endpoint,
                        "stick_baseline [relative]": baseline,
                        "stick_top [relative]": baseline,
                        "baseline_endpoint [boolean]": True,
                        "wavelength_angstrom [angstrom]": wavelength,
                    })
            for peak in unmatched:
                rows.append({
                    "record_type": "unmatched_experimental_peak",
                    "series_name": "Unmatched experimental peak",
                    "two_theta_deg [degree]": peak["two_theta_deg"],
                    "intensity [counts]": peak["intensity"],
                    "unmatched_peak [boolean]": True,
                    "wavelength_angstrom [angstrom]": wavelength,
                })
            source_path = output_dir_path / "source_data.csv"
            _write_source_csv(source_path, headers, rows, created)
            input_records = [{
                "role": "experimental_pattern",
                "path": str(Path(pattern_path_or_dict).expanduser().resolve()) if isinstance(pattern_path_or_dict, (str, Path)) else None,
                "sha256": pattern_hash,
            }, {
                "role": "simulated_candidate_patterns",
                "path": None,
                "sha256": simulated_hash,
            }]
            output_records = {
                **figure_outputs,
                "source_data_csv": {
                    "path": str(source_path),
                    "sha256": _sha256(source_path),
                    "bytes": source_path.stat().st_size,
                    "dpi": None,
                },
            }
            output_manifest = _manifest(
                figure_id="xrd.phase.comparison",
                input_records=input_records,
                output_records=output_records,
                preset_name="xrd_phase_comparison",
                x_range=bounds,
                font_info=font_info,
                profile=profile_style,
                figure_size_cm=(width_cm, height_cm),
                wavelength_angstrom=wavelength,
                warnings=[
                    "Candidate reference only, not confirmed; stick-pattern agreement is screening evidence, not phase identification."
                ],
                assumptions=[
                    f"Unmatched-peak screening uses local experimental maxima and a declared ±{_PHASE_MATCH_TOLERANCE_DEG:g} degree nearest-stick tolerance unless unmatched_peaks are supplied explicitly; min_prominence={min_prominence!r}.",
                    "Candidate stick heights are normalised within each candidate pattern for display; raw relative intensities remain in source_data.csv.",
                ],
                extra={
                    "candidate_reference": "candidate reference only, not confirmed",
                    "candidate_phase_names": [item["phase_name"] for item in candidates],
                    "unmatched_peaks": unmatched,
                    "unmatched_peak_count": len(unmatched),
                    "peak_match_tolerance_deg": _PHASE_MATCH_TOLERANCE_DEG,
                },
            )
            output_manifest["display"]["transformations"] = (
                [f"Crop experimental pattern to inclusive 2theta range {bounds[0]}..{bounds[1]} degree"]
                if bounds is not None else []
            ) + ["Normalise candidate stick heights independently to each candidate maximum"]
            manifest_path = output_dir_path / "figure_manifest.json"
            _write_manifest(manifest_path, output_manifest, created)
            if isinstance(pattern_path_or_dict, (str, Path)):
                current_hash = _sha256(Path(pattern_path_or_dict).expanduser().resolve(strict=True))
                if current_hash != pattern_hash:
                    raise RuntimeError("experimental pattern changed while the XRD figure was rendered")
            elif _canonical_sha256(pattern_path_or_dict) != pattern_hash:
                raise RuntimeError("experimental pattern mapping changed while the XRD figure was rendered")
            if _canonical_sha256(simulated_patterns) != simulated_hash:
                raise RuntimeError("simulated candidate patterns changed while the XRD figure was rendered")
    except Exception:
        for path in created:
            path.unlink(missing_ok=True)
        raise
    finally:
        if fig is not None:
            pyplot.close(fig)

    return {
        "status": "completed",
        "figure_id": "xrd.phase.comparison",
        "figure_path": str(output_dir_path / "xrd_phase_comparison.png"),
        "svg_path": str(output_dir_path / "xrd_phase_comparison.svg"),
        "source_data_path": str(output_dir_path / "source_data.csv"),
        "manifest_path": str(output_dir_path / "figure_manifest.json"),
        "input_sha256": {"pattern": pattern_hash, "simulated_patterns": simulated_hash},
        "output_sha256": {
            **{key: value["sha256"] for key, value in output_records.items()},
            "figure_manifest_json": _sha256(output_dir_path / "figure_manifest.json"),
        },
        "dpi": DPI,
        "candidate_reference": "candidate reference only, not confirmed",
        "unmatched_peaks": unmatched,
        "min_prominence": min_prominence,
    }


__all__ = ["plot_rietveld_fit", "plot_phase_comparison"]
