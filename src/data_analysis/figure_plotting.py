"""Shared, deterministic plotting primitives for Data_analysis."""
from __future__ import annotations

import hashlib
import io
import json
import math
from pathlib import Path
from typing import Any, Iterable, Sequence


def create_fixed_figure(
    width_cm: float,
    height_cm: float,
    profile: dict[str, Any],
    *,
    nrows: int = 1,
    ncols: int = 1,
    sharex: bool = False,
    squeeze: bool = True,
):
    """Create a fixed-physical-size figure; layout may move axes but never resize the canvas."""
    if not (math.isfinite(width_cm) and math.isfinite(height_cm) and width_cm > 0 and height_cm > 0):
        raise ValueError("figure width_cm and height_cm must be finite positive values")
    import matplotlib.pyplot as plt

    fig, axes = plt.subplots(
        nrows=nrows,
        ncols=ncols,
        figsize=(width_cm / 2.54, height_cm / 2.54),
        sharex=sharex,
        squeeze=squeeze,
    )
    fig.set_layout_engine(profile["rendering"]["layout_engine"])
    fig.patch.set_facecolor(profile["rendering"]["background"])
    return fig, axes


def style_axes(axes: Iterable[Any], profile: dict[str, Any]) -> None:
    rendering = profile["rendering"]
    typography = profile["typography"]
    axis_list = list(axes)
    for ax in axis_list:
        ax.set_facecolor(rendering["background"])
        ax.tick_params(
            axis="both",
            which="both",
            direction="out",
            width=float(rendering["tick_width_pt"]),
            colors=typography["text_color"],
            labelsize=float(typography["tick_pt"]),
        )
        for spine in ax.spines.values():
            spine.set_linewidth(float(rendering["axes_linewidth_pt"]))
            spine.set_color(typography["text_color"])
        ax.xaxis.label.set_color(typography["text_color"])
        ax.yaxis.label.set_color(typography["text_color"])
        ax.xaxis.label.set_size(float(typography["body_pt"]))
        ax.yaxis.label.set_size(float(typography["body_pt"]))
        if not rendering.get("grid", False):
            ax.grid(False)


def plot_dual_axis(
    ax: Any,
    x: Sequence[float],
    y_left: Sequence[float],
    y_right: Sequence[float],
    *,
    left_label: str,
    right_label: str,
    left_color: str,
    right_color: str,
    left_kwargs: dict[str, Any] | None = None,
    right_kwargs: dict[str, Any] | None = None,
):
    """Plot two quantities with their own y axes and matching spine/tick/label colours."""
    if not (len(x) == len(y_left) == len(y_right)):
        raise ValueError("x, y_left and y_right must have equal lengths")
    ax_right = ax.twinx()
    line_left, = ax.plot(x, y_left, color=left_color, label=left_label,
                         **(left_kwargs or {}))
    line_right, = ax_right.plot(x, y_right, color=right_color, label=right_label,
                                **(right_kwargs or {}))
    ax.set_ylabel(left_label, color=left_color)
    ax_right.set_ylabel(right_label, color=right_color)
    ax.tick_params(axis="y", colors=left_color)
    ax_right.tick_params(axis="y", colors=right_color)
    ax.spines["left"].set_color(left_color)
    ax_right.spines["right"].set_color(right_color)
    ax.yaxis.label.set_color(left_color)
    ax_right.yaxis.label.set_color(right_color)
    return ax_right, (line_left, line_right)


def configure_legend(axes: Iterable[Any], mode: str, profile: dict[str, Any]):
    """Apply inside/none or return a combined legend payload for standalone export."""
    allowed = profile["legend"]["allowed_modes"]
    if mode not in allowed:
        raise ValueError(f"legend_mode must be one of {allowed}")
    axis_list = list(axes)
    if mode == "none":
        for ax in axis_list:
            legend = ax.get_legend()
            if legend is not None:
                legend.remove()
        return [], []
    handles: list[Any] = []
    labels: list[str] = []
    seen_labels: set[str] = set()
    for ax in axis_list:
        current_handles, current_labels = ax.get_legend_handles_labels()
        for handle, label in zip(current_handles, current_labels):
            if label and not label.startswith("_") and label not in seen_labels:
                handles.append(handle)
                labels.append(label)
                seen_labels.add(label)
    if mode == "inside":
        if handles:
            axis_list[0].legend(handles, labels, frameon=False,
                                fontsize=float(profile["typography"]["legend_pt"]))
        return handles, labels
    for ax in axis_list:
        legend = ax.get_legend()
        if legend is not None:
            legend.remove()
    return handles, labels


def export_standalone_legend(
    handles: Sequence[Any],
    labels: Sequence[str],
    output_dir: str | Path,
    stem: str,
    profile: dict[str, Any],
    *,
    mode: str = "publication",
) -> list[str]:
    if not handles:
        raise ValueError("legend_mode='standalone' requires at least one labelled series")
    if mode not in {"draft", "publication"}:
        raise ValueError("export mode must be draft or publication")
    import matplotlib.pyplot as plt

    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    font_pt = float(profile["typography"]["legend_pt"])
    width_cm = max(4.0, min(17.6, 0.65 * len(labels) + 1.8))
    height_cm = 0.8
    fig = plt.figure(figsize=(width_cm / 2.54, height_cm / 2.54), facecolor="white")
    fig.set_layout_engine("constrained")
    fig.legend(handles, labels, loc="center", ncol=max(1, min(len(labels), 5)),
               frameon=False, fontsize=font_pt)
    fig.canvas.draw()
    formats = profile["legend"]["standalone_formats"] if mode == "publication" else ["svg"]
    paths = []
    for extension in formats:
        path = output / f"{stem}.{extension}"
        fig.savefig(path, format=extension, bbox_inches=None, pad_inches=0.0,
                    facecolor="white")
        paths.append(str(path))
    plt.close(fig)
    return paths


