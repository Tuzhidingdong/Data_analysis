"""Isolated multi-sample XRD workflows and conservative in-situ series tracking.

This module records explicit sample/frame metadata and source hashes. It does not
identify phases, confirm phase transitions, refine an instrument profile, or assign
scientific QC status.
"""
from __future__ import annotations

import csv
import hashlib
import importlib
import json
import math
import platform
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

SCHEMA_VERSION = "1.0.0"
OPERATION_VERSION = "1.0.0"
DPI = 600
_BATCH_OUTPUTS = ("batch_manifest.json", "batch_summary.csv")
_SERIES_OUTPUTS = ("series_tracking.csv", "series_report.json")
_HEATMAP_OUTPUTS = (
    "xrd_series_heatmap.png",
    "xrd_series_heatmap.svg",
    "source_data.csv",
    "figure_manifest.json",
)
_UNCALIBRATED_FWHM_WARNING = (
    "Instrument profile is not calibrated: only apparent FWHM relative changes are "
    "reported; conversion to absolute crystallite size or microstrain is prohibited. "
    "未标定仪器时仅报告表观 FWHM 相对变化，禁止换算为绝对晶粒尺寸或微应变。"
)


def _finite(value: Any, label: str) -> float:
    if isinstance(value, bool):
        raise ValueError(f"{label} must be a finite number")
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError(f"{label} must be a finite number") from exc
    if not math.isfinite(number):
        raise ValueError(f"{label} must be finite; NaN and infinity are not accepted")
    return number


def _positive(value: Any, label: str) -> float:
    number = _finite(value, label)
    if number <= 0:
        raise ValueError(f"{label} must be greater than zero")
    return number


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _canonical_sha256(payload: Any) -> str:
    encoded = json.dumps(
        payload,
        sort_keys=True,
        ensure_ascii=False,
        allow_nan=False,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _json_safe(value: Any, label: str = "value") -> Any:
    """Convert supported metadata to JSON primitives and reject non-finite values."""
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError(f"{label} contains NaN or infinity")
        return value
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, Mapping):
        return {
            str(key): _json_safe(item, f"{label}.{key}") for key, item in value.items()
        }
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        return [
            _json_safe(item, f"{label}[{index}]") for index, item in enumerate(value)
        ]
    raise TypeError(f"{label} contains unsupported value type {type(value).__name__}")


