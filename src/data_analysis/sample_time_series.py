"""Sample-aware time normalization and descriptive trajectory analysis.

This module preserves source values and row locators. It only converts time values
when their units are explicit in the value or in a researcher-confirmed role.
"""
from __future__ import annotations

import csv
import hashlib
import json
import math
import re
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Sequence

_NUMBER_UNIT = re.compile(
    r"^\s*([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)\s*([A-Za-zµμ\u4e00-\u9fff]+)?\s*$"
)

# Exact, dimensionally unambiguous time units. "m" is deliberately excluded.
_TIME_UNITS_SECONDS = {
    "ns": 1e-9, "nanosecond": 1e-9, "nanoseconds": 1e-9,
    "us": 1e-6, "µs": 1e-6, "μs": 1e-6,
    "microsecond": 1e-6, "microseconds": 1e-6,
    "ms": 1e-3, "msec": 1e-3, "millisecond": 1e-3, "milliseconds": 1e-3,
    "s": 1.0, "sec": 1.0, "secs": 1.0, "second": 1.0, "seconds": 1.0,
    "min": 60.0, "mins": 60.0, "minute": 60.0, "minutes": 60.0,
    "h": 3600.0, "hr": 3600.0, "hrs": 3600.0, "hour": 3600.0, "hours": 3600.0,
    "d": 86400.0, "day": 86400.0, "days": 86400.0,
    "week": 604800.0, "weeks": 604800.0, "wk": 604800.0, "wks": 604800.0,
    "秒": 1.0, "秒钟": 1.0, "分钟": 60.0,
    "小时": 3600.0, "天": 86400.0, "日": 86400.0,
}


def _number(value: Any) -> float | None:
    try:
        result = float(str(value if value is not None else "").strip())
    except (TypeError, ValueError):
        return None
    return result if math.isfinite(result) else None


def _unit_seconds(unit: str | None) -> float | None:
    if not unit:
        return None
    return _TIME_UNITS_SECONDS.get(unit.strip().casefold().replace("μ", "µ"))


