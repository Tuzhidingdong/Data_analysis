"""Deterministic battery cycling metrics from normalized step/segment tables.

This adapter does not decode proprietary tester files. First use a validated
vendor reader or export and normalize the table; then provide explicit column
mapping, mode labels and capacity semantics here.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import re
from collections import Counter, OrderedDict
from pathlib import Path
from typing import Any, Sequence

NUMBER = re.compile(r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$")
CAPACITY_TO_MAH = {"Ah": 1000.0, "mAh": 1.0, "uAh": 0.001, "µAh": 0.001, "nAh": 0.000001}
ENERGY_TO_MWH = {"Wh": 1000.0, "mWh": 1.0, "uWh": 0.001, "µWh": 0.001}

def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()

def _number(value: Any) -> float | None:
    if value is None:
        return None
    token = str(value).strip()
    if not token or not NUMBER.fullmatch(token):
        return None
    number = float(token)
    return number if math.isfinite(number) else None

def _normalise_label(value: str) -> str:
    return " ".join(value.casefold().strip().split())

def _delimiter(path: Path, supplied: str | None) -> str:
    if supplied:
        if supplied not in {",", ";", "\t"}:
            raise ValueError("delimiter must be comma, semicolon or tab")
        return supplied

    with path.open("r", encoding="utf-8-sig", newline="") as stream:
        sample = stream.read(8192)

    try:
        return csv.Sniffer().sniff(sample, delimiters=",;\t").delimiter
    except csv.Error:
        # Sniffer fails on valid one-column CSVs and on malformed-width rows.
        # Fall back to observed separators so DictReader can report extra fields.
        lines = [line for line in sample.splitlines() if line.strip()]
        counts = {
            delimiter: sum(line.count(delimiter) for line in lines)
            for delimiter in (",", ";", "\t")
        }
        best = max(counts.values(), default=0)
        if best:
            candidates = [delimiter for delimiter, count in counts.items() if count == best]
            preferred = {".csv": ",", ".tsv": "\t"}.get(path.suffix.casefold())
            if preferred in candidates:
                return preferred
            if len(candidates) == 1:
                return candidates[0]
            raise ValueError("table delimiter is ambiguous; pass an explicit delimiter")

        # A .csv with one field per row is still a valid comma-delimited file.
        if path.suffix.casefold() == ".csv":
            return ","
        if path.suffix.casefold() == ".tsv":
            return "\t"
        raise ValueError("could not determine table delimiter; pass an explicit delimiter")

def _validate_columns(header: list[str], requested: Sequence[str]) -> None:
    if len(header) != len(set(header)):
        raise ValueError("duplicate column names are not supported; disambiguate headers first")
    missing = [name for name in requested if name and name not in header]
    if missing:
        raise ValueError(f"mapped columns are missing from input: {missing}")

def analyze_battery_steps(
    source: str | Path,
    output_dir: str | Path,
    *,
    cycle_column: str,
    mode_column: str,
    capacity_column: str,
    charge_labels: Sequence[str],
    discharge_labels: Sequence[str],
    capacity_unit: str,
    segment_column: str | None = None,
    segments_additive: bool = False,
    energy_column: str | None = None,
    energy_unit: str | None = None,
    source_artifact_id: str | None = None,
    delimiter: str | None = None,
    strict_modes: bool = False,
) -> dict[str, Any]:
    """Summarize cycle capacities from cumulative-within-segment step records.

    For each cycle/mode/segment, capacity is taken from the final physical row
    in source order. If segment_column is supplied, the final segment capacities
    are summed only when segments_additive=True. This is not a time-series
    integration routine.
    """
    source_path = Path(source).expanduser().resolve()
    output_path = Path(output_dir).expanduser().resolve()
    if not source_path.is_file():
        raise FileNotFoundError(source_path)
    if not cycle_column or not mode_column or not capacity_column:
        raise ValueError("cycle, mode and capacity column mappings are required")
    if capacity_unit not in CAPACITY_TO_MAH:
        raise ValueError(f"unsupported capacity unit: {capacity_unit}")
    if bool(energy_column) != bool(energy_unit):
        raise ValueError("energy_column and energy_unit must be supplied together")
    if energy_unit and energy_unit not in ENERGY_TO_MWH:
        raise ValueError(f"unsupported energy unit: {energy_unit}")
    if segment_column and not segments_additive:
        raise ValueError("segment_column requires explicit segments_additive=True")
    if output_path == source_path or output_path == source_path.parent:
        raise ValueError("output directory must be separate from source file and its parent")
    if any(part.casefold() in {"raw", "original_received"} for part in output_path.parts):
        raise ValueError("derived outputs must not be written inside raw/original_received")
    if output_path.exists() and any(output_path.iterdir()):
        raise FileExistsError(f"output directory is not empty: {output_path}")

    charge = {_normalise_label(x) for x in charge_labels if x.strip()}
    discharge = {_normalise_label(x) for x in discharge_labels if x.strip()}
    if not charge or not discharge or charge & discharge:
        raise ValueError("charge/discharge labels must both be non-empty and mutually exclusive")

    source_hash_before = _sha256(source_path)
    sep = _delimiter(source_path, delimiter)
    mapped = [cycle_column, mode_column, capacity_column]
    if segment_column:
        mapped.append(segment_column)
    if energy_column:
        mapped.append(energy_column)

    # Keep only the final record per cycle/mode/segment, not the raw time series.
    endpoints: OrderedDict[tuple[str, str, str], dict[str, Any]] = OrderedDict()
    cycle_order: OrderedDict[str, int] = OrderedDict()
    unknown_modes: Counter[str] = Counter()
    empty_capacity_rows = 0
    total_rows = 0
    with source_path.open("r", encoding="utf-8-sig", errors="strict", newline="") as stream:
        reader = csv.DictReader(stream, delimiter=sep)
        if not reader.fieldnames:
            raise ValueError("input has no header row")
        _validate_columns(reader.fieldnames, mapped)
        for row_number, row in enumerate(reader, start=2):
            total_rows += 1
            cycle = (row.get(cycle_column) or "").strip()
            mode_raw = (row.get(mode_column) or "").strip()
            if not cycle:
                raise ValueError(f"empty cycle ID at source row {row_number}")
            if not mode_raw:
                raise ValueError(f"empty mode label at source row {row_number}")
            if None in row:
                raise ValueError(f"row {row_number} contains unassigned extra fields; fix the table width before battery analysis")
            if cycle not in cycle_order:
                cycle_order[cycle] = len(cycle_order)
            mode = _normalise_label(mode_raw)
            if mode in charge:
                direction = "charge"
            elif mode in discharge:
                direction = "discharge"
            else:
                unknown_modes[mode_raw] += 1
                if strict_modes:
                    raise ValueError(f"unmapped mode label {mode_raw!r} at source row {row_number}")
                continue
            segment = (row.get(segment_column) or "").strip() if segment_column else "__single_segment__"
            if not segment:
                raise ValueError(f"empty segment ID at source row {row_number}")
            raw_capacity = (row.get(capacity_column) or "").strip()
            capacity_value = _number(raw_capacity)
            if not raw_capacity:
                empty_capacity_rows += 1
            converted_capacity = capacity_value * CAPACITY_TO_MAH[capacity_unit] if capacity_value is not None else None

            energy_value = None
            raw_energy = None
            if energy_column:
                raw_energy = (row.get(energy_column) or "").strip()
                parsed_energy = _number(raw_energy)
                energy_value = parsed_energy * ENERGY_TO_MWH[energy_unit] if parsed_energy is not None else None

            endpoints[(cycle, direction, segment)] = {
                "cycle": cycle,
                "direction": direction,
                "segment": segment,
                "endpoint_row": row_number,
                "capacity_mAh": converted_capacity,
                "capacity_raw": raw_capacity,
                "energy_mWh": energy_value,
                "energy_raw": raw_energy,
            }

    if total_rows == 0:
        raise ValueError("input contains no data rows")
    if not endpoints:
        raise ValueError("no rows matched the declared charge/discharge labels")

    # A segment with an invalid endpoint is not silently replaced by an earlier value.
    segment_records = []
    aggregate: dict[tuple[str, str], dict[str, Any]] = {}
    warnings: list[str] = []
    for key, item in endpoints.items():
        segment_records.append(item)
        bucket_key = (item["cycle"], item["direction"])
        bucket = aggregate.setdefault(bucket_key, {
            "capacity_values": [], "energy_values": [], "segment_count": 0,
            "endpoint_rows": [], "invalid_capacity_segments": 0, "invalid_energy_segments": 0,
        })
        bucket["segment_count"] += 1
        bucket["endpoint_rows"].append(item["endpoint_row"])
        if item["capacity_mAh"] is None:
            bucket["invalid_capacity_segments"] += 1
        else:
            bucket["capacity_values"].append(item["capacity_mAh"])
        if energy_column:
            if item["energy_mWh"] is None:
                bucket["invalid_energy_segments"] += 1
            else:
                bucket["energy_values"].append(item["energy_mWh"])

    cycle_metrics = []
    incomplete_cycles = 0
    for cycle, order in cycle_order.items():
        charge_bucket = aggregate.get((cycle, "charge"))
        discharge_bucket = aggregate.get((cycle, "discharge"))
        charge_capacity = None
        discharge_capacity = None
        if charge_bucket and not charge_bucket["invalid_capacity_segments"] and charge_bucket["capacity_values"]:
            charge_capacity = sum(charge_bucket["capacity_values"])
        if discharge_bucket and not discharge_bucket["invalid_capacity_segments"] and discharge_bucket["capacity_values"]:
            discharge_capacity = sum(discharge_bucket["capacity_values"])

        ce = None
        flags = []
        if charge_capacity is None or discharge_capacity is None:
            incomplete_cycles += 1
            flags.append("MISSING_CHARGE_OR_DISCHARGE_CAPACITY")
        elif charge_capacity == 0:
            flags.append("ZERO_CHARGE_CAPACITY")
        else:
            ce = discharge_capacity / charge_capacity * 100.0
            if ce > 100.5:
                flags.append("COULOMBIC_EFFICIENCY_ABOVE_100_PERCENT")
        if charge_bucket and charge_bucket["invalid_capacity_segments"]:
            flags.append("INVALID_CHARGE_SEGMENT_ENDPOINT")
        if discharge_bucket and discharge_bucket["invalid_capacity_segments"]:
            flags.append("INVALID_DISCHARGE_SEGMENT_ENDPOINT")

        charge_energy = None
        discharge_energy = None
        energy_efficiency = None
        if energy_column:
            charge_energy_invalid = bool(charge_bucket and charge_bucket["invalid_energy_segments"])
            discharge_energy_invalid = bool(discharge_bucket and discharge_bucket["invalid_energy_segments"])
            if charge_bucket and not charge_energy_invalid and charge_bucket["energy_values"]:
                charge_energy = sum(charge_bucket["energy_values"])
            if discharge_bucket and not discharge_energy_invalid and discharge_bucket["energy_values"]:
                discharge_energy = sum(discharge_bucket["energy_values"])
            if charge_energy is not None and discharge_energy is not None and charge_energy > 0:
                energy_efficiency = discharge_energy / charge_energy * 100.0
            else:
                flags.append("INCOMPLETE_ENERGY_DATA")

        cycle_metrics.append({
            "cycle_id": cycle,
            "source_order": order,
            "charge_capacity_mAh": charge_capacity,
            "discharge_capacity_mAh": discharge_capacity,
            "coulombic_efficiency_percent": ce,
            "charge_energy_mWh": charge_energy,
            "discharge_energy_mWh": discharge_energy,
            "energy_efficiency_percent": energy_efficiency,
            "charge_segment_count": charge_bucket["segment_count"] if charge_bucket else 0,
            "discharge_segment_count": discharge_bucket["segment_count"] if discharge_bucket else 0,
            "status": "complete" if not any(x.startswith("MISSING") or x.startswith("INVALID") for x in flags) else "incomplete",
            "quality_flags": flags,
        })

    source_hash_after = _sha256(source_path)
    if source_hash_before != source_hash_after:
        raise RuntimeError("source file changed while battery analysis was running")

    if unknown_modes:
        warnings.append("Unmapped mode labels were excluded from charge/discharge metrics and are listed in unknown_mode_counts.")
    if empty_capacity_rows:
        warnings.append("Some rows had empty capacity values; endpoint rows with missing capacity are not backfilled.")
    if incomplete_cycles:
        warnings.append("Some cycles lack a valid charge or discharge endpoint; efficiencies remain null.")

    config = {
        "cycle_column": cycle_column,
        "mode_column": mode_column,
        "capacity_column": capacity_column,
        "charge_labels": sorted(charge),
        "discharge_labels": sorted(discharge),
        "capacity_unit": capacity_unit,
        "segment_column": segment_column,
        "segments_additive": segments_additive,
        "energy_column": energy_column,
        "energy_unit": energy_unit,
        "delimiter": sep,
        "endpoint_rule": "last physical row per cycle/mode/segment in source order",
    }
    analysis_id = "BA-" + hashlib.sha256(
        json.dumps({"source_sha256": source_hash_before, "config": config}, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()[:16]

    output_path.mkdir(parents=True, exist_ok=True)
    segment_csv = output_path / "segment_endpoints.csv"
    with segment_csv.open("w", encoding="utf-8", newline="") as stream:
        fields = ["cycle", "direction", "segment", "endpoint_row", "capacity_mAh", "capacity_raw", "energy_mWh", "energy_raw"]
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(segment_records)

    cycle_csv = output_path / "cycle_metrics.csv"
    with cycle_csv.open("w", encoding="utf-8", newline="") as stream:
        fields = ["cycle_id", "source_order", "charge_capacity_mAh", "discharge_capacity_mAh",
                  "coulombic_efficiency_percent", "charge_energy_mWh", "discharge_energy_mWh",
                  "energy_efficiency_percent", "charge_segment_count", "discharge_segment_count", "status", "quality_flags"]
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        for record in cycle_metrics:
            row = dict(record)
            row["quality_flags"] = ";".join(record["quality_flags"])
            writer.writerow({key: row.get(key) for key in fields})

    report = {
        "schema_version": "1.0.0",
        "analysis_run_id": analysis_id,
        "operation_id": "battery.cycle_metrics",
        "operation_version": "0.1.0",
        "source_artifact_ids": [source_artifact_id] if source_artifact_id else [],
        "source_path": str(source_path),
        "source_sha256": source_hash_before,
        "input_row_count": total_rows,
        "matched_segment_count": len(segment_records),
        "cycle_count": len(cycle_metrics),
        "complete_cycle_count": sum(item["status"] == "complete" for item in cycle_metrics),
        "incomplete_cycle_count": incomplete_cycles,
        "unknown_mode_counts": dict(unknown_modes),
        "empty_capacity_row_count": empty_capacity_rows,
        "configuration": config,
        "cycle_metrics": cycle_metrics,
        "segment_endpoints_path": "segment_endpoints.csv",
        "cycle_metrics_path": "cycle_metrics.csv",
        "output_hashes": {
            "segment_endpoints.csv": _sha256(segment_csv),
            "cycle_metrics.csv": _sha256(cycle_csv),
        },
        "warnings": warnings,
        "limitations": [
            "Input must already be a correctly parsed delimited table with one row per recorded step/time point.",
            "This operation uses cumulative capacity at the final row of each declared segment; it does not integrate current over time.",
            "Multiple segment capacities are summed only after explicit segments_additive=True.",
            "This calculation does not determine data quality, cell health, replicate independence or scientific validity.",
        ],
        "status": "partial" if warnings or incomplete_cycles else "completed",
    }
    report_path = output_path / "battery_metrics.json"
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report

def _capacity_unit_argument(value: str) -> str:
    if value not in CAPACITY_TO_MAH:
        raise argparse.ArgumentTypeError(
            "expected Ah, mAh, uAh or nAh; the Unicode micro-sign alias is also accepted"
        )
    return value


def _energy_unit_argument(value: str) -> str:
    if value not in ENERGY_TO_MWH:
        raise argparse.ArgumentTypeError(
            "expected Wh, mWh or uWh; the Unicode micro-sign alias is also accepted"
        )
    return value


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True, type=Path, help="normalized CSV/TSV table")
    parser.add_argument("--output-dir", required=True, type=Path)
    parser.add_argument("--cycle-column", required=True)
    parser.add_argument("--mode-column", required=True)
    parser.add_argument("--capacity-column", required=True)
    parser.add_argument("--charge-labels", required=True, help="comma-separated explicit labels")
    parser.add_argument("--discharge-labels", required=True, help="comma-separated explicit labels")
    parser.add_argument(
        "--capacity-unit", required=True, type=_capacity_unit_argument,
        metavar="CAPACITY_UNIT",
        help="Ah, mAh, uAh or nAh (the Unicode micro-sign alias is accepted)",
    )
    parser.add_argument("--segment-column")
    parser.add_argument("--segments-additive", action="store_true")
    parser.add_argument("--energy-column")
    parser.add_argument(
        "--energy-unit", type=_energy_unit_argument, metavar="ENERGY_UNIT",
        help="Wh, mWh or uWh (the Unicode micro-sign alias is accepted)",
    )
    parser.add_argument("--source-artifact-id")
    parser.add_argument("--delimiter", choices=[",", ";", "\t"])
    parser.add_argument("--strict-modes", action="store_true")
    return parser


def main() -> int:
    parser = _build_parser()
    args = parser.parse_args()
    report = analyze_battery_steps(
        args.input, args.output_dir,
        cycle_column=args.cycle_column, mode_column=args.mode_column,
        capacity_column=args.capacity_column,
        charge_labels=args.charge_labels.split(","),
        discharge_labels=args.discharge_labels.split(","),
        capacity_unit=args.capacity_unit,
        segment_column=args.segment_column,
        segments_additive=args.segments_additive,
        energy_column=args.energy_column, energy_unit=args.energy_unit,
        source_artifact_id=args.source_artifact_id,
        delimiter=args.delimiter, strict_modes=args.strict_modes,
    )
    print(json.dumps({
        "analysis_run_id": report["analysis_run_id"],
        "cycle_count": report["cycle_count"],
        "complete_cycle_count": report["complete_cycle_count"],
        "incomplete_cycle_count": report["incomplete_cycle_count"],
        "status": report["status"],
        "warnings": report["warnings"],
    }, ensure_ascii=False, indent=2))
    return 1 if report["incomplete_cycle_count"] else 0

if __name__ == "__main__":
    raise SystemExit(main())
