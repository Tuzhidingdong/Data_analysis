"""Shared, deterministic plotting primitives for Data_analysis."""
from __future__ import annotations

import hashlib
import io
import json
import math
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence


def resolve_figure_width(
    profile: dict[str, Any],
    *,
    width_class: str = "auto",
    series_count: int,
    panel_count: int,
    legend_mode: str = "none",
    axis_labels: Sequence[str] = (),
    annotation_count: int = 0,
    selection_reason: str | None = None,
) -> dict[str, Any]:
    """Choose one-third, half or full width from explicit figure complexity.

    Explicit width classes always win. Auto selection uses series, panels,
    visible label lengths, legend placement and annotation count; it never
    uses the number of raw data points as a reason to enlarge a figure.
    """
    if series_count < 1 or panel_count < 1 or annotation_count < 0:
        raise ValueError("series_count/panel_count must be positive and annotation_count non-negative")
    aliases = {
        "third": "one_third",
        "one-third": "one_third",
        "1/3": "one_third",
        "single": "half",
        "single_column": "half",
        "half_page": "half",
        "double": "full",
        "double_column": "full",
        "full_page": "full",
    }
    selected = aliases.get(width_class, width_class)
    widths = profile["canvas"]["width_cm"]
    if selected == "auto":
        policy = profile["canvas"].get("width_selection", {}).get("automatic", {})
        max_label_chars = max((len(str(label).strip()) for label in axis_labels), default=0)
        third = policy.get("one_third", {})
        half = policy.get("half", {})
        third_ok = (
            series_count <= int(third.get("max_series", 2))
            and panel_count <= int(third.get("max_panels", 1))
            and max_label_chars <= int(third.get("max_axis_label_chars", 24))
            and annotation_count <= int(third.get("max_annotations", 0))
            and (legend_mode != "inside" or bool(third.get("allow_inside_legend", False)))
        )
        half_ok = (
            series_count <= int(half.get("max_series", 4))
            and panel_count <= int(half.get("max_panels", 2))
            and max_label_chars <= int(half.get("max_axis_label_chars", 42))
            and annotation_count <= int(half.get("max_annotations", 3))
        )
        if third_ok:
            selected = "one_third"
            reason = "simple single-panel figure with at most two series and short labels"
        elif half_ok:
            selected = "half"
            reason = "routine figure with at most four series and two panels"
        else:
            selected = "full"
            reason = "dense figure exceeds half-width series, panel, label or annotation limits"
    else:
        if selected == "intermediate":
            reason = "explicit intermediate-width request"
        elif selected in {"one_third", "half", "full"}:
            if selected == "full" and not (selection_reason and selection_reason.strip()):
                raise ValueError(
                    "explicit full-width plots require a scientific/layout reason"
                )
            reason = (
                selection_reason.strip()
                if selected == "full" and selection_reason
                else f"explicit {selected.replace('_', ' ')}-width request"
            )
        else:
            raise ValueError("width_class must be auto, one_third, half, intermediate or full")
        if selected not in widths:
            raise ValueError(f"figure profile does not define the {selected} width")
    if selected not in widths:
        raise ValueError(f"figure profile does not define the {selected} width")
    return {
        "width_class": selected,
        "width_cm": float(widths[selected]),
        "selection_reason": reason,
        "series_count": int(series_count),
        "panel_count": int(panel_count),
        "max_axis_label_chars": max((len(str(label).strip()) for label in axis_labels), default=0),
        "legend_mode": legend_mode,
        "annotation_count": int(annotation_count),
    }


def apply_axis_metadata(axes: Iterable[Any], axis_metadata: Sequence[dict[str, Any]]) -> None:
    """Apply semantic axis metadata using the project unit-label convention."""
    from .figure_labels import apply_axis_labels

    axis_list = list(axes)
    if len(axis_list) != len(axis_metadata):
        raise ValueError("axis metadata must describe every plotting axis")
    for axis, metadata in zip(axis_list, axis_metadata):
        apply_axis_labels(axis, metadata)


def create_fixed_figure(
    width_cm: float,
    height_cm: float,
    profile: dict[str, Any],
    *,
    nrows: int = 1,
    ncols: int = 1,
    sharex: bool = False,
    squeeze: bool = True,
    width_decision: dict[str, Any] | None = None,
):
    """Create a fixed-physical-size figure; full width requires an explicit sizing decision."""
    if not (math.isfinite(width_cm) and math.isfinite(height_cm) and width_cm > 0 and height_cm > 0):
        raise ValueError("figure width_cm and height_cm must be finite positive values")
    full_width_cm = float(profile["canvas"]["width_cm"]["full"])
    if abs(width_cm - full_width_cm) <= 0.01:
        if not width_decision:
            raise ValueError(
                "full-width figures must pass a width_decision from resolve_figure_width()"
            )
        if (
            width_decision.get("width_class") != "full"
            or not width_decision.get("selection_reason")
            or abs(float(width_decision.get("width_cm", 0.0)) - width_cm) > 0.01
        ):
            raise ValueError("full-width figure decision does not match the requested canvas")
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


