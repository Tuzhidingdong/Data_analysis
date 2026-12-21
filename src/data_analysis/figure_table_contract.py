"""Portable figure/table handoff contract for downstream writing workflows."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import hashlib
import json
import ntpath
import posixpath
from pathlib import Path
from typing import Any


_CONTRACT_VERSION = "1.0.0"
_VALID_PREFLIGHT_STATES = {
    "PASS": True, "PASSED": True, "WARN": True, "WARNING": True,
    "FAIL": False, "FAILED": False,
}


def _normalise_relative_path(value: str | Path) -> str:
    """Return a portable project-relative POSIX path, including for Windows paths."""
    raw = str(value).strip()
    if not raw or "\x00" in raw:
        raise ValueError("file_path must be a non-empty path")
    raw = raw.replace("\\", "/")
    _drive, tail = ntpath.splitdrive(raw)
    if _drive:
        raw = tail
    raw = raw.lstrip("/")
    normalized = posixpath.normpath(raw)
    if normalized in {"", ".", ".."} or normalized.startswith("../"):
        raise ValueError("file_path must resolve to a project-relative path")
    return normalized


def _canonical_json_sha256(payload: Mapping[str, Any]) -> str:
    try:
        encoded = json.dumps(
            payload, ensure_ascii=False, sort_keys=True,
            separators=(",", ":"), allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise ValueError("preflight_report must contain finite JSON-compatible values") from exc
    return hashlib.sha256(encoded).hexdigest()


def _panel_id(panel: Any) -> str | None:
    if isinstance(panel, str):
        return panel
    if isinstance(panel, Mapping):
        value = panel.get("panel_id", panel.get("id"))
        return str(value) if value is not None else None
    return None


def _validate_json_value(value: Any, name: str) -> None:
    try:
        json.dumps(value, ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be JSON-compatible and finite") from exc


def build_figure_contract_entry(
    figure_id: str,
    file_path: str | Path,
    *,
    preflight_report: dict[str, Any],
    coordinate_system: str = "none",
    panels: Sequence[Any] = (),
    entity_colors: Mapping[str, Any] | None = None,
    atom_color_key: str | None = None,
    atom_legend_panel: str | None = None,
    displayed_values: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Build a schema-complete entry; entity_colors also accepts molecular render metadata."""
    if not isinstance(figure_id, str) or not figure_id.strip():
        raise ValueError("figure_id must be a non-empty string")
    if not isinstance(coordinate_system, str) or not coordinate_system.strip():
        raise ValueError("coordinate_system must be a non-empty string")
    if not isinstance(preflight_report, Mapping):
        raise ValueError("preflight_report must be a mapping")
    status = str(preflight_report.get("status", "")).strip().upper()
    if status not in _VALID_PREFLIGHT_STATES:
        raise ValueError(f"unrecognised preflight status: {status or '<missing>'}")

    if displayed_values is None:
        displayed: dict[str, Any] = {}
    elif isinstance(displayed_values, Mapping):
        displayed = dict(displayed_values)
    else:
        raise ValueError("displayed_values must be a mapping")
    if any(
        not isinstance(key, str)
        or isinstance(value, bool)
        or not isinstance(value, (str, int, float))
        for key, value in displayed.items()
    ):
        raise ValueError("displayed_values values must be strings or numbers")
    _validate_json_value(displayed, "displayed_values")

    if isinstance(panels, str):
        panel_values = [panels]
    elif isinstance(panels, Sequence):
        panel_values = list(panels)
    else:
        raise ValueError("panels must be a sequence")
    if not all(isinstance(panel, (str, Mapping)) for panel in panel_values):
        raise ValueError("each panel must be a string ID or mapping")
    _validate_json_value(panel_values, "panels")

    color_map: dict[str, str] = {}
    if entity_colors is not None:
        if not isinstance(entity_colors, Mapping):
            raise ValueError("entity_colors must be a mapping")
        supplied_colors = dict(entity_colors)
        render_metadata = any(
            key in supplied_colors
            for key in ("entity_colors", "atom_color_key", "atom_legend_panel", "legend")
        )
        if render_metadata:
            raw_colors = supplied_colors.get("entity_colors", {})
            if raw_colors is None:
                raw_colors = {}
            if not isinstance(raw_colors, Mapping):
                raise ValueError("render metadata entity_colors must be a mapping")
            color_map = dict(raw_colors)
            if atom_color_key is None:
                candidate = supplied_colors.get("atom_color_key")
                atom_color_key = str(candidate) if candidate else None
            if atom_legend_panel is None:
                candidate_panel = supplied_colors.get("atom_legend_panel")
                atom_legend_panel = (
                    str(candidate_panel) if candidate_panel is not None else None
                )
                if atom_legend_panel is None and supplied_colors.get("legend") is not None:
                    if len(panel_values) == 1:
                        atom_legend_panel = _panel_id(panel_values[0])
        else:
            color_map = supplied_colors

    if any(not isinstance(key, str) or not isinstance(value, str)
           for key, value in color_map.items()):
        raise ValueError("entity_colors must map string entity IDs to color strings")
    _validate_json_value(color_map, "entity_colors")
    if atom_color_key is not None and not isinstance(atom_color_key, str):
        raise ValueError("atom_color_key must be a string or None")
    if atom_legend_panel is not None and not isinstance(atom_legend_panel, str):
        raise ValueError("atom_legend_panel must be a string or None")

    return {
        "figure_id": figure_id.strip(),
        "file_path": _normalise_relative_path(file_path),
        "coordinate_system": coordinate_system.strip(),
        "panels": panel_values,
        "entity_colors": color_map,
        "atom_color_key": atom_color_key,
        "atom_legend_panel": atom_legend_panel,
        "displayed_values": displayed,
        "preflight_passed": _VALID_PREFLIGHT_STATES[status],
        "preflight_sha256": _canonical_json_sha256(preflight_report),
    }


