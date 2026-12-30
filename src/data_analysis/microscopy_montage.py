"""Compact publication layouts for microscopy and other image data.

Matplotlib, NumPy and Pillow are imported lazily by the functions that need them.
"""
from __future__ import annotations

import math
import os
from collections.abc import Sequence
from typing import Any


def _image_array(image: Any) -> Any:
    import numpy as np

    if isinstance(image, (str, os.PathLike)):
        try:
            from PIL import Image
        except ImportError:
            from matplotlib.image import imread
            array = imread(os.fspath(image))
        else:
            with Image.open(os.fspath(image)) as source:
                array = np.asarray(source).copy()
    else:
        array = np.asarray(image)
    if array.ndim not in (2, 3):
        raise ValueError("images must be 2-D grayscale or 3-D RGB/RGBA arrays")
    if array.ndim == 3 and array.shape[2] not in (3, 4):
        raise ValueError("color images must have 3 (RGB) or 4 (RGBA) channels")
    if array.shape[0] < 1 or array.shape[1] < 1:
        raise ValueError("image dimensions must be non-empty")
    if not np.issubdtype(array.dtype, np.number) and not np.issubdtype(array.dtype, np.bool_):
        raise TypeError("image pixels must be numeric")
    return array


def _image_list(images: Any) -> list[Any]:
    import numpy as np

    if isinstance(images, (str, os.PathLike)) or (
        isinstance(images, np.ndarray) and images.ndim in (2, 3)
    ):
        candidates = [images]
    else:
        try:
            candidates = list(images)
        except TypeError as exc:
            raise TypeError("images must be an image or a sequence of images") from exc
    if not candidates:
        raise ValueError("at least one image is required")
    return [_image_array(item) for item in candidates]


def _number(value: Any, name: str) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be a finite number") from exc
    if not math.isfinite(result):
        raise ValueError(f"{name} must be a finite number")
    return result


def _trim_dark_frame(array: Any) -> Any:
    """Remove only continuous, nearly-black outer frame bands, never an all-dark image."""
    import numpy as np

    source = np.asarray(array)
    values = source.astype(float)
    if values.ndim == 3:
        values = values[..., :3]
    values = np.clip(values / _intensity_scale(source), 0.0, 1.0)
    if values.ndim == 2:
        luminance = values
    else:
        luminance = (
            0.2126 * values[..., 0]
            + 0.7152 * values[..., 1]
            + 0.0722 * values[..., 2]
        )
    dark = np.isfinite(luminance) & (luminance <= 0.02)
    if not np.any(~dark):
        return array

    height, width = luminance.shape
    max_rows = max(2, int(height * 0.12))
    max_cols = max(2, int(width * 0.12))

    def trim_count(fractions: Any, limit: int) -> int:
        count = 0
        for fraction in fractions[:limit]:
            if float(fraction) < 0.995:
                break
            count += 1
        return count if count >= 2 else 0

    top = trim_count(np.mean(dark, axis=1), max_rows)
    bottom = trim_count(np.mean(dark[::-1, :], axis=1), max_rows)
    row_end = height - bottom if bottom else height
    row_start = top
    if row_end - row_start < 1:
        top = bottom = 0
        row_start, row_end = 0, height
    side_mask = dark[row_start:row_end, :]
    left = trim_count(np.mean(side_mask, axis=0), max_cols)
    right = trim_count(np.mean(side_mask[:, ::-1], axis=0), max_cols)
    if height - top - bottom < 1 or width - left - right < 1:
        return array
    return array[top:height - bottom if bottom else height,
                 left:width - right if right else width, ...]