def _profile_tick_fontsize(profile: dict[str, Any]) -> float:
    """Return the single locked tick/legend font size from a style profile."""
    typography = profile.get("typography", {}) if isinstance(profile, dict) else {}
    value = typography.get(
        "tick_pt",
        profile.get("tick_fontsize", typography.get("legend_pt", 8.0)),
    )
    fontsize = float(value)
    if not math.isfinite(fontsize) or fontsize <= 0:
        raise ValueError("profile tick font size must be a finite positive number")
    return fontsize


def _apply_legend_rcparams(profile: dict[str, Any]) -> float:
    """Apply deterministic, transparent legend defaults without eager Matplotlib imports."""
    import matplotlib as mpl

    fontsize = _profile_tick_fontsize(profile)
    typography = profile.get("typography", {}) if isinstance(profile, dict) else {}
    text_color = str(typography.get("text_color", "black"))
    mpl.rcParams.update({
        "text.color": text_color,
        "legend.labelcolor": text_color,
        "legend.frameon": False,
        "legend.facecolor": "none",
        "legend.edgecolor": "none",
        "legend.framealpha": 0.0,
        "legend.borderpad": 0.0,
        "legend.borderaxespad": 0.2,
        "legend.handlelength": 1.6,
        "legend.handletextpad": 0.4,
        "legend.columnspacing": 1.0,
        "legend.fontsize": fontsize,
        "xtick.labelsize": fontsize,
        "ytick.labelsize": fontsize,
    })
    return fontsize


def _style_legend(legend: Any, fontsize: float, allow_frame: bool) -> None:
    """Apply the no-white-frame and fixed-font contract to one legend artist."""
    legend.set_frame_on(bool(allow_frame))
    frame = legend.get_frame()
    frame.set_facecolor("none")
    frame.set_edgecolor("none")
    frame.set_alpha(1.0 if allow_frame else 0.0)
    for label in legend.get_texts():
        label.set_fontsize(fontsize)
    title = legend.get_title()
    if title.get_text():
        title.set_fontsize(fontsize)
    legend._allow_legend_frame = bool(allow_frame)


def style_axes(
    axes: Iterable[Any],
    profile: dict[str, Any],
    *,
    despine: bool = True,
) -> None:
    """Apply publication styling and remove the top/right frame by default.

    A right-positioned y axis created by twinx keeps its right spine;
    ordinary Cartesian axes retain only the left and bottom spines.
    """
    rendering = profile["rendering"]
    typography = profile["typography"]
    tick_fontsize = _apply_legend_rcparams(profile)
    axis_list = list(axes)
    for ax in axis_list:
        ax.set_facecolor(rendering["background"])
        ax.tick_params(
            axis="both",
            which="both",
            direction="out",
            width=float(rendering.get("tick_width_pt", 0.8)),
            colors=typography.get("text_color", "#222222"),
            labelsize=tick_fontsize,
        )
        for spine in ax.spines.values():
            spine.set_linewidth(float(rendering.get("axes_linewidth_pt", 0.8)))
            spine.set_color(typography.get("text_color", "#222222"))
        if despine:
            if "top" in ax.spines:
                ax.spines["top"].set_visible(False)
            y_ticks_position = getattr(ax.yaxis, "get_ticks_position", lambda: "left")()
            y_label_position = getattr(ax.yaxis, "get_label_position", lambda: "left")()
            is_right_y_axis = y_ticks_position == "right" or y_label_position == "right"
            if "right" in ax.spines and not is_right_y_axis:
                ax.spines["right"].set_visible(False)
        ax.xaxis.label.set_color(typography.get("text_color", "#222222"))
        ax.yaxis.label.set_color(typography.get("text_color", "#222222"))
        ax.xaxis.label.set_size(float(typography.get("body_pt", 9)))
        ax.yaxis.label.set_size(float(typography.get("body_pt", 9)))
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
    ax_right.spines["top"].set_visible(False)
    ax_right.spines["left"].set_visible(False)
    ax_right.spines["right"].set_visible(True)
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
    try:
        records = export_figure(fig, output / stem, profile, mode=mode)
        return [records[extension]["path"] for extension in ("tiff", "svg")]
    finally:
        plt.close(fig)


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

def _finite_numeric_values(values: Any):
    """Yield finite numeric values from scalars, arrays and nested sequences."""
    if values is None:
        return
    compressed = getattr(values, "compressed", None)
    if callable(compressed):
        try:
            values = compressed()
        except (TypeError, ValueError):
            return
    try:
        iterator = iter(values)
    except TypeError:
        iterator = iter((values,))
    for value in iterator:
        if isinstance(value, (str, bytes)):
            continue
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            try:
                iter(value)
            except TypeError:
                continue
            yield from _finite_numeric_values(value)
            continue
        if math.isfinite(number):
            yield number