def _normalise_figure_entry(entry: Mapping[str, Any]) -> dict[str, Any]:
    required = {
        "figure_id", "file_path", "coordinate_system", "panels", "entity_colors",
        "atom_color_key", "atom_legend_panel", "displayed_values",
        "preflight_passed", "preflight_sha256",
    }
    missing = sorted(required - set(entry))
    if missing:
        raise ValueError(f"figure entry is missing required fields: {', '.join(missing)}")
    normalized = dict(entry)
    for key in ("figure_id", "coordinate_system"):
        if not isinstance(normalized[key], str) or not normalized[key].strip():
            raise ValueError(f"figure entry {key} must be a non-empty string")
    normalized["file_path"] = _normalise_relative_path(normalized["file_path"])
    if not isinstance(normalized["panels"], list):
        raise ValueError("figure entry panels must be an array")
    if not all(isinstance(item, (str, Mapping)) for item in normalized["panels"]):
        raise ValueError("figure entry panels must contain strings or mappings")
    if not isinstance(normalized["entity_colors"], Mapping):
        raise ValueError("figure entry entity_colors must be an object")
    if any(not isinstance(key, str) or not isinstance(value, str)
           for key, value in normalized["entity_colors"].items()):
        raise ValueError("figure entry entity_colors must map strings to strings")
    for key in ("atom_color_key", "atom_legend_panel"):
        if normalized[key] is not None and not isinstance(normalized[key], str):
            raise ValueError(f"figure entry {key} must be a string or null")
    if not isinstance(normalized["displayed_values"], Mapping):
        raise ValueError("figure entry displayed_values must be an object")
    if any(
        not isinstance(key, str)
        or isinstance(value, bool)
        or not isinstance(value, (str, int, float))
        for key, value in normalized["displayed_values"].items()
    ):
        raise ValueError("figure entry displayed_values values must be strings or numbers")
    if not isinstance(normalized["preflight_passed"], bool):
        raise ValueError("figure entry preflight_passed must be a boolean")
    digest = normalized["preflight_sha256"]
    if not isinstance(digest, str) or len(digest) != 64 or any(
        character not in "0123456789abcdef" for character in digest.lower()
    ):
        raise ValueError("figure entry preflight_sha256 must be a 64-character SHA-256")
    normalized["entity_colors"] = dict(normalized["entity_colors"])
    normalized["displayed_values"] = dict(normalized["displayed_values"])
    _validate_json_value(normalized, "figure entry")
    return normalized


