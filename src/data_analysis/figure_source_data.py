"""Deterministic publication-figure source-data export and provenance helpers."""
from __future__ import annotations

import csv
import hashlib
import math
from pathlib import Path
from typing import Any, Mapping, Sequence

from .artifact_store import register_derived_artifact


def _cell(value: Any) -> str:
    if value is None:
        return ""
    if hasattr(value, "item") and callable(value.item):
        value = value.item()
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("Source Data cannot contain NaN or infinite numeric values")
        return format(value, ".17g")
    return str(value)


def write_source_data_csv(
    project_root: str | Path,
    output_path: str | Path,
    *,
    columns: Mapping[str, Sequence[Any]],
    units: Mapping[str, str] | None = None,
    source_artifact_ids: Sequence[str],
    operation_id: str,
    operation_version: str = "1.0.0",
    provenance: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Write exact plotting arrays to UTF-8 CSV and register the file as a derived Artifact.

    Numeric values use 17 significant digits, sufficient for binary64 round-trip.
    The function never applies rounding, smoothing, sorting, interpolation or filtering.
    """
    if not columns:
        raise ValueError("Source Data requires at least one column")
    names = list(columns)
    if any(not isinstance(name, str) or not name.strip() for name in names):
        raise ValueError("Source Data column names must be non-empty strings")
    lengths = {len(columns[name]) for name in names}
    if len(lengths) != 1 or not lengths or next(iter(lengths)) < 1:
        raise ValueError("Source Data columns must have one equal, non-zero row count")
    if not source_artifact_ids:
        raise ValueError("Source Data must reference at least one registered source Artifact")

    root = Path(project_root).expanduser().resolve()
    target = Path(output_path).expanduser().resolve()
    derived_root = (root / "data" / "derived").resolve()
    try:
        target.relative_to(derived_root)
    except ValueError as exc:
        raise ValueError("Source Data must be written beneath project data/derived") from exc
    target.parent.mkdir(parents=True, exist_ok=True)
    headers = [
        f"{name} [{str((units or {}).get(name, '')).strip()}]" if str((units or {}).get(name, "")).strip() else name
        for name in names
    ]
    with target.open("x", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(headers)
        row_count = next(iter(lengths))
        for row_index in range(row_count):
            writer.writerow([_cell(columns[name][row_index]) for name in names])

    digest = hashlib.sha256(target.read_bytes()).hexdigest()
    details = dict(provenance or {})
    details.update({
        "operation_id": operation_id,
        "operation_version": operation_version,
        "source_data_contract": "plot_input_arrays_v1",
        "encoding": "UTF-8",
        "numeric_format": "17 significant digits; binary64 round-trip",
        "columns": [
            {"name": name, "unit": (units or {}).get(name)}
            for name in names
        ],
        "row_count": next(iter(lengths)),
        "sha256": digest,
    })
    return register_derived_artifact(
        root,
        target,
        source_artifact_ids=list(dict.fromkeys(str(item) for item in source_artifact_ids)),
        format_id="csv_table",
        source_class="computational_output",
        parser_id="data_analysis.figure_source_data",
        parser_version="1.0.0",
        provenance=details,
        parse_status="parsed",
        parse_assurance="structurally_validated",
        quality_status="not_assessed",
        analysis_eligibility="not_assessed",
        use_status="undecided",
        limitations=[
            "Rows and numeric cells are the exact arrays passed to the corresponding plotting calls.",
            "Source Data export does not independently assess scientific validity.",
        ],
    )


def artifact_summary(descriptor: Mapping[str, Any]) -> dict[str, Any]:
    """Return the stable ID/hash/path fields used in operation outputs and evidence."""
    return {
        "artifact_id": descriptor.get("artifact_id"),
        "sha256": descriptor.get("sha256"),
        "path": descriptor.get("relative_path") or descriptor.get("stored_relative_path"),
    }
