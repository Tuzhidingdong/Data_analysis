"""Script-first EIS parsing, screening metrics and explicit Randles fitting."""
from __future__ import annotations
import argparse
import csv
import hashlib
import json
import math
import re
import uuid
from pathlib import Path
from typing import Any, Sequence

_FLOAT = re.compile(r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$")
_ALIASES = {
    "frequency": {"freq", "frequency", "freqhz", "frequencyhz", "f", "f_hz"},
    "z_real": {"zreal", "zre", "realz", "rez", "real", "zrealohm", "rezohm"},
    "z_imag": {"zimag", "zim", "imagz", "imz", "imaginary", "zimagohm", "imzohm"},
}
_FREQUENCY_FACTORS = {"Hz": 1.0, "kHz": 1e3, "mHz": 1e-3}

def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()

_UNIT_SUFFIX = re.compile(
    r"\s*(?:/|\(|\[)?\s*(?:k|m|u|µ|μ)?(?:hz|ohms?|ω)\s*(?:\)|\])?\s*$",
    re.IGNORECASE,
)


def _normalise_label(value: str) -> str:
    # Units are parsed separately from the original label. Remove only a
    # recognized trailing unit for strict role matching.
    without_unit = _UNIT_SUFFIX.sub("", value.strip())
    return re.sub(r"[^a-z0-9]+", "", without_unit.casefold())

def _detect_delimiter(lines: Sequence[str], suffix: str) -> str | None:
    if suffix.casefold() == ".dta":
        return "\t"
    sample = [line for line in lines if line.strip()][:80]
    scores = {delimiter: sum(line.count(delimiter) for line in sample) for delimiter in ("\t", ",", ";")}
    delimiter, score = max(scores.items(), key=lambda item: item[1])
    return delimiter if score else None

def _split(line: str, delimiter: str | None) -> list[str]:
    if delimiter is None:
        return line.strip().split()
    return [item.strip() for item in next(csv.reader([line], delimiter=delimiter))]

def _role_matches(label: str, role: str) -> bool:
    """Match a quantity column independently of trailing unit annotations."""
    normalized = _normalise_label(label)
    if role == "z_imag" and normalized.startswith("minus"):
        normalized = normalized[len("minus"):]
    return normalized in _ALIASES[role]


def _header_index(tokens: Sequence[str]) -> int | None:
    found = {
        role: any(_role_matches(token, role) for token in tokens)
        for role in _ALIASES
    }
    return 0 if all(found.values()) else None


def _resolve_column(spec: str | int | None, labels: Sequence[str], role: str) -> int:
    if spec is None:
        matches = [i for i, label in enumerate(labels) if _role_matches(label, role)]
        if len(matches) != 1:
            raise ValueError(f"cannot identify exactly one {role} column; supply an explicit column mapping")
        return matches[0]
    if isinstance(spec, int) or (isinstance(spec, str) and spec.strip().isdigit()):
        index = int(spec)
        if index < 0 or index >= len(labels):
            raise ValueError(f"{role} column index {index} is outside the {len(labels)} available columns")
        return index
    matches = [i for i, label in enumerate(labels) if label.strip().casefold() == str(spec).strip().casefold()]
    if len(matches) != 1:
        raise ValueError(f"{role} column {spec!r} was not found uniquely; available columns: {list(labels)}")
    return matches[0]

def _is_number(value: str) -> bool:
    if not _FLOAT.fullmatch(value.strip()):
        return False
    try:
        return math.isfinite(float(value))
    except ValueError:
        return False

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

def parse_eis(
    source: str | Path, output_dir: str | Path, *,
    frequency_column: str | int | None = None,
    z_real_column: str | int | None = None,
    z_imag_column: str | int | None = None,
    delimiter: str | None = None, has_header: bool | None = None, skip_rows: int = 0,
    frequency_unit: str = "auto", impedance_unit: str = "auto",
    imaginary_convention: str = "auto", source_artifact_id: str | None = None,
) -> dict[str, Any]:
    """Parse a headed EIS table or a headerless numeric table with explicit indices.

    negative_imaginary means the source column stores -Im(Z). Canonical
    z_imag_ohm is always the signed Im(Z). No frequency sorting or area scaling.
    """
    path = Path(source).expanduser().resolve()
    if not path.is_file():
        raise FileNotFoundError(path)
    if skip_rows < 0:
        raise ValueError("skip_rows cannot be negative")
    if frequency_unit not in {"auto", *_FREQUENCY_FACTORS}:
        raise ValueError("frequency_unit must be auto, Hz, kHz or mHz")
    impedance_factors = {"ohm": 1.0, "kohm": 1e3, "mohm": 1e-3, "uohm": 1e-6, "megohm": 1e6}
    if impedance_unit not in {"auto", *impedance_factors}:
        raise ValueError("impedance_unit must be auto, ohm, kohm, mohm, uohm or megohm")
    if imaginary_convention not in {"auto", "imaginary", "negative_imaginary"}:
        raise ValueError("imaginary_convention must be auto, imaginary or negative_imaginary")

    source_hash_before = _sha256(path)
    raw_lines = path.read_text(encoding="utf-8-sig", errors="strict").splitlines()
    if not raw_lines:
        raise ValueError("EIS input is empty")
    selected_delimiter = delimiter if delimiter is not None else _detect_delimiter(raw_lines, path.suffix)
    records = [(index + 1, line) for index, line in enumerate(raw_lines)
               if line.strip() and not line.lstrip().startswith(("#", "!"))]
    if skip_rows:
        records = records[skip_rows:]
    if not records:
        raise ValueError("no records remain after skip_rows")

    header_record_index = None
    labels: list[str] = []
    if has_header is not False:
        for position, (_, line) in enumerate(records[:1000]):
            tokens = _split(line, selected_delimiter)
            if _header_index(tokens) is not None:
                header_record_index = position
                labels = tokens
                break
        if header_record_index is None and has_header is True:
            labels = _split(records[0][1], selected_delimiter)
            header_record_index = 0
    if header_record_index is not None:
        data_records = records[header_record_index + 1:]
        header_line_number = records[header_record_index][0]
        is_header = True
    else:
        if has_header is True:
            raise ValueError("could not locate an EIS table header")
        first_data = next((i for i, (_, line) in enumerate(records)
                           if len(_split(line, selected_delimiter)) >= 3
                           and all(_is_number(x) for x in _split(line, selected_delimiter)[:3])), None)
        if first_data is None:
            raise ValueError("no numeric EIS rows found")
        first_tokens = _split(records[first_data][1], selected_delimiter)
        labels = [f"column_{i+1}" for i in range(len(first_tokens))]
        data_records = records[first_data:]
        header_line_number = None
        is_header = False

    f_index = _resolve_column(frequency_column, labels, "frequency")
    re_index = _resolve_column(z_real_column, labels, "z_real")
    im_index = _resolve_column(z_imag_column, labels, "z_imag")
    if len({f_index, re_index, im_index}) != 3:
        raise ValueError("frequency, real and imaginary columns must be distinct")

    if not is_header and imaginary_convention == "auto":
        raise ValueError("headerless EIS data requires an explicit imaginary_convention")

    selected_frequency_unit = frequency_unit
    if selected_frequency_unit == "auto":
        if not is_header:
            raise ValueError("headerless EIS data requires an explicit frequency_unit")
        frequency_label = labels[f_index]
        if re.search(r"(?<![A-Za-z])kHz\b", frequency_label):
            selected_frequency_unit = "kHz"
        elif re.search(r"(?<![A-Za-z])mHz\b", frequency_label):
            selected_frequency_unit = "mHz"
        elif re.search(r"(?<![A-Za-z])Hz\b", frequency_label, flags=re.IGNORECASE):
            selected_frequency_unit = "Hz"
        else:
            raise ValueError("frequency unit is not declared in headers; provide frequency_unit explicitly")

    source_imag_label = labels[im_index] if is_header else ""
    selected_impedance_unit = impedance_unit
    if selected_impedance_unit == "auto":
        raw_unit_labels = " ".join([labels[re_index], labels[im_index]])
        if re.search(r"(?<![A-Za-z])M(?:Ohm|\u03a9)", raw_unit_labels):
            selected_impedance_unit = "megohm"
        elif re.search(r"(?<![A-Za-z])k(?:Ohm|\u03a9)", raw_unit_labels, re.IGNORECASE):
            selected_impedance_unit = "kohm"
        elif re.search(r"(?<![A-Za-z])m(?:Ohm|\u03a9)", raw_unit_labels):
            selected_impedance_unit = "mohm"
        elif re.search(r"(?<![A-Za-z])(?:uOhm|\u00b5Ohm|\u03bcOhm|u\u03a9|\u00b5\u03a9|\u03bc\u03a9)", raw_unit_labels, re.IGNORECASE):
            selected_impedance_unit = "uohm"
        elif re.search(r"(?:Ohm|ohm|\u03a9)", raw_unit_labels):
            selected_impedance_unit = "ohm"
        else:
            raise ValueError("impedance unit is not declared in headers; provide impedance_unit explicitly")
    impedance_factor = impedance_factors[selected_impedance_unit]
    if imaginary_convention == "auto":
        if not is_header:
            raise ValueError("headerless EIS data requires an explicit imaginary_convention")
        sign_factor = -1.0 if source_imag_label.strip().startswith("-") else 1.0
        convention_used = "negative_imaginary" if sign_factor < 0 else "imaginary"
    else:
        sign_factor = -1.0 if imaginary_convention == "negative_imaginary" else 1.0
        convention_used = imaginary_convention

    rows: list[dict[str, Any]] = []
    data_started = False
    trailing_non_data_count = 0
    for line_number, line in data_records:
        tokens = _split(line, selected_delimiter)
        if len(tokens) <= max(f_index, re_index, im_index):
            if data_started:
                trailing_non_data_count += 1
            continue
        selected = [tokens[f_index], tokens[re_index], tokens[im_index]]
        if not all(_is_number(item) for item in selected):
            if data_started:
                trailing_non_data_count = len(data_records) - data_records.index((line_number, line))
                break
            continue
        data_started = True
        frequency = float(selected[0]) * _FREQUENCY_FACTORS[selected_frequency_unit]
        z_real = float(selected[1]) * impedance_factor
        z_imag = float(selected[2]) * sign_factor * impedance_factor
        if frequency <= 0:
            raise ValueError(f"frequency at source line {line_number} must be positive")
        rows.append({
            "source_row_index": len(rows) + 1, "source_line_number": line_number,
            "frequency_hz": frequency, "z_real_ohm": z_real, "z_imag_ohm": z_imag,
            "minus_z_imag_ohm": -z_imag, "z_modulus_ohm": math.hypot(z_real, z_imag),
            "phase_degree": math.degrees(math.atan2(z_imag, z_real)),
        })
    if len(rows) < 3:
        raise ValueError("at least three valid EIS frequency/complex-impedance rows are required")

    source_hash_after = _sha256(path)
    if source_hash_before != source_hash_after:
        raise RuntimeError("source file changed during EIS parsing")
    frequencies = [row["frequency_hz"] for row in rows]
    unique_frequencies = len(set(frequencies))
    monotonic_increasing = all(b > a for a, b in zip(frequencies, frequencies[1:]))
    monotonic_decreasing = all(b < a for a, b in zip(frequencies, frequencies[1:]))
    output = _safe_output(output_dir, path)
    canonical_csv = output / "eis_spectrum.csv"
    fields = ["source_row_index", "source_line_number", "frequency_hz", "z_real_ohm",
              "z_imag_ohm", "minus_z_imag_ohm", "z_modulus_ohm", "phase_degree"]
    with canonical_csv.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)

    report = {
        "schema_version": "1.0.0", "dataset_id": "EIS-" + source_hash_before[:16],
        "operation_id": "eis.parse", "source_artifact_ids": [source_artifact_id] if source_artifact_id else [],
        "source_path": str(path), "source_sha256": source_hash_before,
        "format_id": "gamry_dta" if path.suffix.casefold() == ".dta" else "generic_eis_table",
        "delimiter": selected_delimiter or "whitespace", "header_present": is_header,
        "header_line_number": header_line_number, "source_columns": labels,
        "column_mapping": {
            "frequency": {"index": f_index, "label": labels[f_index]},
            "z_real": {"index": re_index, "label": labels[re_index]},
            "z_imag": {"index": im_index, "label": labels[im_index]},
        },
        "frequency_unit_input": selected_frequency_unit, "frequency_unit_canonical": "Hz",
        "impedance_unit_input": selected_impedance_unit, "impedance_unit_canonical": "ohm",
        "imaginary_convention_input": convention_used,
        "point_count": len(rows), "frequency_min_hz": min(frequencies), "frequency_max_hz": max(frequencies),
        "unique_frequency_count": unique_frequencies,
        "duplicate_frequency_count": len(frequencies) - unique_frequencies,
        "frequency_order": "increasing" if monotonic_increasing else "decreasing" if monotonic_decreasing else "non_monotonic",
        "trailing_non_data_line_count": trailing_non_data_count,
        "warnings": [
            warning for condition, warning in [
                (unique_frequencies != len(frequencies), "Duplicate frequency values are present; no rows were removed."),
                (not monotonic_increasing and not monotonic_decreasing, "Frequency order is non-monotonic; source row order was preserved."),
                (path.suffix.casefold() == ".dta", "Gamry DTA is tab-delimited text; the header, not extension alone, defines the columns."),
                (not impedance_unit or impedance_unit.casefold() in {"unknown", "unspecified"}, "Impedance unit is unspecified; numerical values were not rescaled."),
            ] if condition
        ],
        "limitations": ["No area-specific impedance conversion, inductance correction, cable compensation or Kramers-Kronig validation is applied.",
                        "Source order is preserved; no smoothing, sorting or outlier rejection occurs."],
        "normalized_csv_path": "eis_spectrum.csv",
        "output_hashes": {"eis_spectrum.csv": _sha256(canonical_csv)}, "status": "completed",
    }
    (output / "eis_parse_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report

def analyze_eis(source: str | Path, output_dir: str | Path) -> dict[str, Any]:
    """Calculate measured Nyquist/Bode screening metrics from canonical EIS CSV."""
    path = Path(source).expanduser().resolve()
    if not path.is_file():
        raise FileNotFoundError(path)
    source_hash = _sha256(path)
    frequencies: list[float] = []
    z_real: list[float] = []
    z_imag: list[float] = []
    with path.open("r", encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        required = {"frequency_hz", "z_real_ohm", "z_imag_ohm"}
        if not reader.fieldnames or not required.issubset(reader.fieldnames):
            raise ValueError("analysis input must be a canonical eis_spectrum.csv")
        for line_number, row in enumerate(reader, start=2):
            try:
                values = [float(row[key]) for key in ("frequency_hz", "z_real_ohm", "z_imag_ohm")]
            except (TypeError, ValueError) as exc:
                raise ValueError(f"invalid numeric EIS value at canonical CSV line {line_number}") from exc
            if not all(math.isfinite(value) for value in values) or values[0] <= 0:
                raise ValueError(f"non-finite impedance or non-positive frequency at line {line_number}")
            frequencies.append(values[0])
            z_real.append(values[1])
            z_imag.append(values[2])
    if len(frequencies) < 3:
        raise ValueError("at least three EIS points are required")
    by_frequency = sorted(range(len(frequencies)), key=lambda i: frequencies[i])
    high_i, low_i = by_frequency[-1], by_frequency[0]
    candidates = [i for i, value in enumerate(z_imag) if value < 0]
    peak_index = min(candidates, key=lambda i: z_imag[i]) if candidates else None
    phase = [math.degrees(math.atan2(im, re)) for re, im in zip(z_real, z_imag)]
    modulus = [math.hypot(re, im) for re, im in zip(z_real, z_imag)]
    peak_frequency = frequencies[peak_index] if peak_index is not None else None
    tau = 1.0 / (2.0 * math.pi * peak_frequency) if peak_frequency else None
    output = _safe_output(output_dir, path)
    metrics = {
        "schema_version": "1.0.0",
        "analysis_run_id": "EIS-" + hashlib.sha256(json.dumps({"source_sha256": source_hash, "operation_id": "eis.screening_metrics"}, sort_keys=True).encode()).hexdigest()[:16],
        "operation_id": "eis.screening_metrics", "operation_version": "0.1.0",
        "source_sha256": source_hash, "point_count": len(frequencies),
        "frequency_min_hz": min(frequencies), "frequency_max_hz": max(frequencies),
        "high_frequency_point": {"frequency_hz": frequencies[high_i], "z_real_ohm": z_real[high_i], "z_imag_ohm": z_imag[high_i], "z_modulus_ohm": modulus[high_i]},
        "low_frequency_point": {"frequency_hz": frequencies[low_i], "z_real_ohm": z_real[low_i], "z_imag_ohm": z_imag[low_i], "z_modulus_ohm": modulus[low_i]},
        "most_negative_imaginary_point": None if peak_index is None else {
            "frequency_hz": peak_frequency, "z_real_ohm": z_real[peak_index], "z_imag_ohm": z_imag[peak_index],
            "minus_z_imag_ohm": -z_imag[peak_index], "phase_degree": phase[peak_index],
            "characteristic_time_constant_s": tau,
        },
        "phase_degree_range": {"minimum": min(phase), "maximum": max(phase)},
        "modulus_ohm_range": {"minimum": min(modulus), "maximum": max(modulus)},
        "warnings": [
            "High-/low-frequency values are measured endpoints, not extrapolated intercepts.",
            "The most-negative-imaginary point is a screening feature, not proof of one ideal relaxation process.",
            "No Kramers-Kronig validation, equivalent-circuit interpretation or outlier rejection is performed.",
        ],
        "status": "completed",
    }
    (output / "eis_metrics.json").write_text(json.dumps(metrics, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return metrics

def plot_eis(
    source: str | Path,
    output_dir: str | Path,
    *,
    export_mode: str = "draft",
    style_path: str | Path | None = None,
    dataset_id: str | None = None,
    sample_id: str | None = None,
    analysis_run_id: str | None = None,
    analysis_run_dir: str | Path | None = None,
    legend_mode: str | None = None,
    project_root: str | Path | None = None,
    source_artifact_id: str | None = None,
) -> dict[str, Any]:
    """Create traceable Nyquist and Bode figures through the shared Figure Engine."""
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError as exc:
        raise RuntimeError("EIS plotting requires matplotlib; install .[plotting]") from exc

    from .figure_style import default_style_path, load_style_profile, publication_style
    from .figure_plotting import (
        PaletteRegistry,
        apply_axis_metadata,
        configure_legend,
        create_fixed_figure,
        export_figure,
        resolve_figure_width,
        export_standalone_legend,
        style_axes,
    )
    from .figure_preflight import preflight_figure, write_preflight_report
    from .figure_manifest import (
        build_figure_manifest,
        compact_figure_summary,
        write_json_atomic,
    )

    path = Path(source).expanduser().resolve()
    if not path.is_file():
        raise FileNotFoundError(path)
    source_hash = _sha256(path)
    frequencies: list[float] = []
    z_real: list[float] = []
    z_imag: list[float] = []
    with path.open("r", encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        required = {"frequency_hz", "z_real_ohm", "z_imag_ohm"}
        if not reader.fieldnames or not required.issubset(reader.fieldnames):
            raise ValueError("plot input must be canonical eis_spectrum.csv")
        for line_number, row in enumerate(reader, start=2):
            try:
                frequency = float(row["frequency_hz"])
                real = float(row["z_real_ohm"])
                imaginary = float(row["z_imag_ohm"])
            except (TypeError, ValueError) as exc:
                raise ValueError(f"invalid EIS value at CSV line {line_number}") from exc
            if not all(math.isfinite(value) for value in (frequency, real, imaginary)) or frequency <= 0:
                raise ValueError(f"invalid frequency or impedance at CSV line {line_number}")
            frequencies.append(frequency)
            z_real.append(real)
            z_imag.append(imaginary)
    if len(frequencies) < 3:
        raise ValueError("at least three EIS points are required for plotting")

    output = _safe_output(output_dir, path)
    root = Path(project_root).expanduser().resolve() if project_root else output.parent.resolve()
    root.mkdir(parents=True, exist_ok=True)
    from .register import register_inputs
    from .artifact_store import load_artifact_record, register_derived_artifact, resolve_artifact_path
    from .figure_source_data import artifact_summary, write_source_data_csv
    from .dft_provenance import create_dft_analysis_run_from_project

    if source_artifact_id is None:
        intake = register_inputs(root, path, source_class="computational_output")
        candidate_ids = list(intake.get("artifact_ids") or [])
        matching_ids = []
        for candidate_id in candidate_ids:
            candidate_record = load_artifact_record(root, str(candidate_id))
            if str(candidate_record.get("sha256", "")).lower() == source_hash.lower():
                matching_ids.append(str(candidate_id))
        if len(matching_ids) != 1:
            raise ValueError("EIS plot input could not be resolved to one newly registered source Artifact")
        source_artifact_id = matching_ids[0]
    source_record = load_artifact_record(root, source_artifact_id)
    source_verified_path = resolve_artifact_path(root, source_artifact_id)
    if (
        str(source_record.get("sha256", "")).lower() != source_hash.lower()
        or _sha256(source_verified_path).lower() != source_hash.lower()
    ):
        raise ValueError("EIS plot source Artifact does not match the canonical input file SHA-256")
    source_data_descriptors: list[dict[str, Any]] = []
    figure_artifact_descriptors: list[dict[str, Any]] = []
    style_profile_path = Path(style_path).expanduser().resolve() if style_path else default_style_path()
    profile = load_style_profile(style_profile_path)
    heights = profile["canvas"]["default_heights_cm"]
    canvas_decisions: dict[str, dict[str, Any]] = {}
    nyquist_height_cm = float(heights["single_panel"])
    bode_height_cm = float(heights["two_panel"])
    run_id = analysis_run_id or (
        "EISRUN-" + hashlib.sha256(json.dumps({
            "source_sha256": source_hash,
            "operation_id": "eis.plot",
            "style_profile_sha256": _sha256(style_profile_path),
        }, sort_keys=True).encode()).hexdigest()[:16]
    )
    resolved_dataset_id = dataset_id or ("EIS-" + source_hash[:16])
    resolved_sample_id = sample_id or resolved_dataset_id
    run_directory = Path(analysis_run_dir).expanduser().resolve() if analysis_run_dir else output / "analysis_run"
    palette_path = run_directory / "palette_registry.json"
    palette = PaletteRegistry(palette_path, run_id, profile["palette"]["categorical"])
    line_color = palette.color_for(resolved_sample_id)
    order = sorted(range(len(frequencies)), key=lambda index: frequencies[index])
    sorted_frequency = [frequencies[index] for index in order]
    sorted_modulus = [
        math.hypot(z_real[index], z_imag[index]) for index in order
    ]
    sorted_phase = [
        math.degrees(math.atan2(z_imag[index], z_real[index])) for index in order
    ]

    figure_summaries: list[dict[str, Any]] = []
    all_plot_files: list[str] = []
    issue_messages: list[str] = []
    overall_status = "PASS"

    figure_specs = [
        {
            "figure_id": f"{run_id}-NYQUIST",
            "name": "nyquist",
            "default_legend_mode": "none",
            "height_cm": nyquist_height_cm,
            "axis_metadata": [{
                "x": {"label": "Z'", "unit": "Ω"},
                "y": {"label": "−Z''", "unit": "Ω"},
            }],
        },
        {
            "figure_id": f"{run_id}-BODE",
            "name": "bode",
            "default_legend_mode": "none",
            "height_cm": bode_height_cm,
            "axis_metadata": [
                {
                    "x": {"label": "Frequency", "unit": "Hz", "display_label": False},
                    "y": {"label": "|Z|", "unit": "Ω"},
                },
                {
                    "x": {"label": "Frequency", "unit": "Hz"},
                    "y": {"label": "Phase", "unit": "°"},
                },
            ],
        },
    ]

    with publication_style(profile) as font_info:
        for spec in figure_specs:
            selected_legend_mode = (
                legend_mode
                or spec.get("default_legend_mode")
                or profile["legend"]["default_mode"]
            )
            axis_label_bases = [
                axis.get(dimension, {}).get("label", axis.get(dimension, {}).get("quantity", ""))
                for axis in spec["axis_metadata"]
                for dimension in ("x", "y")
            ]
            width_decision = resolve_figure_width(
                profile,
                width_class="auto",
                series_count=1,
                panel_count=len(spec["axis_metadata"]),
                legend_mode=selected_legend_mode,
                axis_labels=axis_label_bases,
                annotation_count=0,
            )
            width_cm = float(width_decision["width_cm"])
            canvas_decisions[spec["name"]] = {
                "width_class": width_decision["width_class"],
                "width_cm": width_cm,
                "height_cm": float(spec["height_cm"]),
                "selection_reason": width_decision["selection_reason"],
            }
            figure_directory = output / spec["name"]
            figure_directory.mkdir(parents=True, exist_ok=True)
            if spec["name"] == "nyquist":
                fig, axis = create_fixed_figure(
                    width_cm, spec["height_cm"], profile,
                    width_decision=width_decision,
                )
                axes = [axis]
                axis.plot(
                    z_real,
                    [-value for value in z_imag],
                    color=line_color,
                    linewidth=float(profile["rendering"]["line_width_pt"]),
                    marker="o",
                    markersize=float(profile["rendering"]["marker_size_pt"]),
                    label=resolved_sample_id,
                )
                axis.set_aspect("equal", adjustable="datalim")
            else:
                fig, axes_array = create_fixed_figure(
                    width_cm, spec["height_cm"], profile,
                    nrows=2, ncols=1, sharex=True,
                    width_decision=width_decision,
                )
                axes = list(axes_array)
                axes[0].loglog(
                    sorted_frequency,
                    sorted_modulus,
                    color=line_color,
                    linewidth=float(profile["rendering"]["line_width_pt"]),
                    marker="o",
                    markersize=float(profile["rendering"]["marker_size_pt"]),
                    label=resolved_sample_id,
                )
                axes[1].semilogx(
                    sorted_frequency,
                    sorted_phase,
                    color=line_color,
                    linewidth=float(profile["rendering"]["line_width_pt"]),
                    marker="o",
                    markersize=float(profile["rendering"]["marker_size_pt"]),
                    label=resolved_sample_id,
                )
            apply_axis_metadata(axes, spec["axis_metadata"])
            style_axes(axes, profile)
            handles, labels = configure_legend(axes, selected_legend_mode, profile)
            if selected_legend_mode == "standalone":
                legend_paths = export_standalone_legend(
                    handles, labels, figure_directory, "legend", profile, mode=export_mode
                )
                all_plot_files.extend(
                    str(Path(item).relative_to(output)) for item in legend_paths
                )

            output_stem = figure_directory / "figure"
            outputs = export_figure(fig, output_stem, profile, mode=export_mode)
            dynamic_preflight = preflight_figure(
                fig,
                axes,
                outputs,
                profile,
                axis_metadata=spec["axis_metadata"],
                font_info=font_info,
                export_mode=export_mode,
            )
            preflight_path = write_preflight_report(
                figure_directory / "preflight_report.json", dynamic_preflight
            )
            plot_plan = {
                "preset_id": f"eis.{spec['name']}.v1",
                "sample_id": resolved_sample_id,
                "legend_mode": selected_legend_mode,
                "width_class": width_decision["width_class"],
                "width_cm": width_decision["width_cm"],
                "width_selection_reason": width_decision["selection_reason"],
                "frequency_display_order": "increasing" if spec["name"] == "bode" else "source_order",
                "transformations": (
                    ["sort by increasing frequency for display"]
                    if spec["name"] == "bode" else ["plot -Im(Z); preserve canonical source values"]
                ),
            }
            assumptions = [
                "Nyquist ordinate displays -Im(Z); canonical signed Im(Z) values are unchanged.",
                "Bode curves are displayed in increasing frequency order; canonical CSV acquisition order is unchanged.",
                "No smoothing, outlier removal, background correction, inductance correction or equivalent-circuit overlay is applied.",
            ]
            manifest = build_figure_manifest(
                figure_id=spec["figure_id"],
                operation_id="eis.plot",
                operation_version="1.0.0",
                source_path=path,
                dataset_id=resolved_dataset_id,
                analysis_run_id=run_id,
                plot_plan=plot_plan,
                axis_metadata=spec["axis_metadata"],
                style_profile=profile,
                style_profile_path=style_profile_path,
                figure_size_cm=(width_cm, spec["height_cm"]),
                export_mode=export_mode,
                outputs=outputs,
                preflight_report=dynamic_preflight,
                font_info=font_info,
                warnings=[
                    item["message"] for item in dynamic_preflight["issues"]
                ],
                assumptions=assumptions,
            )
            if spec["name"] == "nyquist":
                source_columns = {
                    "Z_real_ohm": list(z_real),
                    "minus_Z_imag_ohm": [-value for value in z_imag],
                }
                source_units = {"Z_real_ohm": "ohm", "minus_Z_imag_ohm": "ohm"}
            else:
                source_columns = {
                    "frequency_hz": list(sorted_frequency),
                    "impedance_modulus_ohm": list(sorted_modulus),
                    "phase_degree": list(sorted_phase),
                }
                source_units = {
                    "frequency_hz": "Hz",
                    "impedance_modulus_ohm": "ohm",
                    "phase_degree": "degree",
                }
            source_data_path = (
                root / "data" / "derived" / "eis_source_data"
                / f"{run_id}_{spec['name']}_{uuid.uuid4().hex[:8]}_source_data.csv"
            )
            source_descriptor = write_source_data_csv(
                root,
                source_data_path,
                columns=source_columns,
                units=source_units,
                source_artifact_ids=[source_artifact_id],
                operation_id="eis.plot",
                operation_version="1.0.0",
                provenance={
                    "figure_id": spec["figure_id"],
                    "figure_name": spec["name"],
                    "plot_arrays": "exact_arrays_passed_to_matplotlib",
                    "display_transform": (
                        "Y = -Im(Z); source acquisition order retained"
                        if spec["name"] == "nyquist"
                        else "frequency sorted ascending; modulus and phase from canonical source values"
                    ),
                },
            )
            source_data_descriptors.append(source_descriptor)
            source_data_link = {
                "source_data_artifact_id": source_descriptor["artifact_id"],
                "source_data_sha256": source_descriptor["sha256"],
                "source_data_path": source_descriptor["relative_path"],
            }
            figure_artifact_summaries = []
            for extension, output_record in outputs.items():
                figure_path = Path(output_record["path"]).resolve()
                format_id = {
                    "png": "png_image",
                    "tiff": "tiff_image",
                    "svg": "svg_document",
                }.get(extension)
                if format_id is None:
                    continue
                # Artifact Store only registers files already persisted under
                # project data/derived. Keep the user-facing publication export
                # in its requested directory and register a byte-identical copy.
                from shutil import copy2
                figure_artifact_path = (
                    root / "data" / "derived" / "eis_figures"
                    / f"{run_id}_{spec['name']}_{uuid.uuid4().hex[:8]}{figure_path.suffix}"
                )
                figure_artifact_path.parent.mkdir(parents=True, exist_ok=True)
                copy2(figure_path, figure_artifact_path)
                figure_descriptor = register_derived_artifact(
                    root,
                    figure_artifact_path,
                    source_artifact_ids=[source_artifact_id],
                    format_id=format_id,
                    source_class="manuscript_asset",
                    parser_id="data_analysis.eis.plot",
                    parser_version="1.0.0",
                    provenance={
                        "operation_id": "eis.plot",
                        "figure_id": spec["figure_id"],
                        "figure_name": spec["name"],
                        "source_data_artifact_id": source_descriptor["artifact_id"],
                        "source_data_sha256": source_descriptor["sha256"],
                        "export_dpi": output_record.get("dpi"),
                    },
                    parse_status="not_attempted",
                    parse_assurance="not_applicable",
                    quality_status="not_assessed",
                    analysis_eligibility="not_assessed",
                    use_status="undecided",
                )
                figure_artifact_descriptors.append(figure_descriptor)
                figure_artifact_summaries.append(artifact_summary(figure_descriptor))
            source_data_link["figure_artifacts"] = figure_artifact_summaries
            manifest["source_data"] = source_data_link
            manifest["source_data_contract"] = "plot_input_arrays_v1"
            manifest_path = write_json_atomic(
                figure_directory / "figure_manifest.json", manifest
            )
            summary = compact_figure_summary(
                spec["figure_id"],
                outputs["tiff"]["path"],
                manifest_path,
                preflight_path,
                dynamic_preflight,
            )
            figure_summaries.append({**summary, **source_data_link})
            for extension, record in outputs.items():
                relative = str(Path(record["path"]).relative_to(output))
                all_plot_files.append(Path(relative).as_posix())
            if dynamic_preflight["status"] == "FAIL":
                overall_status = "FAIL"
            elif dynamic_preflight["status"] == "WARN" and overall_status == "PASS":
                overall_status = "WARN"
            issue_messages.extend(
                item["message"] for item in dynamic_preflight["issues"]
            )
            plt.close(fig)

    output_hashes = {
        filename: _sha256(output / filename)
        for filename in all_plot_files
        if (output / filename).is_file()
    }
    report = {
        "schema_version": "1.0.0",
        "analysis_run_id": run_id,
        "operation_id": "eis.plot",
        "operation_version": "1.0.0",
        "source_path": str(path),
        "source_sha256": source_hash,
        "dataset_id": resolved_dataset_id,
        "sample_id": resolved_sample_id,
        "point_count": len(frequencies),
        "export_mode": export_mode,
        "style_profile": {
            "profile_id": profile["profile_id"],
            "profile_version": profile["profile_version"],
            "path": str(style_profile_path),
            "sha256": _sha256(style_profile_path),
        },
        "physical_canvases": canvas_decisions,
        "plot_files": all_plot_files,
        "output_hashes": output_hashes,
        "figure_summaries": figure_summaries,
        "warnings": issue_messages,
        "status": overall_status,
    }
    analysis = create_dft_analysis_run_from_project(
        project_root=str(root),
        input_artifact_ids=[source_artifact_id],
        output_artifacts=[*figure_artifact_descriptors, *source_data_descriptors],
        operation_id="eis.plot",
        operation_version="1.0.0",
        parameters={
            "analysis_run_id": run_id,
            "source_sha256": source_hash,
            "source_data_artifact_ids": [item["artifact_id"] for item in source_data_descriptors],
        },
        software={"data-analysis": "0.3.0", "matplotlib": matplotlib.__version__},
        parser_id="data_analysis.figure_source_data",
        parser_version="1.0.0",
        status="completed",
        qc_status="not_assessed",
    )
    report["figure_artifacts"] = [artifact_summary(item) for item in figure_artifact_descriptors]
    report["source_data_artifacts"] = [artifact_summary(item) for item in source_data_descriptors]
    report["source_artifact_id"] = source_artifact_id
    report["provenance_analysis_run_id"] = analysis["analysis_run"]["analysis_run_id"]
    report["analysis_run_path"] = analysis["record_path"]
    write_json_atomic(output / "eis_plot_report.json", report)
    return {
        "schema_version": report["schema_version"],
        "analysis_run_id": run_id,
        "operation_id": "eis.plot",
        "point_count": len(frequencies),
        "plot_files": all_plot_files,
        "figure_summaries": figure_summaries,
        "report_path": str(output / "eis_plot_report.json"),
        "status": overall_status,
        "outputs": [
            artifact_summary(item) for item in [*figure_artifact_descriptors, *source_data_descriptors]
        ],
        "figure_artifacts": [artifact_summary(item) for item in figure_artifact_descriptors],
        "source_data_artifacts": [artifact_summary(item) for item in source_data_descriptors],
        "source_artifact_id": source_artifact_id,
        "provenance_analysis_run_id": analysis["analysis_run"]["analysis_run_id"],
        "analysis_run_path": analysis["record_path"],
        "evidence": {
            "figure_artifact_ids": [item["artifact_id"] for item in figure_artifact_descriptors],
            "source_data_artifact_ids": [item["artifact_id"] for item in source_data_descriptors],
            "source_data_sha256": [item["sha256"] for item in source_data_descriptors],
            "figure_source_data_links": [
                {
                    "figure_id": item["figure_id"],
                    "figure_artifacts": item["figure_artifacts"],
                    "source_data_artifact_id": item["source_data_artifact_id"],
                    "source_data_sha256": item["source_data_sha256"],
                }
                for item in figure_summaries
            ],
            "source_artifact_id": source_artifact_id,
            "analysis_run_id": analysis["analysis_run"]["analysis_run_id"],
        },
    }


def fit_randles(
    source: str | Path, output_dir: str | Path, *, circuit: str,
    initial_guess: dict[str, float], weighting: str = "uniform",
) -> dict[str, Any]:
    """Fit an explicitly selected Rs-(Rct||Cdl/CPE) model using optional SciPy.

    The circuit and initial parameter values must come from the user. No model
    selection or automatic circuit recommendation is performed.
    """
    if circuit not in {"randles_rc", "randles_cpe"}:
        raise ValueError("supported explicit circuits are randles_rc and randles_cpe")
    if weighting not in {"uniform", "modulus"}:
        raise ValueError("weighting must be uniform or modulus")
    required = {"Rs", "Rct", "Cdl"} if circuit == "randles_rc" else {"Rs", "Rct", "Q", "alpha"}
    if set(initial_guess) != required:
        raise ValueError(f"{circuit} initial_guess must contain exactly {sorted(required)}")
    if any(not math.isfinite(float(value)) for value in initial_guess.values()):
        raise ValueError("all initial guesses must be finite")
    for key, value in initial_guess.items():
        if key != "alpha" and float(value) <= 0:
            raise ValueError(f"initial guess {key} must be positive")
    if circuit == "randles_cpe" and not 0 < float(initial_guess["alpha"]) <= 1:
        raise ValueError("CPE alpha initial guess must be in (0, 1]")
    try:
        import numpy as np
        from scipy.optimize import least_squares
    except ImportError as exc:
        raise RuntimeError("Randles fitting requires optional EIS dependencies: pip install .[eis]") from exc

    path = Path(source).expanduser().resolve()
    if not path.is_file():
        raise FileNotFoundError(path)
    f_values = []
    z_values = []
    with path.open("r", encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        required_columns = {"frequency_hz", "z_real_ohm", "z_imag_ohm"}
        if not reader.fieldnames or not required_columns.issubset(reader.fieldnames):
            raise ValueError("fit input must be canonical eis_spectrum.csv")
        for row in reader:
            frequency = float(row["frequency_hz"])
            impedance = complex(float(row["z_real_ohm"]), float(row["z_imag_ohm"]))
            if not math.isfinite(frequency) or frequency <= 0 or not math.isfinite(impedance.real) or not math.isfinite(impedance.imag):
                raise ValueError("fit input contains invalid frequencies or impedance")
            f_values.append(frequency)
            z_values.append(impedance)
    if len(f_values) < 6:
        raise ValueError("at least six EIS points are required for fitting")
    f = np.asarray(f_values, dtype=float)
    z = np.asarray(z_values, dtype=complex)
    keys = ["Rs", "Rct", "Cdl"] if circuit == "randles_rc" else ["Rs", "Rct", "Q", "alpha"]
    x0 = [math.log10(float(initial_guess[key])) for key in keys if key != "alpha"]
    if circuit == "randles_cpe":
        x0.append(float(initial_guess["alpha"]))
    x0 = np.asarray(x0, dtype=float)

    def unpack(parameters):
        result = {}
        cursor = 0
        for key in keys:
            if key == "alpha":
                result[key] = float(parameters[cursor])
                cursor += 1
            else:
                result[key] = float(10.0 ** parameters[cursor])
                cursor += 1
        return result

    def predict(parameters):
        p = unpack(parameters)
        omega = 2.0 * np.pi * f
        exponent = 1.0 if circuit == "randles_rc" else p["alpha"]
        q = p["Cdl"] if circuit == "randles_rc" else p["Q"]
        z_element = 1.0 / (q * (1j * omega) ** exponent)
        z_parallel = 1.0 / (1.0 / p["Rct"] + 1.0 / z_element)
        return p["Rs"] + z_parallel

    scale = np.maximum(np.abs(z), np.finfo(float).tiny) if weighting == "modulus" else np.ones(len(z))
    def residual(parameters):
        delta = (predict(parameters) - z) / scale
        return np.concatenate([delta.real, delta.imag])
    lower = [-12.0] * len(x0)
    upper = [12.0] * len(x0)
    if circuit == "randles_cpe":
        lower[-1], upper[-1] = 1e-4, 1.0
    result = least_squares(residual, x0, bounds=(lower, upper), x_scale="jac", max_nfev=20000)
    fitted = unpack(result.x)
    predicted = predict(result.x)
    difference = predicted - z
    rmse = float(np.sqrt(np.mean(np.abs(difference) ** 2)))
    errors: dict[str, float | None] = {key: None for key in keys}
    covariance_warning = None
    try:
        dof = max(1, len(result.fun) - len(result.x))
        covariance = np.linalg.inv(result.jac.T @ result.jac) * (2.0 * result.cost / dof)
        for index, key in enumerate(keys):
            derivative = 1.0 if key == "alpha" else math.log(10.0) * fitted[key]
            variance = float(covariance[index, index])
            errors[key] = derivative * math.sqrt(max(variance, 0.0)) if variance >= 0 else None
    except (ValueError, np.linalg.LinAlgError):
        covariance_warning = "Parameter covariance could not be estimated reliably from the local Jacobian."

    output = _safe_output(output_dir, path)
    fit_csv = output / "eis_fit.csv"
    with fit_csv.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["frequency_hz", "z_real_measured_ohm", "z_imag_measured_ohm",
                         "z_real_fitted_ohm", "z_imag_fitted_ohm", "residual_modulus_ohm"])
        for frequency, observed, fitted_value, delta in zip(f, z, predicted, difference):
            writer.writerow([frequency, observed.real, observed.imag, fitted_value.real, fitted_value.imag, abs(delta)])
    report = {
        "schema_version": "1.0.0",
        "analysis_run_id": "EISFIT-" + hashlib.sha256(json.dumps({
            "source_sha256": _sha256(path), "circuit": circuit, "initial_guess": initial_guess, "weighting": weighting,
        }, sort_keys=True).encode()).hexdigest()[:16],
        "operation_id": "eis.equivalent_circuit_fit", "operation_version": "0.1.0",
        "source_sha256": _sha256(path), "circuit": circuit,
        "circuit_equation": "Rs + (Rct parallel Cdl)" if circuit == "randles_rc" else "Rs + (Rct parallel CPE)",
        "initial_guess": initial_guess, "fitted_parameters": fitted,
        "parameter_standard_errors_approximate": errors, "weighting": weighting,
        "success": bool(result.success), "optimizer_message": str(result.message),
        "function_evaluations": int(result.nfev), "rmse_complex_ohm": rmse,
        "fit_csv_path": "eis_fit.csv", "output_hashes": {"eis_fit.csv": _sha256(fit_csv)},
        "warnings": [
            "The circuit topology was supplied by the user; fit quality does not establish that this circuit is physically unique.",
            "Equivalent-circuit parameters can be correlated and depend on frequency range, weighting and initial values.",
            "Approximate parameter errors come from local Jacobian covariance and may be unreliable for ill-conditioned fits.",
        ] + ([covariance_warning] if covariance_warning else []),
        "status": "completed" if result.success else "partial",
    }
    (output / "eis_fit_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report

def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    parse = sub.add_parser("parse", help="parse generic or Gamry DTA EIS tables")
    parse.add_argument("--input", required=True, type=Path)
    parse.add_argument("--output-dir", required=True, type=Path)
    parse.add_argument("--frequency-column")
    parse.add_argument("--z-real-column")
    parse.add_argument("--z-imag-column")
    parse.add_argument("--delimiter", choices=["tab", "comma", "semicolon", "whitespace"])
    parse.add_argument("--has-header", choices=["yes", "no", "auto"], default="auto")
    parse.add_argument("--skip-rows", type=int, default=0)
    parse.add_argument("--frequency-unit", choices=["auto", "Hz", "kHz", "mHz"], default="auto")
    parse.add_argument("--impedance-unit", choices=["auto", "ohm", "kohm", "mohm", "uohm", "megohm"], default="auto")
    parse.add_argument("--imaginary-convention", choices=["auto", "imaginary", "negative_imaginary"], default="auto")
    metrics = sub.add_parser("metrics", help="calculate Nyquist/Bode screening metrics")
    metrics.add_argument("--input", required=True, type=Path)
    metrics.add_argument("--output-dir", required=True, type=Path)
    plot = sub.add_parser("plot", help="create Nyquist and Bode plots")
    plot.add_argument("--input", required=True, type=Path)
    plot.add_argument("--output-dir", required=True, type=Path)
    plot.add_argument("--export-mode", choices=["draft", "publication"], default="draft")
    plot.add_argument("--style-profile", type=Path)
    plot.add_argument("--dataset-id")
    plot.add_argument("--sample-id")
    plot.add_argument("--analysis-run-id")
    plot.add_argument("--analysis-run-dir", type=Path)
    plot.add_argument("--legend-mode", choices=["inside", "none", "standalone"])
    fit = sub.add_parser("fit", help="fit an explicitly selected Randles circuit")
    fit.add_argument("--input", required=True, type=Path)
    fit.add_argument("--output-dir", required=True, type=Path)
    fit.add_argument("--circuit", choices=["randles_rc", "randles_cpe"], required=True)
    fit.add_argument("--initial-guess-json", required=True, type=Path)
    fit.add_argument("--weighting", choices=["uniform", "modulus"], default="uniform")
    args = parser.parse_args()
    if args.command == "parse":
        delimiter = {"tab": "\t", "comma": ",", "semicolon": ";", "whitespace": None}.get(args.delimiter)
        result = parse_eis(args.input, args.output_dir, frequency_column=args.frequency_column,
            z_real_column=args.z_real_column, z_imag_column=args.z_imag_column, delimiter=delimiter,
            has_header=None if args.has_header == "auto" else args.has_header == "yes",
            skip_rows=args.skip_rows, frequency_unit=args.frequency_unit, impedance_unit=args.impedance_unit,
            imaginary_convention=args.imaginary_convention)
        print(json.dumps({"dataset_id": result["dataset_id"], "point_count": result["point_count"]}, ensure_ascii=False))
        return 0
    if args.command == "metrics":
        result = analyze_eis(args.input, args.output_dir)
        print(json.dumps({"analysis_run_id": result["analysis_run_id"], "point_count": result["point_count"]}, ensure_ascii=False))
        return 0
    if args.command == "plot":
        result = plot_eis(
            args.input, args.output_dir, export_mode=args.export_mode,
            style_path=args.style_profile, dataset_id=args.dataset_id,
            sample_id=args.sample_id, analysis_run_id=args.analysis_run_id,
            analysis_run_dir=args.analysis_run_dir, legend_mode=args.legend_mode,
        )
        response = {
            "analysis_run_id": result["analysis_run_id"],
            "status": result["status"],
            "figures": result["figure_summaries"],
            "source_data_artifacts": result["source_data_artifacts"],
            "evidence": result["evidence"],
            "analysis_run_path": result["analysis_run_path"],
            "report_path": result["report_path"],
        }
        print(json.dumps(response, ensure_ascii=False))
        return 2 if result["status"] == "FAIL" else 0
    guess = json.loads(args.initial_guess_json.read_text(encoding="utf-8"))
    if not isinstance(guess, dict):
        parser.error("initial guess JSON must be an object")
    result = fit_randles(args.input, args.output_dir, circuit=args.circuit, initial_guess=guess, weighting=args.weighting)
    print(json.dumps({"analysis_run_id": result["analysis_run_id"], "success": result["success"]}, ensure_ascii=False))
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