def ensure_headroom(
    ax: Any,
    *,
    top_frac: float = 0.28,
    bottom_frac: float = 0.0,
) -> tuple[float, float]:
    """Expand y limits from plotted data bounds, leaving a deterministic clear band.

    Bounds are collected from Line2D y data, patch and collection data bounding
    boxes, and the artists held by error-bar containers. Existing y limits are
    used only when an axis has no inspectable plotted data.
    """
    for name, value in (("top_frac", top_frac), ("bottom_frac", bottom_frac)):
        if isinstance(value, bool) or not math.isfinite(float(value)) or float(value) < 0:
            raise ValueError(f"{name} must be a finite non-negative number")
    old_limits = tuple(float(value) for value in ax.get_ylim())
    values: list[float] = []

    def collect_artist(artist: Any) -> None:
        if artist is None:
            return
        getter = getattr(artist, "get_ydata", None)
        if callable(getter):
            try:
                values.extend(_finite_numeric_values(getter(orig=False)))
            except (TypeError, ValueError, AttributeError):
                try:
                    values.extend(_finite_numeric_values(getter()))
                except (TypeError, ValueError, AttributeError):
                    pass
        bbox_getter = getattr(artist, "get_datalim", None)
        if callable(bbox_getter):
            try:
                bbox = bbox_getter(ax.transData)
                y0, y1 = float(bbox.y0), float(bbox.y1)
                if math.isfinite(y0) and math.isfinite(y1):
                    values.extend((y0, y1))
            except (TypeError, ValueError, AttributeError, RuntimeError):
                pass
        children = getattr(artist, "lines", None)
        if isinstance(children, (tuple, list)):
            for child in children:
                if isinstance(child, (tuple, list)):
                    for nested in child:
                        collect_artist(nested)
                else:
                    collect_artist(child)

    for artist in list(getattr(ax, "lines", [])):
        collect_artist(artist)
    for artist in list(getattr(ax, "patches", [])):
        collect_artist(artist)
    for artist in list(getattr(ax, "collections", [])):
        collect_artist(artist)
    for container in list(getattr(ax, "containers", [])):
        collect_artist(container)

    is_log = getattr(ax, "get_yscale", lambda: "linear")() == "log"
    if is_log:
        values = [value for value in values if value > 0]
    if not values:
        lower, upper = old_limits
        if is_log and lower <= 0:
            return old_limits
    else:
        lower, upper = min(values), max(values)

    if is_log:
        if lower <= 0 or upper <= 0:
            return old_limits
        ratio = upper / lower
        if ratio <= 1.0 + 1e-12:
            ratio = 1.0 + max(float(top_frac), float(bottom_frac), 0.01)
        padded_lower = lower / (ratio ** float(bottom_frac))
        padded_upper = upper * (ratio ** float(top_frac))
    else:
        span = upper - lower
        if span <= max(abs(lower), abs(upper), 1.0) * 1e-12:
            span = max(abs(lower), abs(upper), 1.0) * 0.05
        padded_lower = lower - span * float(bottom_frac)
        padded_upper = upper + span * float(top_frac)

    if old_limits[0] > old_limits[1]:
        ax.set_ylim(padded_upper, padded_lower)
    else:
        ax.set_ylim(padded_lower, padded_upper)
    return tuple(float(value) for value in ax.get_ylim())


def normalize_figure_legends(fig: Any, profile: dict[str, Any]) -> None:
    """Normalize all figure/axes legends before export to prevent white frames or tiny text."""
    fontsize = _apply_legend_rcparams(profile)
    legends: list[Any] = []
    seen: set[int] = set()
    for legend in list(getattr(fig, "legends", [])):
        if legend is not None and id(legend) not in seen:
            legends.append(legend)
            seen.add(id(legend))
    for ax in list(getattr(fig, "axes", [])):
        legend = ax.get_legend()
        if legend is not None and id(legend) not in seen:
            legends.append(legend)
            seen.add(id(legend))

    for legend in legends:
        allow_frame = getattr(legend, "_allow_legend_frame", False) is True
        frame = legend.get_frame()
        if not allow_frame:
            legend.set_frame_on(False)
            frame.set_alpha(0.0)
        frame.set_facecolor("none")
        frame.set_edgecolor("none")
        for label in legend.get_texts():
            label.set_fontsize(fontsize)
        title = legend.get_title()
        if title.get_text():
            title.set_fontsize(fontsize)



