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
    listed = _first_text(position_element, ["listPositions"])
    if listed is not None:
        values = _floats(listed)
        if len(values) == 1 and point_count > 1:
            # Some schema variants wrap every point in a repeated child element.
            nested = [x.text.strip() for x in _children(position_element, "pos") if x.text and x.text.strip()]
            values = _floats(" ".join(nested)) if nested else values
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
            divergence_present = bool(_children(data_points, "commonBeamDivergenceFactor") or _children(data_points, "beamDivergenceFactors"))
            if values_kind == "counts" and divergence_present:
                raise ValueError("XRDML raw counts with divergence correction metadata are refused; use a validated vendor reader/export")
            if divergence_present:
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

def _is_openreadout_xrd_candidate(source: Path) -> bool:
    """Return True only for known vendor XRD signatures, never by .raw suffix alone."""
    with source.open("rb") as stream:
        header = stream.read(4096)
    if header.startswith((b"RAW1.01", b"RAW4.00")):
        return True
    suffix = source.suffix.casefold()
    if suffix == ".ras" and b"*RAS_DATA_START" in header:
        return True
    if suffix in {".brml", ".rasx"} and header.startswith(b"PK\x03\x04"):
        return True
    return False


def _openreadout_data(result: dict[str, Any], action: str) -> tuple[dict[str, Any], dict[str, Any]]:
    if not result.get("ok"):
        detail = result.get("stderr") or result.get("payload") or result.get("status")
        raise RuntimeError(f"OpenReadout {action} failed: {detail}")
    envelope = result.get("payload")
    if not isinstance(envelope, dict) or envelope.get("ok") is False:
        raise RuntimeError(f"OpenReadout {action} returned an invalid or unsuccessful JSON envelope")
    data = envelope.get("data")
    if not isinstance(data, dict):
        raise RuntimeError(f"OpenReadout {action} did not return a JSON data object")
    return envelope, data


