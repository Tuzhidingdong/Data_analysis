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


def _trim_dark_frame(array: Any, *, trim_bottom: bool = False) -> Any:
    """Remove continuous dark outer frames without implicitly trimming a footer."""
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

    # A bottom-only dark band may be valid instrument metadata. Preserve it
    # unless the caller explicitly enabled footer trimming; keep legacy
    # four-sided black-frame cleanup deterministic.
    if bottom and not trim_bottom and not (top and left and right):
        bottom = 0
    if height - top - bottom < 1 or width - left - right < 1:
        return array
    return array[
        top:height - bottom if bottom else height,
        left:width - right if right else width,
        ...,
    ]

def detect_instrument_footer(
    image: Any,
    *,
    max_footer_frac: float = 0.18,
    dark_threshold: float = 35,
    uniform_std_max: float = 18.0,
) -> int:
    """Return the pixel height of a clearly separated, uniform dark footer.

    The candidate must touch the bottom edge, span almost the full width,
    remain uniformly dark, and differ visibly from the image content above.
    Ambiguous borders, textured content, white ROI frames, and all-dark images
    return zero.
    """
    import numpy as np

    array = _image_array(image)
    fraction = _number(max_footer_frac, "max_footer_frac")
    threshold = _number(dark_threshold, "dark_threshold")
    uniformity = _number(uniform_std_max, "uniform_std_max")
    if not 0.0 < fraction <= 0.5:
        raise ValueError("max_footer_frac must be in (0, 0.5]")
    if not 0.0 <= threshold <= 255.0:
        raise ValueError("dark_threshold must be in [0, 255]")
    if uniformity < 0:
        raise ValueError("uniform_std_max must be non-negative")

    source = np.asarray(array)
    values = source.astype(float)
    if values.ndim == 3:
        values = values[..., :3]
    intensity_scale = _intensity_scale(source)
    luminance = (
        values * 255.0 if intensity_scale <= 1.0
        else values / intensity_scale * 255.0
    )
    if luminance.ndim == 3:
        luminance = (
            0.2126 * luminance[..., 0]
            + 0.7152 * luminance[..., 1]
            + 0.0722 * luminance[..., 2]
        )
    if not np.all(np.isfinite(luminance)):
        return 0

    height, width = luminance.shape
    max_rows = min(height - 1, max(3, int(math.floor(height * fraction))))
    if max_rows < 3 or width < 4:
        return 0
    candidate = 0
    for offset in range(max_rows):
        row = luminance[height - 1 - offset, :]
        if float(np.mean(row <= threshold)) < 0.92 or float(np.std(row)) > uniformity:
            break
        candidate += 1

    minimum_rows = max(3, int(math.ceil(height * 0.01)))
    if candidate < minimum_rows or candidate >= height:
        return 0
    footer = luminance[height - candidate :, :]
    above = luminance[max(0, height - candidate - 5) : height - candidate, :]
    if above.size == 0:
        return 0
    mean_jump = float(np.mean(above)) - float(np.mean(footer))
    texture_jump = float(np.std(above)) - float(np.std(footer))
    if mean_jump < max(18.0, threshold * 0.5) and texture_jump < 12.0:
        return 0
    if float(np.mean(above <= threshold)) >= 0.92 and texture_jump < 12.0:
        return 0
    return candidate

def crop_microscopy_image(
    image: Any,
    *,
    roi: Sequence[float] | None = None,
    trim_footer_frac: float = 0.0,
    target_aspect: float | None = None,
    auto_trim_footer: bool = False,
) -> Any:
    """Preserve the source view by default; crop only when explicitly requested.

    trim_footer_frac and target_aspect are opt-in geometric crops.
    auto_trim_footer enables conservative detection of a uniform instrument
    footer. Ordinary image content and edge ROI frames are retained.
    ROI coordinates in [0, 1] are normalized fractions; other values are pixels.
    """
    array = _image_array(image)
    footer = _number(trim_footer_frac, "trim_footer_frac")
    if not 0.0 <= footer < 1.0:
        raise ValueError("trim_footer_frac must be in [0, 1)")
    if footer:
        keep = max(1, int(round(array.shape[0] * (1.0 - footer))))
        array = array[:keep, ...]
    if auto_trim_footer:
        footer_pixels = detect_instrument_footer(array)
        if 0 < footer_pixels < array.shape[0]:
            array = array[:-footer_pixels, ...]

    # Retain the established conservative removal of a genuinely black outer
    # frame; footer/aspect trimming is otherwise opt-in.
    array = _trim_dark_frame(array, trim_bottom=auto_trim_footer)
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


