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


def _load_toc_preset(preset_name: str) -> dict[str, Any]:
    source = (
        Path(__file__).resolve().parents[2]
        / "configs"
        / "figure_styles"
        / "toc_presets.json"
    )
    try:
        data = json.loads(source.read_text(encoding="utf-8"))
        preset = data["presets"][preset_name]
    except KeyError as exc:
        raise ValueError(f"unknown ToC preset: {preset_name}") from exc
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"could not load ToC presets from {source}") from exc

    for key in ("width_cm", "height_cm", "minimum_dpi", "default_dpi"):
        value = preset.get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
            raise ValueError(f"ToC preset {preset_name} has an invalid {key}")
    return {"preset_name": preset_name, **preset}


def create_toc_figure(preset_name: str, *, dpi: float = 600) -> tuple[Any, Any]:
    """Create a blank fixed-size ToC canvas and return its Figure and Axes."""
    import math

    if isinstance(dpi, bool) or not isinstance(dpi, (int, float)):
        raise ValueError("dpi must be a positive finite number")
    if not math.isfinite(float(dpi)) or float(dpi) <= 0:
        raise ValueError("dpi must be a positive finite number")
    preset = _load_toc_preset(preset_name)

    import matplotlib.pyplot as plt

    fig, ax = plt.subplots(
        figsize=(float(preset["width_cm"]) / 2.54, float(preset["height_cm"]) / 2.54),
        dpi=float(dpi),
        constrained_layout=True,
        facecolor="white",
    )
    ax.set_axis_off()
    fig._data_analysis_toc_preset = preset_name
    return fig, ax


def validate_toc_image(image_path: str | Path, preset_name: str) -> dict[str, Any]:
    """Validate PNG physical dimensions (±0.1 cm) and embedded resolution."""
    preset = _load_toc_preset(preset_name)
    expected_width = float(preset["width_cm"])
    expected_height = float(preset["height_cm"])
    minimum_dpi = float(preset["minimum_dpi"])
    source = Path(image_path)

    result: dict[str, Any] = {
        "preset_name": preset_name,
        "image_path": str(source),
        "status": "FAIL",
        "format": None,
        "pixel_size": None,
        "dpi": [],
        "minimum_dpi": minimum_dpi,
        "expected_size_cm": [expected_width, expected_height],
        "actual_size_cm": None,
        "size_error_cm": None,
        "size_valid": False,
        "dpi_valid": False,
        "issues": [],
    }
    try:
        from PIL import Image

        with Image.open(source) as image:
            result["format"] = image.format
            pixel_width, pixel_height = image.size
            result["pixel_size"] = [int(pixel_width), int(pixel_height)]
            raw_dpi = image.info.get("dpi")
            if isinstance(raw_dpi, (int, float)):
                dpi_values = [float(raw_dpi), float(raw_dpi)]
            elif raw_dpi is not None:
                dpi_values = [float(value) for value in raw_dpi[:2]]
            else:
                dpi_values = []
    except Exception as exc:
        result["issues"].append(f"could_not_read_image: {exc}")
        return result

    result["dpi"] = dpi_values
    if result["format"] != "PNG":
        result["issues"].append("image_must_be_png")
    if len(dpi_values) < 2 or any(value <= 0 for value in dpi_values):
        result["issues"].append("missing_or_invalid_dpi_metadata")
    else:
        actual_width = pixel_width / dpi_values[0] * 2.54
        actual_height = pixel_height / dpi_values[1] * 2.54
        width_error = abs(actual_width - expected_width)
        height_error = abs(actual_height - expected_height)
        result["actual_size_cm"] = [actual_width, actual_height]
        result["size_error_cm"] = [width_error, height_error]
        result["size_valid"] = width_error <= 0.1 and height_error <= 0.1
        if not result["size_valid"]:
            result["issues"].append("physical_size_error_exceeds_0.1_cm")
        result["dpi_valid"] = all(value >= minimum_dpi for value in dpi_values)
        if not result["dpi_valid"]:
            result["issues"].append("dpi_below_preset_minimum")
    if result["format"] == "PNG" and result["size_valid"] and result["dpi_valid"]:
        result["status"] = "PASS"
    return result
