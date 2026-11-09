"""Open-format XRD parsing and conservative powder peak analysis.

Supported inputs in this module:
- PANalytical XRDML 1D scans (XML; 2D area-detector data are refused).
- Generic whitespace/comma/semicolon/tab XY exports.

Vendor binary formats remain routed through optional readers such as OpenReadout.
No phase identification, automatic background subtraction, smoothing or profile
fitting is performed here.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import re
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Iterable, Sequence

NUMBER = re.compile(r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$")
FLOAT_RE = re.compile(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?")

def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()

def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]

def _children(element: ET.Element, name: str) -> list[ET.Element]:
    return [child for child in element.iter() if _local(child.tag) == name]

def _first_text(element: ET.Element, names: Sequence[str]) -> str | None:
    for name in names:
        for child in _children(element, name):
            if child.text and child.text.strip():
                return child.text.strip()
    return None

def _floats(text: str | None) -> list[float]:
    if not text:
        return []
    values = [float(token) for token in FLOAT_RE.findall(text)]
    if any(not math.isfinite(value) for value in values):
        raise ValueError("non-finite value found in numeric array")
    return values

def _position_values(position_element: ET.Element, point_count: int) -> list[float]:
    common = _first_text(position_element, ["commonPosition"])
    if common is not None:
        value = float(common)
        return [value] * point_count
    list_nodes = _children(position_element, "listPositions")
    if list_nodes:
        listed = list_nodes[0]
        values = _floats(listed.text)
        if len(values) != point_count:
            nested = [node.text.strip() for node in listed.iter()
                      if node is not listed and node.text and node.text.strip()]
            values = _floats(" ".join(nested))
        if len(values) != point_count:
            raise ValueError(f"XRDML listPositions has {len(values)} values, expected {point_count}")
        return values
    start = _first_text(position_element, ["startPosition"])
    end = _first_text(position_element, ["endPosition"])
    if start is not None and end is not None:
        a, b = float(start), float(end)
        if point_count == 1:
            return [a]
        step = (b - a) / (point_count - 1)
        return [a + index * step for index in range(point_count)]
    raise ValueError("XRDML position axis has no commonPosition, listPositions or start/end pair")

def _wavelength(root: ET.Element) -> float | None:
    for node in _children(root, "usedWavelength"):
        for key in ("kAlpha1", "kAlpha2", "kBeta"):
            value = _first_text(node, [key])
            if value is not None:
                try:
                    number = float(value)
                    if math.isfinite(number) and number > 0:
                        return number
                except ValueError:
                    pass
    return None

def _scan_axis(scan: ET.Element, data_points: ET.Element, point_count: int) -> tuple[str, list[float], dict[str, list[float]]]:
    axes = []
    for position in _children(data_points, "positions"):
        axis_name = position.attrib.get("axis", "unknown")
        axes.append((axis_name, _position_values(position, point_count)))
    varying = [(name, values) for name, values in axes if len(values) > 1 and any(v != values[0] for v in values[1:])]
    if not varying:
        raise ValueError("XRDML scan has no varying position axis")
    preferred = next((item for item in varying if "2theta" in item[0].casefold()), None)
    selected_name, selected_values = preferred or varying[0]
    other = {name: values for name, values in axes if name != selected_name}
    return selected_name, selected_values, other

def parse_xrdml(path: str | Path) -> dict[str, Any]:
    """Parse 1D XRDML scans using the published XRDML XML structure."""
    source = Path(path).expanduser().resolve()
    if not source.is_file():
        raise FileNotFoundError(source)
    source_hash = _sha256(source)
    try:
        root = ET.parse(source).getroot()
    except ET.ParseError as exc:
        raise ValueError(f"invalid XRDML XML: {exc}") from exc
    measurement_nodes = [node for node in root.iter() if _local(node.tag) == "xrdMeasurement"]
    if not measurement_nodes and _local(root.tag) == "xrdMeasurement":
        measurement_nodes = [root]
    if not measurement_nodes:
        raise ValueError("no xrdMeasurement element found")

    scans = []
    warnings: list[str] = []
    for measurement_index, measurement in enumerate(measurement_nodes, start=1):
        wavelength = _wavelength(measurement) or _wavelength(root)
        for scan_index, scan in enumerate(_children(measurement, "scan"), start=1):
            data_points_nodes = [node for node in _children(scan, "dataPoints")]
            if not data_points_nodes:
                continue
            data_points = data_points_nodes[0]
            values_text = _first_text(data_points, ["intensities"])
            channel_name = "intensity"
            values_kind = "intensities"
            if values_text is None:
                values_text = _first_text(data_points, ["counts"])
                channel_name = "counts"
                values_kind = "counts"
            values = _floats(values_text)
            if not values:
                raise ValueError(f"XRDML measurement {measurement_index}, scan {scan_index} has no 1D intensity/count data")
            axis_name, axis_values, other_axes = _scan_axis(scan, data_points, len(values))
            if len(axis_values) != len(values):
                raise ValueError("XRDML axis and intensity arrays have different lengths")

            attenuation: list[float] | None = None
            common_attenuation = _first_text(data_points, ["commonBeamAttenuationFactor"])
            listed_attenuation = _first_text(data_points, ["beamAttenuationFactors"])
            if common_attenuation is not None:
                factor = float(common_attenuation)
                attenuation = [factor] * len(values)
            elif listed_attenuation is not None:
                attenuation = _floats(listed_attenuation)
                if len(attenuation) != len(values):
                    raise ValueError("XRDML attenuation-factor count does not match intensity count")
            corrected = None
            if values_kind == "counts" and attenuation is not None:
                corrected = [value * factor for value, factor in zip(values, attenuation)]
            if values_kind == "counts":
                warnings.append("XRDML counts retained as raw counts; attenuation correction applied only when an attenuation factor was present.")
            if _children(data_points, "commonBeamDivergenceFactor") or _children(data_points, "beamDivergenceFactors"):
                warnings.append("XRDML divergence correction metadata detected; divergence correction is not applied by this parser.")

            scan_mode = scan.attrib.get("mode")
            scan_axis_attr = _first_text(scan, ["scanAxis"])
            header = _children(scan, "header")
            scan_meta = {}
            if header:
                h = header[0]
                for key in ("startTimeStamp", "endTimeStamp", "author", "instrumentControlSoftware", "instrumentID"):
                    value = _first_text(h, [key])
                    if value:
                        scan_meta[key] = value
            scans.append({
                "measurement_index": measurement_index,
                "scan_index": scan_index,
                "axis_name": axis_name,
                "axis_values": axis_values,
                "other_axes": other_axes,
                "signal_name": channel_name,
                "signal_values": values,
                "attenuation_corrected_values": corrected,
                "wavelength_angstrom": wavelength,
                "scan_mode": scan_mode,
                "scan_axis_metadata": scan_axis_attr,
                "metadata": scan_meta,
            })
    if not scans:
        raise ValueError("no supported 1D scans found; area-detector/2D XRDML is not supported")
    return {
        "schema_version": "1.0.0",
        "format_id": "panalytical_xrdml",
        "source_path": str(source),
        "source_sha256": source_hash,
        "scan_count": len(scans),
        "scans": scans,
        "warnings": sorted(set(warnings)),
        "limitations": [
            "Only 1D position-versus-intensity/count scans are supported.",
            "2D area-detector frames are not decoded.",
            "Counts are not silently treated as attenuation-corrected intensity.",
            "Phase identification, background subtraction and profile fitting are outside this parser.",
        ],
    }

def parse_xy(
    path: str | Path,
    *,
    delimiter: str | None = None,
    has_header: bool | None = None,
    x_column: int | str = 0,
    y_column: int | str = 1,
    skip_rows: int = 0,
) -> dict[str, Any]:
    """Parse a generic 1D XY powder-diffraction export."""
    source = Path(path).expanduser().resolve()
    if not source.is_file():
        raise FileNotFoundError(source)
    if skip_rows < 0:
        raise ValueError("skip_rows cannot be negative")
    source_hash = _sha256(source)
    lines = []
    with source.open("r", encoding="utf-8-sig", errors="strict") as stream:
        for line in stream:
            stripped = line.strip()
            if not stripped or stripped.startswith(("#", "!", ";")):
                continue
            lines.append(stripped)
    if skip_rows:
        lines = lines[skip_rows:]
    if not lines:
        raise ValueError("no XY data rows remain after comments/skip_rows")

    chosen = delimiter
    if chosen is None:
        sample = "\n".join(lines[:30])
        try:
            chosen = csv.Sniffer().sniff(sample, delimiters=",;\t").delimiter
        except csv.Error:
            chosen = None
    rows = [next(csv.reader([line], delimiter=chosen)) if chosen else line.split() for line in lines]
    first = rows[0]
    second = rows[1] if len(rows) > 1 else None
    def is_numeric(value: str) -> bool:
        return bool(NUMBER.fullmatch(value.strip()))
    inferred_header = bool(second) and not all(is_numeric(x) for x in first) and all(is_numeric(x) for x in second)
    header_present = inferred_header if has_header is None else has_header
    if header_present:
        labels = [x.strip() for x in first]
        data_rows = rows[1:]
    else:
        labels = [f"column_{i+1}" for i in range(len(first))]
        data_rows = rows

    def resolve_column(spec: int | str) -> int:
        if isinstance(spec, int):
            return spec
        if spec not in labels:
            raise ValueError(f"column label not found: {spec}")
        return labels.index(spec)
    xi, yi = resolve_column(x_column), resolve_column(y_column)
    if xi < 0 or yi < 0 or xi >= len(labels) or yi >= len(labels) or xi == yi:
        raise ValueError("x/y column selections must be distinct valid columns")
    x_values, y_values = [], []
    malformed = []
    for row_index, row in enumerate(data_rows, start=2 if header_present else 1):
        if len(row) != len(labels):
            malformed.append({"row": row_index, "columns": len(row), "expected": len(labels)})
            continue
        try:
            x, y = float(row[xi]), float(row[yi])
        except ValueError:
            malformed.append({"row": row_index, "error": "non-numeric x/y"})
            continue
        if not math.isfinite(x) or not math.isfinite(y):
            malformed.append({"row": row_index, "error": "non-finite x/y"})
            continue
        x_values.append(x)
        y_values.append(y)
    if len(x_values) < 3:
        raise ValueError("at least three valid XY points are required")
    if any(b <= a for a, b in zip(x_values, x_values[1:])):
        raise ValueError("XRD x-axis must be strictly increasing; sorting is not performed automatically")
    return {
        "schema_version": "1.0.0",
        "format_id": "generic_xrd_xy",
        "source_path": str(source),
        "source_sha256": source_hash,
        "x_label": labels[xi],
        "y_label": labels[yi],
        "x_values": x_values,
        "y_values": y_values,
        "point_count": len(x_values),
        "malformed_rows": malformed,
        "warnings": ["Malformed rows were skipped; inspect malformed_rows."] if malformed else [],
    }

def _safe_output(output_dir: str | Path, source: Path) -> Path:
    output = Path(output_dir).expanduser().resolve()
    if output == source or output == source.parent:
        raise ValueError("output directory must be separate from source file and its parent")
    if any(part.casefold() in {"raw", "original_received"} for part in output.parts):
        raise ValueError("derived outputs must not be written inside raw/original_received")
    if output.exists() and any(output.iterdir()):
        raise FileExistsError(f"output directory is not empty: {output}")
    output.mkdir(parents=True, exist_ok=True)
    return output

def _parse_openreadout_xrd(path: Path) -> dict[str, Any]:
    """Read a vendor XRD file through the optional OpenReadout CLI wrapper."""
    from .openreadout import run_openreadout

    info_result = run_openreadout(path, action="info")
    if not info_result["ok"]:
        raise RuntimeError(f"OpenReadout info failed: {info_result.get('stderr') or info_result.get('payload')}")
    envelope = info_result.get("payload") or {}
    data = envelope.get("data")
    if not isinstance(data, dict):
        raise ValueError("OpenReadout info JSON has no data object")
    trace_infos = data.get("traces")
    if not isinstance(trace_infos, list) or not trace_infos:
        raise ValueError("OpenReadout did not expose XRD scans as traces for this file")
    scans = []
    for trace_index, trace_info in enumerate(trace_infos):
        trace_result = run_openreadout(
            path, action="trace",
            extra_args=["--trace", str(trace_index), "--max-samples", "100000"],
            timeout_seconds=600,
        )
        if not trace_result["ok"]:
            raise RuntimeError(f"OpenReadout trace {trace_index} failed: {trace_result.get('stderr') or trace_result.get('payload')}")
        trace_data = (trace_result.get("payload") or {}).get("data")
        if not isinstance(trace_data, dict):
            raise ValueError(f"OpenReadout trace {trace_index} has no data object")
        if trace_data.get("truncated") or trace_data.get("sample_count") != trace_data.get("sweep_sample_count"):
            raise ValueError(f"OpenReadout trace {trace_index} is truncated; refusing partial scan as complete")
        axis = trace_data.get("axis")
        if not isinstance(axis, dict) or axis.get("irregular"):
            raise ValueError(f"OpenReadout trace {trace_index} has no regular numeric axis")
        first, step = axis.get("first"), axis.get("step")
        if not isinstance(first, (int, float)) or not isinstance(step, (int, float)) or step == 0:
            raise ValueError(f"OpenReadout trace {trace_index} has incomplete axis calibration")
        channels = trace_data.get("channels")
        if not isinstance(channels, list) or not channels:
            raise ValueError(f"OpenReadout trace {trace_index} has no signal channels")
        preferred = next((item for item in channels if str(item.get("name", "")).casefold() in {"intensity", "counts", "cps"}), channels[0])
        values = preferred.get("samples")
        count = trace_data.get("sample_count")
        if not isinstance(values, list) or len(values) != count:
            raise ValueError(f"OpenReadout trace {trace_index} returned inconsistent sample count")
        axis_values = [float(first) + i * float(step) for i in range(count)]
        scans.append({
            "measurement_index": 1,
            "scan_index": trace_index + 1,
            "axis_name": (axis.get("quantity") or "unknown"),
            "axis_values": axis_values,
            "signal_name": preferred.get("name") or "intensity",
            "signal_values": [float(value) for value in values],
            "attenuation_corrected_values": None,
            "wavelength_angstrom": None,
            "other_axes": {},
            "metadata": {
                "reader": "OpenReadout",
                "reader_version": ((envelope.get("tool") or {}).get("version")),
                "reader_assurance": data.get("assurance"),
                "channel_unit": preferred.get("unit"),
                "axis_unit": axis.get("unit"),
                "trace_metadata": trace_info,
            },
        })
    return {
        "schema_version": "1.0.0",
        "format_id": "openreadout_xrd",
        "source_path": str(path),
        "source_sha256": _sha256(path),
        "scan_count": len(scans),
        "scans": scans,
        "reader_assurance": data.get("assurance"),
        "warnings": data.get("notes", []),
        "limitations": [
            "The scan was returned through the optional OpenReadout reader.",
            "Only complete, regular-axis traces of up to 100000 samples are accepted by this adapter.",
            "Reader assurance and calibration status must be reviewed before scientific use.",
        ],
    }

def parse_xrd_file(path: str | Path, output_dir: str | Path, *, delimiter: str | None = None,
                   has_header: bool | None = None, x_column: int | str = 0, y_column: int | str = 1,
                   skip_rows: int = 0) -> dict[str, Any]:
    source = Path(path).expanduser().resolve()
    output = _safe_output(output_dir, source)
    if source.suffix.casefold() == ".xrdml":
        parsed = parse_xrdml(source)
        scans = parsed["scans"]
        report_meta = {key: value for key, value in parsed.items() if key != "scans"}
    elif source.suffix.casefold() in {".raw", ".brml", ".ras", ".rasx"}:
        if source.suffix.casefold() == ".raw":
            with source.open("rb") as stream:
                signature = stream.read(7)
            if signature not in {b"RAW1.01", b"RAW4.00"}:
                raise ValueError("ambiguous or unsupported .raw variant; expected Bruker RAW1.01 or RAW4.00 signature")
        parsed = _parse_openreadout_xrd(source)
        scans = parsed["scans"]
        report_meta = {key: value for key, value in parsed.items() if key != "scans"}
    else:
        parsed = parse_xy(source, delimiter=delimiter, has_header=has_header,
                          x_column=x_column, y_column=y_column, skip_rows=skip_rows)
        scans = [{
            "measurement_index": 1, "scan_index": 1,
            "axis_name": parsed["x_label"], "axis_values": parsed["x_values"],
            "signal_name": parsed["y_label"], "signal_values": parsed["y_values"],
            "wavelength_angstrom": None, "other_axes": {}, "metadata": {},
        }]
        report_meta = {key: value for key, value in parsed.items()
                       if key not in {"x_values", "y_values"}}
    output_scans = []
    for index, scan in enumerate(scans, start=1):
        if scan.get("attenuation_corrected_values") is not None:
            signal = scan["attenuation_corrected_values"]
            signal_label = "intensity_attenuation_corrected"
        else:
            signal = scan["signal_values"]
            signal_label = scan["signal_name"]
        filename = f"scan_{index:03d}.csv"
        target = output / filename
        with target.open("w", encoding="utf-8", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(["axis_value", signal_label])
            writer.writerows(zip(scan["axis_values"], signal))
        output_scans.append({
            "scan_id": f"SCAN-{index:03d}",
            "measurement_index": scan["measurement_index"],
            "scan_index": scan["scan_index"],
            "axis_name": scan["axis_name"],
            "axis_unit": "degree" if "theta" in scan["axis_name"].casefold() or "omega" in scan["axis_name"].casefold() else None,
            "signal_name": signal_label,
            "point_count": len(scan["axis_values"]),
            "wavelength_angstrom": scan.get("wavelength_angstrom"),
            "csv_path": filename,
            "metadata": scan.get("metadata", {}),
        })
    report = {
        "schema_version": "1.0.0",
        **report_meta,
        "output_scan_count": len(output_scans),
        "scans": output_scans,
        "output_hashes": {item["csv_path"]: _sha256(output / item["csv_path"]) for item in output_scans},
    }
    (output / "xrd_scans.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report

def _interp_crossing(x1: float, y1: float, x2: float, y2: float, level: float) -> float:
    if y2 == y1:
        return (x1 + x2) / 2.0
    return x1 + (level - y1) * (x2 - x1) / (y2 - y1)

def analyze_xrd_peaks(
    source: str | Path,
    output_dir: str | Path,
    *,
    x_column: int | str = 0,
    y_column: int | str = 1,
    delimiter: str | None = None,
    has_header: bool | None = None,
    min_height: float | None = None,
    min_prominence: float = 0.0,
    min_distance_points: int = 1,
    prominence_window_points: int = 20,
    wavelength_angstrom: float | None = None,
) -> dict[str, Any]:
    """Detect simple local maxima without smoothing or global background subtraction."""
    path = Path(source).expanduser().resolve()
    if min_prominence < 0 or min_distance_points < 1 or prominence_window_points < 1:
        raise ValueError("prominence must be >=0 and point windows/distances must be positive")
    if wavelength_angstrom is not None and not (math.isfinite(wavelength_angstrom) and wavelength_angstrom > 0):
        raise ValueError("wavelength_angstrom must be finite and positive")
    parsed = parse_xy(path, delimiter=delimiter, has_header=has_header, x_column=x_column, y_column=y_column)
    x, y = parsed["x_values"], parsed["y_values"]
    candidates = []
    for index in range(1, len(y) - 1):
        if not (y[index] > y[index - 1] and y[index] >= y[index + 1]):
            continue
        lo = max(0, index - prominence_window_points)
        hi = min(len(y), index + prominence_window_points + 1)
        left_min_index = min(range(lo, index + 1), key=lambda j: y[j])
        right_min_index = min(range(index, hi), key=lambda j: y[j])
        base = max(y[left_min_index], y[right_min_index])
        prominence = y[index] - base
        if min_height is not None and y[index] < min_height:
            continue
        if prominence < min_prominence or prominence <= 0:
            continue
        half_level = base + prominence / 2.0
        left_cross = None
        for j in range(index - 1, lo - 1, -1):
            if y[j] <= half_level <= y[j + 1]:
                left_cross = _interp_crossing(x[j], y[j], x[j + 1], y[j + 1], half_level)
                break
        right_cross = None
        for j in range(index, hi - 1):
            if y[j] >= half_level >= y[j + 1]:
                right_cross = _interp_crossing(x[j], y[j], x[j + 1], y[j + 1], half_level)
                break
        fwhm = right_cross - left_cross if left_cross is not None and right_cross is not None else None

        # Integrate the positive signal above a constant local trough baseline
        # between interpolated half-prominence crossings (a screening metric).
        area = None
        if left_cross is not None and right_cross is not None:
            interior = [j for j in range(len(x)) if left_cross < x[j] < right_cross]
            segment_x = [left_cross] + [x[j] for j in interior] + [right_cross]
            segment_y = [half_level] + [max(base, y[j]) for j in interior] + [half_level]
            area = sum((segment_x[k + 1] - segment_x[k]) *
                       ((segment_y[k] - base) + (segment_y[k + 1] - base)) / 2.0
                       for k in range(len(segment_x) - 1))
        two_theta = x[index]
        d_spacing = None
        if wavelength_angstrom is not None and 0 < two_theta < 180:
            d_spacing = wavelength_angstrom / (2.0 * math.sin(math.radians(two_theta / 2.0)))
        candidates.append({
            "point_index": index,
            "two_theta": two_theta,
            "intensity": y[index],
            "local_baseline": base,
            "prominence": prominence,
            "fwhm_degree": fwhm,
            "half_prominence_area_intensity_degree": area,
            "d_spacing_angstrom": d_spacing,
            "left_half_height_position": left_cross,
            "right_half_height_position": right_cross,
        })

    selected = []
    for peak in sorted(candidates, key=lambda item: item["intensity"], reverse=True):
        if all(abs(peak["point_index"] - kept["point_index"]) >= min_distance_points for kept in selected):
            selected.append(peak)
    selected.sort(key=lambda item: item["two_theta"])
    output = _safe_output(output_dir, path)
    peak_csv = output / "xrd_peaks.csv"
    fields = list(selected[0].keys()) if selected else [
        "point_index", "two_theta", "intensity", "local_baseline", "prominence",
        "fwhm_degree", "half_prominence_area_intensity_degree", "d_spacing_angstrom",
        "left_half_height_position", "right_half_height_position"
    ]
    with peak_csv.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(selected)
    report = {
        "schema_version": "1.0.0",
        "analysis_run_id": "XRD-" + hashlib.sha256(
            json.dumps({"source_sha256": parsed["source_sha256"], "min_height": min_height,
                        "min_prominence": min_prominence, "min_distance_points": min_distance_points,
                        "prominence_window_points": prominence_window_points,
                        "wavelength_angstrom": wavelength_angstrom}, sort_keys=True).encode()
        ).hexdigest()[:16],
        "operation_id": "xrd.profile",
        "operation_version": "0.1.0",
        "source_sha256": parsed["source_sha256"],
        "source_path": str(path),
        "point_count": len(x),
        "peak_count": len(selected),
        "configuration": {
            "min_height": min_height, "min_prominence": min_prominence,
            "min_distance_points": min_distance_points,
            "prominence_window_points": prominence_window_points,
            "wavelength_angstrom": wavelength_angstrom,
            "smoothing": "none", "global_background_subtraction": "none",
        },
        "peaks": selected,
        "peak_table_path": "xrd_peaks.csv",
        "output_hashes": {"xrd_peaks.csv": _sha256(peak_csv)},
        "warnings": [
            "Peak detection uses raw pointwise local maxima; noise can create false peaks.",
            "Prominence and FWHM use a local trough baseline, not a fitted diffraction background.",
            "Peak areas are screening integrals over half-prominence width, not whole-profile integrated intensities.",
            "d-spacing assumes the x-axis is 2theta in degrees and the supplied wavelength is appropriate.",
        ],
        "limitations": ["No phase identification, Rietveld refinement, crystallite-size estimation or strain analysis."],
        "status": "completed",
    }
    (output / "xrd_peak_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report

def _parse_range(value: str) -> tuple[float, float]:
    parts = [float(x.strip()) for x in value.split(",")]
    if len(parts) != 2 or not all(math.isfinite(x) for x in parts) or parts[0] >= parts[1]:
        raise argparse.ArgumentTypeError("range must be START,END with START < END")
    return parts[0], parts[1]

def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    parse = sub.add_parser("parse", help="parse XRDML or generic XY data")
    parse.add_argument("--input", required=True, type=Path)
    parse.add_argument("--output-dir", required=True, type=Path)
    parse.add_argument("--delimiter", choices=[",", ";", "\t"])
    parse.add_argument("--has-header", choices=["yes", "no", "auto"], default="auto")
    parse.add_argument("--x-column", default="0")
    parse.add_argument("--y-column", default="1")
    parse.add_argument("--skip-rows", type=int, default=0)

    peaks = sub.add_parser("peaks", help="detect local peaks in a two-column XY table")
    peaks.add_argument("--input", required=True, type=Path)
    peaks.add_argument("--output-dir", required=True, type=Path)
    peaks.add_argument("--delimiter", choices=[",", ";", "\t"])
    peaks.add_argument("--has-header", choices=["yes", "no", "auto"], default="auto")
    peaks.add_argument("--min-height", type=float)
    peaks.add_argument("--min-prominence", type=float, default=0.0)
    peaks.add_argument("--min-distance-points", type=int, default=1)
    peaks.add_argument("--prominence-window-points", type=int, default=20)
    peaks.add_argument("--wavelength-angstrom", type=float)

    args = parser.parse_args()
    if args.command == "parse":
        def column(value: str) -> int | str:
            try:
                return int(value)
            except ValueError:
                return value
        header = None if args.has_header == "auto" else args.has_header == "yes"
        result = parse_xrd_file(args.input, args.output_dir, delimiter=args.delimiter,
                                has_header=header, x_column=column(args.x_column),
                                y_column=column(args.y_column), skip_rows=args.skip_rows)
        print(json.dumps({"scan_count": result["output_scan_count"], "output_dir": str(args.output_dir)}, ensure_ascii=False))
        return 0
    result = analyze_xrd_peaks(
        args.input, args.output_dir, delimiter=args.delimiter,
        has_header=None if args.has_header == "auto" else args.has_header == "yes",
        min_height=args.min_height, min_prominence=args.min_prominence,
        min_distance_points=args.min_distance_points,
        prominence_window_points=args.prominence_window_points,
        wavelength_angstrom=args.wavelength_angstrom,
    )
    print(json.dumps({"peak_count": result["peak_count"], "analysis_run_id": result["analysis_run_id"]}, ensure_ascii=False))
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
