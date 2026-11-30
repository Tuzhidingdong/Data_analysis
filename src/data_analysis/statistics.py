"""Streaming descriptive statistics with explicit observation/replicate semantics."""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import re
from collections import OrderedDict
from pathlib import Path
from typing import Any, Sequence

NUMBER = re.compile(r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$")

def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()

def _parse_number(value: Any) -> tuple[float | None, str]:
    if value is None or str(value).strip() == "":
        return None, "missing"
    token = str(value).strip()
    if not NUMBER.fullmatch(token):
        return None, "invalid"
    number = float(token)
    if not math.isfinite(number):
        return None, "invalid"
    return number, "numeric"

def _update(state: dict[str, Any], value: float) -> None:
    state["n"] += 1
    if state["minimum"] is None or value < state["minimum"]:
        state["minimum"] = value
    if state["maximum"] is None or value > state["maximum"]:
        state["maximum"] = value
    delta = value - state["mean"]
    state["mean"] += delta / state["n"]
    state["m2"] += delta * (value - state["mean"])

def _new_state() -> dict[str, Any]:
    return {"n": 0, "mean": 0.0, "m2": 0.0, "minimum": None, "maximum": None,
            "missing_count": 0, "invalid_count": 0}

def _finish(state: dict[str, Any]) -> dict[str, Any]:
    n = state["n"]
    return {
        "n_numeric": n,
        "missing_count": state["missing_count"],
        "invalid_count": state["invalid_count"],
        "mean": state["mean"] if n else None,
        "sample_std": math.sqrt(state["m2"] / (n - 1)) if n > 1 else None,
        "standard_error": math.sqrt(state["m2"] / (n - 1) / n) if n > 1 else None,
        "minimum": state["minimum"],
        "maximum": state["maximum"],
    }

def _delimiter(path: Path, provided: str | None) -> str:
    if provided:
        if provided not in {",", ";", "\t"}:
            raise ValueError("delimiter must be comma, semicolon or tab")
        return provided

    with path.open("r", encoding="utf-8-sig", newline="") as stream:
        sample = stream.read(8192)

    try:
        return csv.Sniffer().sniff(sample, delimiters=",;\t").delimiter
    except csv.Error:
        # Sniffer is unreliable for one-column inputs and rows with width errors.
        # Detect the delimiter without discarding malformed fields; DictReader
        # below remains responsible for reporting unassigned extra columns.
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
            raise ValueError("table delimiter is ambiguous; provide an explicit delimiter")

        if path.suffix.casefold() == ".csv":
            return ","
        if path.suffix.casefold() == ".tsv":
            return "\t"
        raise ValueError("cannot determine table delimiter; provide an explicit delimited file")

def summarize_table(
    source: str | Path,
    output_dir: str | Path,
    *,
    value_columns: Sequence[str],
    group_columns: Sequence[str] = (),
    replicate_column: str | None = None,
    replicate_kind: str = "unknown",
    source_artifact_id: str | None = None,
    delimiter: str | None = None,
    units: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Calculate observation-level summaries and, when declared, replicate-level summaries.

    replicate_kind='independent' is an explicit user assertion. Technical or
    unknown replicate IDs are counted but never treated as independent n.
    """
    source_path = Path(source).expanduser().resolve()
    output_path = Path(output_dir).expanduser().resolve()
    if not source_path.is_file():
        raise FileNotFoundError(source_path)
    if not value_columns:
        raise ValueError("at least one numeric value column is required")
    if replicate_kind not in {"unknown", "technical", "independent"}:
        raise ValueError("replicate_kind must be unknown, technical or independent")
    if replicate_kind != "unknown" and not replicate_column:
        raise ValueError("replicate_column is required when replicate_kind is declared")
    if units and (set(units) - set(value_columns) or any(not isinstance(unit, str) for unit in units.values())):
        raise ValueError("units must map only selected value columns to string unit labels")
    if output_path == source_path or output_path == source_path.parent:
        raise ValueError("output directory must be separate from source file and its parent")
    if any(part.casefold() in {"raw", "original_received"} for part in output_path.parts):
        raise ValueError("derived outputs must not be written inside raw/original_received")
    if output_path.exists() and any(output_path.iterdir()):
        raise FileExistsError(f"output directory is not empty: {output_path}")

    requested = list(group_columns) + list(value_columns) + ([replicate_column] if replicate_column else [])
    if len(requested) != len(set(requested)):
        raise ValueError("group, value and replicate columns must be distinct")
    reserved_output_names = {
        "row_count", "variable", "unit", "n_observations", "observation_mean",
        "observation_sample_std", "observation_standard_error", "minimum", "maximum",
        "missing_count", "invalid_count", "replicate_kind", "replicate_id_count",
        "independent_replicate_n", "independent_replicate_mean",
        "independent_replicate_sample_std", "independent_replicate_standard_error",
    }
    if set(group_columns) & reserved_output_names:
        raise ValueError(f"group columns collide with reserved output fields: {sorted(set(group_columns) & reserved_output_names)}")
    source_hash_before = _sha256(source_path)
    sep = _delimiter(source_path, delimiter)
    groups: OrderedDict[tuple[str, ...], dict[str, Any]] = OrderedDict()
    total_rows = 0
    group_missing_rows = 0

    with source_path.open("r", encoding="utf-8-sig", errors="strict", newline="") as stream:
        reader = csv.DictReader(stream, delimiter=sep)
        if not reader.fieldnames:
            raise ValueError("input has no header")
        if len(reader.fieldnames) != len(set(reader.fieldnames)):
            raise ValueError("duplicate column names are not supported")
        missing = [name for name in requested if name not in reader.fieldnames]
        if missing:
            raise ValueError(f"mapped columns are missing: {missing}")

        for row_number, row in enumerate(reader, start=2):
            total_rows += 1
            if None in row:
                raise ValueError(f"row {row_number} has unassigned extra fields; resolve table width first")
            group_values = tuple((row.get(name) or "").strip() or "__MISSING__" for name in group_columns)
            if any(value == "__MISSING__" for value in group_values):
                group_missing_rows += 1
            group = groups.setdefault(group_values, {
                "row_count": 0,
                "missing_replicate_row_count": 0,
                "variables": {name: {"observations": _new_state(), "replicates": OrderedDict()} for name in value_columns},
            })
            group["row_count"] += 1
            replicate_id = (row.get(replicate_column) or "").strip() if replicate_column else ""
            if replicate_column and not replicate_id:
                group["missing_replicate_row_count"] += 1
                replicate_id = "__MISSING_REPLICATE__"

            for variable in value_columns:
                value, status = _parse_number(row.get(variable))
                state = group["variables"][variable]["observations"]
                if status == "missing":
                    state["missing_count"] += 1
                    continue
                if status == "invalid":
                    state["invalid_count"] += 1
                    continue
                _update(state, value)
                if replicate_column:
                    rep_state = group["variables"][variable]["replicates"].setdefault(replicate_id, _new_state())
                    _update(rep_state, value)

    if total_rows == 0:
        raise ValueError("input contains no data rows")
    source_hash_after = _sha256(source_path)
    if source_hash_before != source_hash_after:
        raise RuntimeError("source file changed during statistical analysis")

    result_rows = []
    group_records = []
    for group_values, group in groups.items():
        group_record = {name: value for name, value in zip(group_columns, group_values)}
        group_record["row_count"] = group["row_count"]
        group_variable_records = []
        for variable in value_columns:
            value_info = group["variables"][variable]
            observation_stats = _finish(value_info["observations"])
            rep_states = value_info["replicates"]
            replicate_stats = None
            if replicate_column and replicate_kind == "independent":
                independent_means = _new_state()
                for rep_id, rep_state in rep_states.items():
                    # Missing replicate IDs cannot define an independent unit.
                    if rep_id == "__MISSING_REPLICATE__":
                        continue
                    if rep_state["n"]:
                        _update(independent_means, rep_state["mean"])
                replicate_stats = _finish(independent_means)
            variable_record = {
                "variable": variable,
                "unit": (units or {}).get(variable),
                "observation_level": observation_stats,
                "replicate_column": replicate_column,
                "replicate_kind": replicate_kind if replicate_column else None,
                "replicate_id_count": len(rep_states),
                "missing_replicate_row_count": group["missing_replicate_row_count"],
                "independent_replicate_summary": replicate_stats,
                "statistical_unit": "independent_replicate_mean" if replicate_stats is not None else "row_observation",
                "independence_assessed": replicate_kind == "independent",
            }
            group_variable_records.append(variable_record)
            row = dict(group_record)
            row.update({
                "variable": variable,
                "unit": variable_record["unit"],
                "n_observations": observation_stats["n_numeric"],
                "observation_mean": observation_stats["mean"],
                "observation_sample_std": observation_stats["sample_std"],
                "observation_standard_error": observation_stats["standard_error"],
                "minimum": observation_stats["minimum"],
                "maximum": observation_stats["maximum"],
                "missing_count": observation_stats["missing_count"],
                "invalid_count": observation_stats["invalid_count"],
                "replicate_kind": variable_record["replicate_kind"],
                "replicate_id_count": variable_record["replicate_id_count"],
                "independent_replicate_n": replicate_stats["n_numeric"] if replicate_stats else None,
                "independent_replicate_mean": replicate_stats["mean"] if replicate_stats else None,
                "independent_replicate_sample_std": replicate_stats["sample_std"] if replicate_stats else None,
                "independent_replicate_standard_error": replicate_stats["standard_error"] if replicate_stats else None,
            })
            result_rows.append(row)
        group_records.append({**group_record, "variables": group_variable_records})

    config = {
        "value_columns": list(value_columns),
        "group_columns": list(group_columns),
        "replicate_column": replicate_column,
        "replicate_kind": replicate_kind,
        "units": units or {},
        "delimiter": sep,
        "statistics": "Welford streaming mean/variance; exact count/min/max",
    }
    analysis_id = "ST-" + hashlib.sha256(
        json.dumps({"source_sha256": source_hash_before, "config": config}, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()[:16]

    output_path.mkdir(parents=True, exist_ok=True)
    summary_csv = output_path / "descriptive_statistics.csv"
    fields = list(group_columns) + [
        "row_count", "variable", "unit", "n_observations", "observation_mean",
        "observation_sample_std", "observation_standard_error", "minimum", "maximum",
        "missing_count", "invalid_count", "replicate_kind", "replicate_id_count",
        "independent_replicate_n", "independent_replicate_mean",
        "independent_replicate_sample_std", "independent_replicate_standard_error",
    ]
    with summary_csv.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(result_rows)

    report = {
        "schema_version": "1.0.0",
        "analysis_run_id": analysis_id,
        "operation_id": "statistics.descriptive",
        "operation_version": "0.1.0",
        "source_artifact_ids": [source_artifact_id] if source_artifact_id else [],
        "source_sha256": source_hash_before,
        "input_row_count": total_rows,
        "group_count": len(groups),
        "group_missing_rows": group_missing_rows,
        "configuration": config,
        "groups": group_records,
        "summary_csv_path": "descriptive_statistics.csv",
        "output_hashes": {"descriptive_statistics.csv": _sha256(summary_csv)},
        "warnings": [
            "Observation-level statistics describe rows, not necessarily independent experimental units.",
            "Independent-replicate statistics are produced only when replicate_kind='independent' is explicitly declared.",
            "No hypothesis tests, confidence intervals or outlier exclusions are performed by this operation.",
        ],
        "status": "completed",
    }
    report_path = output_path / "statistics_summary.json"
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report

def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--output-dir", required=True, type=Path)
    parser.add_argument("--value-columns", required=True, help="comma-separated numeric columns")
    parser.add_argument("--group-columns", default="", help="comma-separated grouping columns")
    parser.add_argument("--replicate-column")
    parser.add_argument("--replicate-kind", choices=["unknown", "technical", "independent"], default="unknown")
    parser.add_argument("--source-artifact-id")
    parser.add_argument("--delimiter", choices=[",", ";", "\t"])
    parser.add_argument("--units-json", type=Path, help="JSON object mapping value column names to units")
    args = parser.parse_args()
    units = json.loads(args.units_json.read_text(encoding="utf-8")) if args.units_json else {}
    if not isinstance(units, dict) or any(not isinstance(v, str) for v in units.values()):
        parser.error("--units-json must contain an object mapping column names to unit strings")
    result = summarize_table(
        args.input, args.output_dir,
        value_columns=[x.strip() for x in args.value_columns.split(",") if x.strip()],
        group_columns=[x.strip() for x in args.group_columns.split(",") if x.strip()],
        replicate_column=args.replicate_column,
        replicate_kind=args.replicate_kind,
        source_artifact_id=args.source_artifact_id,
        delimiter=args.delimiter,
        units=units,
    )
    print(json.dumps({
        "analysis_run_id": result["analysis_run_id"],
        "input_row_count": result["input_row_count"],
        "group_count": result["group_count"],
        "status": result["status"],
    }, ensure_ascii=False, indent=2))
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