def crop_microscopy_image(
    image: Any,
    *,
    roi: Sequence[float] | None = None,
    trim_footer_frac: float = 0.0,
    target_aspect: float | None = None,
) -> Any:
    """Trim dark frames/footer, apply an optional ROI, then center-crop to an aspect ratio.

    Continuous near-black outer frames are removed conservatively before explicit
    cropping. ROI coordinates in [0, 1] are normalized fractions; other values
    are pixel coordinates.
    """
    array = _image_array(image)
    footer = _number(trim_footer_frac, "trim_footer_frac")
    if not 0.0 <= footer < 1.0:
        raise ValueError("trim_footer_frac must be in [0, 1)")
    if footer:
        keep = max(1, int(round(array.shape[0] * (1.0 - footer))))
        array = array[:keep, ...]
    array = _trim_dark_frame(array)

    if roi is not None:
        if len(roi) != 4:
            raise ValueError("roi must be (x0, y0, x1, y1)")
        coords = tuple(_number(value, "roi coordinate") for value in roi)
        x0, y0, x1, y1 = coords
        normalized = all(0.0 <= value <= 1.0 for value in coords)
        height, width = array.shape[:2]
        if normalized:
            left, top, right, bottom = (
                int(round(x0 * width)), int(round(y0 * height)),
                int(round(x1 * width)), int(round(y1 * height)),
            )
        else:
            if any(not value.is_integer() for value in coords):
                raise ValueError("pixel ROI coordinates must be integers")
            left, top, right, bottom = (int(value) for value in coords)
        if not (0 <= left < right <= width and 0 <= top < bottom <= height):
            raise ValueError("roi must be an increasing rectangle inside the image")
        array = array[top:bottom, left:right, ...]

    if target_aspect is not None:
        aspect = _number(target_aspect, "target_aspect")
        if aspect <= 0:
            raise ValueError("target_aspect must be positive")
        height, width = array.shape[:2]
        current = width / height
        if current > aspect:
            new_width = max(1, min(width, int(round(height * aspect))))
            left = (width - new_width) // 2
            array = array[:, left:left + new_width, ...]
        elif current < aspect:
            new_height = max(1, min(height, int(round(width / aspect))))
            top = (height - new_height) // 2
            array = array[top:top + new_height, ...]
    return array


def _grid_shape(count: int, rows: int | None, cols: int | None) -> tuple[int, int]:
    for value, name in ((rows, "rows"), (cols, "cols")):
        if value is not None and (
            isinstance(value, bool) or int(value) != value or int(value) < 1
        ):
            raise ValueError(f"{name} must be a positive integer")
    if rows is None and cols is None:
        cols = int(math.ceil(math.sqrt(count)))
        rows = int(math.ceil(count / cols))
    elif rows is None:
        rows = int(math.ceil(count / int(cols)))
    elif cols is None:
        cols = int(math.ceil(count / int(rows)))
    if int(rows) * int(cols) < count:
        raise ValueError("rows * cols must hold every image")
    return int(rows), int(cols)


def _panel_labels(value: Any, count: int) -> list[str | None]:
    if value is None or value is False:
        return [None] * count
    if isinstance(value, str) and value == "auto":
        labels = []
        for index in range(count):
            number, label = index + 1, ""
            while number:
                number, remainder = divmod(number - 1, 26)
                label = chr(97 + remainder) + label
            labels.append(label)
        return labels
    values = list(value) if not isinstance(value, str) else list(value)
    if len(values) != count:
        raise ValueError("panel_labels must contain one item per image")
    return [None if item is None else str(item) for item in values]


def _intensity_scale(values: Any) -> float:
    """Choose a fixed pixel-to-display scale for consistent grayscale rendering."""
    import numpy as np

    source = np.asarray(values)
    if source.dtype.kind == "b":
        return 1.0
    if source.dtype.kind == "u":
        return float(np.iinfo(source.dtype).max)
    finite = source[np.isfinite(source)]
    maximum = float(np.max(finite)) if finite.size else 1.0
    if maximum > 255.0:
        return maximum
    return 255.0 if maximum > 1.0 else 1.0