def _draw_corner_label(
    ax: Any,
    array: Any,
    label: str | None,
    style: str,
    label_loc: str = "upper left",
) -> Any:
    if label is None or not label.strip():
        return None
    key = " ".join(str(label_loc).casefold().replace("-", " ").split())
    if key not in {"upper left", "upper right", "outside upper left"}:
        raise ValueError("label_loc must be 'upper left', 'upper right', or 'outside upper left'")
    color, bbox = _corner_style(array, style)
    if style == "badge":
        from matplotlib.patches import Rectangle

        axis_box = ax.get_window_extent()
        size_inches = 4.2 / 25.4
        width_fraction = size_inches / max(axis_box.width / ax.figure.dpi, 1e-12)
        height_fraction = size_inches / max(axis_box.height / ax.figure.dpi, 1e-12)
        x0 = 1.0 - width_fraction if key == "upper right" else (
            -width_fraction if key == "outside upper left" else 0.0
        )
        y0 = 1.0 - height_fraction
        patch = Rectangle(
            (x0, y0), width_fraction, height_fraction,
            transform=ax.transAxes, facecolor="#FFFFFF", edgecolor="none",
            alpha=0.92, zorder=20, clip_on=False,
        )
        ax.add_patch(patch)
        artist = ax.text(
            x0 + width_fraction / 2.0, y0 + height_fraction / 2.0, label,
            transform=ax.transAxes, ha="center", va="center",
            fontsize=9.0, fontweight="bold", color=color,
            zorder=21, clip_on=False,
            bbox={
                "boxstyle": "square,pad=0.0",
                "facecolor": "#FFFFFF", "edgecolor": "none", "alpha": 0.0,
            },
        )
        artist._microscopy_badge_patch = patch
        artist._microscopy_badge_size_mm = 4.2
    else:
        if key == "upper right":
            xy, ha, offset = (1.0, 1.0), "right", (-4.0, -3.0)
        elif key == "outside upper left":
            xy, ha, offset = (0.0, 1.0), "right", (-4.0, -3.0)
        else:
            xy, ha, offset = (0.0, 1.0), "left", (4.0, -3.0)
        artist = ax.annotate(
            label, xy=xy, xycoords=ax.transAxes,
            xytext=offset, textcoords="offset points",
            ha=ha, va="top", fontsize=9.5, fontweight="bold",
            color=color, zorder=20, annotation_clip=False,
            clip_on=False, bbox=bbox,
        )
    artist._microscopy_corner_label = True
    return artist