def _write_csv(path: Path, fieldnames: Sequence[str], records: Sequence[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(fieldnames), extrasaction="ignore")
        writer.writeheader()
        writer.writerows(records)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _parse_datetime(value: str) -> float | None:
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    # Naive datetimes are treated as a common local clock with no timezone claim.
    if parsed.tzinfo is not None:
        return parsed.astimezone(timezone.utc).timestamp()
    return (
        parsed.toordinal() * 86400.0 + parsed.hour * 3600.0
        + parsed.minute * 60.0 + parsed.second + parsed.microsecond / 1e6
    )


def _normalize_time_values(
    rows: Sequence[dict[str, str]], time_name: str, default_unit: str | None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Normalize explicit duration units to seconds; preserve unscaled numeric axes."""
    parsed: list[dict[str, Any]] = []
    kinds: set[str] = set()
    errors: dict[str, int] = defaultdict(int)
    datetime_awareness: set[str] = set()
    default_factor = _unit_seconds(default_unit)
    default_unit_invalid = bool(default_unit and default_factor is None)

    for source_row, row in enumerate(rows, start=2):
        raw = (row.get(time_name) or "").strip()
        item: dict[str, Any] = {
            "source_row": source_row, "time_raw": raw, "time_seconds": None,
            "time_minutes": None, "time_order_value": None, "time_unit_detected": "",
            "time_conversion_factor_to_seconds": None,
            "time_parse_status": "MISSING" if not raw else "UNPARSED",
            "time_kind": "",
        }
        if not raw:
            errors["MISSING"] += 1
            parsed.append(item)
            continue

        match = _NUMBER_UNIT.fullmatch(raw)
        if match:
            numeric = float(match.group(1))
            suffix = match.group(2)
            if suffix:
                factor = _unit_seconds(suffix)
                if factor is None:
                    item["time_parse_status"] = "UNSUPPORTED_TIME_UNIT"
                    errors[item["time_parse_status"]] += 1
                else:
                    kinds.add("duration")
                    item.update({
                        "time_seconds": numeric * factor,
                        "time_unit_detected": suffix,
                        "time_conversion_factor_to_seconds": factor,
                        "time_parse_status": "CONVERTED_EXPLICIT_UNIT",
                        "time_kind": "duration",
                    })
            elif default_unit:
                if default_unit_invalid:
                    item["time_parse_status"] = "DECLARED_TIME_UNIT_UNSUPPORTED"
                    errors[item["time_parse_status"]] += 1
                else:
                    kinds.add("duration")
                    item.update({
                        "time_seconds": numeric * float(default_factor),
                        "time_unit_detected": default_unit,
                        "time_conversion_factor_to_seconds": default_factor,
                        "time_parse_status": "CONVERTED_DECLARED_UNIT",
                        "time_kind": "duration",
                    })
            else:
                kinds.add("unitless_numeric")
                item.update({
                    "time_order_value": numeric,
                    "time_parse_status": "UNIT_UNDECLARED_ORDER_ONLY",
                    "time_kind": "unitless_numeric",
                })
            parsed.append(item)
            continue

        datetime_seconds = _parse_datetime(raw)
        if datetime_seconds is not None:
            parsed_datetime = datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
            datetime_awareness.add(
                "aware" if parsed_datetime.tzinfo is not None and parsed_datetime.utcoffset() is not None else "naive"
            )
            kinds.add("datetime")
            item.update({
                "time_order_value": datetime_seconds,
                "time_parse_status": "PARSED_DATETIME",
                "time_conversion_factor_to_seconds": 1.0,
                "time_kind": "datetime",
            })
        else:
            item["time_parse_status"] = "INVALID_TIME_VALUE"
            errors[item["time_parse_status"]] += 1
        parsed.append(item)

    nonempty = [item for item in parsed if item["time_raw"]]
    if not nonempty:
        return parsed, {
            "status": "BLOCKED", "time_variable": time_name, "default_unit": default_unit,
            "canonical_unit": None, "parsed_count": 0, "excluded_count": len(rows),
            "errors": dict(errors), "note": "No non-empty time values were supplied.",
        }

    if "datetime" in kinds and len(datetime_awareness) > 1:
        for item in parsed:
            if item["time_raw"]:
                item.update({"time_order_value": None, "time_seconds": None, "time_minutes": None,
                             "time_parse_status": "MIXED_TIMEZONE_AWARENESS"})
        return parsed, {
            "status": "BLOCKED", "time_variable": time_name, "default_unit": default_unit,
            "canonical_unit": None, "parsed_count": 0, "excluded_count": len(rows),
            "errors": {"MIXED_TIMEZONE_AWARENESS": len(nonempty)},
            "note": "Naive and timezone-aware calendar timestamps cannot be combined without an explicit timezone policy.",
        }

    if "datetime" in kinds and (len(kinds) > 1):
        for item in parsed:
            if item["time_raw"]:
                item.update({"time_order_value": None, "time_seconds": None, "time_minutes": None,
                             "time_parse_status": "MIXED_TIME_KINDS"})
        return parsed, {
            "status": "BLOCKED", "time_variable": time_name, "default_unit": default_unit,
            "canonical_unit": None, "parsed_count": 0, "excluded_count": len(rows),
            "errors": {"MIXED_TIME_KINDS": len(nonempty)},
            "note": "Calendar timestamps and elapsed-duration values cannot be mixed in one time axis.",
        }

    if kinds == {"datetime"}:
        valid = [item for item in parsed if item["time_order_value"] is not None]
        origin = min(item["time_order_value"] for item in valid)
        for item in valid:
            item["time_seconds"] = item["time_order_value"] - origin
            item["time_minutes"] = item["time_seconds"] / 60.0
            item["time_order_value"] = item["time_seconds"]
        return parsed, {
            "status": "COMPLETED" if len(valid) == len(rows) else "PARTIAL",
            "time_variable": time_name, "default_unit": default_unit,
            "canonical_unit": "s_from_first_timestamp", "plot_unit": "day",
            "parsed_count": len(valid), "excluded_count": len(rows) - len(valid),
            "errors": dict(errors), "note": "Calendar timestamps are expressed as elapsed time from the earliest timestamp.",
        }

    if "duration" in kinds:
        # An unlabelled zero is invariant under time-unit scaling and may represent
        # the origin; non-zero unitless values still require an explicit unit.
        for item in parsed:
            if item["time_kind"] == "unitless_numeric":
                raw_number = item["time_order_value"]
                if raw_number == 0:
                    item.update({
                        "time_seconds": 0.0, "time_minutes": 0.0,
                        "time_unit_detected": "zero_origin",
                        "time_conversion_factor_to_seconds": 1.0,
                        "time_parse_status": "ZERO_ORIGIN",
                        "time_kind": "duration",
                    })
                else:
                    item.update({"time_order_value": None, "time_parse_status": "TIME_UNIT_REQUIRED"})
                    errors["TIME_UNIT_REQUIRED"] += 1
            if item["time_seconds"] is not None:
                item["time_order_value"] = item["time_seconds"]
                item["time_minutes"] = item["time_seconds"] / 60.0
        valid = [item for item in parsed if item["time_order_value"] is not None]
        return parsed, {
            "status": "COMPLETED" if len(valid) == len(rows) else ("PARTIAL" if valid else "BLOCKED"),
            "time_variable": time_name, "default_unit": default_unit,
            "canonical_unit": "s", "plot_unit": "min",
            "parsed_count": len(valid), "excluded_count": len(rows) - len(valid),
            "errors": dict(errors),
            "note": "Explicit duration units were converted to seconds; unlabelled non-zero values require a declared default unit.",
        }

    if kinds == {"unitless_numeric"}:
        valid = [item for item in parsed if item["time_order_value"] is not None]
        for item in valid:
            item["time_unit_detected"] = ""
        return parsed, {
            "status": "UNIT_UNDECLARED_ORDER_ONLY",
            "time_variable": time_name, "default_unit": None,
            "canonical_unit": None, "plot_unit": "unscaled numeric value",
            "parsed_count": len(valid), "excluded_count": len(rows) - len(valid),
            "errors": dict(errors),
            "note": "Numeric ordering is retained, but unit-dependent intervals and rates are not calculated.",
        }

    return parsed, {
        "status": "BLOCKED", "time_variable": time_name, "default_unit": default_unit,
        "canonical_unit": None, "parsed_count": 0, "excluded_count": len(rows),
        "errors": dict(errors), "note": "No compatible time values could be normalized.",
    }


def _linear_trend(points: Sequence[tuple[float, float]]) -> tuple[float | None, float | None]:
    if len(points) < 2:
        return None, None
    xs = [point[0] for point in points]
    ys = [point[1] for point in points]
    mean_x = sum(xs) / len(xs)
    mean_y = sum(ys) / len(ys)
    ss_x = sum((x - mean_x) ** 2 for x in xs)
    if ss_x == 0:
        return None, None
    slope = sum((x - mean_x) * (y - mean_y) for x, y in points) / ss_x
    ss_y = sum((y - mean_y) ** 2 for y in ys)
    ss_res = sum((y - (mean_y + slope * (x - mean_x))) ** 2 for x, y in points)
    r_squared = (1.0 - ss_res / ss_y) if ss_y > 0 else None
    return slope, r_squared


def _std(values: Sequence[float]) -> float | None:
    if len(values) < 2:
        return None
    mean = sum(values) / len(values)
    return math.sqrt(sum((value - mean) ** 2 for value in values) / (len(values) - 1))


def _write_figure_data(path: Path, records: Sequence[dict[str, Any]]) -> None:
    fields = list(records[0]) if records else ["source_row", "sample_id", "sample_name", "time_value", "outcome"]
    _write_csv(path, fields, records)


def _figure(
    records: Sequence[dict[str, Any]], path: Path, data_path: Path,
    *, figure_id: str, figure_type: str, x_key: str, y_key: str,
    x_label: str, y_label: str, title: str, group_key: str,
    source_rows: Sequence[int], metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    path.parent.mkdir(parents=True, exist_ok=True)
    data_path.parent.mkdir(parents=True, exist_ok=True)
    _write_figure_data(data_path, records)
    fig, ax = plt.subplots(figsize=(9, 5.5))
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for record in records:
        grouped[str(record.get(group_key, "all"))].append(record)
    for label, group in sorted(grouped.items()):
        group.sort(key=lambda item: float(item[x_key]))
        ax.plot(
            [float(item[x_key]) for item in group],
            [float(item[y_key]) for item in group],
            marker="o", linewidth=1.4, markersize=4, label=label,
        )
    ax.set_xlabel(x_label)
    ax.set_ylabel(y_label)
    ax.set_title(title)
    if len(grouped) <= 12 and len(grouped) > 1:
        ax.legend(title=group_key, fontsize="small")
    elif len(grouped) > 12:
        ax.text(0.99, 0.02, f"{len(grouped)} series; see sample index and plot data",
                transform=ax.transAxes, ha="right", va="bottom", fontsize="small")
    fig.tight_layout()
    fig.savefig(path, dpi=180)
    plt.close(fig)
    return {
        "figure_id": figure_id, "status": "GENERATED", "figure_type": figure_type,
        "included_rows": len(records), "series_count": len(grouped),
        "source_row_locators": sorted(set(int(row) for row in source_rows)),
        "image_path": str(path), "image_sha256": _sha256(path),
        "plot_data_path": str(data_path), "plot_data_sha256": _sha256(data_path),
        **(metadata or {}),
    }


def build_sample_time_series(
    rows: Sequence[dict[str, str]], roles: dict[str, dict[str, Any]],
    design: dict[str, Any], plan: dict[str, Any], output: Path, plot_root: Path,
    figure_start: int, plot_font_support: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Create sample-linked observations, interval descriptors and trajectory plots."""
    sample_key = design.get("sample_id") or design.get("experimental_unit")
    sample_name_key = design.get("sample_name")
    if not sample_key:
        return {
            "status": "SAMPLE_IDENTITY_MISSING", "sample_identity_variable": None,
            "sample_name_variable": sample_name_key, "figure_count": 0,
            "figures": [], "image_paths": [], "files": [],
            "note": "Per-sample trajectories require a researcher-confirmed sample_id or experimental_unit.",
        }

    try:
        import matplotlib  # noqa: F401
    except ImportError:
        return {
            "status": "DEPENDENCY_MISSING", "sample_identity_variable": sample_key,
            "sample_name_variable": sample_name_key, "figure_count": 0,
            "figures": [], "image_paths": [], "files": [],
        }

    out_dir = output / "sample_time_series"
    out_dir.mkdir(parents=True, exist_ok=True)
    plot_data_dir = plot_root / "plot_data"
    plot_data_dir.mkdir(parents=True, exist_ok=True)
    categorical_factors = [
        name for name in plan.get("factors", [])
        if name in roles and roles[name].get("data_type") == "categorical"
    ]
    all_figures: list[dict[str, Any]] = []
    all_image_paths: list[str] = []
    all_file_paths: list[Path] = []
    analyses: list[dict[str, Any]] = []
    figure_counter = figure_start
    output_counter = 1

    for time_name in plan.get("time_variables", []):
        time_role = roles.get(time_name, {})
        normalized, time_meta = _normalize_time_values(rows, time_name, time_role.get("unit"))
        by_row = {item["source_row"]: item for item in normalized}

        for outcome in plan.get("response_variables", []):
            analysis_file_start = len(all_file_paths)
            observation_records: list[dict[str, Any]] = []
            selected: list[dict[str, Any]] = []
            sample_names: dict[str, set[str]] = defaultdict(set)
            sample_name_missing_rows: dict[str, int] = defaultdict(int)
            sample_factor_values: dict[str, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))

            for source_row, row in enumerate(rows, start=2):
                sample_id = (row.get(sample_key) or "").strip()
                sample_name = (row.get(sample_name_key) or "").strip() if sample_name_key else ""
                time_item = by_row[source_row]
                outcome_value = _number(row.get(outcome))
                label = f"{sample_id} — {sample_name}" if sample_name else sample_id
                if sample_id:
                    if sample_name:
                        sample_names[sample_id].add(sample_name)
                    else:
                        sample_name_missing_rows[sample_id] += 1
                    for factor in categorical_factors:
                        value = (row.get(factor) or "").strip()
                        sample_factor_values[sample_id][factor].add(value or "__MISSING__")

                record = {
                    "source_row": source_row, "sample_id": sample_id, "sample_name": sample_name,
                    "sample_display_name": label, "time_raw": time_item["time_raw"],
                    "time_order_value": time_item["time_order_value"],
                    "time_seconds": time_item["time_seconds"], "time_minutes": time_item["time_minutes"],
                    "time_unit_detected": time_item["time_unit_detected"],
                    "time_conversion_factor_to_seconds": time_item["time_conversion_factor_to_seconds"],
                    "time_parse_status": time_item["time_parse_status"],
                    "outcome_variable": outcome, "outcome_value": outcome_value,
                }
                for factor in categorical_factors:
                    record[f"condition__{factor}"] = row.get(factor, "")
                observation_records.append(record)

                if sample_id and outcome_value is not None and time_item["time_order_value"] is not None:
                    selected.append({
                        **record, "time_value": float(time_item["time_order_value"]),
                        "time_seconds_value": time_item["time_seconds"],
                        "time_is_normalized": time_item["time_seconds"] is not None,
                    })

            obs_path = out_dir / f"sample_observations_{output_counter:03d}.csv"
            _write_csv(obs_path, list(observation_records[0]) if observation_records else [], observation_records)
            all_file_paths.append(obs_path)
            output_counter += 1

            grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
            for record in selected:
                grouped[record["sample_id"]].append(record)

            sample_summaries: list[dict[str, Any]] = []
            interval_records: list[dict[str, Any]] = []
            point_records: list[dict[str, Any]] = []
            for sample_id, sample_records in sorted(grouped.items()):
                sample_records.sort(key=lambda item: (item["time_value"], item["source_row"]))
                display_names = sample_names.get(sample_id, set())
                sample_name = next(iter(display_names)) if len(display_names) == 1 else ""
                name_status = (
                    "MULTIPLE_NAMES" if len(display_names) > 1 else
                    "NOT_MAPPED" if not sample_name_key else
                    "MISSING" if not display_names else
                    "PARTIAL_MISSING" if sample_name_missing_rows.get(sample_id, 0) else
                    "CONFIRMED_SINGLE_NAME"
                )
                stable_factors: dict[str, str] = {}
                for factor in categorical_factors:
                    values = sample_factor_values[sample_id].get(factor, set())
                    stable_factors[factor] = next(iter(values)) if len(values) == 1 else (
                        "__MISSING__" if not values else "__VARIES_WITHIN_SAMPLE__"
                    )
                by_time: dict[float, list[dict[str, Any]]] = defaultdict(list)
                for record in sample_records:
                    by_time[record["time_value"]].append(record)
                points: list[dict[str, Any]] = []
                for time_value, time_records in sorted(by_time.items()):
                    mean_value = sum(item["outcome_value"] for item in time_records) / len(time_records)
                    points.append({
                        "time_value": time_value, "outcome_mean": mean_value,
                        "n_observations": len(time_records),
                        "source_rows": [item["source_row"] for item in time_records],
                        "time_raw_values": sorted({item["time_raw"] for item in time_records}),
                    })
                    point_records.append({
                        "sample_id": sample_id, "sample_name": sample_name,
                        "sample_display_name": f"{sample_id} — {sample_name}" if sample_name else sample_id,
                        "time_value": time_value, "outcome_mean": mean_value,
                        "n_observations": len(time_records),
                        "source_rows": ";".join(str(item["source_row"]) for item in time_records),
                        **{f"condition__{key}": value for key, value in stable_factors.items()},
                    })

                condition_values_complete = all(
                    value not in {"", "__MISSING__", "__VARIES_WITHIN_SAMPLE__"}
                    for value in stable_factors.values()
                )
                condition_bundle = (
                    json.dumps(stable_factors, ensure_ascii=False, sort_keys=True)
                    if stable_factors and condition_values_complete else ""
                )
                for point in points:
                    point["condition_bundle"] = condition_bundle
                for point_record in point_records:
                    if point_record["sample_id"] == sample_id:
                        point_record["condition_bundle"] = condition_bundle
                first, last = points[0], points[-1]
                has_repeated_timepoints = len(points) >= 2
                delta = last["outcome_mean"] - first["outcome_mean"] if has_repeated_timepoints else None
                elapsed_raw = last["time_value"] - first["time_value"] if has_repeated_timepoints else None
                slope, r_squared = _linear_trend([(p["time_value"], p["outcome_mean"]) for p in points])
                if time_meta["canonical_unit"] in {"s", "s_from_first_timestamp"}:
                    elapsed_seconds = elapsed_raw
                    average_change_per_minute = (
                        delta / (elapsed_seconds / 60.0)
                        if delta is not None and elapsed_seconds is not None and elapsed_seconds > 0 else None
                    )
                    slope_per_minute = slope * 60.0 if slope is not None else None
                    slope_per_unscaled_unit = None
                    rate_label = f"{outcome} per minute"
                else:
                    elapsed_seconds = None
                    average_change_per_minute = None
                    slope_per_minute = None
                    slope_per_unscaled_unit = slope
                    rate_label = f"{outcome} per unscaled time unit (unit unknown)"
                differences = [points[i + 1]["outcome_mean"] - points[i]["outcome_mean"]
                               for i in range(len(points) - 1)]
                if len(points) < 2:
                    monotonicity = "INSUFFICIENT_TIMEPOINTS"
                elif all(value == 0 for value in differences):
                    monotonicity = "NO_CHANGE"
                elif all(value >= 0 for value in differences):
                    monotonicity = "NONDECREASING"
                elif all(value <= 0 for value in differences):
                    monotonicity = "NONINCREASING"
                else:
                    monotonicity = "NON_MONOTONIC"
                summary_record = {
                    "sample_id": sample_id, "sample_name": sample_name,
                    "sample_name_values": ";".join(sorted(display_names)),
                    "sample_name_status": name_status,
                    "sample_name_missing_rows": sample_name_missing_rows.get(sample_id, 0),
                    "sample_display_name": f"{sample_id} — {sample_name}" if sample_name else sample_id,
                    "n_observations": len(sample_records), "n_distinct_timepoints": len(points),
                    "n_duplicate_timepoint_observations": len(sample_records) - len(points),
                    "first_time_raw": ";".join(first["time_raw_values"]),
                    "last_time_raw": ";".join(last["time_raw_values"]),
                    "first_time_order_value": first["time_value"],
                    "last_time_order_value": last["time_value"],
                    "elapsed_time_in_time_order_scale": elapsed_raw,
                    "time_order_unit": time_meta["canonical_unit"],
                    "elapsed_time_seconds": elapsed_seconds,
                    "elapsed_time_minutes": elapsed_seconds / 60.0 if elapsed_seconds is not None else None,
                    "first_outcome_mean": first["outcome_mean"],
                    "last_outcome_mean": last["outcome_mean"],
                    "endpoint_change": delta, "minimum_outcome": min(p["outcome_mean"] for p in points),
                    "maximum_outcome": max(p["outcome_mean"] for p in points),
                    "mean_timepoint_outcome": sum(p["outcome_mean"] for p in points) / len(points),
                    "condition_bundle": condition_bundle,
                    "sd_of_timepoint_means": _std([p["outcome_mean"] for p in points]),
                    "linear_trend_slope_per_minute": slope_per_minute,
                    "linear_trend_slope_per_unscaled_time_unit": slope_per_unscaled_unit,
                    "linear_trend_r_squared": r_squared,
                    "average_change_per_minute": average_change_per_minute,
                    "rate_unit_label": rate_label,
                    "endpoint_change_direction": (
                        "INSUFFICIENT_TIMEPOINTS" if delta is None else
                        "INCREASED" if delta > 0 else
                        "DECREASED" if delta < 0 else "NO_ENDPOINT_CHANGE"
                    ),
                    "trajectory_monotonicity": monotonicity,
                    "source_rows": ";".join(str(item["source_row"]) for item in sample_records),
                    **{f"condition__{key}": value for key, value in stable_factors.items()},
                }
                sample_summaries.append(summary_record)

                for index in range(len(points) - 1):
                    earlier, later = points[index], points[index + 1]
                    elapsed = later["time_value"] - earlier["time_value"]
                    change = later["outcome_mean"] - earlier["outcome_mean"]
                    interval_records.append({
                        "sample_id": sample_id, "sample_name": sample_name,
                        "time_from": earlier["time_value"], "time_to": later["time_value"],
                        "time_delta_in_time_order_scale": elapsed,
                        "time_order_unit": time_meta["canonical_unit"],
                        "time_delta_seconds": elapsed if elapsed_seconds is not None else None,
                        "outcome_from": earlier["outcome_mean"], "outcome_to": later["outcome_mean"],
                        "outcome_change": change,
                        "change_per_minute": change * 60.0 / elapsed if elapsed > 0 and elapsed_seconds is not None else None,
                        "change_per_unscaled_time_unit": change / elapsed if elapsed > 0 and elapsed_seconds is None else None,
                        "rate_status": "COMPUTED" if elapsed > 0 else "ZERO_TIME_INTERVAL",
                        "source_rows_from": ";".join(str(value) for value in earlier["source_rows"]),
                        "source_rows_to": ";".join(str(value) for value in later["source_rows"]),
                    })

            summary_fields = list(sample_summaries[0]) if sample_summaries else [
                "sample_id", "sample_name", "n_observations", "endpoint_change"
            ]
            summary_path = out_dir / f"sample_summary_{output_counter:03d}.csv"
            _write_csv(summary_path, summary_fields, sample_summaries)
            all_file_paths.append(summary_path)
            interval_fields = list(interval_records[0]) if interval_records else [
                "sample_id", "sample_name", "time_from", "time_to", "outcome_change", "change_per_minute"
            ]
            interval_path = out_dir / f"sample_intervals_{output_counter:03d}.csv"
            _write_csv(interval_path, interval_fields, interval_records)
            all_file_paths.append(interval_path)
            points_path = out_dir / f"sample_timepoint_means_{output_counter:03d}.csv"
            point_fields = list(point_records[0]) if point_records else [
                "sample_id", "sample_name", "time_value", "outcome_mean", "n_observations"
            ]
            _write_csv(points_path, point_fields, point_records)
            all_file_paths.append(points_path)
            output_counter += 1

            # Descriptive comparisons use each sample once; these are not inferential n.
            condition_summaries: list[dict[str, Any]] = []
            condition_summary_groups = [
                (factor, f"condition__{factor}") for factor in categorical_factors
            ]
            if len(categorical_factors) > 1:
                condition_summary_groups.append(("condition_bundle", "condition_bundle"))
            for factor, factor_key in condition_summary_groups:
                levels = sorted({
                    record.get(factor_key, "") for record in sample_summaries
                    if record.get(factor_key) not in ("", "__MISSING__", "__VARIES_WITHIN_SAMPLE__")
                })
                for level in levels:
                    group = [record for record in sample_summaries if record.get(factor_key) == level]
                    changes = [
                        float(record["endpoint_change"]) for record in group
                        if record.get("endpoint_change") is not None
                    ]
                    slopes = [
                        float(record["linear_trend_slope_per_minute"])
                        for record in group if record.get("linear_trend_slope_per_minute") is not None
                    ] if time_meta["canonical_unit"] in {"s", "s_from_first_timestamp"} else [
                        float(record["linear_trend_slope_per_unscaled_time_unit"])
                        for record in group if record.get("linear_trend_slope_per_unscaled_time_unit") is not None
                    ]
                    condition_summaries.append({
                        "grouping_factor": factor, "condition": level,
                        "n_samples": len(group),
                        "n_samples_with_observed_change": len(changes),
                        "n_observations": sum(int(record["n_observations"]) for record in group),
                        "mean_sample_endpoint_change": sum(changes) / len(changes) if changes else None,
                        "sd_sample_endpoint_change": _std(changes),
                        "mean_sample_linear_trend_slope": sum(slopes) / len(slopes) if slopes else None,
                        "linear_trend_slope_unit": (
                            f"{outcome} per minute" if time_meta["canonical_unit"] in {"s", "s_from_first_timestamp"}
                            else f"{outcome} per unscaled time unit (unit unknown)"
                        ),
                        "mean_sample_rate_per_minute": (
                            sum(float(record["average_change_per_minute"]) for record in group
                                if record.get("average_change_per_minute") is not None)
                            / sum(1 for record in group if record.get("average_change_per_minute") is not None)
                            if any(record.get("average_change_per_minute") is not None for record in group) else None
                        ),
                        "sample_ids": ";".join(record["sample_id"] for record in group),
                    })
            condition_path = out_dir / f"condition_sample_summary_{output_counter:03d}.csv"
            condition_fields = list(condition_summaries[0]) if condition_summaries else [
                "grouping_factor", "condition", "n_samples", "mean_sample_endpoint_change"
            ]
            _write_csv(condition_path, condition_fields, condition_summaries)
            all_file_paths.append(condition_path)
            output_counter += 1

            # Build one sample-level trajectory plot. The legend is suppressed for
            # large sample counts; the corresponding IDs/names remain in the tables.
            longitudinal_sample_ids = {
                record["sample_id"] for record in sample_summaries
                if record["n_distinct_timepoints"] >= 2
            }
            sample_figure_status = "INSUFFICIENT_REPEATED_TIMEPOINTS"
            trajectory_points = [
                point for point in point_records if point["sample_id"] in longitudinal_sample_ids
            ]
            if len(trajectory_points) >= 2:
                if time_meta["canonical_unit"] == "s":
                    plot_x = lambda value: value / 60.0
                    x_label = "Elapsed time (min)"
                elif time_meta["canonical_unit"] == "s_from_first_timestamp":
                    plot_x = lambda value: value / 86400.0
                    x_label = "Elapsed time (day)"
                else:
                    plot_x = lambda value: value
                    x_label = f"{time_name} (unit not declared)"
                trajectory_records = []
                for point in trajectory_points:
                    trajectory_records.append({
                        **point, "plot_time": plot_x(float(point["time_value"])),
                        "plot_series": point["sample_display_name"],
                    })
                fig_id = f"FIG-{figure_counter:03d}"
                figure_counter += 1
                fig_path = plot_root / f"{fig_id.lower()}.png"
                data_path = plot_data_dir / f"{fig_id.lower()}_plot_data.csv"
                figure = _figure(
                    trajectory_records, fig_path, data_path,
                    figure_id=fig_id, figure_type="sample_trajectories",
                    x_key="plot_time", y_key="outcome_mean", x_label=x_label,
                    y_label=outcome, title=f"Individual sample trajectories: {outcome}",
                    group_key="plot_series",
                    source_rows=[int(row) for item in selected for row in [item["source_row"]]],
                    metadata={
                        "outcome": outcome, "time_variable": time_name,
                        "sample_identity_variable": sample_key,
                        "sample_name_variable": sample_name_key,
                        "sample_count": len(longitudinal_sample_ids),
                        "samples_with_one_timepoint": sum(
                            1 for record in sample_summaries if record["n_distinct_timepoints"] == 1
                        ),
                        "time_normalization_status": time_meta["status"],
                        "time_canonical_unit": time_meta["canonical_unit"],
                        "plot_font_support": plot_font_support,
                    },
                )
                figure["image_path"] = str(fig_path.relative_to(output))
                figure["plot_data_path"] = str(data_path.relative_to(output))
                all_figures.append(figure)
                all_image_paths.append(figure["image_path"])
                all_file_paths.extend([fig_path, data_path])
                sample_figure_status = "GENERATED"

            # Condition-level trajectories first average repeat records within each
            # longitudinal sample/time, then average sample means so dense samples do not dominate.
            condition_plot_groups = [(factor, f"condition__{factor}") for factor in categorical_factors]
            if len(categorical_factors) > 1:
                condition_plot_groups.append(("condition_bundle", "condition_bundle"))
            if time_meta["canonical_unit"] == "s":
                group_plot_x = lambda value: value / 60.0
                group_x_label = "Elapsed time (min)"
            elif time_meta["canonical_unit"] == "s_from_first_timestamp":
                group_plot_x = lambda value: value / 86400.0
                group_x_label = "Elapsed time (day)"
            else:
                group_plot_x = lambda value: value
                group_x_label = f"{time_name} (unit not declared)"
            for factor, factor_key in condition_plot_groups:
                # Select eligible longitudinal samples independently for each factor.
                # Filtering after aggregation would either reference an unbound variable
                # on the first pass or reuse the previous factor's eligible records.
                eligible_point_records = [
                    point for point in point_records
                    if point["sample_id"] in longitudinal_sample_ids
                    and point.get(factor_key, "") not in ("", "__MISSING__", "__VARIES_WITHIN_SAMPLE__")
                ]
                condition_points: dict[tuple[str, float], list[float]] = defaultdict(list)
                for point in eligible_point_records:
                    level = point.get(factor_key, "")
                    if level and level not in {"__MISSING__", "__VARIES_WITHIN_SAMPLE__"}:
                        condition_points[(str(level), float(point["time_value"]))].append(float(point["outcome_mean"]))
                condition_records: list[dict[str, Any]] = []
                for (level, time_value), values in sorted(condition_points.items(), key=lambda item: (item[0][0], item[0][1])):
                    condition_records.append({
                        "condition": level, "time_value": time_value,
                        "time_order_unit": time_meta["canonical_unit"],
                        "plot_time": group_plot_x(time_value),
                        "outcome_mean_across_samples": sum(values) / len(values),
                        "n_samples": len(values), "sd_across_sample_means": _std(values),
                    })
                if len(condition_records) >= 2 and len({item["condition"] for item in condition_records}) >= 1:
                    fig_id = f"FIG-{figure_counter:03d}"
                    figure_counter += 1
                    fig_path = plot_root / f"{fig_id.lower()}.png"
                    data_path = plot_data_dir / f"{fig_id.lower()}_plot_data.csv"
                    figure = _figure(
                        condition_records, fig_path, data_path,
                        figure_id=fig_id, figure_type="condition_time_series",
                        x_key="plot_time", y_key="outcome_mean_across_samples",
                        x_label=group_x_label, y_label=outcome,
                        title=(
                            f"Sample-averaged trajectories by condition combination: {outcome}"
                            if factor == "condition_bundle"
                            else f"Sample-averaged trajectories by {factor}: {outcome}"
                        ),
                        group_key="condition",
                        source_rows=[
                            int(source_row)
                            for point in eligible_point_records
                            for source_row in str(point["source_rows"]).split(";")
                            if source_row
                        ],
                        metadata={
                            "outcome": outcome, "time_variable": time_name,
                            "grouping_factor": factor, "sample_identity_variable": sample_key,
                            "condition_factors": categorical_factors if factor == "condition_bundle" else [factor],
                            "plot_font_support": plot_font_support,
                            "aggregation": "mean of sample-time means; each sample contributes at most once per time point",
                            "n_samples_by_time": [
                                {"condition": item["condition"], "time_value": item["time_value"],
                                 "n_samples": item["n_samples"]}
                                for item in condition_records
                            ],
                        },
                    )
                    figure["image_path"] = str(fig_path.relative_to(output))
                    figure["plot_data_path"] = str(data_path.relative_to(output))
                    all_figures.append(figure)
                    all_image_paths.append(figure["image_path"])
                    all_file_paths.extend([fig_path, data_path])

            analysis_record = {
                "status": "COMPLETED" if sample_summaries else "INSUFFICIENT_DATA",
                "outcome": outcome, "time_variable": time_name,
                "sample_identity_variable": sample_key, "sample_name_variable": sample_name_key,
                "sample_count": len(sample_summaries),
                "samples_with_multiple_timepoints": sum(1 for item in sample_summaries if item["n_distinct_timepoints"] >= 2),
                "observation_count": len(rows), "analysed_observation_count": len(selected),
                "rows_missing_sample_id": sum(1 for row in rows if not (row.get(sample_key) or "").strip()),
                "rows_missing_sample_name": (
                    sum(1 for row in rows if not (row.get(sample_name_key) or "").strip())
                    if sample_name_key else None
                ),
                "time_normalization": time_meta,
                "sample_summaries": sample_summaries,
                "condition_summaries": condition_summaries,
                "sample_figure_status": sample_figure_status,
                "files": [
                    {"path": str(path.relative_to(output)), "sha256": _sha256(path)}
                    for path in all_file_paths[analysis_file_start:] if path.is_file()
                ],
                "notes": [
                    "n_samples counts distinct declared sample identifiers; it is not an independent-replicate count.",
                    "Endpoint changes and slopes describe the measured outcome, not a chemical conversion rate or kinetic constant.",
                    "Condition comparisons are descriptive sample-level summaries; no independence or randomization is inferred.",
                ],
            }
            analyses.append(analysis_record)

    result_path = out_dir / "sample_time_series_summary.json"
    result = {
        "schema_version": "1.0.0", "status": "COMPLETED" if analyses else "NO_TIME_VARIABLES",
        "sample_identity_variable": sample_key, "sample_name_variable": sample_name_key,
        "analyses": analyses, "figure_count": len(all_figures),
        "interpretation_boundary": (
            "Measured-outcome trajectories and descriptive slopes are not automatically chemical reaction rates, "
            "conversion yields, thermodynamic quantities or causal effects."
        ),
    }
    result["files"] = [
        {"path": str(path.relative_to(output)), "sha256": _sha256(path)}
        for path in all_file_paths if path.is_file()
    ]
    result_path.write_text(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    all_file_paths.append(result_path)
    return {
        "status": result["status"], "sample_identity_variable": sample_key,
        "sample_name_variable": sample_name_key, "analyses": analyses,
        "figure_count": len(all_figures), "figures": all_figures,
        "image_paths": all_image_paths,
        "files": [{"path": str(path.relative_to(output)), "sha256": _sha256(path)} for path in all_file_paths],
        "summary_path": str(result_path.relative_to(output)),
    }