def normalize_figure_typography(fig: Any, profile: dict[str, Any]) -> None:
    """Lock legend/annotation sizes and keep non-panel text at normal weight."""
    normalize_figure_legends(fig, profile)
    fontsize = _profile_tick_fontsize(profile)
    minimum = max(7.5, fontsize - 0.5)
    size_targets: list[Any] = []
    seen_sizes: set[int] = set()

    def add_size_target(artist: Any) -> None:
        if artist is not None and id(artist) not in seen_sizes:
            seen_sizes.add(id(artist))
            size_targets.append(artist)

    def add_legend_text(legend: Any) -> None:
        if legend is None:
            return
        for label in legend.get_texts():
            add_size_target(label)
        add_size_target(legend.get_title())

    for legend in list(getattr(fig, "legends", ())):
        add_legend_text(legend)
    for ax in list(getattr(fig, "axes", ())):
        add_legend_text(ax.get_legend())
        for artist in list(getattr(ax, "texts", ())):
            add_size_target(artist)
    for artist in list(getattr(fig, "texts", ())):
        add_size_target(artist)

    for artist in size_targets:
        if not (
            callable(getattr(artist, "get_fontsize", None))
            and callable(getattr(artist, "set_fontsize", None))
        ):
            continue
        is_panel_label = any(
            getattr(artist, marker, False) is True
            for marker in (
                "_panel_label", "_mixed_row_panel_label",
                "_microscopy_corner_label",
            )
        )
        allow_small = getattr(artist, "_allow_small_font", False) is True
        if not (allow_small or is_panel_label):
            try:
                if float(artist.get_fontsize()) < minimum:
                    artist.set_fontsize(fontsize)
            except (TypeError, ValueError):
                pass

    for artist in fig.findobj():
        if not callable(getattr(artist, "set_fontweight", None)):
            continue
        is_panel_label = any(
            getattr(artist, marker, False) is True
            for marker in (
                "_panel_label", "_mixed_row_panel_label",
                "_microscopy_corner_label",
            )
        )
        allow_bold = getattr(artist, "_allow_bold", False) is True
        if not (is_panel_label or allow_bold):
            artist.set_fontweight("normal")


def export_figure(
    fig: Any,
    output_stem: str | Path,
    profile: dict[str, Any],
    *,
    mode: str = "draft",
    formats_override: Sequence[str] | None = None,
) -> dict[str, dict[str, Any]]:
    """Export a fixed-size figure. Cropping with bbox_inches='tight' is intentionally unavailable."""
    if mode not in {"draft", "publication"}:
        raise ValueError("export mode must be draft or publication")
    output_stem = Path(output_stem)
    output_stem.parent.mkdir(parents=True, exist_ok=True)
    export_profile = profile["export"][mode]
    dpi = int(export_profile["dpi"])
    formats = list(formats_override) if formats_override is not None else list(export_profile["formats"])
    allowed_pairs = ({"tiff", "svg"}, {"png", "svg"})
    if len(formats) != 2 or set(formats) not in allowed_pairs:
        raise ValueError("figure exports must contain either TIFF+SVG (default) or explicit PNG+SVG")
    outputs: dict[str, dict[str, Any]] = {}
    normalize_figure_typography(fig, profile)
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
            import matplotlib as mpl

            svg_fonttype = str(profile["rendering"].get("svg_fonttype", "none"))
            with mpl.rc_context({"svg.fonttype": svg_fonttype}):
                fig.savefig(target, format=extension, dpi=dpi, bbox_inches=None, pad_inches=0.0,
                            facecolor=profile["rendering"]["background"])
        outputs[extension] = {
            "path": str(target),
            "dpi": dpi if extension in {"png", "tiff"} else None,
        }
    return outputs