def _luminance_stats(pixels: Any) -> tuple[float, float]:
    import numpy as np

    source = np.asarray(pixels)
    values = source.astype(float)
    if values.size == 0:
        return 1.0, 0.0
    if values.ndim == 3:
        values = values[..., :3]
    elif values.ndim == 1 and values.size >= 3:
        values = values[:3].reshape((1, 1, 3))
    finite_values = values[np.isfinite(values)]
    if finite_values.size == 0:
        return 1.0, 0.0
    values = values / _intensity_scale(source)
    values = np.clip(values, 0.0, 1.0)
    if values.ndim == 2:
        luminance = values
    else:
        luminance = (
            0.2126 * values[..., 0]
            + 0.7152 * values[..., 1]
            + 0.0722 * values[..., 2]
        )
    finite = luminance[np.isfinite(luminance)]
    if finite.size == 0:
        return 1.0, 0.0
    return float(np.mean(finite)), float(np.std(finite))

def _corner_style(array: Any, style: str) -> tuple[str, dict[str, Any] | None]:
    if style == "badge":
        return "#000000", {
            "boxstyle": "round,pad=0.18", "facecolor": "#FFFFFF",
            "edgecolor": "none", "alpha": 0.92,
        }
    if style != "auto":
        raise ValueError("label_style must be 'auto' or 'badge'")
    height, width = array.shape[:2]
    patch = array[:max(1, int(height * 0.14)), :max(1, int(width * 0.18)), ...]
    mean, _ = _luminance_stats(patch)
    return ("#FFFFFF" if mean < 0.46 else "#000000"), None


def _hide_image_axis(ax: Any, array: Any) -> None:
    ax.set_aspect("equal", adjustable="box")
    ax.set_axis_off()
    ax.set_xticks([])
    ax.set_yticks([])
    ax.tick_params(left=False, bottom=False, labelleft=False, labelbottom=False)
    for spine in ax.spines.values():
        spine.set_visible(False)
    ax.set_facecolor("#000000")
    ax._microscopy_image_array = array


def _draw_corner_label(ax: Any, array: Any, label: str | None, style: str) -> Any:
    if label is None or not label.strip():
        return None
    color, bbox = _corner_style(array, style)
    artist = ax.annotate(
        label, xy=(0.0, 1.0), xycoords=ax.transAxes,
        xytext=(4.0, -3.0), textcoords="offset points",
        ha="left", va="top", fontsize=9.5, fontweight="bold",
        color=color, zorder=20, annotation_clip=False,
        clip_on=True, bbox=bbox,
    )
    artist._microscopy_corner_label = True
    return artist


def _add_image_axes(
    fig: Any, array: Any, bounds: tuple[float, float, float, float],
    label: str | None, label_style: str,
) -> Any:
    import numpy as np

    ax = fig.add_axes(bounds)
    display_array = array
    image_options: dict[str, Any] = {}
    if array.ndim == 2:
        image_options.update(cmap="gray", vmin=0.0, vmax=_intensity_scale(array))
    elif array.dtype.kind in "ui" and np.iinfo(array.dtype).max > 255:
        display_array = array.astype(float) / _intensity_scale(array)
    elif array.dtype.kind == "f" and _intensity_scale(array) > 1.0:
        display_array = array.astype(float) / _intensity_scale(array)
    image_artist = ax.imshow(
        display_array, origin="upper", interpolation="nearest",
        aspect="equal", **image_options,
    )
    ax._microscopy_image_artist = image_artist
    _hide_image_axis(ax, array)
    _draw_corner_label(ax, array, label, label_style)
    return ax