def _add_image_axes(
    fig: Any,
    array: Any,
    bounds: tuple[float, float, float, float],
    label: str | None,
    label_style: str,
    label_loc: str = "upper left",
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
    _draw_corner_label(ax, array, label, label_style, label_loc)
    return ax

def _row_item_aspect(item: Any) -> float:
    """Resolve an item aspect ratio from an image or explicit geometry metadata."""
    if isinstance(item, dict):
        if "aspect_ratio" in item:
            aspect = _number(item["aspect_ratio"], "aspect_ratio")
        elif "width_ratio" in item:
            aspect = _number(item["width_ratio"], "width_ratio")
        elif "width" in item and "height" in item:
            aspect = _number(item["width"], "width") / _number(item["height"], "height")
        elif "width_cm" in item and "height_cm" in item:
            aspect = _number(item["width_cm"], "width_cm") / _number(item["height_cm"], "height_cm")
        else:
            raise ValueError("row item dict needs aspect_ratio, width_ratio, or width/height")
    elif hasattr(item, "shape") and len(getattr(item, "shape", ())) >= 2:
        aspect = float(item.shape[1]) / float(item.shape[0])
    elif isinstance(item, (tuple, list)) and len(item) == 2:
        aspect = _number(item[0], "item width") / _number(item[1], "item height")
    else:
        aspect = _number(item, "aspect ratio")
    if not math.isfinite(aspect) or aspect <= 0:
        raise ValueError("row item aspect ratios must be finite and positive")
    return aspect


def compute_row_height_ratios(row_specs: Any, width_cm: float) -> list[float]:
    """Compute normalized row heights from each row's true horizontal aspect sum.

    Each row may be a sequence of images/aspect ratios, a mapping with items,
    panels, images or aspect_ratios, or a single item mapping.
    Item mappings accept aspect_ratio or explicit width/height.
    """
    width = _number(width_cm, "width_cm")
    if width <= 0:
        raise ValueError("width_cm must be positive")
    try:
        rows = list(row_specs)
    except TypeError as exc:
        raise TypeError("row_specs must be a non-empty sequence") from exc
    if not rows:
        raise ValueError("row_specs must contain at least one row")
    physical_heights = []
    for row in rows:
        gap_mm = 0.0
        if isinstance(row, dict):
            gap_mm = _number(row.get("gap_mm", 0.0), "gap_mm")
            if gap_mm < 0:
                raise ValueError("gap_mm must be non-negative")
            if "aspect_ratios" in row:
                items = list(row["aspect_ratios"])
            else:
                items = row.get("items", row.get("panels", row.get("images")))
                if items is None:
                    items = [row]
                elif hasattr(items, "shape") and len(items.shape) >= 2:
                    items = [items]
                else:
                    items = list(items)
        elif hasattr(row, "shape") and len(getattr(row, "shape", ())) >= 2:
            items = [row]
        elif isinstance(row, Sequence) and not isinstance(row, (str, bytes)):
            items = list(row)
        else:
            items = [row]
        if not items:
            raise ValueError("each row must contain at least one item")
        usable_width = width - gap_mm / 10.0 * max(0, len(items) - 1)
        if usable_width <= 0:
            raise ValueError("row gaps exceed width_cm")
        aspect_sum = sum(_row_item_aspect(item) for item in items)
        physical_heights.append(usable_width / aspect_sum)
    maximum = max(physical_heights)
    return [height / maximum for height in physical_heights]


def _shared_colorbar_limits(
    arrays: list[Any],
    vmin: float | None,
    vmax: float | None,
) -> tuple[float, float]:
    import numpy as np

    if any(array.ndim != 2 for array in arrays):
        raise ValueError("shared_colorbar requires 2-D scalar images")
    finite_chunks = []
    for array in arrays:
        values = np.asarray(array, dtype=float)
        finite = values[np.isfinite(values)]
        if finite.size:
            finite_chunks.append(finite)
    if not finite_chunks:
        raise ValueError("shared_colorbar images must contain finite values")
    data_min = min(float(np.min(chunk)) for chunk in finite_chunks)
    data_max = max(float(np.max(chunk)) for chunk in finite_chunks)
    lower = data_min if vmin is None else _number(vmin, "colorbar_vmin")
    upper = data_max if vmax is None else _number(vmax, "colorbar_vmax")
    if upper < lower:
        raise ValueError("colorbar_vmax must be greater than or equal to colorbar_vmin")
    if upper == lower:
        if vmin is not None and vmax is not None:
            raise ValueError("colorbar_vmin and colorbar_vmax must differ")
        upper = lower + 1.0
    return lower, upper


def _add_row_shared_colorbar(
    fig: Any,
    axes: list[Any],
    bounds: tuple[float, float, float, float],
    *,
    label: str,
    vmin: float,
    vmax: float,
) -> Any:
    cax = fig.add_axes(bounds)
    mappable = axes[-1]._microscopy_image_artist
    for ax in axes:
        ax._microscopy_image_artist.set_clim(vmin, vmax)
    colorbar = fig.colorbar(mappable, cax=cax)
    colorbar.ax.tick_params(axis="y", labelsize=7, colors="#000000", length=2)
    colorbar.ax._microscopy_shared_colorbar = True
    if label:
        colorbar.set_label(
            str(label), rotation=90, labelpad=3,
            fontsize=8, fontweight="bold", color="#000000",
        )
        colorbar.ax.yaxis.set_label_position("right")
    colorbar._microscopy_shared_colorbar = True
    return colorbar

def create_microscopy_montage(
    images: Any,
    *,
    rows: int | None = None,
    cols: int | None = None,
    width_cm: float = 17.6,
    gap_mm: float = 1.5,
    panel_labels: Any = "auto",
    label_style: str = "auto",
    label_loc: str = "upper left",
    outer_margin_mm: float = 1.0,
    shared_colorbar: bool = False,
    colorbar_label: str = "",
    colorbar_vmin: float | None = None,
    colorbar_vmax: float | None = None,
) -> tuple[Any, list[Any]]:
    """Create a physical-width montage without cropping or stretching its images."""
    import matplotlib.pyplot as plt

    arrays = _image_list(images)
    _nrows, ncols = _grid_shape(len(arrays), rows, cols)
    width = _number(width_cm, "width_cm")
    gap = _number(gap_mm, "gap_mm") / 10.0
    margin = _number(outer_margin_mm, "outer_margin_mm") / 10.0
    if width <= 0 or gap < 0 or margin < 0:
        raise ValueError("width_cm must be positive; gaps and margins non-negative")
    if shared_colorbar:
        cbar_vmin, cbar_vmax = _shared_colorbar_limits(arrays, colorbar_vmin, colorbar_vmax)
        cbar_width_cm, cbar_pad_cm = 0.20, 0.10
        cbar_label_reserve_cm = 1.25 if str(colorbar_label).strip() else 0.95
        colorbar_reserve = cbar_width_cm + cbar_pad_cm + cbar_label_reserve_cm
    else:
        cbar_vmin = cbar_vmax = None
        cbar_width_cm = cbar_pad_cm = cbar_label_reserve_cm = colorbar_reserve = 0.0
    groups = [arrays[index:index + ncols] for index in range(0, len(arrays), ncols)]
    row_widths = [
        width - 2 * margin - gap * max(0, len(group) - 1) - colorbar_reserve
        for group in groups
    ]
    if any(value <= 0 for value in row_widths):
        raise ValueError("width_cm is too small for the requested gaps and colorbar")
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
    axes: list[Any] = []
    colorbars: list[Any] = []
    index = 0
    top = height_cm - margin
    for group, aspects, row_height in zip(groups, aspect_groups, row_heights):
        bottom = top - row_height
        left = margin
        row_axes: list[Any] = []
        for array, aspect in zip(group, aspects):
            panel_width = row_height * aspect
            bounds = (
                left / width, bottom / height_cm,
                panel_width / width, row_height / height_cm,
            )
            ax = _add_image_axes(fig, array, bounds, labels[index], label_style, label_loc)
            row_axes.append(ax)
            axes.append(ax)
            left += panel_width + gap
            index += 1
        if shared_colorbar:
            cbar_bounds = (
                (left - gap + cbar_pad_cm) / width,
                bottom / height_cm, cbar_width_cm / width, row_height / height_cm,
            )
            colorbars.append(_add_row_shared_colorbar(
                fig, row_axes, cbar_bounds,
                label=colorbar_label, vmin=cbar_vmin, vmax=cbar_vmax,
            ))
        top = bottom - gap
    fig._microscopy_shared_colorbars = colorbars
    return fig, axes



def _add_external_mixed_panel_label(ax: Any, label: str, color: str = "#222222") -> Any:
    """Place a panel letter outside an axes with a fixed physical point offset."""
    axes_box = ax.get_window_extent()
    dpi = float(ax.figure.dpi)
    x_offset = (4.0 / 72.0 * dpi) / max(float(axes_box.width), 1.0)
    y_offset = (3.0 / 72.0 * dpi) / max(float(axes_box.height), 1.0)
    artist = ax.text(
        -x_offset, 1.0 + y_offset, label,
        transform=ax.transAxes, ha="right", va="bottom",
        fontsize=9.5, fontweight="bold", color=color,
        zorder=30, clip_on=False,
    )
    artist._mixed_row_panel_label = True
    return artist

def create_mixed_row_figure(
    row_specs: Sequence[dict[str, Any]],
    *,
    width_cm: float = 17.6,
    outer_margin_mm: Sequence[float] = (2.0, 2.0, 4.0, 2.0),
    row_gap_mm: float = 4.0,
    panel_labels: Any = "auto",
) -> tuple[Any, list[list[Any]], dict[str, Any]]:
    """Create mixed data/photo rows with independently measured physical dimensions.

    outer_margin_mm is (left, bottom, right, top). Data-row height_cm measures
    the plotting axes; bottom and top-legend pads are added to the physical row.
    Photo-row height follows each source image's native aspect ratio. Every axes
    is positioned by Figure.add_axes; the enabled layout engine does not own
    these manually positioned axes and is retained for standard preflight.
    """
    import matplotlib.pyplot as plt

    from .figure_style import load_style_profile
    from .figure_plotting import style_axes

    try:
        specs = list(row_specs)
    except TypeError as exc:
        raise TypeError("row_specs must be a non-empty sequence") from exc
    if not specs:
        raise ValueError("row_specs must contain at least one row")

    width = _number(width_cm, "width_cm")
    row_gap = _number(row_gap_mm, "row_gap_mm")
    if width <= 0:
        raise ValueError("width_cm must be positive")
    if row_gap < 0:
        raise ValueError("row_gap_mm must be non-negative")
    if len(outer_margin_mm) != 4:
        raise ValueError("outer_margin_mm must be (left, bottom, right, top)")
    margin_left, margin_bottom, margin_right, margin_top = (
        _number(value, "outer margin") for value in outer_margin_mm
    )
    if min(margin_left, margin_bottom, margin_right, margin_top) < 0:
        raise ValueError("outer margins must be non-negative")

    width_mm = width * 10.0
    total_panels = 0
    prepared: list[dict[str, Any]] = []
    for row_index, raw_spec in enumerate(specs):
        if not isinstance(raw_spec, dict):
            raise TypeError(f"row_specs[{row_index}] must be a mapping")
        kind = str(raw_spec.get("kind", "")).strip().casefold()
        if kind == "data":
            cols_value = raw_spec.get("cols")
            if (
                isinstance(cols_value, bool)
                or cols_value is None
                or int(cols_value) != cols_value
                or int(cols_value) < 1
            ):
                raise ValueError(f"data row {row_index} cols must be a positive integer")
            cols = int(cols_value)
            axis_height_mm = _number(raw_spec.get("height_cm", 4.1), "height_cm") * 10.0
            col_gap = _number(raw_spec.get("col_gap_mm", 12.0), "col_gap_mm")
            left_pad = _number(raw_spec.get("left_pad_mm", 11.0), "left_pad_mm")
            effective_left_pad = left_pad + 0.25
            bottom_pad = _number(raw_spec.get("bottom_pad_mm", 9.0), "bottom_pad_mm")
            top_legend = _number(raw_spec.get("top_legend_mm", 7.5), "top_legend_mm")
            if axis_height_mm <= 0 or min(col_gap, left_pad, bottom_pad, top_legend) < 0:
                raise ValueError("data-row height must be positive and pads/gaps non-negative")
            available_width = (
                width_mm - margin_left - margin_right - effective_left_pad
                - col_gap * max(0, cols - 1)
            )
            if available_width <= 0:
                raise ValueError(f"data row {row_index} pads and gaps exceed figure width")
            axis_width = available_width / cols
            row_height = bottom_pad + axis_height_mm + top_legend
            prepared.append({
                "kind": "data", "cols": cols, "axis_height_mm": axis_height_mm,
                "col_gap_mm": col_gap, "left_pad_mm": left_pad,
                "effective_left_pad_mm": effective_left_pad,
                "bottom_pad_mm": bottom_pad, "top_legend_mm": top_legend,
                "axis_width_mm": axis_width, "row_height_mm": row_height,
            })
            total_panels += cols
        elif kind == "photo":
            arrays = _image_list(raw_spec.get("images"))
            gap = _number(raw_spec.get("gap_mm", 1.5), "gap_mm")
            shared = bool(raw_spec.get("shared_colorbar", False))
            colorbar_label = str(raw_spec.get("colorbar_label", ""))
            colorbar_width = _number(raw_spec.get("colorbar_width_mm", 3.2), "colorbar_width_mm")
            colorbar_pad = _number(raw_spec.get("colorbar_pad_mm", 1.5), "colorbar_pad_mm")
            colorbar_right = _number(raw_spec.get("colorbar_right_mm", 9.5), "colorbar_right_mm")
            label_loc = " ".join(
                str(raw_spec.get("label_loc", "outside upper left"))
                .casefold().replace("-", " ").split()
            )
            label_style = str(raw_spec.get("label_style", "plain")).casefold()
            if label_loc not in {"outside upper left", "upper left", "upper right"}:
                raise ValueError(
                    "photo label_loc must be 'outside upper left', 'upper left', or 'upper right'"
                )
            if label_style not in {"plain", "auto", "badge"}:
                raise ValueError("photo label_style must be 'plain', 'auto', or 'badge'")
            default_top_pad = 4.5 if label_loc == "outside upper left" else 0.0
            panel_top_pad = _number(
                raw_spec.get("panel_top_pad_mm", default_top_pad), "panel_top_pad_mm"
            )
            if min(gap, colorbar_width, colorbar_pad, colorbar_right, panel_top_pad) < 0:
                raise ValueError("photo-row gaps, pads and colorbar dimensions must be non-negative")
            if shared:
                vmin, vmax = _shared_colorbar_limits(
                    arrays, raw_spec.get("colorbar_vmin"), raw_spec.get("colorbar_vmax")
                )
                colorbar_reserve = colorbar_width + colorbar_pad + colorbar_right
            else:
                vmin = vmax = None
                colorbar_reserve = 0.0
            photo_label_left_reserve = 3.5 if label_loc == "outside upper left" else 0.0
            photo_left_mm = margin_left + photo_label_left_reserve
            photo_width = width_mm - photo_left_mm - margin_right - colorbar_reserve
            gap_total = gap * max(0, len(arrays) - 1)
            usable_image_width = photo_width - gap_total
            if photo_width <= 0 or usable_image_width <= 0:
                raise ValueError(f"photo row {row_index} gaps/colorbar exceed figure width")
            aspects = [float(array.shape[1]) / float(array.shape[0]) for array in arrays]
            image_height = usable_image_width / sum(aspects)
            if not math.isfinite(image_height) or image_height <= 0:
                raise ValueError(f"photo row {row_index} has invalid physical height")
            prepared.append({
                "kind": "photo", "arrays": arrays, "aspects": aspects,
                "gap_mm": gap, "shared_colorbar": shared,
                "colorbar_label": colorbar_label, "colorbar_width_mm": colorbar_width,
                "colorbar_pad_mm": colorbar_pad, "colorbar_right_mm": colorbar_right,
                "colorbar_vmin": vmin, "colorbar_vmax": vmax,
                "photo_left_mm": photo_left_mm,
                "photo_width_mm": photo_width, "image_height_mm": image_height,
                "panel_top_pad_mm": panel_top_pad, "label_loc": label_loc,
                "label_style": label_style,
                "row_height_mm": panel_top_pad + image_height,
            })
            total_panels += len(arrays)
        else:
            raise ValueError(f"row_specs[{row_index}].kind must be 'data' or 'photo'")

    labels = _panel_labels(panel_labels, total_panels)
    has_shared_colorbar = any(
        row["kind"] == "photo" and row["shared_colorbar"] for row in prepared
    )
    # Keep the outermost shared-colorbar tick labels clear of the canvas edge.
    colorbar_bottom_clearance_mm = 0.25 if has_shared_colorbar else 0.0
    effective_margin_bottom = margin_bottom + colorbar_bottom_clearance_mm
    total_height_mm = (
        margin_top + effective_margin_bottom
        + sum(row["row_height_mm"] for row in prepared)
        + row_gap * max(0, len(prepared) - 1)
    )
    height_cm = total_height_mm / 10.0
    profile = load_style_profile()
    fig = plt.figure(
        figsize=(width / 2.54, height_cm / 2.54),
        facecolor="#FFFFFF",
        constrained_layout=True,
    )
    fig._microscopy_width_cm = width
    fig._microscopy_height_cm = height_cm
    fig._mixed_row_row_gap_mm = row_gap
    fig._mixed_row_label_hosts = []
    fig._microscopy_shared_colorbars = []

    axes_by_row: list[list[Any]] = []
    preflight_axes: list[Any] = []
    row_records: list[dict[str, Any]] = []
    shared_colorbars: list[Any] = []
    label_index = 0
    cursor_top = total_height_mm - margin_top

    for row_index, row in enumerate(prepared):
        row_top = cursor_top
        row_axes: list[Any] = []
        if row["kind"] == "data":
            axis_top = row_top - row["top_legend_mm"]
            axis_bottom = axis_top - row["axis_height_mm"]
            x_left = margin_left + row["effective_left_pad_mm"]
            for col in range(row["cols"]):
                x_mm = x_left + col * (row["axis_width_mm"] + row["col_gap_mm"])
                bounds = (
                    x_mm / width_mm,
                    axis_bottom / total_height_mm,
                    row["axis_width_mm"] / width_mm,
                    row["axis_height_mm"] / total_height_mm,
                )
                ax = fig.add_axes(bounds)
                label = labels[label_index]
                if label is not None:
                    _add_external_mixed_panel_label(
                        ax, label, profile["typography"].get("text_color", "#222222")
                    )
                row_axes.append(ax)
                preflight_axes.append(ax)
                label_index += 1
            style_axes(row_axes, profile, despine=True)
            for ax in row_axes:
                # Keep y-axis titles clear of the preceding panel's data while
                # retaining a dedicated physical left margin for the first panel.
                ax.yaxis.labelpad = min(float(ax.yaxis.labelpad), 2.0)
            row_bottom = axis_bottom - row["bottom_pad_mm"]
            row_records.append({
                "index": row_index, "kind": "data", "top_mm": row_top,
                "bottom_mm": row_bottom, "axes_top_mm": axis_top,
                "axes_bottom_mm": axis_bottom,
            })
        else:
            image_top = row_top - row["panel_top_pad_mm"]
            image_bottom = image_top - row["image_height_mm"]
            x_left = row["photo_left_mm"]
            photo_axes: list[Any] = []
            label_hosts: list[Any] = []
            for array, aspect in zip(row["arrays"], row["aspects"]):
                image_width = row["image_height_mm"] * aspect
                bounds = (
                    x_left / width_mm,
                    image_bottom / total_height_mm,
                    image_width / width_mm,
                    row["image_height_mm"] / total_height_mm,
                )
                label = labels[label_index]
                ax = _add_image_axes(fig, array, bounds, None, row["label_style"])
                if label is not None:
                    if row["label_loc"] == "outside upper left":
                        host = fig.add_axes(bounds, frameon=False)
                        host.set_axis_off()
                        host.patch.set_visible(False)
                        host.set_facecolor("none")
                        _add_external_mixed_panel_label(
                            host, label, profile["typography"].get("text_color", "#222222")
                        )
                        host._mixed_row_label_host = True
                        label_hosts.append(host)
                        fig._mixed_row_label_hosts.append(host)
                        preflight_axes.append(host)
                    else:
                        _draw_corner_label(ax, array, label, "badge", row["label_loc"])
                photo_axes.append(ax)
                preflight_axes.append(ax)
                x_left += image_width + row["gap_mm"]
                label_index += 1
            if row["shared_colorbar"]:
                cbar_x = (
                    row["photo_left_mm"] + row["photo_width_mm"] + row["colorbar_pad_mm"]
                )
                cbar_bounds = (
                    cbar_x / width_mm,
                    image_bottom / total_height_mm,
                    row["colorbar_width_mm"] / width_mm,
                    row["image_height_mm"] / total_height_mm,
                )
                cbar = _add_row_shared_colorbar(
                    fig, photo_axes, cbar_bounds,
                    label=row["colorbar_label"],
                    vmin=row["colorbar_vmin"], vmax=row["colorbar_vmax"],
                )
                shared_colorbars.append(cbar)
            row_axes.extend(photo_axes)
            row_bottom = image_bottom
            row_records.append({
                "index": row_index, "kind": "photo", "top_mm": row_top,
                "bottom_mm": row_bottom, "image_top_mm": image_top,
                "image_bottom_mm": image_bottom,
                "photo_width_mm": row["photo_width_mm"],
                "image_height_mm": row["image_height_mm"],
                "label_hosts": label_hosts,
            })

        axes_by_row.append(row_axes)
        cursor_top = row_bottom - row_gap

    fig._microscopy_shared_colorbars = shared_colorbars
    meta = {
        "width_cm": width,
        "height_cm": height_cm,
        "outer_margin_mm": (margin_left, effective_margin_bottom, margin_right, margin_top),
        "requested_outer_margin_mm": (margin_left, margin_bottom, margin_right, margin_top),
        "colorbar_bottom_clearance_mm": colorbar_bottom_clearance_mm,
        "row_gap_mm": row_gap,
        "row_heights_mm": [row["row_height_mm"] for row in prepared],
        "row_records": row_records,
        "panel_labels": labels,
        "shared_colorbars": shared_colorbars,
        "label_hosts": list(fig._mixed_row_label_hosts),
        "preflight_axes": preflight_axes,
    }
    fig._mixed_row_meta = meta
    return fig, axes_by_row, meta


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
    box_alpha: float = 0.0,
) -> dict[str, Any]:
    """Add a thin high-contrast scale bar; a backing is opt-in via box_alpha."""
    from matplotlib.lines import Line2D
    from matplotlib.patches import Rectangle
    import matplotlib.patheffects as patheffects

    fraction = _number(bar_fraction, "bar_fraction")
    backing_alpha = _number(box_alpha, "box_alpha")
    if not 0.0 < fraction <= 0.85:
        raise ValueError("bar_fraction must be in (0, 0.85]")
    if not 0.0 <= backing_alpha <= 1.0:
        raise ValueError("box_alpha must be between 0 and 1")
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
    mean, _deviation, image_height = _axes_image_stats(
        ax, max(0.0, x0), max(0.0, y - 0.045), min(1.0, x1), min(1.0, y + 0.045),
    )
    foreground = str(color)
    if foreground.casefold() == "auto":
        foreground = "#000000" if mean >= 0.46 else "#FFFFFF"
    opposite = "#FFFFFF" if foreground.casefold() in {"#000000", "black"} else "#000000"

    backing = None
    label_y = y + 0.035
    if backing_alpha > 0:
        if vertical == "lower":
            backing_y, backing_height = y - 0.025, 0.105
        else:
            backing_y, backing_height = y - 0.080, 0.105
        backing = Rectangle(
            (max(0.0, x0 - 0.01), backing_y),
            min(1.0 - max(0.0, x0 - 0.01), fraction + 0.02),
            backing_height,
            transform=ax.transAxes,
            facecolor=opposite,
            edgecolor="none",
            alpha=backing_alpha,
            zorder=7,
            clip_on=True,
        )
        ax.add_patch(backing)

    if bar_height_px is None:
        bar = Line2D(
            [x0, x1], [y, y], transform=ax.transAxes,
            color=foreground, linewidth=1.45, solid_capstyle="butt",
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
    label_artist = ax.text(
        (x0 + x1) / 2, label_y, str(length_label),
        transform=ax.transAxes, ha="center",
        va="bottom",
        color=foreground, fontsize=max(8.0, _number(fontsize, "fontsize")),
        fontweight="bold", zorder=9, clip_on=True,
    )
    label_artist.set_path_effects([
        patheffects.withStroke(linewidth=1.2, foreground=opposite),
    ])
    label_artist._allow_bold = True
    if backing_alpha > 0:
        label_artist.set_bbox({
            "boxstyle": "square,pad=0.0",
            "facecolor": opposite, "edgecolor": "none",
            "alpha": backing_alpha,
        })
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
    label_loc: str = "upper left",
    shared_colorbar: bool = False,
    colorbar_label: str = "",
    colorbar_vmin: float | None = None,
    colorbar_vmax: float | None = None,
) -> list[Any]:
    """Place native-aspect image panels inside a GridSpec region without cropping."""
    arrays = _image_list(images)
    _, ncols = _grid_shape(len(arrays), None, None)
    gap = _number(gap_mm, "gap_mm") / 10.0
    if gap < 0:
        raise ValueError("gap_mm must be non-negative")
    position = subspec.get_position(fig)
    fig_width_cm, fig_height_cm = (value * 2.54 for value in fig.get_size_inches())
    parent_width = float(position.width) * fig_width_cm
    parent_height = float(position.height) * fig_height_cm
    if parent_width <= 0 or parent_height <= 0:
        raise ValueError("subspec must have a positive physical size")
    if shared_colorbar:
        cbar_vmin, cbar_vmax = _shared_colorbar_limits(arrays, colorbar_vmin, colorbar_vmax)
        cbar_width_cm, cbar_pad_cm = 0.20, 0.10
        cbar_label_reserve_cm = 1.25 if str(colorbar_label).strip() else 0.95
        image_width = (
            parent_width - cbar_width_cm - cbar_pad_cm - cbar_label_reserve_cm
        )
    else:
        cbar_vmin = cbar_vmax = None
        cbar_width_cm = cbar_pad_cm = cbar_label_reserve_cm = 0.0
        image_width = parent_width
    if image_width <= 0:
        raise ValueError("subspec is too narrow for the shared colorbar")
    groups = [arrays[index:index + ncols] for index in range(0, len(arrays), ncols)]
    aspects = [
        [float(array.shape[1]) / float(array.shape[0]) for array in group]
        for group in groups
    ]
    available_height = parent_height - gap * max(0, len(groups) - 1)
    if available_height <= 0:
        raise ValueError("gap_mm is too large for the supplied subspec")
    raw_heights = [
        (image_width - gap * max(0, len(group) - 1)) / sum(row_aspects)
        for group, row_aspects in zip(groups, aspects)
    ]
    scale = min(1.0, available_height / sum(raw_heights))
    row_heights = [height * scale for height in raw_heights]
    used_height = sum(row_heights) + gap * max(0, len(groups) - 1)
    top_margin = (parent_height - used_height) / 2
    labels = _panel_labels(panel_labels, len(arrays))
    axes: list[Any] = []
    colorbars: list[Any] = []
    image_index = 0
    top = float(position.y1) - top_margin / fig_height_cm
    for group, row_aspects, row_height in zip(groups, aspects, row_heights):
        row_width = row_height * sum(row_aspects) + gap * max(0, len(group) - 1)
        left = float(position.x0) + (image_width - row_width) / (2 * fig_width_cm)
        bottom = top - row_height / fig_height_cm
        cursor = left
        row_axes: list[Any] = []
        for array, aspect in zip(group, row_aspects):
            panel_width = row_height * aspect
            bounds = (cursor, bottom, panel_width / fig_width_cm, row_height / fig_height_cm)
            ax = _add_image_axes(fig, array, bounds, labels[image_index], label_style, label_loc)
            axes.append(ax)
            row_axes.append(ax)
            cursor += panel_width / fig_width_cm + gap / fig_width_cm
            image_index += 1
        if shared_colorbar:
            cbar_left = left + row_width / fig_width_cm + cbar_pad_cm / fig_width_cm
            cbar_bounds = (
                cbar_left, bottom, cbar_width_cm / fig_width_cm, row_height / fig_height_cm,
            )
            colorbars.append(_add_row_shared_colorbar(
                fig, row_axes, cbar_bounds,
                label=colorbar_label, vmin=cbar_vmin, vmax=cbar_vmax,
            ))
        top = bottom - gap / fig_height_cm
    fig._microscopy_shared_colorbars = colorbars
    return axes