class PaletteRegistry:
    """Append-only sample_id -> colour map scoped to one Analysis Run (single writer)."""

    def __init__(self, path: str | Path, analysis_run_id: str, palette: Sequence[str]):
        if not palette:
            raise ValueError("categorical palette cannot be empty")
        self.path = Path(path)
        self.analysis_run_id = analysis_run_id
        self.palette = list(palette)
        self.palette_hash = hashlib.sha256(
            json.dumps(self.palette, separators=(",", ":")).encode("utf-8")
        ).hexdigest()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if self.path.exists():
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if data.get("analysis_run_id") != analysis_run_id:
                raise ValueError("palette_registry belongs to a different Analysis Run")
            if data.get("palette_sha256") != self.palette_hash:
                raise ValueError("palette definition changed within an Analysis Run")
            self.mapping = dict(data.get("sample_colors", {}))
        else:
            self.mapping: dict[str, str] = {}
            self._save()

    def _save(self) -> None:
        payload = {
            "schema_version": "1.0.0",
            "analysis_run_id": self.analysis_run_id,
            "palette_sha256": self.palette_hash,
            "sample_colors": self.mapping,
        }
        temporary = self.path.with_suffix(self.path.suffix + ".tmp")
        temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
                             encoding="utf-8")
        temporary.replace(self.path)

    def color_for(self, sample_id: str) -> str:
        if not sample_id or not sample_id.strip():
            raise ValueError("sample_id must be a non-empty stable identifier")
        if sample_id in self.mapping:
            return self.mapping[sample_id]
        start = int(hashlib.sha256(sample_id.encode("utf-8")).hexdigest()[:12], 16) % len(self.palette)
        used = set(self.mapping.values())
        color = next((self.palette[(start + offset) % len(self.palette)]
                      for offset in range(len(self.palette))
                      if self.palette[(start + offset) % len(self.palette)] not in used),
                     self.palette[start])
        self.mapping[sample_id] = color
        self._save()
        return color



def resolve_error_bar_policy(plot_plan: dict[str, Any]) -> dict[str, Any]:
    """Resolve error-bar rendering without inventing uncertainty semantics."""
    requested = bool(plot_plan.get("error_bars_requested", False) or plot_plan.get("error_bar_type"))
    if not requested:
        return {"draw_error_bars": False, "warnings": [], "status": "PASS"}
    error_type = plot_plan.get("error_bar_type")
    if not error_type:
        return {
            "draw_error_bars": False,
            "warnings": ["raw_points_only_no_error_bar_defined"],
            "status": "WARN",
        }
    columns = plot_plan.get("error_bar_columns")
    if not columns:
        raise ValueError("error bars were requested with a type but no source uncertainty columns")
    return {"draw_error_bars": True, "error_bar_type": error_type,
            "error_bar_columns": list(columns), "warnings": [], "status": "PASS"}


def resolve_replicate_policy(plot_plan: dict[str, Any]) -> dict[str, Any]:
    """Prevent aggregation when experimental independence has not been established."""
    aggregation = plot_plan.get("aggregation")
    if not aggregation:
        return {"aggregation_enabled": False, "warnings": [], "status": "PASS"}
    if plot_plan.get("replicate_independence") is not True:
        return {
            "aggregation_enabled": False,
            "warnings": ["replicate_independence_unresolved_no_aggregation"],
            "status": "WARN",
        }
    return {"aggregation_enabled": True, "aggregation": aggregation,
            "warnings": [], "status": "PASS"}

def export_figure(
    fig: Any,
    output_stem: str | Path,
    profile: dict[str, Any],
    *,
    mode: str = "draft",
) -> dict[str, dict[str, Any]]:
    """Export a fixed-size figure. Cropping with bbox_inches='tight' is intentionally unavailable."""
    if mode not in {"draft", "publication"}:
        raise ValueError("export mode must be draft or publication")
    output_stem = Path(output_stem)
    output_stem.parent.mkdir(parents=True, exist_ok=True)
    export_profile = profile["export"][mode]
    dpi = int(export_profile["dpi"])
    formats = list(export_profile["formats"])
    outputs: dict[str, dict[str, Any]] = {}
    fig.canvas.draw()

    for extension in formats:
        target = output_stem.with_suffix(f".{extension}")
        if extension in {"png", "tiff"}:
            try:
                from PIL import Image, ImageCms
            except ImportError as exc:
                raise RuntimeError("raster exports require Pillow; install .[plotting]") from exc
            buffer = io.BytesIO()
            fig.savefig(buffer, format="png", dpi=dpi, bbox_inches=None, pad_inches=0.0,
                        facecolor=profile["rendering"]["background"])
            buffer.seek(0)
            srgb_profile = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
            with Image.open(buffer) as rendered:
                image = rendered.convert("RGB")
                if extension == "png":
                    image.save(target, format="PNG", dpi=(dpi, dpi), icc_profile=srgb_profile)
                else:
                    image.save(target, format="TIFF",
                               compression=profile["export"]["publication"]["tiff_compression"],
                               dpi=(dpi, dpi), icc_profile=srgb_profile)
        else:
            fig.savefig(target, format=extension, dpi=dpi, bbox_inches=None, pad_inches=0.0,
                        facecolor=profile["rendering"]["background"])
        outputs[extension] = {
            "path": str(target),
            "dpi": dpi if extension in {"png", "tiff"} else None,
        }
    return outputs