def _normalise_table_entry(entry: Mapping[str, Any]) -> dict[str, Any]:
    if not isinstance(entry, Mapping):
        raise ValueError("each table entry must be an object")
    normalized = dict(entry)
    if not isinstance(normalized.get("table_id"), str) or not normalized["table_id"].strip():
        raise ValueError("table entry table_id must be a non-empty string")
    if "file_path" not in normalized:
        raise ValueError("table entry is missing required field: file_path")
    normalized["file_path"] = _normalise_relative_path(normalized["file_path"])
    _validate_json_value(normalized, "table entry")
    return normalized


def export_figure_table_contract(
    figures: Sequence[Mapping[str, Any]],
    tables: Sequence[Mapping[str, Any]],
    *,
    si_counts: Mapping[str, int] | None = None,
    output_path: str | Path | None = None,
) -> dict[str, Any]:
    """Validate and write the UTF-8 v1.0.0 writing-side read-only contract."""
    if isinstance(figures, (str, bytes)) or not isinstance(figures, Sequence):
        raise ValueError("figures must be a sequence of figure objects")
    if isinstance(tables, (str, bytes)) or not isinstance(tables, Sequence):
        raise ValueError("tables must be a sequence of table objects")
    normalized_figures = []
    for index, entry in enumerate(figures):
        if not isinstance(entry, Mapping):
            raise ValueError(f"figure entry at index {index} must be an object")
        normalized_figures.append(_normalise_figure_entry(entry))
    normalized_tables = [_normalise_table_entry(entry) for entry in tables]

    if si_counts is None:
        supplied_si_counts: dict[str, int] = {}
    elif isinstance(si_counts, Mapping):
        supplied_si_counts = dict(si_counts)
    else:
        raise ValueError("si_counts must be a mapping")

    aliases = {
        "si_figures": ("si_figures", "figures"),
        "si_tables": ("si_tables", "tables"),
        "si_references": ("si_references", "references"),
    }
    accepted_keys = {alias for group in aliases.values() for alias in group}
    unknown_keys = sorted(set(supplied_si_counts) - accepted_keys)
    if unknown_keys:
        raise ValueError(f"unknown si_counts key(s): {', '.join(map(str, unknown_keys))}")

    normalized_si_counts: dict[str, int] = {}
    for canonical, names in aliases.items():
        present = [(name, supplied_si_counts[name]) for name in names if name in supplied_si_counts]
        if len(present) == 2 and present[0][1] != present[1][1]:
            raise ValueError(f"conflicting aliases supplied for {canonical}")
        value = present[0][1] if present else 0
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise ValueError(f"si_counts values must be non-negative integers ({canonical})")
        normalized_si_counts[canonical] = value

    payload = {
        "schema_version": _CONTRACT_VERSION,
        "figures": normalized_figures,
        "tables": normalized_tables,
        "counts": {
            "figure_count": len(normalized_figures),
            "table_count": len(normalized_tables),
            **normalized_si_counts,
        },
    }
    _validate_json_value(payload, "figure_table_contract")
    target = Path(output_path) if output_path is not None else (
        Path.cwd() / "figure_table_contract.json"
    )
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_suffix(target.suffix + ".tmp")
    temporary.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    temporary.replace(target)
    return payload


def format_shared_metric(
    value: int | float | Decimal,
    *,
    decimals: int = 2,
    suffix: str = "",
    unit: str = "",
) -> str:
    """Format displayed numeric values consistently using decimal half-up rounding."""
    if isinstance(value, bool):
        raise ValueError("value must be a finite numeric value")
    if isinstance(decimals, bool) or not isinstance(decimals, int) or decimals < 0:
        raise ValueError("decimals must be a non-negative integer")
    if not isinstance(suffix, str) or not isinstance(unit, str):
        raise ValueError("suffix and unit must be strings")
    try:
        number = Decimal(str(value))
        if not number.is_finite():
            raise ValueError("value must be finite")
        rounded = number.quantize(Decimal(1).scaleb(-decimals), rounding=ROUND_HALF_UP)
    except (InvalidOperation, ValueError) as exc:
        raise ValueError("value must be a finite numeric value") from exc
    formatted = f"{rounded:.{decimals}f}{suffix}"
    return f"{formatted} {unit}" if unit else formatted


__all__ = [
    "build_figure_contract_entry",
    "export_figure_table_contract",
    "format_shared_metric",
]