def create_microscopy_montage(
    images: Any,
    *,
    rows: int | None = None,
    cols: int | None = None,
    width_cm: float = 17.6,
    gap_mm: float = 1.5,
    panel_labels: Any = "auto",
    label_style: str = "auto",
    outer_margin_mm: float = 1.0,
) -> tuple[Any, list[Any]]:
    """Create a physical-width montage with per-row exact aspect-ratio layout."""
    import matplotlib.pyplot as plt

    arrays = _image_list(images)
    _nrows, ncols = _grid_shape(len(arrays), rows, cols)
    width = _number(width_cm, "width_cm")
    gap = _number(gap_mm, "gap_mm") / 10.0
    margin = _number(outer_margin_mm, "outer_margin_mm") / 10.0
    if width <= 0 or gap < 0 or margin < 0:
        raise ValueError("width_cm must be positive; gaps and margins non-negative")
    groups = [arrays[index:index + ncols] for index in range(0, len(arrays), ncols)]
    row_widths = [
        width - 2 * margin - gap * max(0, len(group) - 1) for group in groups
    ]
    if any(value <= 0 for value in row_widths):
        raise ValueError("width_cm is too small for the requested gaps and margins")
    aspect_groups = [
        [float(array.shape[1]) / float(array.shape[0]) for array in group]
        for group in groups
    ]
    row_heights = [
        available / sum(aspects)
        for available, aspects in zip(row_widths, aspect_groups)
    ]
    height_cm = 2 * margin + sum(row_heights) + gap * max(0, len(groups) - 1)
    fig = plt.figure(figsize=(width / 2.54, height_cm / 2.54), facecolor="#FFFFFF")
    fig._microscopy_width_cm = width
    fig._microscopy_height_cm = height_cm
    fig._microscopy_gap_mm = gap_mm
    labels = _panel_labels(panel_labels, len(arrays))
    axes = []
    index = 0
    top = height_cm - margin
    for group, aspects, row_height in zip(groups, aspect_groups, row_heights):
        bottom = top - row_height
        left = margin
        for array, aspect in zip(group, aspects):
            panel_width = row_height * aspect
            bounds = (
                left / width, bottom / height_cm,
                panel_width / width, row_height / height_cm,
            )
            axes.append(_add_image_axes(fig, array, bounds, labels[index], label_style))
            left += panel_width + gap
            index += 1
        top = bottom - gap
    return fig, axes


def _axes_image_stats(
    ax: Any, x0: float, y0: float, x1: float, y1: float,
) -> tuple[float, float, int]:
    array = getattr(ax, "_microscopy_image_array", None)
    if array is None and getattr(ax, "images", None):
        array = ax.images[-1].get_array()
    if array is None:
        mean, deviation = _luminance_stats(ax.get_facecolor()[:3])
        return mean, deviation, 0
    height, width = array.shape[:2]
    left = max(0, min(width - 1, int(x0 * width)))
    right = max(left + 1, min(width, int(math.ceil(x1 * width))))
    top = max(0, min(height - 1, int((1.0 - y1) * height)))
    bottom = max(top + 1, min(height, int(math.ceil((1.0 - y0) * height))))
    mean, deviation = _luminance_stats(array[top:bottom, left:right, ...])
    return mean, deviation, height


