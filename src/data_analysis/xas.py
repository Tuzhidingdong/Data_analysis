"""XDI parsing and explicit-window XANES edge-jump normalization."""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import re
from pathlib import Path
from typing import Any, Sequence

FLOAT_RE = re.compile(r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$")

def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()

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

def parse_xdi(path: str | Path) -> dict[str, Any]:
    """Parse one XDI spectrum, retaining metadata and labelled numeric columns."""
    source = Path(path).expanduser().resolve()
    if not source.is_file():
        raise FileNotFoundError(source)
    source_hash = _sha256(source)
    metadata: dict[str, str] = {}
    comments: list[str] = []
    rows: list[list[float]] = []
    column_labels: list[str] = []
    in_comments = False
    in_data = False
    version = None
    expected_columns = None

    with source.open("r", encoding="utf-8-sig", errors="strict") as stream:
        for line_number, raw in enumerate(stream, start=1):
            line = raw.strip()
            if not line:
                continue
            if not in_data:
                if not line.startswith("#"):
                    raise ValueError(f"XDI line {line_number} appears before the data divider")
                content = line[1:].strip()
                if content.startswith("XDI/"):
                    version = content.split()[0]
                elif content.startswith("///"):
                    in_comments = True
                elif content.startswith("---"):
                    in_comments = False
                    in_data = True
                elif ":" in content and not in_comments:
                    key, value = content.split(":", 1)
                    metadata[key.strip()] = value.strip()
                elif in_comments:
                    comments.append(content)
                elif content and not column_labels:
                    # The last hash-prefixed line before numeric data commonly
                    # repeats plain column labels (e.g. "# energy mu i0").
                    tokens = content.split()
                    if tokens and all(re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.-]*", token) for token in tokens):
                        column_labels = tokens
                continue

            if line.startswith("#"):
                content = line[1:].strip()
                if content and not column_labels:
                    column_labels = content.split()
                continue
            tokens = line.split()
            if expected_columns is None:
                expected_columns = len(tokens)
                if expected_columns < 2:
                    raise ValueError("XDI table must contain at least two columns")
            if len(tokens) != expected_columns:
                raise ValueError(f"XDI data row {line_number} has {len(tokens)} values, expected {expected_columns}")
            if not all(FLOAT_RE.fullmatch(token) for token in tokens):
                raise ValueError(f"XDI data row {line_number} contains a non-numeric value")
            row = [float(token) for token in tokens]
            if not all(math.isfinite(value) for value in row):
                raise ValueError(f"XDI data row {line_number} contains non-finite values")
            rows.append(row)

    if version is None:
        raise ValueError("XDI version header (# XDI/...) is missing")
    if not in_data:
        raise ValueError("XDI data divider (#---) is missing")
    if len(rows) < 2 or expected_columns is None:
        raise ValueError("XDI file contains fewer than two numeric rows")
    if not column_labels:
        for index in range(1, expected_columns + 1):
            column_meta = metadata.get(f"Column.{index}", "")
            if column_meta:
                column_labels.append(column_meta.split()[0])
            else:
                column_labels.append(f"column_{index}")
    if len(column_labels) != expected_columns:
        raise ValueError(f"XDI column label count ({len(column_labels)}) does not match numeric columns ({expected_columns})")
    if len(set(column_labels)) != len(column_labels):
        raise ValueError("XDI column labels are not unique")
    if any(b[0] <= a[0] for a, b in zip(rows, rows[1:])):
        raise ValueError("XDI abscissa must be strictly increasing; automatic sorting is not performed")

    return {
        "schema_version": "1.0.0",
        "format_id": "xdi",
        "xdi_version": version,
        "source_path": str(source),
        "source_sha256": source_hash,
        "metadata": metadata,
        "comments": comments,
        "column_labels": column_labels,
        "row_count": len(rows),
        "columns": {name: [row[index] for row in rows] for index, name in enumerate(column_labels)},
        "warnings": [
            warning for condition, warning in [
                (not any(key.casefold() == "element.symbol" for key in metadata), "XDI Element.symbol metadata is missing."),
                (not any(key.casefold() == "element.edge" for key in metadata), "XDI Element.edge metadata is missing."),
                (not any(key.casefold() == "column.1" for key in metadata), "XDI Column.1 energy-axis metadata is missing."),
            ] if condition
        ],
    }

def write_xdi_outputs(path: str | Path, output_dir: str | Path) -> dict[str, Any]:
    source = Path(path).expanduser().resolve()
    output = _safe_output(output_dir, source)
    parsed = parse_xdi(source)
    csv_path = output / "spectrum.csv"
    labels = parsed["column_labels"]
    with csv_path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(labels)
        writer.writerows(zip(*(parsed["columns"][label] for label in labels)))
    summary = {key: value for key, value in parsed.items() if key != "columns"}
    summary["spectrum_csv_path"] = "spectrum.csv"
    summary["output_hashes"] = {"spectrum.csv": _sha256(csv_path)}
    (output / "xdi_metadata.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return summary

def _linear_fit(x: Sequence[float], y: Sequence[float]) -> tuple[float, float]:
    if len(x) != len(y) or len(x) < 3:
        raise ValueError("each normalization window must contain at least three points")
    x_mean = sum(x) / len(x)
    y_mean = sum(y) / len(y)
    denominator = sum((value - x_mean) ** 2 for value in x)
    if denominator <= 0:
        raise ValueError("normalization window has no energy range")
    slope = sum((xv - x_mean) * (yv - y_mean) for xv, yv in zip(x, y)) / denominator
    intercept = y_mean - slope * x_mean
    return slope, intercept

def _fit_value(fit: tuple[float, float], energy: float) -> float:
    return fit[0] * energy + fit[1]

def normalize_xanes(
    source: str | Path,
    output_dir: str | Path,
    *,
    energy_column: str,
    mu_column: str,
    pre_edge_range: tuple[float, float],
    post_edge_range: tuple[float, float],
    edge_search_range: tuple[float, float] | None = None,
    edge_energy: float | None = None,
    energy_unit: str = "eV",
    minimum_edge_step: float = 1e-12,
) -> dict[str, Any]:
    """Apply linear pre/post-edge edge-jump normalization with explicit windows.

    Fitting ranges and edge_energy are always specified in eV. Input values
    are converted from energy_unit to eV before fits and output.
    """
    source_path = Path(source).expanduser().resolve()
    if energy_unit not in {"eV", "keV"}:
        raise ValueError("energy_unit must be eV or keV")
    energy_factor = 1000.0 if energy_unit == "keV" else 1.0
    if not source_path.is_file():
        raise FileNotFoundError(source_path)
    if edge_energy is None and edge_search_range is None:
        raise ValueError("provide an explicit edge_energy or edge_search_range")
    if edge_energy is not None and not math.isfinite(edge_energy):
        raise ValueError("edge_energy must be finite")
    if pre_edge_range[0] >= pre_edge_range[1] or post_edge_range[0] >= post_edge_range[1]:
        raise ValueError("normalization windows must have increasing bounds")
    if pre_edge_range[1] >= post_edge_range[0]:
        raise ValueError("pre-edge and post-edge windows must not overlap or be reversed")

    source_hash = _sha256(source_path)
    with source_path.open("r", encoding="utf-8-sig", errors="strict", newline="") as stream:
        reader = csv.DictReader(stream)
        if not reader.fieldnames:
            raise ValueError("input CSV has no header")
        if energy_column not in reader.fieldnames or mu_column not in reader.fieldnames:
            raise ValueError(f"required energy/mu columns not found; available: {reader.fieldnames}")
        energy, mu = [], []
        for row_index, row in enumerate(reader, start=2):
            try:
                e, value = float(row[energy_column]), float(row[mu_column])
            except (TypeError, ValueError) as exc:
                raise ValueError(f"invalid numeric value at CSV row {row_index}") from exc
            if not math.isfinite(e) or not math.isfinite(value):
                raise ValueError(f"non-finite energy or mu at CSV row {row_index}")
            energy.append(e * energy_factor)
            mu.append(value)
    if len(energy) < 6:
        raise ValueError("at least six XANES points are required")
    if any(b <= a for a, b in zip(energy, energy[1:])):
        raise ValueError("energy axis must be strictly increasing; automatic sorting is not performed")
    if edge_energy is None:
        lo, hi = edge_search_range
        indices = [i for i in range(1, len(energy) - 1) if lo <= energy[i] <= hi]
        if not indices:
            raise ValueError("edge search window contains no derivative points")
        derivative = [(mu[i + 1] - mu[i - 1]) / (energy[i + 1] - energy[i - 1]) for i in indices]
        max_position = max(range(len(indices)), key=lambda j: derivative[j])
        edge_energy_used = energy[indices[max_position]]
        edge_method = "maximum_central_first_derivative_in_user_window"
    else:
        edge_energy_used = edge_energy
        edge_method = "user_supplied_edge_energy"
    if not pre_edge_range[1] < edge_energy_used < post_edge_range[0]:
        raise ValueError("edge energy must lie between the pre-edge and post-edge fitting windows")

    pre_indices = [i for i, e in enumerate(energy) if pre_edge_range[0] <= e <= pre_edge_range[1]]
    post_indices = [i for i, e in enumerate(energy) if post_edge_range[0] <= e <= post_edge_range[1]]
    if len(pre_indices) < 3 or len(post_indices) < 3:
        raise ValueError("pre-edge and post-edge windows must each contain at least three points")
    pre_fit = _linear_fit([energy[i] for i in pre_indices], [mu[i] for i in pre_indices])
    post_fit = _linear_fit([energy[i] for i in post_indices], [mu[i] for i in post_indices])
    pre_at_edge = _fit_value(pre_fit, edge_energy_used)
    post_at_edge = _fit_value(post_fit, edge_energy_used)
    edge_step = post_at_edge - pre_at_edge
    if not math.isfinite(edge_step) or edge_step <= minimum_edge_step:
        raise ValueError(f"edge step is not positive or is too small: {edge_step}")

    normalized = [(value - _fit_value(pre_fit, e)) / edge_step for e, value in zip(energy, mu)]
    source_hash_after = _sha256(source_path)
    if source_hash_before := source_hash != source_hash_after:
        raise RuntimeError("source file changed during XANES normalization")

    output = _safe_output(output_dir, source_path)
    csv_path = output / "xanes_normalized.csv"
    with csv_path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["energy_eV", "mu_raw", "pre_edge_fit", "post_edge_fit", "mu_normalized"])
        for e, value, norm in zip(energy, mu, normalized):
            writer.writerow([e, value, _fit_value(pre_fit, e), _fit_value(post_fit, e), norm])
    report = {
        "schema_version": "1.0.0",
        "analysis_run_id": "XAS-" + hashlib.sha256(json.dumps({
            "source_sha256": source_hash, "energy_column": energy_column, "mu_column": mu_column,
            "pre_edge_range": pre_edge_range, "post_edge_range": post_edge_range,
            "edge_energy": edge_energy, "edge_search_range": edge_search_range,
        }, sort_keys=True).encode()).hexdigest()[:16],
        "operation_id": "xas.xanes_normalization",
        "operation_version": "0.1.0",
        "source_sha256": source_hash,
        "source_path": str(source_path),
        "point_count": len(energy),
        "energy_column": energy_column,
        "input_energy_unit": energy_unit,
        "analysis_energy_unit": "eV",
        "mu_column": mu_column,
        "edge_energy_eV": edge_energy_used,
        "edge_energy_method": edge_method,
        "edge_search_range_eV": edge_search_range,
        "pre_edge_range_eV": pre_edge_range,
        "post_edge_range_eV": post_edge_range,
        "pre_edge_point_count": len(pre_indices),
        "post_edge_point_count": len(post_indices),
        "pre_edge_fit_linear": {"slope": pre_fit[0], "intercept": pre_fit[1]},
        "post_edge_fit_linear": {"slope": post_fit[0], "intercept": post_fit[1]},
        "pre_edge_at_edge": pre_at_edge,
        "post_edge_at_edge": post_at_edge,
        "edge_step": edge_step,
        "normalized_csv_path": "xanes_normalized.csv",
        "output_hashes": {"xanes_normalized.csv": _sha256(csv_path)},
        "warnings": [
            "Edge-jump normalization is method- and window-dependent; preserve and inspect the raw spectrum.",
            "Linear pre-edge and post-edge fits were used; verify that both windows represent appropriate background regions.",
            "The first-derivative edge estimate can be sensitive to noise; no smoothing was applied.",
        ],
        "limitations": ["No EXAFS background removal, k-weighting, Fourier transform, path fitting or oxidation-state assignment."],
        "status": "completed",
    }
    (output / "xanes_normalization.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report

def _range(value: str) -> tuple[float, float]:
    try:
        start, end = (float(x.strip()) for x in value.split(","))
    except Exception as exc:
        raise argparse.ArgumentTypeError("range must be START,END") from exc
    if not math.isfinite(start) or not math.isfinite(end) or start >= end:
        raise argparse.ArgumentTypeError("range must be finite START,END with START < END")
    return start, end

def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    parse = sub.add_parser("parse", help="parse an XDI spectrum")
    parse.add_argument("--input", required=True, type=Path)
    parse.add_argument("--output-dir", required=True, type=Path)

    norm = sub.add_parser("normalize", help="normalize one XANES spectrum")
    norm.add_argument("--input", required=True, type=Path, help="CSV produced by da-xas parse")
    norm.add_argument("--output-dir", required=True, type=Path)
    norm.add_argument("--energy-column", default="energy")
    norm.add_argument("--mu-column", default="mu")
    norm.add_argument("--pre-edge-range", required=True, type=_range)
    norm.add_argument("--post-edge-range", required=True, type=_range)
    norm.add_argument("--edge-search-range", type=_range)
    norm.add_argument("--edge-energy", type=float)
    norm.add_argument("--energy-unit", choices=["eV", "keV"], default="eV")

    args = parser.parse_args()
    if args.command == "parse":
        report = write_xdi_outputs(args.input, args.output_dir)
        print(json.dumps({"row_count": report["row_count"], "columns": report["column_labels"]}, ensure_ascii=False))
        return 0
    report = normalize_xanes(
        args.input, args.output_dir,
        energy_column=args.energy_column, mu_column=args.mu_column,
        pre_edge_range=args.pre_edge_range, post_edge_range=args.post_edge_range,
        edge_search_range=args.edge_search_range, edge_energy=args.edge_energy,
        energy_unit=args.energy_unit,
    )
    print(json.dumps({"edge_energy_eV": report["edge_energy_eV"], "edge_step": report["edge_step"],
                      "analysis_run_id": report["analysis_run_id"]}, ensure_ascii=False))
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
