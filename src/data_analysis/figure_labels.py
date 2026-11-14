"""Figure axis label formatting and semantic unit helpers."""
from __future__ import annotations

import re
from typing import Any

_DIMENSIONLESS_UNITS = {
    "", "-", "−", "—", "1", "dimensionless", "unitless", "none", "n/a", "na"
}
_DIMENSIONLESS_SUFFIX = re.compile(
    r"\s*\((?:-|−|—|1|dimensionless|unitless)\)\s*$",
    flags=re.IGNORECASE,
)


def is_dimensionless_unit(unit: str | None) -> bool:
    """Return whether a unit token denotes a dimensionless quantity."""
    return (unit or "").strip().casefold() in _DIMENSIONLESS_UNITS


def format_axis_label(label: str, unit: str | None) -> str:
    """Format quantity plus unit, omitting placeholders for dimensionless axes."""
    base = (label or "").strip()
    unit_text = (unit or "").strip()
    if not base:
        raise ValueError("axis quantity label must not be empty")
    if is_dimensionless_unit(unit_text):
        return _DIMENSIONLESS_SUFFIX.sub("", base).strip()
    if not unit_text:
        return base
    if re.search(rf"\(\s*{re.escape(unit_text)}\s*\)\s*$", base):
        return base
    return f"{base} ({unit_text})"


def apply_axis_labels(axis: Any, metadata: dict[str, Any]) -> None:
    """Set visible x/y labels from axis metadata with dimensionless-unit cleanup."""
    x_axis = metadata.get("x", {})
    y_axis = metadata.get("y", {})
    x_label = x_axis.get("label") or x_axis.get("quantity")
    y_label = y_axis.get("label") or y_axis.get("quantity")
    axis.set_xlabel(
        format_axis_label(x_label, x_axis.get("unit"))
        if x_axis.get("display_label", True) else ""
    )
    axis.set_ylabel(
        format_axis_label(y_label, y_axis.get("unit"))
        if y_axis.get("display_label", True) else ""
    )


def normalize_axis_metadata(axis_metadata: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Return a copy with display labels normalized but unit provenance preserved."""
    normalized: list[dict[str, Any]] = []
    for item in axis_metadata:
        clean_item: dict[str, Any] = {}
        for dimension in ("x", "y"):
            axis = dict(item.get(dimension, {}))
            label = axis.get("label") or axis.get("quantity")
            unit = axis.get("unit")
            if label:
                axis["label"] = format_axis_label(label, unit)
            clean_item[dimension] = axis
        normalized.append(clean_item)
    return normalized