def recommend_panel_layout(
    panel_specs: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Recommend a compact physical layout from panel information density.

    panel_specs contains lightweight plotting metadata, not data arrays.
    Each mapping may provide chart_type, category_count and/or series_count.
    A horizontal forest plot with at least eight categories is treated as a
    dense bottom panel in a three-panel composition. For dense layouts,
    panel_order gives original spec indices in the order to render them.
    """
    if isinstance(panel_specs, (str, bytes)) or not isinstance(panel_specs, Sequence):
        raise TypeError("panel_specs must be a sequence of panel mappings")
    specs = list(panel_specs)
    if not specs:
        raise ValueError("panel_specs must contain at least one panel")
    if any(not isinstance(spec, Mapping) for spec in specs):
        raise TypeError("every panel spec must be a mapping")

    def read_count(spec: Mapping[str, Any], key: str, fallback: int = 0) -> int:
        value = spec.get(key, fallback)
        if value is None:
            return 0
        if isinstance(value, bool):
            raise ValueError(f"{key} must be a non-negative integer")
        try:
            numeric = float(value)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"{key} must be a non-negative integer") from exc
        if not math.isfinite(numeric) or numeric < 0 or not numeric.is_integer():
            raise ValueError(f"{key} must be a non-negative integer")
        return int(numeric)

    normalized: list[dict[str, Any]] = []
    for spec in specs:
        series_count = read_count(spec, "series_count")
        category_count = read_count(spec, "category_count", series_count)
        chart_type = str(spec.get("chart_type", "")).strip().lower()
        chart_type = chart_type.replace("-", "_").replace(" ", "_")
        orientation = str(spec.get("orientation", "horizontal")).strip().lower()
        is_dense_panel = (
            (
                "forest" in chart_type
                and category_count >= 8
                and orientation in {"horizontal", "h", "y"}
            )
            or (
                "heatmap" in chart_type
                and (category_count >= 8 or series_count >= 5)
            )
            or (
                any(token in chart_type for token in ("time", "line"))
                and (category_count >= 12 or series_count >= 5)
            )
        )
        normalized.append({
            "category_count": category_count,
            "series_count": series_count,
            "chart_type": chart_type,
            "is_dense_panel": is_dense_panel,
        })

    raw_weights = [
        0.8
        + 0.045 * min(item["category_count"], 12)
        + 0.12 * min(max(item["series_count"] - 1, 0), 4)
        for item in normalized
    ]
    mean_weight = sum(raw_weights) / len(raw_weights)
    weights = [
        round(max(0.7, min(1.6, weight / mean_weight)), 3)
        for weight in raw_weights
    ]

    dense_forest_indices = [
        index for index, item in enumerate(normalized) if item["is_dense_panel"]
    ]
    panel_order = list(range(len(specs)))
    if len(specs) == 3 and len(dense_forest_indices) == 1:
        dense_index = dense_forest_indices[0]
        panel_order = [
            index for index in panel_order if index != dense_index
        ] + [dense_index]
        return {
            "layout": "top2_bottom1",
            "panel_weights": [weights[index] for index in panel_order],
            "panel_order": panel_order,
            "bottom_panel_dense": True,
            "width_cm": 17.6,
            "width_class": "full",
            "selection_reason": (
                "three-panel composition with one high-density forest, time-series or heatmap panel"
            ),
        }

    if len(specs) == 3:
        return {
            "layout": "1x3",
            "panel_weights": weights,
            "panel_order": panel_order,
            "bottom_panel_dense": False,
            "width_cm": 17.6,
            "width_class": "full",
            "selection_reason": "three compact panels share one row with density-weighted columns",
        }

    is_single_low_category_bar = False
    if len(specs) == 1:
        item = normalized[0]
        is_bar = "bar" in item["chart_type"] or "column" in item["chart_type"]
        is_single_low_category_bar = is_bar and 2 <= item["category_count"] <= 4

    complex_panels = any(
        item["category_count"] >= 8
        or item["series_count"] >= 5
        or "heatmap" in item["chart_type"]
        for item in normalized
    )
    width_cm = 17.6 if complex_panels or len(specs) >= 4 else 8.5
    width_class = "full" if width_cm > 10 else "half"
    if is_single_low_category_bar:
        width_cm = 8.5
        width_class = "half"
        reason = "a two-to-four-category bar chart does not need a double-column canvas"
    elif width_class == "half":
        reason = "compact panel content fits a single-column canvas"
    else:
        reason = "high category, series or heatmap density benefits from a double-column canvas"

    return {
        "layout": "auto",
        "panel_weights": weights,
        "panel_order": panel_order,
        "bottom_panel_dense": False,
        "width_cm": width_cm,
        "width_class": width_class,
        "selection_reason": reason,
    }


def create_panel_grid(
    panel_count: int,
    profile: dict[str, Any],
    *,
    width_cm: float | None = None,
    height_cm: float | None = None,
    layout: str = "auto",
    panel_weights: Sequence[float] | None = None,
    bottom_panel_dense: bool = False,
    add_panel_labels: bool = True,
) -> tuple[Any, list[Any]]:
    """Create a compact GridSpec with exactly panel_count occupied axes.

    Three panels default to a single row. The optional top2_bottom1 layout
    is reserved for a caller-declared dense lower panel, such as a long
    horizontal forest plot or heatmap. panel_weights controls relative
    column widths where panel columns share a row.
    """
    if isinstance(panel_count, bool) or not isinstance(panel_count, int) or panel_count < 1:
        raise ValueError("panel_count must be a positive integer")
    if layout not in {"auto", "1x3", "top2_bottom1"}:
        raise ValueError("layout must be 'auto', '1x3' or 'top2_bottom1'")
    if layout in {"1x3", "top2_bottom1"} and panel_count != 3:
        raise ValueError(f"layout={layout!r} is available only for three panels")
    if not isinstance(bottom_panel_dense, bool):
        raise TypeError("bottom_panel_dense must be a bool")

    weights: list[float] | None = None
    if panel_weights is not None:
        if isinstance(panel_weights, (str, bytes)):
            raise TypeError("panel_weights must be a sequence of positive numbers")
        try:
            raw_weights = list(panel_weights)
        except TypeError as exc:
            raise TypeError("panel_weights must be a sequence of positive numbers") from exc
        if len(raw_weights) != panel_count:
            raise ValueError("panel_weights must contain one weight per panel")
        weights = []
        for value in raw_weights:
            if isinstance(value, bool):
                raise ValueError("panel_weights must contain finite positive numbers")
            try:
                numeric = float(value)
            except (TypeError, ValueError) as exc:
                raise ValueError("panel_weights must contain finite positive numbers") from exc
            if not math.isfinite(numeric) or numeric <= 0:
                raise ValueError("panel_weights must contain finite positive numbers")
            weights.append(numeric)

    # A two-row, full-width lower panel must be an explicit semantic choice.
    if layout == "top2_bottom1" and not bottom_panel_dense:
        layout = "1x3"

    layouts: dict[int, tuple[int, int, list[tuple[int, int, int]], float]] = {
        1: (1, 1, [(0, 0, 1)], 1.25),
        2: (1, 2, [(0, 0, 1), (0, 1, 2)], 2.05),
        3: (1, 3, [(0, 0, 1), (0, 1, 2), (0, 2, 3)], 2.55),
        4: (2, 2, [(0, 0, 1), (0, 1, 2), (1, 0, 1), (1, 1, 2)], 1.2),
        5: (2, 6, [(0, 0, 2), (0, 2, 4), (0, 4, 6), (1, 0, 3), (1, 3, 6)], 1.5),
        6: (2, 3, [(0, 0, 1), (0, 1, 2), (0, 2, 3),
                   (1, 0, 1), (1, 1, 2), (1, 2, 3)], 1.5),
    }
    if panel_count not in layouts:
        raise ValueError("panel_count must be between 1 and 6")
    nrows, ncols, spans, aspect_ratio = layouts[panel_count]
    if panel_count == 3 and layout == "top2_bottom1":
        nrows, ncols = 2, 2
        spans = [(0, 0, 1), (0, 1, 2), (1, 0, 2)]
        aspect_ratio = 1.45

    canvas = profile.get("canvas", {}) if isinstance(profile, dict) else {}
    available_widths = canvas.get("width_cm", {}) if isinstance(canvas, dict) else {}
    if width_cm is None:
        preferred = ("full", "half", "one_third") if panel_count >= 3 else (
            "half", "one_third", "full"
        )
        width_cm = next(
            (float(available_widths[key]) for key in preferred if key in available_widths),
            17.6 if panel_count >= 3 else 8.6,
        )
    if isinstance(width_cm, bool) or not math.isfinite(float(width_cm)) or float(width_cm) <= 0:
        raise ValueError("width_cm must be a finite positive number")
    if height_cm is None:
        height_cm = float(width_cm) / aspect_ratio
    if isinstance(height_cm, bool) or not math.isfinite(float(height_cm)) or float(height_cm) <= 0:
        raise ValueError("height_cm must be a finite positive number")

    import matplotlib.pyplot as plt

    rendering = profile.get("rendering", {}) if isinstance(profile, dict) else {}
    background = rendering.get("background", "white")
    fig = plt.figure(
        figsize=(float(width_cm) / 2.54, float(height_cm) / 2.54),
        facecolor=background,
    )
    grid_kwargs: dict[str, Any] = {}
    if weights is not None:
        if nrows == 1 and ncols == panel_count:
            grid_kwargs["width_ratios"] = weights
        elif layout == "top2_bottom1":
            grid_kwargs["width_ratios"] = weights[:2]
        elif panel_count == 4 and ncols == 2:
            grid_kwargs["width_ratios"] = [
                weights[0] + weights[2], weights[1] + weights[3]
            ]
        elif panel_count == 6 and ncols == 3:
            grid_kwargs["width_ratios"] = [
                weights[0] + weights[3], weights[1] + weights[4],
                weights[2] + weights[5],
            ]
    grid = fig.add_gridspec(nrows=nrows, ncols=ncols, **grid_kwargs)
    axes = [fig.add_subplot(grid[row, start:stop]) for row, start, stop in spans]
    layout_engine = rendering.get("layout_engine")
    if layout_engine == "constrained":
        dense_bottom_layout = layout == "top2_bottom1" and bottom_panel_dense
        fig.set_layout_engine(
            "constrained",
            h_pad=0.08 if dense_bottom_layout else 0.025,
            w_pad=0.025,
            hspace=0.08 if dense_bottom_layout else 0.025,
            wspace=0.025,
        )
    elif layout_engine:
        fig.set_layout_engine(layout_engine)
    fig.patch.set_facecolor(background)
    style_axes(axes, profile, despine=True)

    if add_panel_labels and panel_count > 1:
        typography = profile.get("typography", {}) if isinstance(profile, dict) else {}
        fontsize = float(typography.get("panel_label_pt", typography.get("body_pt", 10)))
        for index, ax in enumerate(axes):
            label = chr(ord("a") + index)
            artist = ax.text(
                -0.10, 1.035, label,
                transform=ax.transAxes,
                ha="right", va="bottom",
                fontsize=fontsize, fontweight="bold",
                color=str(typography.get("text_color", "black")),
                bbox={"facecolor": background, "edgecolor": "none", "pad": 0.15},
                clip_on=False,
            )
            artist._panel_label = True
    return fig, axes

def _visible_handle_color(handle: Any) -> str:
    """Return a stable colour signature for a Matplotlib legend handle."""
    for attribute in ("get_color", "get_facecolor", "get_edgecolor", "get_colors"):
        getter = getattr(handle, attribute, None)
        if not callable(getter):
            continue
        try:
            value = getter()
        except (TypeError, ValueError, RuntimeError):
            continue
        if value is None:
            continue
        try:
            from matplotlib.colors import to_rgba

            try:
                rgba = to_rgba(value)
                return repr(tuple(round(float(channel), 6) for channel in rgba))
            except (TypeError, ValueError):
                values = value.tolist() if callable(getattr(value, "tolist", None)) else value
                if isinstance(values, (list, tuple)) and values:
                    first = values[0]
                    rgba = to_rgba(first)
                    return repr(tuple(round(float(channel), 6) for channel in rgba))
        except ImportError:
            pass
        return repr(value)
    return "unspecified"


def _axis_legend_payload(ax: Any) -> tuple[list[Any], list[str], dict[str, str]]:
    handles, labels = ax.get_legend_handles_labels()
    visible_handles: list[Any] = []
    visible_labels: list[str] = []
    semantics: dict[str, str] = {}
    for handle, label in zip(handles, labels):
        cleaned = str(label).strip()
        visible = getattr(handle, "get_visible", lambda: True)()
        if not visible or not cleaned or cleaned.startswith("_"):
            continue
        visible_handles.append(handle)
        visible_labels.append(cleaned)
        semantics[cleaned] = _visible_handle_color(handle)
    return visible_handles, visible_labels, semantics


def _reserve_docked_legend_headroom(
    fig: Any, axes: Sequence[Any], legends: Sequence[Any],
) -> None:
    """Uniformly compress supplied axes until top-docked legends clear the canvas."""
    if not legends or not axes:
        return
    fig.canvas.draw()
    renderer = fig.canvas.get_renderer()
    figure_height = float(fig.bbox.height)
    if figure_height <= 0:
        return
    positions = [(ax, ax.get_position().frozen()) for ax in axes]
    top = max((position.y1 for _, position in positions), default=0.0)
    offsets = []
    for legend in legends:
        box = legend.get_window_extent(renderer=renderer)
        anchor_ax = getattr(legend, "_microscopy_anchor_axes", None)
        if anchor_ax is None:
            continue
        offsets.append(box.y1 / figure_height - anchor_ax.get_position().y1)
    if not offsets or top <= 0:
        return
    required_scale = (0.99 - max(offsets)) / top
    if required_scale >= 0.999:
        return
    scale = max(0.65, min(0.995, required_scale))
    for ax, position in positions:
        ax.set_position([
            position.x0, position.y0 * scale,
            position.width, position.height * scale,
        ])
    fig.canvas.draw()


def _reserve_shared_legend_headroom(
    fig: Any, axes: Sequence[Any], legend: Any,
) -> None:
    """Move a shared top legend above uniformly compressed axes, inside the canvas."""
    if not axes:
        return
    fig.canvas.draw()
    figure_height = float(fig.bbox.height)
    if figure_height <= 0:
        return
    positions = [(ax, ax.get_position().frozen()) for ax in axes]
    top = max((position.y1 for _, position in positions), default=0.0)
    if top <= 0:
        return
    renderer = fig.canvas.get_renderer()
    legend_height = legend.get_window_extent(renderer=renderer).height / figure_height
    pad = 0.012
    allowed_top = 0.99 - legend_height - pad
    if top > allowed_top and allowed_top > 0:
        scale = max(0.5, min(0.995, allowed_top / top))
        for ax, position in positions:
            ax.set_position([
                position.x0, position.y0 * scale,
                position.width, position.height * scale,
            ])
        top = max(ax.get_position().y1 for ax in axes)
    legend.set_bbox_to_anchor((0.5, top + pad), transform=fig.transFigure)
    fig.canvas.draw()

    # Recheck after the renderer applies font metrics; correct any residual
    # rounding overflow without clipping the shared legend at export time.
    box = legend.get_window_extent(renderer=fig.canvas.get_renderer())
    overflow = max(0.0, box.y1 / figure_height - 0.99)
    if overflow > 0.001:
        positions = [(ax, ax.get_position().frozen()) for ax in axes]
        top = max(position.y1 for _, position in positions)
        scale = max(0.5, min(0.995, (top - overflow - 0.003) / top))
        for ax, position in positions:
            ax.set_position([
                position.x0, position.y0 * scale,
                position.width, position.height * scale,
            ])
        top = max(ax.get_position().y1 for ax in axes)
        legend.set_bbox_to_anchor((0.5, top + pad), transform=fig.transFigure)
        fig.canvas.draw()


def place_panel_legends(
    fig: Any,
    axes: Sequence[Any],
    profile: dict[str, Any],
    *,
    mode: str = "dock_top",
    shared_location: str = "top",
    allow_frame: bool = False,
) -> dict[str, Any]:
    """Place semantic legends and reserve figure headroom for docked top legends."""
    if mode not in {"dock_top", "headroom_inside"}:
        raise ValueError("mode must be 'dock_top' or 'headroom_inside'")
    if shared_location not in {"top", "bottom"}:
        raise ValueError("shared_location must be 'top' or 'bottom'")
    axis_list = list(axes)
    fontsize = _apply_legend_rcparams(profile)
    payloads = [(ax, *_axis_legend_payload(ax)) for ax in axis_list]
    populated = [item for item in payloads if item[2]]

    for legend in list(getattr(fig, "legends", [])):
        legend.remove()
    for ax in axis_list:
        current = ax.get_legend()
        if current is not None:
            current.remove()

    shared = bool(populated)
    if populated:
        reference_semantics = populated[0][3]
        reference_labels = set(reference_semantics)
        shared = all(
            set(item[3]) == reference_labels and item[3] == reference_semantics
            for item in populated[1:]
        )

    if shared:
        _, handles, labels, _ = populated[0]
        legend_kwargs = {
            "ncol": max(1, len(labels)),
            "frameon": bool(allow_frame),
            "fontsize": fontsize,
            "handlelength": 1.6,
            "handletextpad": 0.4,
            "columnspacing": 1.0,
            "borderpad": 0.0,
            "borderaxespad": 0.2,
        }
        layout_engine = getattr(fig, "get_layout_engine", lambda: None)()
        constrained = (
            layout_engine is not None
            and type(layout_engine).__name__ == "ConstrainedLayoutEngine"
        )
        native_location = (
            "outside upper center" if shared_location == "top"
            else "outside lower center"
        )
        placed = False
        if constrained:
            try:
                legend = fig.legend(handles, labels, loc=native_location, **legend_kwargs)
                _style_legend(legend, fontsize, allow_frame)
                placed = True
            except (TypeError, ValueError):
                placed = False
        if not placed:
            fig.canvas.draw()
            positions = [ax.get_position() for ax in axis_list]
            if positions and shared_location == "top":
                anchor_y = min(0.995, max(position.y1 for position in positions) + 0.008)
                anchor_location = "lower center"
            elif positions:
                anchor_y = max(0.005, min(position.y0 for position in positions) - 0.008)
                anchor_location = "upper center"
            else:
                anchor_y = 0.995 if shared_location == "top" else 0.005
                anchor_location = "lower center" if shared_location == "top" else "upper center"
            legend = fig.legend(
                handles, labels, loc=anchor_location,
                bbox_to_anchor=(0.5, anchor_y),
                bbox_transform=fig.transFigure, **legend_kwargs,
            )
            _style_legend(legend, fontsize, allow_frame)
            if shared_location == "top":
                _reserve_shared_legend_headroom(fig, axis_list, legend)
        normalize_figure_legends(fig, profile)
        return {
            "mode": "shared",
            "legend_count": 1,
            "axes_with_legends": len(populated),
            "labels": list(labels),
            "location": shared_location,
        }

    panel_legends_by_axes: dict[int, Any] = {}
    for ax, handles, labels, _ in populated:
        legend_kwargs = {
            "frameon": bool(allow_frame),
            "fontsize": fontsize,
            "handlelength": 1.6,
            "handletextpad": 0.4,
            "columnspacing": 1.0,
            "borderpad": 0.0,
            "borderaxespad": 0.2,
            "ncol": max(1, min(len(handles), 3)),
        }
        if mode == "dock_top":
            legend = fig.legend(
                handles, labels, loc="lower left",
                bbox_to_anchor=(0.0, 1.02), bbox_transform=ax.transAxes,
                **legend_kwargs,
            )
            legend._microscopy_anchor_axes = ax
            panel_legends_by_axes[id(ax)] = legend
        else:
            ensure_headroom(ax, top_frac=0.28)
            legend = ax.legend(handles, labels, loc="upper left", **legend_kwargs)
        _style_legend(legend, fontsize, allow_frame)

    if mode == "dock_top" and populated:
        panel_labels: list[Any] = []
        for ax in axis_list:
            for label in ax.texts:
                text_value = str(label.get_text()).strip()
                x_pos, y_pos = label.get_position()
                if len(text_value) == 1 and text_value.isalpha() and x_pos < 0 and y_pos > 1:
                    panel_labels.append(label)
        dock_legends = list(panel_legends_by_axes.values())
        for _ in range(5):
            fig.canvas.draw()
            renderer = fig.canvas.get_renderer()
            has_collision = False
            for label in panel_labels:
                label_box = label.get_window_extent(renderer=renderer)
                for legend in dock_legends:
                    legend_box = legend.get_window_extent(renderer=renderer)
                    gap_x = max(
                        legend_box.x0 - label_box.x1,
                        label_box.x0 - legend_box.x1, 0.0,
                    )
                    gap_y = max(
                        legend_box.y0 - label_box.y1,
                        label_box.y0 - legend_box.y1, 0.0,
                    )
                    if label_box.overlaps(legend_box) or (gap_x < 5.0 and gap_y < 5.0):
                        has_collision = True
                        break
                if has_collision:
                    break
            if not has_collision:
                break
            for label in panel_labels:
                transform = label.get_transform()
                anchor = transform.transform(label.get_position())
                shifted = transform.inverted().transform((anchor[0], anchor[1] + 4.0))
                label.set_position((float(shifted[0]), float(shifted[1])))
        _reserve_docked_legend_headroom(
            fig, axis_list, list(panel_legends_by_axes.values()),
        )

    normalize_figure_legends(fig, profile)
    return {
        "mode": "local" if populated else "none",
        "legend_count": len(populated),
        "axes_with_legends": len(populated),
        "labels_by_axes": [list(item[2]) for item in populated],
        "location": "axes-above" if mode == "dock_top" else "axes-inside",
    }