def add_scale_bar(
    ax: Any,
    *,
    length_label: str,
    bar_fraction: float = 0.22,
    location: str = "lower right",
    color: str = "auto",
    fontsize: float = 8.0,
    bar_height_px: float | None = None,
) -> dict[str, Any]:
    """Add a vector scale bar and legible bold label inside an image axis."""
    from matplotlib.lines import Line2D
    from matplotlib.patches import Rectangle

    fraction = _number(bar_fraction, "bar_fraction")
    if not 0.0 < fraction <= 0.85:
        raise ValueError("bar_fraction must be in (0, 0.85]")
    if not str(length_label).strip():
        raise ValueError("length_label must be non-empty")
    key = " ".join(str(location).casefold().replace("-", " ").split())
    positions = {
        "lower right": ("right", "lower"), "lower left": ("left", "lower"),
        "upper right": ("right", "upper"), "upper left": ("left", "upper"),
    }
    if key not in positions:
        raise ValueError("location must be lower/upper left/right")
    horizontal, vertical = positions[key]
    x1 = 0.94 if horizontal == "right" else 0.06 + fraction
    x0 = x1 - fraction if horizontal == "right" else 0.06
    y = 0.10 if vertical == "lower" else 0.90
    mean, deviation, image_height = _axes_image_stats(
        ax, max(0.0, x0), max(0.0, y - 0.045), min(1.0, x1), min(1.0, y + 0.045),
    )
    foreground = str(color)
    backing = None
    if foreground.casefold() == "auto":
        foreground = "#000000" if mean >= 0.46 else "#FFFFFF"
        if deviation >= 0.18:
            backing_color = "#FFFFFF" if foreground == "#000000" else "#000000"
            backing = Rectangle(
                (max(0.0, x0 - 0.025), max(0.0, y - 0.055)),
                min(1.0, x1 + 0.025) - max(0.0, x0 - 0.025), 0.11,
                transform=ax.transAxes, facecolor=backing_color,
                edgecolor="none", alpha=0.32, zorder=7, clip_on=True,
            )
            ax.add_patch(backing)
    if bar_height_px is None:
        bar = Line2D(
            [x0, x1], [y, y], transform=ax.transAxes,
            color=foreground, linewidth=2.2, solid_capstyle="butt",
            zorder=8, clip_on=True,
        )
        ax.add_line(bar)
    else:
        thickness = _number(bar_height_px, "bar_height_px")
        if thickness <= 0:
            raise ValueError("bar_height_px must be positive")
        height_fraction = thickness / max(1, image_height)
        bar = Rectangle(
            (x0, y - height_fraction / 2), fraction, height_fraction,
            transform=ax.transAxes, facecolor=foreground, edgecolor="none",
            zorder=8, clip_on=True,
        )
        ax.add_patch(bar)
    text_y = y + 0.055 if vertical == "lower" else y - 0.055
    text_bbox = None
    if backing is not None:
        backing_color = "#FFFFFF" if foreground == "#000000" else "#000000"
        text_bbox = {
            "boxstyle": "round,pad=0.18", "facecolor": backing_color,
            "edgecolor": "none", "alpha": 0.32,
        }
    label_artist = ax.text(
        (x0 + x1) / 2, text_y, str(length_label),
        transform=ax.transAxes, ha="center",
        va="bottom" if vertical == "lower" else "top",
        color=foreground, fontsize=max(8.0, _number(fontsize, "fontsize")),
        fontweight="bold", zorder=9, clip_on=True, bbox=text_bbox,
    )
    return {"bar": bar, "label": label_artist, "backing": backing}


def attach_flush_colorbar(
    fig: Any,
    ax: Any,
    mappable: Any,
    *,
    label: str = "",
    width_pct: str = "5%",
    pad_mm: float = 1.2,
    fontsize: float = 8.0,
) -> Any:
    """Append a slim, axes-divider colorbar with the image axis height."""
    from mpl_toolkits.axes_grid1 import make_axes_locatable

    pad = _number(pad_mm, "pad_mm") / 25.4
    if pad < 0:
        raise ValueError("pad_mm must be non-negative")
    divider = make_axes_locatable(ax)
    cax = divider.append_axes("right", size=width_pct, pad=pad)
    colorbar = fig.colorbar(mappable, cax=cax)
    size = max(8.0, _number(fontsize, "fontsize"))
    colorbar.ax.tick_params(axis="y", labelsize=size, colors="#000000")
    for tick in colorbar.ax.get_yticklabels():
        tick.set_color("#000000")
        tick.set_fontsize(size)
        tick.set_fontweight("bold")
    if label:
        colorbar.set_label(str(label), fontsize=size, fontweight="bold", color="#000000")
    colorbar.ax.yaxis.label.set_color("#000000")
    return colorbar