def _write_json_exclusive(path: Path, payload: Mapping[str, Any]) -> None:
    with path.open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(payload, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write("\n")


def _write_csv_exclusive(
    path: Path,
    fieldnames: Sequence[str],
    rows: Sequence[Mapping[str, Any]],
) -> None:
    with path.open("x", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(
            stream,
            fieldnames=list(fieldnames),
            extrasaction="ignore",
            lineterminator="\n",
        )
        writer.writeheader()
        for row in rows:
            cleaned = {}
            for key in fieldnames:
                value = row.get(key)
                if isinstance(value, float) and not math.isfinite(value):
                    raise ValueError(f"CSV field {key} contains NaN or infinity")
                if isinstance(value, (dict, list, tuple)):
                    value = json.dumps(
                        value, ensure_ascii=False, allow_nan=False, sort_keys=True
                    )
                cleaned[key] = "" if value is None else value
            writer.writerow(cleaned)


def _preflight_empty_output(
    output_dir: str | Path,
    expected_names: Sequence[str],
) -> Path:
    raw_target = Path(output_dir).expanduser()
    if raw_target.is_symlink():
        raise ValueError(f"output_dir must not be a symbolic link: {raw_target}")
    target = raw_target.resolve()
    if target.exists():
        raise FileExistsError(f"refusing to reuse existing output directory: {target}")
    for name in expected_names:
        candidate = target / name
        if candidate.exists() or candidate.is_symlink():
            raise FileExistsError(f"refusing to overwrite existing output: {candidate}")
    return target


def _normalise_status(value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        return "completed"
    status = value.strip().upper()
    if status in {"SUCCESS", "SUCCEEDED", "OK", "COMPLETE", "COMPLETED"}:
        return "completed"
    if status in {"ERROR", "EXCEPTION", "FAIL", "FAILED"}:
        return "failed"
    if status == "BLOCKED":
        return "BLOCKED"
    return status.lower()


def _default_sample_runner(
    sample_spec: Mapping[str, Any],
    sample_output_dir: Path,
) -> dict[str, Any]:
    del sample_spec, sample_output_dir
    from .xrd_backends.protocols import build_blocked_result

    return build_blocked_result(
        "xrd_sample_runner",
        "xrd_sample_runner",
        "materials",
        "No sample_runner was supplied; configure the per-sample XRD workflow explicitly.",
        reason_code="sample_runner_not_configured",
    )


def _validate_sample_specs(
    samples: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    if (
        isinstance(samples, (str, bytes))
        or not isinstance(samples, Sequence)
        or not samples
    ):
        raise ValueError("samples must be a non-empty explicit sequence of sample mappings")
    prepared: list[dict[str, Any]] = []
    seen: set[str] = set()
    required = {
        "sample_id",
        "pattern_path",
        "wavelength_angstrom",
        "geometry",
        "parameters",
    }
    reserved_names = {
        "con",
        "prn",
        "aux",
        "nul",
        *(f"com{i}" for i in range(1, 10)),
        *(f"lpt{i}" for i in range(1, 10)),
    }
    for index, raw in enumerate(samples):
        if not isinstance(raw, Mapping):
            raise ValueError(f"samples[{index}] must be a mapping")
        missing = sorted(required.difference(raw))
        if missing:
            raise ValueError(
                f"samples[{index}] is missing required explicit fields: {missing}"
            )
        sample_id = raw["sample_id"]
        if not isinstance(sample_id, str) or not sample_id:
            raise ValueError(f"samples[{index}].sample_id must be a non-empty string")
        if (
            len(sample_id) > 64
            or not sample_id.isascii()
            or sample_id != sample_id.strip()
            or sample_id.endswith(".")
            or sample_id.split(".", 1)[0].casefold() in reserved_names
            or any(char.isspace() for char in sample_id)
            or ".." in sample_id
            or "/" in sample_id
            or "\\" in sample_id
            or not sample_id[0].isalnum()
            or any(not (char.isalnum() or char in "._-") for char in sample_id)
        ):
            raise ValueError(
                f"unsafe sample_id {sample_id!r}; use a path-safe identifier"
            )
        folded_id = sample_id.casefold()
        if folded_id in seen:
            raise ValueError(
                f"duplicate sample_id (case-insensitive): {sample_id!r}"
            )
        seen.add(folded_id)
        pattern_raw = raw["pattern_path"]
        if not isinstance(pattern_raw, (str, Path)) or not str(pattern_raw).strip():
            raise ValueError(
                f"samples[{index}].pattern_path must be an explicit file path"
            )
        source = Path(pattern_raw).expanduser().resolve(strict=True)
        if not source.is_file():
            raise ValueError(
                f"samples[{index}].pattern_path is not a regular file: {source}"
            )
        wavelength = _positive(
            raw["wavelength_angstrom"],
            f"samples[{index}].wavelength_angstrom",
        )
        geometry = raw["geometry"]
        if not isinstance(geometry, str) or not geometry.strip():
            raise ValueError(
                f"samples[{index}].geometry must be a non-empty explicit string"
            )
        parameters = raw["parameters"]
        if not isinstance(parameters, Mapping):
            raise ValueError(
                f"samples[{index}].parameters must be a mapping (use {{}} when empty)"
            )
        safe_parameters = _json_safe(parameters, f"samples[{index}].parameters")
        metadata = _json_safe(
            {key: value for key, value in raw.items() if key not in required},
            f"samples[{index}].metadata",
        )
        prepared.append(
            {
                **metadata,
                "sample_id": sample_id,
                "pattern_path": str(source),
                "wavelength_angstrom": wavelength,
                "geometry": geometry.strip(),
                "parameters": safe_parameters,
                "input_sha256": _sha256_file(source),
            }
        )
    return prepared


def run_batch_xrd_workflow(
    samples: Sequence[Mapping[str, Any]],
    output_dir: str | Path,
    *,
    sample_runner: Callable[
        [Mapping[str, Any], Path], Mapping[str, Any]
    ] | None = None,
) -> dict[str, Any]:
    """Run explicit samples in isolated output subdirectories and write a batch index.

    Each sample must declare sample_id, pattern_path, wavelength_angstrom, geometry
    and parameters. A missing runner is reported as BLOCKED; it is never described
    as a completed scientific analysis.
    """
    prepared = _validate_sample_specs(samples)
    expected = [*_BATCH_OUTPUTS, *(item["sample_id"] for item in prepared)]
    target = _preflight_empty_output(output_dir, expected)
    runner = sample_runner or _default_sample_runner
    if not callable(runner):
        raise ValueError("sample_runner must be callable")
    target.mkdir(parents=True, exist_ok=True)

    sample_records: list[dict[str, Any]] = []
    for spec in prepared:
        sample_output_dir = target / spec["sample_id"]
        sample_output_dir.mkdir(mode=0o700)
        status = "failed"
        error: str | None = None
        result_payload: dict[str, Any] = {}
        try:
            returned = runner(dict(spec), sample_output_dir)
            if not isinstance(returned, Mapping):
                raise TypeError("sample_runner must return a mapping")
            result_payload = _json_safe(
                returned, f"sample_runner[{spec['sample_id']}].result"
            )
            status = _normalise_status(result_payload.get("status"))
            result_payload["status"] = status
            if status == "failed":
                error = str(
                    result_payload.get("error")
                    or result_payload.get("reason")
                    or "sample runner reported failure"
                )
            elif status == "BLOCKED":
                blocked_reason = (
                    result_payload.get("error") or result_payload.get("reason")
                )
                error = str(blocked_reason or "sample runner returned BLOCKED")
        except Exception as exc:
            status = "failed"
            error = f"{type(exc).__name__}: {exc}"
            result_payload = {"status": "failed", "error": error}

        metrics = result_payload.get(
            "key_metrics", result_payload.get("metrics", {})
        )
        if not isinstance(metrics, Mapping):
            metrics = {"value": metrics}
        warnings = result_payload.get("warnings", [])
        if warnings is None:
            warnings = []
        elif isinstance(warnings, str):
            warnings = [warnings]
        elif not isinstance(warnings, Sequence):
            warnings = [str(warnings)]
        record = {
            "sample_id": spec["sample_id"],
            "pattern_path": spec["pattern_path"],
            "input_sha256": spec["input_sha256"],
            "output_dir": spec["sample_id"],
            "status": status,
            "key_metrics": _json_safe(
                metrics, f"{spec['sample_id']}.key_metrics"
            ),
            "warnings": _json_safe(
                list(warnings), f"{spec['sample_id']}.warnings"
            ),
            "error": error,
            "scientific_qc": "not_assessed",
            "parameters": spec["parameters"],
            "geometry": spec["geometry"],
            "wavelength_angstrom": spec["wavelength_angstrom"],
            "runner_result": result_payload,
        }
        sample_records.append(record)

    manifest = {
        "schema_version": SCHEMA_VERSION,
        "operation_id": "xrd.batch.workflow",
        "operation_version": OPERATION_VERSION,
        "status": (
            "completed"
            if all(item["status"] == "completed" for item in sample_records)
            else "BLOCKED"
            if all(item["status"] == "BLOCKED" for item in sample_records)
            else "failed"
            if all(item["status"] == "failed" for item in sample_records)
            else "partial"
        ),
        "sample_count": len(sample_records),
        "samples": sample_records,
        "scientific_qc": "not_assessed",
        "warnings": [
            "Each sample was routed to its own output_dir/sample_id directory.",
            "A completed runner status does not establish scientific QC.",
        ],
        "limitations": [
            "Sample identity and wavelength are caller-supplied; no filename inference is performed.",
            "Sample execution is delegated to sample_runner; exceptions are isolated per sample.",
        ],
    }
    summary_rows = [
        {
            "sample_id": item["sample_id"],
            "pattern_path": item["pattern_path"],
            "input_sha256": item["input_sha256"],
            "output_dir": item["output_dir"],
            "status": item["status"],
            "key_metrics_json": item["key_metrics"],
            "warnings_json": item["warnings"],
            "error": item["error"],
            "scientific_qc": item["scientific_qc"],
        }
        for item in sample_records
    ]

    created: list[Path] = []
    try:
        manifest_path = target / "batch_manifest.json"
        _write_json_exclusive(manifest_path, manifest)
        created.append(manifest_path)
        summary_path = target / "batch_summary.csv"
        _write_csv_exclusive(
            summary_path,
            (
                "sample_id",
                "pattern_path",
                "input_sha256",
                "output_dir",
                "status",
                "key_metrics_json",
                "warnings_json",
                "error",
                "scientific_qc",
            ),
            summary_rows,
        )
        created.append(summary_path)
    except Exception:
        for path in created:
            path.unlink(missing_ok=True)
        raise
    return {
        "status": manifest["status"],
        "sample_count": len(sample_records),
        "samples": sample_records,
        "manifest_path": str(manifest_path),
        "summary_path": str(summary_path),
        "scientific_qc": "not_assessed",
    }


def _read_frame_pattern(frame: Mapping[str, Any], index: int) -> dict[str, Any]:
    if "pattern_path" in frame:
        if (
            not isinstance(frame["pattern_path"], (str, Path))
            or not str(frame["pattern_path"]).strip()
        ):
            raise ValueError(
                f"frames[{index}].pattern_path must be a non-empty file path"
            )
        source = Path(frame["pattern_path"]).expanduser().resolve(strict=True)
        if not source.is_file():
            raise ValueError(
                f"frames[{index}].pattern_path is not a regular file: {source}"
            )
        source_hash = _sha256_file(source)
        if source.suffix.casefold() == ".xrdml":
            from .xrd import parse_xrdml

            parsed = parse_xrdml(source)
            if len(parsed["scans"]) != 1:
                raise ValueError(
                    "each XRDML series frame must contain exactly one explicit 1D scan"
                )
            scan = parsed["scans"][0]
            axis_name = str(scan.get("axis_name", "")).casefold()
            if not any(token in axis_name for token in ("2theta", "2 theta", "2θ")):
                raise ValueError(
                    "XRDML series frame must use an explicit 2theta position axis"
                )
            x_raw, y_raw = scan["axis_values"], scan["signal_values"]
            embedded_wavelength = scan.get("wavelength_angstrom")
        else:
            from .xrd import parse_xy

            parsed = parse_xy(source)
            x_raw, y_raw = parsed["x_values"], parsed["y_values"]
            embedded_wavelength = None
        source_record = {
            "kind": "file",
            "path": str(source),
            "sha256": source_hash,
        }
    elif "x_values" in frame and "y_values" in frame:
        x_raw, y_raw = frame["x_values"], frame["y_values"]
        embedded_wavelength = None
        source_record = {
            "kind": "arrays",
            "path": None,
            "sha256": _canonical_sha256(
                {"x_values": x_raw, "y_values": y_raw}
            ),
        }
    else:
        raise ValueError(
            f"frames[{index}] must declare pattern_path or both x_values and y_values"
        )

    if not isinstance(x_raw, Sequence) or isinstance(x_raw, (str, bytes)):
        raise ValueError(f"frames[{index}] x_values must be a numeric sequence")
    if not isinstance(y_raw, Sequence) or isinstance(y_raw, (str, bytes)):
        raise ValueError(f"frames[{index}] y_values must be a numeric sequence")
    x = [
        _finite(value, f"frames[{index}].x_values[{point}]")
        for point, value in enumerate(x_raw)
    ]
    y = [
        _finite(value, f"frames[{index}].y_values[{point}]")
        for point, value in enumerate(y_raw)
    ]
    if len(x) < 3 or len(x) != len(y):
        raise ValueError(
            f"frames[{index}] x/y arrays must have equal lengths of at least three"
        )
    if any(value < 0 or value > 180 for value in x):
        raise ValueError(f"frames[{index}] two-theta values must lie in [0, 180] degrees")
    if any(right <= left for left, right in zip(x, x[1:])):
        raise ValueError(f"frames[{index}] x_values must be strictly increasing")
    if embedded_wavelength is not None:
        source_record["embedded_wavelength_angstrom"] = _positive(
            embedded_wavelength, f"frames[{index}] embedded wavelength"
        )
    return {"x_values": x, "y_values": y, "source": source_record}


def _validate_rois(
    roi_windows: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    if (
        isinstance(roi_windows, (str, bytes))
        or not isinstance(roi_windows, Sequence)
        or not roi_windows
    ):
        raise ValueError("roi_windows must be a non-empty explicit sequence")
    output = []
    seen: set[str] = set()
    for index, raw in enumerate(roi_windows):
        if not isinstance(raw, Mapping):
            raise ValueError(f"roi_windows[{index}] must be a mapping")
        missing = {"label", "two_theta_min", "two_theta_max"}.difference(raw)
        if missing:
            raise ValueError(
                f"roi_windows[{index}] is missing fields: {sorted(missing)}"
            )
        label = raw["label"]
        if not isinstance(label, str) or not label.strip():
            raise ValueError(f"roi_windows[{index}].label must be non-empty")
        folded = label.strip().casefold()
        if folded in seen:
            raise ValueError(f"duplicate roi label: {label!r}")
        seen.add(folded)
        low = _finite(raw["two_theta_min"], f"roi_windows[{index}].two_theta_min")
        high = _finite(raw["two_theta_max"], f"roi_windows[{index}].two_theta_max")
        if not 0 < low < high < 180:
            raise ValueError("ROI limits must satisfy 0 < two_theta_min < two_theta_max < 180")
        output.append(
            {
                "label": label.strip(),
                "two_theta_min": low,
                "two_theta_max": high,
            }
        )
    return output


def _quadratic_peak_position(
    x: Sequence[float],
    y: Sequence[float],
    index: int,
) -> tuple[float, float]:
    """Return a three-point parabolic apex when the local fit is concave and bounded."""
    if index <= 0 or index >= len(x) - 1:
        return x[index], y[index]
    x1, x2, x3 = x[index - 1 : index + 2]
    y1, y2, y3 = y[index - 1 : index + 2]
    slope_left = (y2 - y1) / (x2 - x1)
    slope_right = (y3 - y2) / (x3 - x2)
    a = (slope_right - slope_left) / (x3 - x1)
    if a >= 0:
        return x[index], y[index]
    b = slope_left - a * (x1 + x2)
    vertex = -b / (2.0 * a)
    if not x1 <= vertex <= x3:
        return x[index], y[index]
    apex = a * vertex * vertex + b * vertex + (y2 - a * x2 * x2 - b * x2)
    return vertex, max(y[index], apex)


def _half_width(
    x: Sequence[float],
    y: Sequence[float],
    peak_index: int,
    baseline: float,
    peak_height: float,
) -> float | None:
    prominence = peak_height - baseline
    if prominence <= 0:
        return None
    half_level = baseline + prominence / 2.0
    left_crossing = None
    for index in range(peak_index - 1, -1, -1):
        if y[index] <= half_level <= y[index + 1]:
            fraction = (half_level - y[index]) / (y[index + 1] - y[index])
            left_crossing = x[index] + fraction * (x[index + 1] - x[index])
            break
    right_crossing = None
    for index in range(peak_index, len(x) - 1):
        if y[index] >= half_level >= y[index + 1]:
            fraction = (half_level - y[index]) / (y[index + 1] - y[index])
            right_crossing = x[index] + fraction * (x[index + 1] - x[index])
            break
    if (
        left_crossing is None
        or right_crossing is None
        or right_crossing <= left_crossing
    ):
        return None
    return right_crossing - left_crossing


def _integral(x: Sequence[float], y: Sequence[float]) -> float:
    return sum(
        (x[index + 1] - x[index]) * (y[index] + y[index + 1]) / 2.0
        for index in range(len(x) - 1)
    )


def _roi_metrics(
    x: Sequence[float],
    y: Sequence[float],
    roi: Mapping[str, Any],
    wavelength: float,
    prominence_threshold: float,
) -> dict[str, Any]:
    indices = [
        index
        for index, angle in enumerate(x)
        if roi["two_theta_min"] <= angle <= roi["two_theta_max"]
    ]
    if len(indices) < 3:
        raise ValueError(
            f"ROI {roi['label']!r} contains fewer than three observations in a series frame"
        )
    local_x = [x[index] for index in indices]
    local_y = [y[index] for index in indices]
    peak_index = max(range(len(local_y)), key=local_y.__getitem__)
    baseline = min(local_y)
    peak_angle, peak_height = _quadratic_peak_position(
        local_x, local_y, peak_index
    )
    prominence = max(0.0, peak_height - baseline)
    d_spacing = wavelength / (2.0 * math.sin(math.radians(peak_angle / 2.0)))
    return {
        "roi_label": roi["label"],
        "peak_present": prominence > prominence_threshold,
        "two_theta_deg": peak_angle,
        "d_spacing_angstrom": d_spacing,
        "peak_prominence": prominence,
        "window_integral_area": _integral(local_x, local_y),
        "apparent_fwhm_deg": _half_width(
            local_x, local_y, peak_index, baseline, peak_height
        ),
    }


def _validate_frames(
    frames: Sequence[Mapping[str, Any]],
    state_variable: str,
    state_unit: str,
    wavelength: float,
) -> list[dict[str, Any]]:
    if isinstance(frames, (str, bytes)) or not isinstance(frames, Sequence) or not frames:
        raise ValueError("frames must be a non-empty explicit ordered sequence")
    if not isinstance(state_variable, str) or not state_variable.strip():
        raise ValueError("state_variable must be explicitly supplied and non-empty")
    if not isinstance(state_unit, str) or not state_unit.strip():
        raise ValueError("state_unit must be explicitly supplied and non-empty")
    seen: set[str] = set()
    prepared = []
    for index, raw in enumerate(frames):
        if not isinstance(raw, Mapping):
            raise ValueError(f"frames[{index}] must be a mapping")
        if "frame_id" not in raw or "state_value" not in raw:
            raise ValueError(f"frames[{index}] requires explicit frame_id and state_value")
        frame_id = raw["frame_id"]
        if not isinstance(frame_id, str) or not frame_id.strip():
            raise ValueError(f"frames[{index}].frame_id must be a non-empty string")
        folded_id = frame_id.strip().casefold()
        if folded_id in seen:
            raise ValueError(f"duplicate frame_id (case-insensitive): {frame_id!r}")
        seen.add(folded_id)
        state_value = _finite(raw["state_value"], f"frames[{index}].state_value")
        if raw.get("wavelength_angstrom") is not None:
            frame_wavelength = _positive(
                raw["wavelength_angstrom"],
                f"frames[{index}].wavelength_angstrom",
            )
            if not math.isclose(
                frame_wavelength, wavelength, rel_tol=1e-8, abs_tol=1e-10
            ):
                raise ValueError(
                    f"frame {frame_id!r} wavelength {frame_wavelength:g} Å "
                    f"conflicts with series wavelength {wavelength:g} Å"
                )
        pattern = _read_frame_pattern(raw, index)
        embedded_wavelength = pattern["source"].get(
            "embedded_wavelength_angstrom"
        )
        if embedded_wavelength is not None and not math.isclose(
            embedded_wavelength, wavelength, rel_tol=1e-8, abs_tol=1e-10
        ):
            raise ValueError(
                f"frame {frame_id!r} embedded wavelength {embedded_wavelength:g} Å "
                f"conflicts with series wavelength {wavelength:g} Å"
            )
        prepared.append(
            {
                "frame_id": frame_id.strip(),
                "state_value": state_value,
                "state_variable": state_variable.strip(),
                "state_unit": state_unit.strip(),
                "wavelength_angstrom": wavelength,
                **pattern,
            }
        )
    return prepared


def _transition_events(
    frame_records: Sequence[Mapping[str, Any]],
    roi_labels: Sequence[str],
    tolerance: float,
) -> list[dict[str, Any]]:
    events: dict[tuple[Any, ...], dict[str, Any]] = {}
    for frame_index in range(1, len(frame_records)):
        previous = frame_records[frame_index - 1]
        current = frame_records[frame_index]
        for roi_label in roi_labels:
            previous_peak = next(
                item
                for item in previous["roi_metrics"]
                if item["roi_label"] == roi_label
            )
            current_peak = next(
                item
                for item in current["roi_metrics"]
                if item["roi_label"] == roi_label
            )
            previous_present = bool(previous_peak["peak_present"])
            current_present = bool(current_peak["peak_present"])
            matched = (
                previous_present
                and current_present
                and abs(
                    float(previous_peak["two_theta_deg"])
                    - float(current_peak["two_theta_deg"])
                )
                <= tolerance
            )
            proposals = []
            if current_present and not matched:
                proposals.append(
                    (
                        "new_peak_appeared",
                        float(current_peak["two_theta_deg"]),
                        current["frame_id"],
                        "The current local maximum is not matched to the preceding frame's local maximum.",
                    )
                )
            if previous_present and not matched:
                proposals.append(
                    (
                        "previous_peak_disappeared",
                        float(previous_peak["two_theta_deg"]),
                        previous["frame_id"],
                        "The preceding local maximum is not matched to the current frame's local maximum.",
                    )
                )
            for event_type, angle, source_frame_id, description in proposals:
                key = (current["frame_id"], roi_label, event_type, round(angle, 8))
                events[key] = {
                    "event_status": "candidate_event",
                    "event_type": event_type,
                    "frame_id": current["frame_id"],
                    "compared_to_frame_id": previous["frame_id"],
                    "reference_peak_frame_id": source_frame_id,
                    "roi_label": roi_label,
                    "two_theta_deg": angle,
                    "description": description,
                    "scientific_interpretation": (
                        "Screening candidate only; not a confirmed phase transition."
                    ),
                }

    if frame_records:
        first = frame_records[0]
        for frame_index in range(1, len(frame_records)):
            current = frame_records[frame_index]
            previous = frame_records[frame_index - 1]
            for roi_label in roi_labels:
                first_peak = next(
                    item
                    for item in first["roi_metrics"]
                    if item["roi_label"] == roi_label
                )
                previous_peak = next(
                    item
                    for item in previous["roi_metrics"]
                    if item["roi_label"] == roi_label
                )
                current_peak = next(
                    item
                    for item in current["roi_metrics"]
                    if item["roi_label"] == roi_label
                )
                baseline_present = bool(first_peak["peak_present"])
                previous_present = bool(previous_peak["peak_present"])
                current_present = bool(current_peak["peak_present"])
                baseline_match = (
                    baseline_present
                    and current_present
                    and abs(
                        float(first_peak["two_theta_deg"])
                        - float(current_peak["two_theta_deg"])
                    )
                    <= tolerance
                )
                if current_present and not baseline_match and not previous_present:
                    key = (
                        current["frame_id"],
                        roi_label,
                        "new_peak_vs_first",
                        round(float(current_peak["two_theta_deg"]), 8),
                    )
                    events.setdefault(
                        key,
                        {
                            "event_status": "candidate_event",
                            "event_type": "new_peak_appeared_vs_first_frame",
                            "frame_id": current["frame_id"],
                            "compared_to_frame_id": first["frame_id"],
                            "reference_peak_frame_id": first["frame_id"],
                            "roi_label": roi_label,
                            "two_theta_deg": float(current_peak["two_theta_deg"]),
                            "description": (
                                "A local maximum is present relative to the first frame's ROI baseline."
                            ),
                            "scientific_interpretation": (
                                "Screening candidate only; not a confirmed phase transition."
                            ),
                        }
                    )
    return list(events.values())


def analyze_xrd_series(
    frames: Sequence[Mapping[str, Any]],
    output_dir: str | Path,
    *,
    wavelength_angstrom: float | None = None,
    state_variable: str | None = None,
    state_unit: str | None = None,
    roi_windows: Sequence[Mapping[str, Any]] | None = None,
    instrument_profile_calibrated: bool = False,
    peak_match_tolerance_deg: float = 0.15,
    peak_prominence_threshold: float = 0.0,
) -> dict[str, Any]:
    """Track caller-defined diffraction ROIs over an explicitly ordered frame list."""
    if wavelength_angstrom is None:
        raise ValueError("wavelength_angstrom must be explicitly supplied")
    wavelength = _positive(wavelength_angstrom, "wavelength_angstrom")
    if not isinstance(instrument_profile_calibrated, bool):
        raise ValueError("instrument_profile_calibrated must be a boolean")
    match_tolerance = _positive(peak_match_tolerance_deg, "peak_match_tolerance_deg")
    prominence_threshold = _finite(
        peak_prominence_threshold, "peak_prominence_threshold"
    )
    if prominence_threshold < 0:
        raise ValueError("peak_prominence_threshold must be non-negative")
    if state_variable is None or state_unit is None:
        raise ValueError("state_variable and state_unit must be explicitly supplied")
    if roi_windows is None:
        raise ValueError("roi_windows must be explicitly supplied")
    rois = _validate_rois(roi_windows)
    prepared_frames = _validate_frames(
        frames, state_variable, state_unit, wavelength
    )
    target = _preflight_empty_output(output_dir, _SERIES_OUTPUTS)

    frame_records: list[dict[str, Any]] = []
    baseline_by_roi: dict[str, dict[str, float | None]] = {}
    for frame_index, frame in enumerate(prepared_frames):
        roi_metrics = [
            _roi_metrics(
                frame["x_values"],
                frame["y_values"],
                roi,
                wavelength,
                prominence_threshold,
            )
            for roi in rois
        ]
        if frame_index == 0:
            for item in roi_metrics:
                baseline_by_roi[item["roi_label"]] = {
                    "two_theta_deg": item["two_theta_deg"],
                    "d_spacing_angstrom": item["d_spacing_angstrom"],
                    "apparent_fwhm_deg": item["apparent_fwhm_deg"],
                }
        for item in roi_metrics:
            baseline = baseline_by_roi[item["roi_label"]]
            item["delta_two_theta_deg"] = (
                float(item["two_theta_deg"]) - float(baseline["two_theta_deg"])
            )
            item["delta_d_over_d0"] = (
                float(item["d_spacing_angstrom"])
                - float(baseline["d_spacing_angstrom"])
            ) / float(baseline["d_spacing_angstrom"])
            initial_fwhm = baseline["apparent_fwhm_deg"]
            current_fwhm = item["apparent_fwhm_deg"]
            item["delta_apparent_fwhm_over_fwhm0"] = (
                (float(current_fwhm) - float(initial_fwhm)) / float(initial_fwhm)
                if initial_fwhm is not None
                and current_fwhm is not None
                and initial_fwhm > 0
                else None
            )
        frame_records.append(
            {
                "frame_index": frame_index,
                "frame_id": frame["frame_id"],
                "state_variable": frame["state_variable"],
                "state_unit": frame["state_unit"],
                "state_value": frame["state_value"],
                "wavelength_angstrom": wavelength,
                "input": frame["source"],
                "roi_metrics": roi_metrics,
            }
        )

    warnings = []
    limitations = [
        "Peak transitions are deterministic local-maximum screens and remain candidate events, not confirmed phase transitions.",
        "Window integrals use the supplied intensity values without background subtraction or normalization.",
        "No phase identification, profile refinement, or scientific QC decision is performed.",
    ]
    if not instrument_profile_calibrated:
        warnings.append(_UNCALIBRATED_FWHM_WARNING)
        limitations.append(_UNCALIBRATED_FWHM_WARNING)
    transition_events = _transition_events(
        frame_records, [item["label"] for item in rois], match_tolerance
    )
    report = {
        "schema_version": SCHEMA_VERSION,
        "operation_id": "xrd.series.track",
        "operation_version": OPERATION_VERSION,
        "status": "completed",
        "frame_count": len(frame_records),
        "state_variable": state_variable.strip(),
        "state_unit": state_unit.strip(),
        "wavelength_angstrom": wavelength,
        "roi_windows": rois,
        "instrument_profile_calibrated": instrument_profile_calibrated,
        "peak_match_tolerance_deg": match_tolerance,
        "peak_prominence_threshold": prominence_threshold,
        "frames": frame_records,
        "transition_events": transition_events,
        "warnings": warnings,
        "limitations": limitations,
        "scientific_qc": "not_assessed",
    }
    tracking_rows = []
    for frame in frame_records:
        for roi_metric in frame["roi_metrics"]:
            tracking_rows.append(
                {
                    "frame_index": frame["frame_index"],
                    "frame_id": frame["frame_id"],
                    "state_variable": frame["state_variable"],
                    "state_value": frame["state_value"],
                    "state_unit": frame["state_unit"],
                    "wavelength_angstrom": frame["wavelength_angstrom"],
                    "input_sha256": frame["input"]["sha256"],
                    **roi_metric,
                    "scientific_qc": "not_assessed",
                }
            )

    created: list[Path] = []
    try:
        target.mkdir(parents=True, exist_ok=True)
        tracking_path = target / "series_tracking.csv"
        _write_csv_exclusive(
            tracking_path,
            (
                "frame_index",
                "frame_id",
                "state_variable",
                "state_value",
                "state_unit",
                "wavelength_angstrom",
                "input_sha256",
                "roi_label",
                "peak_present",
                "two_theta_deg",
                "d_spacing_angstrom",
                "delta_two_theta_deg",
                "delta_d_over_d0",
                "peak_prominence",
                "window_integral_area",
                "apparent_fwhm_deg",
                "delta_apparent_fwhm_over_fwhm0",
                "scientific_qc",
            ),
            tracking_rows,
        )
        created.append(tracking_path)
        report_path = target / "series_report.json"
        report["outputs"] = {
            "series_tracking_csv": {
                "path": tracking_path.name,
                "sha256": _sha256_file(tracking_path),
                "bytes": tracking_path.stat().st_size,
            }
        }
        _write_json_exclusive(report_path, report)
        created.append(report_path)
    except Exception:
        for path in created:
            path.unlink(missing_ok=True)
        raise

    plot_data = [
        {
            "frame_id": frame["frame_id"],
            "state_value": frame["state_value"],
            "x_values": frame["x_values"],
            "y_values": frame["y_values"],
            "input": frame["source"],
        }
        for frame in prepared_frames
    ]
    return {
        "status": "completed",
        "report": report,
        "report_path": str(report_path),
        "tracking_path": str(tracking_path),
        "transition_events": transition_events,
        "scientific_qc": "not_assessed",
        "_plot_data": plot_data,
    }


def _load_matplotlib() -> tuple[tuple[Any, Any] | None, dict[str, str] | None]:
    try:
        matplotlib = importlib.import_module("matplotlib")
        matplotlib.use("Agg", force=True)
        pyplot = importlib.import_module("matplotlib.pyplot")
    except (ImportError, ModuleNotFoundError):
        from .xrd_backends.protocols import build_blocked_result

        return (
            None,
            build_blocked_result(
                "matplotlib",
                "matplotlib",
                "plotting",
                "XRD series heatmap export requires matplotlib; install the plotting extra.",
            ),
        )
    return (matplotlib, pyplot), None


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


def plot_xrd_series_heatmap(
    series_result: Mapping[str, Any],
    output_dir: str | Path,
    *,
    title: str | None = None,
    intensity_unit: str = "counts",
) -> dict[str, Any]:
    """Export a publication-style 2theta/state/intensity heatmap for an analysis result."""
    if title is not None and (not isinstance(title, str) or not title.strip()):
        raise ValueError("title must be None or a non-empty string")
    if not isinstance(intensity_unit, str) or not intensity_unit.strip():
        raise ValueError("intensity_unit must be a non-empty string")
    intensity_unit = intensity_unit.strip()
    mpl_result, blocked = _load_matplotlib()
    if blocked is not None:
        return blocked
    matplotlib, pyplot = mpl_result
    if (
        not isinstance(series_result, Mapping)
        or not isinstance(series_result.get("report"), Mapping)
    ):
        raise ValueError(
            "series_result must be the mapping returned by analyze_xrd_series"
        )
    plot_data = series_result.get("_plot_data")
    report = dict(series_result["report"])
    if not isinstance(plot_data, Sequence) or len(plot_data) < 2:
        raise ValueError(
            "series_result does not contain at least two frame profiles for plotting"
        )

    raw_target = Path(output_dir).expanduser()
    if raw_target.is_symlink():
        raise ValueError(f"output_dir must not be a symbolic link: {raw_target}")
    target = raw_target.resolve()
    if target.exists() and not target.is_dir():
        raise NotADirectoryError(f"output_dir is not a directory: {target}")
    collisions = [
        name
        for name in _HEATMAP_OUTPUTS
        if (target / name).exists() or (target / name).is_symlink()
    ]
    if collisions:
        raise FileExistsError(
            "refusing to overwrite existing heatmap output(s): "
            + ", ".join(collisions)
        )

    prepared = []
    for index, frame in enumerate(plot_data):
        x = [
            _finite(value, f"plot frame {index} x") for value in frame["x_values"]
        ]
        y = [
            _finite(value, f"plot frame {index} y") for value in frame["y_values"]
        ]
        if len(x) != len(y) or len(x) < 3:
            raise ValueError(
                "heatmap frame x/y arrays must have equal lengths of at least three"
            )
        if any(right <= left for left, right in zip(x, x[1:])):
            raise ValueError("heatmap frame x_values must be strictly increasing")
        prepared.append({**frame, "x_values": x, "y_values": y})

    lower = max(frame["x_values"][0] for frame in prepared)
    upper = min(frame["x_values"][-1] for frame in prepared)
    grid = [
        value for value in prepared[0]["x_values"] if lower <= value <= upper
    ]
    if len(grid) < 3:
        raise ValueError("series frames have fewer than three common 2theta grid points")
    intensity = [
        [
            _interpolate(frame["x_values"], frame["y_values"], value)
            for value in grid
        ]
        for frame in prepared
    ]
    state_values = [
        _finite(frame["state_value"], "heatmap state_value") for frame in prepared
    ]
    state_variable = str(report["state_variable"])
    state_unit = str(report["state_unit"])
    frame_indices = list(range(len(prepared)))
    increasing = all(right > left for left, right in zip(state_values, state_values[1:]))
    decreasing = all(right < left for left, right in zip(state_values, state_values[1:]))
    state_is_strictly_monotonic = increasing or decreasing
    y_axis_mode = "state_value" if state_is_strictly_monotonic else "frame_index"
    y_coordinates = state_values if state_is_strictly_monotonic else frame_indices
    y_axis_label = (
        f"{state_variable} ({state_unit})"
        if state_is_strictly_monotonic
        else "Frame index"
    )
    state_value_tick_labels = (
        None if state_is_strictly_monotonic else [str(value) for value in state_values]
    )

    from .figure_style import (
        default_style_path,
        load_style_profile,
        publication_style,
    )

    profile = load_style_profile()
    width_cm = float(profile["canvas"]["width_cm"]["full"])
    height_cm = max(7.0, min(14.0, 5.5 + 0.22 * len(prepared)))
    figure_size = (width_cm / 2.54, height_cm / 2.54)
    created: list[Path] = []
    output_records: dict[str, dict[str, Any]] = {}
    fig = None
    target_was_created = not target.exists()
    target.mkdir(parents=True, exist_ok=True)
    try:
        with publication_style(profile) as font_info:
            fig, ax = pyplot.subplots(
                figsize=figure_size,
                layout="constrained",
                facecolor="white",
            )
            mesh = ax.pcolormesh(
                grid,
                y_coordinates,
                intensity,
                shading="auto",
                cmap="viridis",
            )
            ax.set_facecolor("#FFFFFF")
            ax.set_xlabel("2θ (°)")
            ax.set_ylabel(y_axis_label)
            if not state_is_strictly_monotonic:
                ax.set_yticks(frame_indices, state_value_tick_labels)
            colorbar = fig.colorbar(mesh, ax=ax)
            colorbar.set_label(f"Intensity ({intensity_unit})")
            if title is not None:
                ax.set_title(title, loc="left")
            for extension in ("png", "svg"):
                path = target / f"xrd_series_heatmap.{extension}"
                with path.open("xb") as stream:
                    created.append(path)
                    fig.savefig(
                        stream,
                        format=extension,
                        dpi=DPI,
                        facecolor="white",
                        edgecolor="white",
                        transparent=False,
                        bbox_inches=None,
                    )
                output_records[extension] = {
                    "path": path.name,
                    "sha256": _sha256_file(path),
                    "bytes": path.stat().st_size,
                    "dpi": DPI if extension == "png" else None,
                }

            source_path = target / "source_data.csv"
            source_rows = []
            for frame_index, frame in enumerate(prepared):
                for x_value, y_value in zip(grid, intensity[frame_index]):
                    source_rows.append(
                        {
                            "frame_index": frame_index,
                            "frame_id": frame["frame_id"],
                            "state_variable": state_variable,
                            "state_value": state_values[frame_index],
                            "state_unit": state_unit,
                            "two_theta_deg": x_value,
                            "intensity": y_value,
                            "intensity_unit": intensity_unit,
                            "input_sha256": frame["input"]["sha256"],
                        }
                    )
            _write_csv_exclusive(
                source_path,
                (
                    "frame_index",
                    "frame_id",
                    "state_variable",
                    "state_value",
                    "state_unit",
                    "two_theta_deg",
                    "intensity",
                    "intensity_unit",
                    "input_sha256",
                ),
                source_rows,
            )
            created.append(source_path)
            output_records["source_data_csv"] = {
                "path": source_path.name,
                "sha256": _sha256_file(source_path),
                "bytes": source_path.stat().st_size,
                "dpi": None,
            }

            style_path = default_style_path()
            manifest = {
                "schema_version": SCHEMA_VERSION,
                "figure_id": "xrd.series.heatmap",
                "operation_version": OPERATION_VERSION,
                "inputs": [
                    {"frame_id": frame["frame_id"], **frame["input"]}
                    for frame in prepared
                ],
                "series_parameters": {
                    key: report.get(key)
                    for key in (
                        "state_variable",
                        "state_unit",
                        "wavelength_angstrom",
                        "roi_windows",
                        "instrument_profile_calibrated",
                        "peak_match_tolerance_deg",
                        "peak_prominence_threshold",
                        "scientific_qc",
                    )
                },
                "outputs": output_records,
                "axis_metadata": {
                    "x": {
                        "quantity": "Scattering angle 2theta",
                        "unit": "degree",
                        "label": "2θ (°)",
                    },
                    "y": {
                        "quantity": state_variable if state_is_strictly_monotonic else "Frame index",
                        "unit": state_unit if state_is_strictly_monotonic else "index",
                        "label": y_axis_label,
                        "mode": y_axis_mode,
                        "tick_positions": frame_indices,
                        "state_values": state_values,
                        "tick_labels": state_value_tick_labels,
                    },
                    "colour": {
                        "quantity": "Diffraction intensity",
                        "unit": intensity_unit,
                        "label": f"Intensity ({intensity_unit})",
                    },
                },
                "interpolation": {
                    "method": "piecewise_linear",
                    "grid_source": "first frame points inside the common angular overlap",
                    "common_two_theta_range_deg": [lower, upper],
                },
                "style_profile": {
                    "profile_id": profile["profile_id"],
                    "profile_version": profile["profile_version"],
                    "path": str(style_path),
                    "sha256": _sha256_file(style_path),
                },
                "typography": {
                    "requested_font": font_info.get("requested_font"),
                    "resolved_font": font_info.get("resolved_font"),
                    "font_path": font_info.get("font_path"),
                    "svg_fonttype": profile["rendering"]["svg_fonttype"],
                },
                "canvas": {
                    "width_cm": width_cm,
                    "height_cm": height_cm,
                    "background": "#FFFFFF",
                    "layout_engine": profile["rendering"]["layout_engine"],
                },
                "export": {
                    "formats": ["png", "svg"],
                    "png_dpi": DPI,
                    "white_background": True,
                    "title": title,
                    "intensity_unit": intensity_unit,
                },
                "software": {
                    "python": platform.python_version(),
                    "matplotlib": matplotlib.__version__,
                },
                "scientific_qc": "not_assessed",
                "warnings": list(report.get("warnings", [])),
                "inherited_limitations": list(report.get("limitations", [])),
                "limitations": [
                    "Heatmap interpolation is a display operation; exported source_data.csv contains the interpolated grid.",
                    "No smoothing, background subtraction, or phase assignment is performed.",
                ],
            }
            manifest_path = target / "figure_manifest.json"
            _write_json_exclusive(manifest_path, manifest)
            created.append(manifest_path)
    except Exception:
        for path in created:
            path.unlink(missing_ok=True)
        if target_was_created:
            target.rmdir()
        raise
    finally:
        if fig is not None:
            pyplot.close(fig)

    return {
        "status": "completed",
        "figure_id": "xrd.series.heatmap",
        "png_path": str(target / "xrd_series_heatmap.png"),
        "svg_path": str(target / "xrd_series_heatmap.svg"),
        "source_data_path": str(target / "source_data.csv"),
        "manifest_path": str(target / "figure_manifest.json"),
        "output_sha256": {
            key: value["sha256"] for key, value in output_records.items()
        }
        | {"figure_manifest_json": _sha256_file(target / "figure_manifest.json")},
        "dpi": DPI,
        "scientific_qc": "not_assessed",
    }
