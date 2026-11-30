"""Validated declarative plotting presets for domain-specific operations."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def load_plot_preset(preset_id: str, path: str | Path | None = None) -> dict[str, Any]:
    source = Path(path).resolve() if path else (
        Path(__file__).resolve().parents[2] / "registries" / "plot_presets.json"
    )
    data = json.loads(source.read_text(encoding="utf-8"))
    try:
        preset = data["presets"][preset_id]
    except KeyError as exc:
        raise ValueError(f"unknown figure plot preset: {preset_id}") from exc
    kind = preset.get("figure_kind")
    if kind not in {"nyquist", "bode", "generic"}:
        raise ValueError(f"unsupported figure_kind in preset {preset_id}")
    if not preset.get("required_columns"):
        raise ValueError(f"preset {preset_id} must define required_columns")
    if preset.get("default_legend_mode") not in {"inside", "none", "standalone"}:
        raise ValueError(f"preset {preset_id} has an invalid default_legend_mode")
    axes = ([preset.get("x_axis"), preset.get("y_axis")] if kind == "nyquist"
            else [preset.get("x_axis"), *(preset.get("y_axes") or [])])
    from .figure_labels import format_axis_label
    for axis in axes:
        if not axis or not axis.get("quantity") or not axis.get("label") or not axis.get("unit"):
            raise ValueError(f"preset {preset_id} has incomplete axis quantity/label/unit metadata")
        axis["label"] = format_axis_label(axis["label"], axis["unit"])
    return {"preset_id": preset_id, **preset}