def add_roi_zoom(
    ax_overview: Any,
    roi_box: Sequence[float],
    *,
    color: str = "#FFFFFF",
    linewidth: float = 1.2,
    linestyle: str = "--",
    label: str | None = None,
) -> Any:
    """Draw a dashed ROI using normalized fractions or image pixel coordinates."""
    from matplotlib.patches import Rectangle

    if len(roi_box) != 4:
        raise ValueError("roi_box must be (x0, y0, x1, y1)")
    values = tuple(_number(value, "roi_box coordinate") for value in roi_box)
    x0, y0, x1, y1 = values
    normalized = all(0.0 <= value <= 1.0 for value in values)
    if normalized:
        if not (x0 < x1 and y0 < y1):
            raise ValueError("normalized roi_box must be an increasing rectangle")
        bounds = (x0, y0, x1 - x0, y1 - y0)
    else:
        array = getattr(ax_overview, "_microscopy_image_array", None)
        if array is None and getattr(ax_overview, "images", None):
            array = ax_overview.images[-1].get_array()
        if array is None:
            raise ValueError("pixel roi_box requires an image on the overview axes")
        image_height, image_width = array.shape[:2]
        if not (0 <= x0 < x1 <= image_width and 0 <= y0 < y1 <= image_height):
            raise ValueError("pixel roi_box must be inside the overview image")
        bounds = (
            x0 / image_width, 1.0 - y1 / image_height,
            (x1 - x0) / image_width, (y1 - y0) / image_height,
        )
    patch = Rectangle(
        bounds[:2], bounds[2], bounds[3], transform=ax_overview.transAxes,
        fill=False, facecolor="none", edgecolor=color,
        linewidth=_number(linewidth, "linewidth"),
        linestyle=linestyle, zorder=15, clip_on=True,
    )
    patch._microscopy_roi_box = True
    ax_overview.add_patch(patch)
    if label is not None and str(label).strip():
        artist = ax_overview.text(
            x0, y1, str(label), transform=ax_overview.transAxes,
            color=color, fontsize=8.0, fontweight="bold",
            ha="left", va="bottom", zorder=16, clip_on=True,
        )
        artist._microscopy_roi_label = True
        patch._microscopy_roi_label = artist
    return patch


def add_microscopy_subgrid(
    fig: Any,
    subspec: Any,
    images: Any,
    *,
    gap_mm: float = 1.5,
    panel_labels: Any = None,
    label_style: str = "auto",
) -> list[Any]:
    """Place native-aspect image panels compactly inside a GridSpec region."""
    arrays = _image_list(images)
    _, ncols = _grid_shape(len(arrays), None, None)
    gap = _number(gap_mm, "gap_mm") / 10.0
    if gap < 0:
        raise ValueError("gap_mm must be non-negative")
    position = subspec.get_position(fig)
    fig_width_cm, fig_height_cm = (
        value * 2.54 for value in fig.get_size_inches()
    )
    parent_width = float(position.width) * fig_width_cm
    parent_height = float(position.height) * fig_height_cm
    if parent_width <= 0 or parent_height <= 0:
        raise ValueError("subspec must have a positive physical size")
    groups = [arrays[index:index + ncols] for index in range(0, len(arrays), ncols)]
    aspects = [
        [float(array.shape[1]) / float(array.shape[0]) for array in group]
        for group in groups
    ]
    available_height = parent_height - gap * max(0, len(groups) - 1)
    if available_height <= 0:
        raise ValueError("gap_mm is too large for the supplied subspec")
    raw_heights = [
        (parent_width - gap * max(0, len(group) - 1)) / sum(row_aspects)
        for group, row_aspects in zip(groups, aspects)
    ]
    scale = min(1.0, available_height / sum(raw_heights))
    row_heights = [height * scale for height in raw_heights]
    used_height = sum(row_heights) + gap * max(0, len(groups) - 1)
    top_margin = (parent_height - used_height) / 2
    labels = _panel_labels(panel_labels, len(arrays))
    axes = []
    image_index = 0
    top = float(position.y1) - top_margin / fig_height_cm
    for group, row_aspects, row_height in zip(groups, aspects, row_heights):
        row_width = row_height * sum(row_aspects) + gap * max(0, len(group) - 1)
        left = float(position.x0) + (
            parent_width - row_width
        ) / (2 * fig_width_cm)
        bottom = top - row_height / fig_height_cm
        cursor = left
        for array, aspect in zip(group, row_aspects):
            panel_width = row_height * aspect
            bounds = (
                cursor, bottom, panel_width / fig_width_cm, row_height / fig_height_cm,
            )
            axes.append(_add_image_axes(
                fig, array, bounds, labels[image_index], label_style,
            ))
            cursor += panel_width / fig_width_cm + gap / fig_width_cm
            image_index += 1
        top = bottom - gap / fig_height_cm
    return axes