def _openreadout_xrd(source: Path) -> dict[str, Any]:
    """Read every regular 1-D XRD trace through the optional OpenReadout CLI."""
    from .openreadout import run_openreadout

    # Request the full metadata tree and field provenance, not just the
    # abbreviated summary view. The full response wraps normalized file info
    # under "file" and may also include the vendor tree and provenance map.
    info_result = run_openreadout(
        source, action="info", extra_args=("--view", "full", "--vendor")
    )
    info_envelope, reader_info = _openreadout_data(info_result, "info")
    info_data = reader_info.get("file") if isinstance(reader_info.get("file"), dict) else reader_info

    format_value = info_data.get("format")
    if isinstance(format_value, dict):
        format_id = str(format_value.get("id") or "")
    else:
        format_id = str(format_value or "")
    supported_format_ids = {"bruker-raw", "bruker-brml", "rigaku-ras", "rigaku-rasx"}
    if format_id.casefold() not in supported_format_ids:
        raise ValueError(
            f"OpenReadout identified {format_id or 'no format ID'!r}; "
            f"expected one of {sorted(supported_format_ids)}"
        )

    trace_infos = info_data.get("traces")
    if not isinstance(trace_infos, list) or not trace_infos:
        raise ValueError("OpenReadout info found no XRD traces; refusing to treat the file as generic XY text")

    scans: list[dict[str, Any]] = []
    assurance = info_data.get("assurance")
    warnings = [str(item) for item in (info_data.get("warnings") or [])]
    warnings.extend(str(item) for item in (info_data.get("notes") or []))
    if isinstance(assurance, dict) and assurance.get("level") not in (None, "validated"):
        warnings.append(
            "OpenReadout reader assurance is "
            + str(assurance.get("level"))
            + "; inspect the reader assurance details before scientific interpretation."
        )

    max_window = 100000
    for trace_index, trace_info in enumerate(trace_infos):
        if not isinstance(trace_info, dict):
            raise ValueError(f"OpenReadout trace metadata {trace_index} is not an object")
        try:
            sweep_count = int(trace_info.get("sweep_count", 1))
        except (TypeError, ValueError) as exc:
            raise ValueError(f"OpenReadout trace {trace_index} has an invalid sweep_count") from exc
        if sweep_count < 1:
            raise ValueError(f"OpenReadout trace {trace_index} declares no sweeps")

        for sweep_index in range(sweep_count):
            first_sample = 0
            total_samples: int | None = None
            x_first: float | None = None
            x_step: float | None = None
            axis_name: str | None = None
            axis_unit: str | None = None
            selected_channel: dict[str, Any] | None = None
            channel_values: dict[int, dict[str, Any]] = {}

            while total_samples is None or first_sample < total_samples:
                request_count = max_window if total_samples is None else min(max_window, total_samples - first_sample)
                trace_result = run_openreadout(
                    source,
                    action="trace",
                    extra_args=(
                        "--trace", str(trace_index),
                        "--sweep", str(sweep_index),
                        "--first-sample", str(first_sample),
                        "--count", str(request_count),
                        "--max-samples", str(request_count),
                    ),
                )
                _, trace_data = _openreadout_data(trace_result, "trace")

                try:
                    sweep_total = int(trace_data["sweep_sample_count"])
                    window_count = int(trace_data["sample_count"])
                except (KeyError, TypeError, ValueError) as exc:
                    raise ValueError(
                        f"OpenReadout trace {trace_index}, sweep {sweep_index} omitted valid sample counts"
                    ) from exc
                if sweep_total < 1 or window_count < 1:
                    raise ValueError(f"OpenReadout trace {trace_index}, sweep {sweep_index} is empty")
                if total_samples is None:
                    total_samples = sweep_total
                elif sweep_total != total_samples:
                    raise ValueError("OpenReadout sweep length changed between trace windows")
                expected_count = min(request_count, total_samples - first_sample)
                if window_count != expected_count:
                    raise ValueError(
                        f"OpenReadout returned {window_count} of {expected_count} requested samples "
                        f"for trace {trace_index}, sweep {sweep_index}"
                    )
                if trace_data.get("truncated") is True:
                    raise ValueError("OpenReadout marked an XRD trace window as truncated")

                axis = trace_data.get("axis")
                trace_extra = trace_info.get("extra")
                if not isinstance(trace_extra, dict):
                    trace_extra = {}
                if not isinstance(axis, dict):
                    axis = trace_extra.get("axis")
                if not isinstance(axis, dict):
                    raise ValueError(
                        f"OpenReadout trace {trace_index}, sweep {sweep_index} has no regular scan axis"
                    )
                if axis.get("irregular") is True:
                    raise ValueError("irregular XRD scan axes are not supported by this 1-D adapter")
                try:
                    page_first = float(axis["first"])
                    page_step = float(axis["step"])
                except (KeyError, TypeError, ValueError) as exc:
                    raise ValueError("OpenReadout XRD axis must declare numeric first and step values") from exc
                if not math.isfinite(page_first) or not math.isfinite(page_step) or page_step <= 0:
                    raise ValueError("OpenReadout XRD axis must be finite and strictly increasing")
                if x_first is None:
                    x_first, x_step = page_first, page_step
                    axis_name = str(axis.get("quantity") or "unknown")
                    axis_unit = str(axis.get("unit") or "") or None
                elif (not math.isclose(page_first, x_first, rel_tol=1e-12, abs_tol=1e-12)
                      or not math.isclose(page_step, x_step, rel_tol=1e-12, abs_tol=1e-12)):
                    raise ValueError("OpenReadout XRD axis changed between trace windows")

                channels = trace_data.get("channels")
                if not isinstance(channels, list) or not channels:
                    raise ValueError("OpenReadout trace returned no signal channels")

                page_channels: dict[int, dict[str, Any]] = {}
                for channel in channels:
                    if not isinstance(channel, dict):
                        raise ValueError("OpenReadout trace contains a non-object channel")
                    try:
                        channel_index = int(channel.get("index", 0))
                    except (TypeError, ValueError) as exc:
                        raise ValueError("OpenReadout trace channel has an invalid index") from exc
                    if channel_index in page_channels:
                        raise ValueError(f"OpenReadout trace repeats channel index {channel_index}")

                    channel_name = str(channel.get("name") or f"channel_{channel_index}")
                    channel_unit = channel.get("unit")
                    samples = channel.get("samples")
                    if not isinstance(samples, list) or len(samples) != window_count:
                        raise ValueError(
                            f"OpenReadout channel {channel_name!r} returned a sampled preview "
                            "rather than every requested XRD point"
                        )
                    try:
                        numeric_samples = [float(value) for value in samples]
                    except (TypeError, ValueError) as exc:
                        raise ValueError(
                            f"OpenReadout XRD channel {channel_name!r} contains non-numeric samples"
                        ) from exc
                    if any(not math.isfinite(value) for value in numeric_samples):
                        raise ValueError(
                            f"OpenReadout XRD channel {channel_name!r} contains non-finite samples"
                        )

                    accumulated = channel_values.get(channel_index)
                    if accumulated is None:
                        accumulated = {
                            "index": channel_index,
                            "name": channel_name,
                            "unit": channel_unit,
                            "samples": [],
                        }
                        channel_values[channel_index] = accumulated
                    elif accumulated["name"] != channel_name or accumulated.get("unit") != channel_unit:
                        raise ValueError(
                            f"OpenReadout channel {channel_index} metadata changed between trace windows"
                        )
                    accumulated["samples"].extend(numeric_samples)
                    page_channels[channel_index] = accumulated

                if selected_channel is None:
                    named = [
                        channel for channel in channels
                        if isinstance(channel, dict)
                        and str(channel.get("name", "")).strip().casefold() in {"intensity", "counts"}
                    ]
                    if len(named) == 1:
                        selected_channel = named[0]
                    elif len(channels) == 1 and isinstance(channels[0], dict):
                        selected_channel = channels[0]
                    else:
                        raise ValueError(
                            "OpenReadout XRD trace does not identify one unambiguous intensity/counts channel"
                        )
                try:
                    selected_index = int(selected_channel.get("index", 0))
                except (TypeError, ValueError) as exc:
                    raise ValueError("OpenReadout intensity channel has an invalid index") from exc
                if selected_index not in page_channels:
                    raise ValueError("OpenReadout intensity channel is missing from a later trace window")
                channel_name = str(selected_channel.get("name") or "intensity")
                first_sample += window_count


            if total_samples is None or x_first is None or x_step is None or axis_name is None:
                raise ValueError("OpenReadout returned no complete XRD trace")
            ordered_channels = [channel_values[index] for index in sorted(channel_values)]
            selected_index = int(selected_channel.get("index", 0))
            y_values = channel_values[selected_index]["samples"]
            if len(channel_values) == 0 or any(
                len(channel["samples"]) != total_samples for channel in ordered_channels
            ):
                raise ValueError("OpenReadout XRD trace assembly did not preserve every channel point")

            x_values = [x_first + index * x_step for index in range(total_samples)]
            if any(b <= a for a, b in zip(x_values, x_values[1:])):
                raise ValueError("OpenReadout XRD axis is not strictly increasing")
            wavelength = None
            trace_extra = trace_info.get("extra") if isinstance(trace_info.get("extra"), dict) else {}
            for key in ("range_wavelength_angstrom", "wavelength_angstrom"):
                value = trace_extra.get(key)
                if isinstance(value, (int, float)) and math.isfinite(value) and value > 0:
                    wavelength = float(value)
                    break

            scans.append({
                "measurement_index": 1,
                "scan_index": len(scans) + 1,
                "axis_name": axis_name,
                "axis_unit": axis_unit,
                "axis_values": x_values,
                "other_axes": {},
                "signal_name": str(selected_channel.get("name") or "intensity"),
                "signal_values": y_values,
                "channels": ordered_channels,
                "wavelength_angstrom": wavelength,
                "scan_mode": None,
                "scan_axis_metadata": axis_name,
                "metadata": {
                    "openreadout_trace_index": trace_index,
                    "openreadout_sweep_index": sweep_index,
                    "channel_name": channel_name,
                    "channel_unit": selected_channel.get("unit"),
                    "trace_info": trace_info,
                    "assurance": assurance,
                },
            })

    return {
        "schema_version": "1.0.0",
        "format_id": "openreadout_xrd",
        "source_path": str(source),
        "source_sha256": _sha256(source),
        "reader": {
            "name": "openreadout",
            "version": (info_envelope.get("tool") or {}).get("version"),
            "format": format_id or None,
            "assurance": assurance,
        },
        "reader_info": reader_info,
        "scan_count": len(scans),
        "scans": scans,
        "warnings": warnings,
        "limitations": [
            "Vendor binary decoding is delegated to the optional OpenReadout executable.",
            "Only complete regular 1-D traces are accepted; truncated previews and irregular axes are refused.",
            "The adapter does not identify phases or perform profile refinement.",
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
    elif _is_openreadout_xrd_candidate(source):
        parsed = _openreadout_xrd(source)
        scans = parsed["scans"]
        report_meta = {key: value for key, value in parsed.items() if key != "scans"}
    else:
        parsed = parse_xy(source, delimiter=delimiter, has_header=has_header,
                          x_column=x_column, y_column=y_column, skip_rows=skip_rows)
        scans = [{
            "measurement_index": 1, "scan_index": 1,
            "axis_name": parsed["x_label"], "axis_unit": None,
            "axis_values": parsed["x_values"], "signal_name": parsed["y_label"],
            "signal_values": parsed["y_values"], "wavelength_angstrom": None,
            "other_axes": {}, "metadata": {},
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

        source_channels = scan.get("channels")
        if source_channels:
            export_channels = source_channels
        else:
            export_channels = [{
                "index": 0,
                "name": signal_label,
                "unit": scan.get("signal_unit"),
                "samples": signal,
            }]

        channel_labels: list[str] = []
        seen_labels: set[str] = set()
        for channel in export_channels:
            base_label = str(channel.get("name") or f"channel_{channel.get('index', 0)}")
            label = base_label
            if label in seen_labels:
                label = f"{base_label}[{channel.get('index', len(channel_labels))}]"
            if label in seen_labels:
                raise ValueError(f"XRD scan contains duplicate channel label {label!r}")
            seen_labels.add(label)
            channel_labels.append(label)
            values = channel.get("samples")
            if not isinstance(values, list) or len(values) != len(scan["axis_values"]):
                raise ValueError(
                    f"XRD channel {base_label!r} does not contain the complete scan point count"
                )

        filename = f"scan_{index:03d}.csv"
        target = output / filename
        with target.open("w", encoding="utf-8", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(["axis_value", *channel_labels])
            for point_index, axis_value in enumerate(scan["axis_values"]):
                writer.writerow([
                    axis_value,
                    *[channel["samples"][point_index] for channel in export_channels],
                ])

        output_channel_metadata = [
            {
                "index": channel.get("index"),
                "name": channel.get("name"),
                "unit": channel.get("unit"),
                "csv_column": label,
            }
            for channel, label in zip(export_channels, channel_labels)
        ]
        output_scans.append({
            "scan_id": f"SCAN-{index:03d}",
            "measurement_index": scan["measurement_index"],
            "scan_index": scan["scan_index"],
            "axis_name": scan["axis_name"],
            "axis_unit": scan.get("axis_unit") or ("degree" if "theta" in scan["axis_name"].casefold() or "omega" in scan["axis_name"].casefold() else None),
            "signal_name": signal_label,
            "point_count": len(scan["axis_values"]),
            "channels": output_channel_metadata,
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
    x_axis_kind: str = "unknown",
) -> dict[str, Any]:
    """Detect pointwise local maxima without smoothing or global background subtraction."""
    path = Path(source).expanduser().resolve()
    if min_prominence < 0 or min_distance_points < 1 or prominence_window_points < 1:
        raise ValueError("prominence must be >=0 and point windows/distances must be positive")
    if wavelength_angstrom is not None and not (math.isfinite(wavelength_angstrom) and wavelength_angstrom > 0):
        raise ValueError("wavelength_angstrom must be finite and positive")
    if x_axis_kind not in {"unknown", "two_theta", "other"}:
        raise ValueError("x_axis_kind must be unknown, two_theta or other")
    if x_axis_kind == "two_theta" and wavelength_angstrom is not None and wavelength_angstrom <= 0:
        raise ValueError("wavelength_angstrom must be positive for d-spacing")

    parsed = parse_xy(
        path, delimiter=delimiter, has_header=has_header,
        x_column=x_column, y_column=y_column,
    )
    x, y = parsed["x_values"], parsed["y_values"]
    candidates = []
    for index in range(1, len(y) - 1):
        if not (y[index] > y[index - 1] and y[index] >= y[index + 1]):
            continue
        lo = max(0, index - prominence_window_points)
        hi = min(len(y), index + prominence_window_points + 1)
        left_min_index = min(range(lo, index + 1), key=lambda j: y[j])
        right_min_index = min(range(index, hi), key=lambda j: y[j])
        baseline = max(y[left_min_index], y[right_min_index])
        prominence = y[index] - baseline
        if min_height is not None and y[index] < min_height:
            continue
        if prominence < min_prominence or prominence <= 0:
            continue
        half_level = baseline + prominence / 2.0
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
        fwhm_x = right_cross - left_cross if left_cross is not None and right_cross is not None else None

        # Screening integral above the local trough baseline between half-height crossings.
        area_x = None
        if left_cross is not None and right_cross is not None:
            interior = [j for j in range(len(x)) if left_cross < x[j] < right_cross]
            segment_x = [left_cross] + [x[j] for j in interior] + [right_cross]
            segment_y = [half_level] + [max(baseline, y[j]) for j in interior] + [half_level]
            area_x = sum(
                (segment_x[k + 1] - segment_x[k])
                * ((segment_y[k] - baseline) + (segment_y[k + 1] - baseline)) / 2.0
                for k in range(len(segment_x) - 1)
            )

        x_position = x[index]
        d_spacing = None
        if x_axis_kind == "two_theta" and wavelength_angstrom is not None and 0 < x_position < 180:
            d_spacing = wavelength_angstrom / (2.0 * math.sin(math.radians(x_position / 2.0)))
        candidates.append({
            "point_index": index,
            "x_position": x_position,
            "x_axis_kind": x_axis_kind,
            "intensity": y[index],
            "local_baseline": baseline,
            "prominence": prominence,
            "fwhm_x": fwhm_x,
            "half_prominence_area_intensity_x": area_x,
            "d_spacing_angstrom": d_spacing,
            "left_half_height_position": left_cross,
            "right_half_height_position": right_cross,
        })

    selected = []
    for peak in sorted(candidates, key=lambda item: item["intensity"], reverse=True):
        if all(abs(peak["point_index"] - kept["point_index"]) >= min_distance_points for kept in selected):
            selected.append(peak)
    selected.sort(key=lambda item: item["x_position"])
    output = _safe_output(output_dir, path)
    peak_csv = output / "xrd_peaks.csv"
    fields = list(selected[0].keys()) if selected else [
        "point_index", "x_position", "x_axis_kind", "intensity", "local_baseline", "prominence",
        "fwhm_x", "half_prominence_area_intensity_x", "d_spacing_angstrom",
        "left_half_height_position", "right_half_height_position"
    ]
    with peak_csv.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(selected)
    config = {
        "min_height": min_height,
        "min_prominence": min_prominence,
        "min_distance_points": min_distance_points,
        "prominence_window_points": prominence_window_points,
        "wavelength_angstrom": wavelength_angstrom,
        "x_axis_kind": x_axis_kind,
        "has_header": has_header,
        "x_column": x_column,
        "y_column": y_column,
        "smoothing": "none",
        "global_background_subtraction": "none",
    }
    report = {
        "schema_version": "1.0.0",
        "analysis_run_id": "XRD-" + hashlib.sha256(
            json.dumps({"source_sha256": parsed["source_sha256"], "configuration": config},
                       sort_keys=True, default=str).encode()
        ).hexdigest()[:16],
        "operation_id": "xrd.profile",
        "operation_version": "0.1.0",
        "source_sha256": parsed["source_sha256"],
        "source_path": str(path),
        "point_count": len(x),
        "peak_count": len(selected),
        "configuration": config,
        "peaks": selected,
        "peak_table_path": "xrd_peaks.csv",
        "output_hashes": {"xrd_peaks.csv": _sha256(peak_csv)},
        "warnings": [
            "Peak detection uses raw pointwise local maxima; noise can create false peaks.",
            "Prominence and FWHM use a local trough baseline, not a fitted diffraction background.",
            "Peak areas are screening integrals over half-prominence width, not whole-profile integrated intensities.",
            "d-spacing is calculated only when x_axis_kind is explicitly two_theta and a wavelength is supplied.",
        ],
        "limitations": ["No phase identification, Rietveld refinement, crystallite-size estimation or strain analysis."],
        "status": "completed",
    }
    (output / "xrd_peak_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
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
    peaks.add_argument("--x-axis-kind", choices=["unknown", "two_theta", "other"], default="unknown")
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
        x_axis_kind=args.x_axis_kind,
    )
    print(json.dumps({"peak_count": result["peak_count"], "analysis_run_id": result["analysis_run_id"]}, ensure_ascii=False))
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
