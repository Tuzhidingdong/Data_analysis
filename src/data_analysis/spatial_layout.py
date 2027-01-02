"""Spatially aware figure layout helpers with lazy plotting dependencies."""
from __future__ import annotations

import math
import re
from typing import Any, Iterable, Sequence


def _physical_axes_size_mm(ax: Any) -> tuple[float, float]:
    bbox = ax.get_window_extent()
    dpi = float(ax.figure.dpi)
    return bbox.width / dpi * 25.4, bbox.height / dpi * 25.4


def _visible(artist: Any) -> bool:
    getter = getattr(artist, "get_visible", None)
    if callable(getter) and not getter():
        return False
    alpha = getattr(artist, "get_alpha", lambda: None)()
    if alpha is None:
        return True
    try:
        return float(alpha) > 0.0
    except (TypeError, ValueError):
        try:
            return any(float(value) > 0.0 for value in alpha)
        except (TypeError, ValueError):
            return True


def _clip_bbox(bbox: Any, bounds: Any) -> tuple[float, float, float, float] | None:
    x0 = max(float(bbox.x0), float(bounds.x0))
    y0 = max(float(bbox.y0), float(bounds.y0))
    x1 = min(float(bbox.x1), float(bounds.x1))
    y1 = min(float(bbox.y1), float(bounds.y1))
    if x1 <= x0 or y1 <= y0:
        return None
    return x0, y0, x1, y1


def _mark_cell(
    grid: list[list[bool]],
    col: int,
    row: int,
    radius_x: int,
    radius_y: int,
) -> None:
    rows, cols = len(grid), len(grid[0])
    for y in range(max(0, row - radius_y), min(rows, row + radius_y + 1)):
        for x in range(max(0, col - radius_x), min(cols, col + radius_x + 1)):
            grid[y][x] = True


def _display_to_cell(
    x: float, y: float, bounds: Any, cols: int, rows: int,
) -> tuple[int, int] | None:
    if not (bounds.x0 <= x <= bounds.x1 and bounds.y0 <= y <= bounds.y1):
        return None
    col = min(cols - 1, max(0, int((x - bounds.x0) / bounds.width * cols)))
    row = min(rows - 1, max(0, int((bounds.y1 - y) / bounds.height * rows)))
    return col, row


def _mark_bbox(
    grid: list[list[bool]],
    bbox: Any,
    bounds: Any,
    radius_x: int,
    radius_y: int,
) -> None:
    clipped = _clip_bbox(bbox, bounds)
    if clipped is None:
        return
    x0, y0, x1, y1 = clipped
    cols, rows = len(grid[0]), len(grid)
    first = _display_to_cell(x0, y1, bounds, cols, rows)
    last = _display_to_cell(x1, y0, bounds, cols, rows)
    if first is None or last is None:
        return
    for row in range(max(0, first[1] - radius_y), min(rows, last[1] + radius_y + 1)):
        for col in range(max(0, first[0] - radius_x), min(cols, last[0] + radius_x + 1)):
            grid[row][col] = True


def _mark_segment(
    grid: list[list[bool]],
    start: tuple[float, float],
    end: tuple[float, float],
    bounds: Any,
    radius_x: int,
    radius_y: int,
) -> None:
    """Rasterize every grid cell touched by a padded, axes-clipped segment.

    Testing the segment against expanded cell rectangles is a supercover
    rasterizer: unlike a centerline-only Bresenham walk, it also marks both
    sides when a trace lies exactly on a grid boundary.
    """
    x0, y0 = float(start[0]), float(start[1])
    dx, dy = float(end[0]) - x0, float(end[1]) - y0
    lower, upper = 0.0, 1.0
    for p, q in (
        (-dx, x0 - float(bounds.x0)),
        (dx, float(bounds.x1) - x0),
        (-dy, y0 - float(bounds.y0)),
        (dy, float(bounds.y1) - y0),
    ):
        if abs(p) <= 1e-15:
            if q < 0.0:
                return
            continue
        ratio = q / p
        if p < 0.0:
            lower = max(lower, ratio)
        else:
            upper = min(upper, ratio)
        if lower > upper:
            return

    clipped_start = (x0 + lower * dx, y0 + lower * dy)
    clipped_end = (x0 + upper * dx, y0 + upper * dy)
    cols, rows = len(grid[0]), len(grid)
    cell_start = (
        (clipped_start[0] - float(bounds.x0)) / max(float(bounds.width), 1e-12) * cols,
        (float(bounds.y1) - clipped_start[1]) / max(float(bounds.height), 1e-12) * rows,
    )
    cell_end = (
        (clipped_end[0] - float(bounds.x0)) / max(float(bounds.width), 1e-12) * cols,
        (float(bounds.y1) - clipped_end[1]) / max(float(bounds.height), 1e-12) * rows,
    )
    cell_dx = cell_end[0] - cell_start[0]
    cell_dy = cell_end[1] - cell_start[1]

    first_col = max(0, int(math.floor(min(cell_start[0], cell_end[0]))) - radius_x - 1)
    last_col = min(cols - 1, int(math.floor(max(cell_start[0], cell_end[0]))) + radius_x)
    first_row = max(0, int(math.floor(min(cell_start[1], cell_end[1]))) - radius_y - 1)
    last_row = min(rows - 1, int(math.floor(max(cell_start[1], cell_end[1]))) + radius_y)

    for row in range(first_row, last_row + 1):
        top = float(row - radius_y)
        bottom = float(row + 1 + radius_y)
        for col in range(first_col, last_col + 1):
            left = float(col - radius_x)
            right = float(col + 1 + radius_x)
            cell_lower, cell_upper = 0.0, 1.0
            for p, q in (
                (-cell_dx, cell_start[0] - left),
                (cell_dx, right - cell_start[0]),
                (-cell_dy, cell_start[1] - top),
                (cell_dy, bottom - cell_start[1]),
            ):
                if abs(p) <= 1e-15:
                    if q < 0.0:
                        cell_lower = 1.0
                        cell_upper = 0.0
                        break
                    continue
                ratio = q / p
                if p < 0.0:
                    cell_lower = max(cell_lower, ratio)
                else:
                    cell_upper = min(cell_upper, ratio)
                if cell_lower > cell_upper:
                    break
            if cell_lower <= cell_upper:
                grid[row][col] = True

def _line_points(line: Any, renderer: Any) -> list[tuple[float, float]]:
    try:
        vertices = line.get_path().vertices
        transformed = line.get_transform().transform(vertices)
        return [
            (float(point[0]), float(point[1]))
            for point in transformed
            if len(point) >= 2 and math.isfinite(float(point[0]))
            and math.isfinite(float(point[1]))
        ]
    except (AttributeError, TypeError, ValueError, RuntimeError):
        try:
            bbox = line.get_window_extent(renderer=renderer)
            return [(float(bbox.x0), float(bbox.y0)), (float(bbox.x1), float(bbox.y1))]
        except Exception:
            return []


def _mark_line(
    grid: list[list[bool]],
    line: Any,
    bounds: Any,
    radius_x: int,
    radius_y: int,
    renderer: Any,
) -> None:
    points = _line_points(line, renderer)
    if not points:
        return
    dpi = float(line.figure.dpi)
    line_halfwidth_px = float(line.get_linewidth()) * dpi / 144.0
    line_radius_x = int(math.ceil(
        line_halfwidth_px / max(bounds.width, 1e-12) * len(grid[0])
    ))
    line_radius_y = int(math.ceil(
        line_halfwidth_px / max(bounds.height, 1e-12) * len(grid)
    ))
    has_line = str(line.get_linestyle()).lower() not in {"none", "", " "}
    marker = line.get_marker()
    has_marker = marker is not None and str(marker).lower() not in {"none", "", " "}
    if has_line:
        for start, end in zip(points, points[1:]):
            _mark_segment(
                grid, start, end, bounds,
                radius_x + line_radius_x, radius_y + line_radius_y,
            )
    if has_marker:
        marker_radius_px = float(line.get_markersize()) * dpi / 144.0
        marker_radius_x = int(math.ceil(
            marker_radius_px / max(bounds.width, 1e-12) * len(grid[0])
        ))
        marker_radius_y = int(math.ceil(
            marker_radius_px / max(bounds.height, 1e-12) * len(grid)
        ))
        for point in points:
            cell = _display_to_cell(
                point[0], point[1], bounds, len(grid[0]), len(grid),
            )
            if cell is not None:
                _mark_cell(
                    grid, cell[0], cell[1],
                    radius_x + marker_radius_x, radius_y + marker_radius_y,
                )

def _mark_collection(
    grid: list[list[bool]],
    collection: Any,
    bounds: Any,
    radius_x: int,
    radius_y: int,
    renderer: Any,
) -> None:
    if type(collection).__name__ != "PathCollection":
        try:
            _mark_bbox(
                grid, collection.get_window_extent(renderer=renderer), bounds,
                radius_x, radius_y,
            )
        except (AttributeError, TypeError, ValueError, RuntimeError):
            return
        return
    try:
        offsets = collection.get_offsets()
        transform = collection.get_offset_transform()
        points = transform.transform(offsets)
        sizes = collection.get_sizes()
        marker_radius_x = 0
        marker_radius_y = 0
        if len(sizes):
            marker_radius_px = (
                math.sqrt(max(float(value) for value in sizes) / math.pi)
                * float(collection.figure.dpi) / 72.0
            )
            marker_radius_x = int(math.ceil(
                marker_radius_px / max(bounds.width, 1e-12) * len(grid[0])
            ))
            marker_radius_y = int(math.ceil(
                marker_radius_px / max(bounds.height, 1e-12) * len(grid)
            ))
        for point in points:
            cell = _display_to_cell(
                float(point[0]), float(point[1]), bounds, len(grid[0]), len(grid),
            )
            if cell is not None:
                _mark_cell(
                    grid, cell[0], cell[1], radius_x + marker_radius_x,
                    radius_y + marker_radius_y,
                )
        if len(points):
            return
    except (AttributeError, TypeError, ValueError, RuntimeError):
        pass
    try:
        _mark_bbox(
            grid, collection.get_window_extent(renderer=renderer), bounds,
            radius_x, radius_y,
        )
    except (AttributeError, TypeError, ValueError, RuntimeError):
        return


def _largest_empty_rectangle(
    free: list[list[bool]],
) -> tuple[int, int, int, int, int] | None:
    """Return (area, top, left, height, width) using the histogram stack method."""
    rows, cols = len(free), len(free[0])
    heights = [0] * cols
    best: tuple[int, int, int, int, int] | None = None
    for row in range(rows):
        for col in range(cols):
            heights[col] = heights[col] + 1 if free[row][col] else 0
        stack: list[int] = []
        for col in range(cols + 1):
            current = heights[col] if col < cols else 0
            while stack and heights[stack[-1]] > current:
                index = stack.pop()
                height = heights[index]
                left = stack[-1] + 1 if stack else 0
                width = col - left
                area = height * width
                candidate = (area, row - height + 1, left, height, width)
                if area and (
                    best is None
                    or area > best[0]
                    or (area == best[0] and (width, height, -candidate[1], -left)
                        > (best[4], best[3], -best[1], -best[2]))
                ):
                    best = candidate
            stack.append(col)
    return best


def _quadrant(x: float, y: float) -> str:
    if 0.35 <= x <= 0.65 and 0.35 <= y <= 0.65:
        return "center"
    vertical = "upper" if y >= 0.5 else "lower"
    horizontal = "left" if x < 0.5 else "right"
    return f"{vertical} {horizontal}"


def find_empty_regions(
    ax: Any,
    *,
    grid_size: int = 60,
    pad_mm: float = 1.8,
    top_k: int = 5,
) -> list[dict[str, Any]]:
    """Project visible artists to a padded occupancy grid and return empty pockets."""
    if isinstance(grid_size, bool) or int(grid_size) < 4:
        raise ValueError("grid_size must be an integer of at least 4")
    if isinstance(top_k, bool) or int(top_k) < 1:
        raise ValueError("top_k must be a positive integer")
    if not math.isfinite(float(pad_mm)) or float(pad_mm) < 0:
        raise ValueError("pad_mm must be finite and non-negative")
    grid_size, top_k = int(grid_size), int(top_k)
    fig = ax.figure
    fig.canvas.draw()
    renderer = fig.canvas.get_renderer()
    bounds = ax.get_window_extent(renderer=renderer)
    if bounds.width <= 0 or bounds.height <= 0:
        return []
    width_mm, height_mm = _physical_axes_size_mm(ax)
    radius_x = int(math.ceil(float(pad_mm) / max(width_mm, 1e-12) * grid_size))
    radius_y = int(math.ceil(float(pad_mm) / max(height_mm, 1e-12) * grid_size))
    occupancy = [[False for _ in range(grid_size)] for _ in range(grid_size)]

    for line in list(getattr(ax, "lines", ())):
        if _visible(line):
            _mark_line(occupancy, line, bounds, radius_x, radius_y, renderer)
    for collection in list(getattr(ax, "collections", ())):
        if _visible(collection):
            _mark_collection(occupancy, collection, bounds, radius_x, radius_y, renderer)
    for patch in list(getattr(ax, "patches", ())):
        if _visible(patch):
            try:
                _mark_bbox(
                    occupancy, patch.get_window_extent(renderer=renderer), bounds,
                    radius_x, radius_y,
                )
            except (AttributeError, TypeError, ValueError, RuntimeError):
                continue
    # Containers may own visible error-bar caps and bar geometry not otherwise
    # surfaced consistently by Axes.lines, Axes.patches or Axes.collections.
    for container in list(getattr(ax, "containers", ())):
        if not _visible(container):
            continue
        for child in getattr(container, "get_children", lambda: [])():
            if not _visible(child):
                continue
            if type(child).__name__ == "PathCollection":
                _mark_collection(occupancy, child, bounds, radius_x, radius_y, renderer)
            elif type(child).__name__ == "Line2D":
                _mark_line(occupancy, child, bounds, radius_x, radius_y, renderer)
            else:
                try:
                    _mark_bbox(
                        occupancy, child.get_window_extent(renderer=renderer), bounds,
                        radius_x, radius_y,
                    )
                except (AttributeError, TypeError, ValueError, RuntimeError):
                    continue

    for image in list(getattr(ax, "images", ())):
        if _visible(image):
            try:
                _mark_bbox(
                    occupancy, image.get_window_extent(renderer=renderer), bounds,
                    radius_x, radius_y,
                )
            except (AttributeError, TypeError, ValueError, RuntimeError):
                continue
    for child_ax in list(getattr(ax, "child_axes", ())):
        if _visible(child_ax):
            try:
                _mark_bbox(
                    occupancy, child_ax.get_window_extent(renderer=renderer), bounds,
                    radius_x, radius_y,
                )
            except (AttributeError, TypeError, ValueError, RuntimeError):
                continue
    for artist in list(getattr(ax, "texts", ())):
        if _visible(artist):
            try:
                _mark_bbox(
                    occupancy, artist.get_window_extent(renderer=renderer), bounds,
                    radius_x, radius_y,
                )
            except (AttributeError, TypeError, ValueError, RuntimeError):
                continue
    legend = ax.get_legend()
    if legend is not None and _visible(legend):
        _mark_bbox(
            occupancy, legend.get_window_extent(renderer=renderer), bounds,
            radius_x, radius_y,
        )
    for legend in list(getattr(fig, "legends", ())):
        if _visible(legend):
            _mark_bbox(
                occupancy, legend.get_window_extent(renderer=renderer), bounds,
                radius_x, radius_y,
            )

    free = [[not value for value in row] for row in occupancy]
    regions: list[dict[str, Any]] = []
    while len(regions) < top_k:
        rectangle = _largest_empty_rectangle(free)
        if rectangle is None:
            break
        area, top, left, height, width = rectangle
        x0 = left / grid_size
        y0 = 1.0 - (top + height) / grid_size
        w = width / grid_size
        h = height / grid_size
        width_mm = w * _physical_axes_size_mm(ax)[0]
        height_mm = h * _physical_axes_size_mm(ax)[1]
        regions.append({
            "bbox_axes": (x0, y0, w, h),
            "width_mm": float(width_mm),
            "height_mm": float(height_mm),
            "area_mm2": float(width_mm * height_mm),
            "quadrant": _quadrant(x0 + w / 2.0, y0 + h / 2.0),
        })
        for row in range(top, top + height):
            for col in range(left, left + width):
                free[row][col] = False
    return regions


def _series_signature(ax: Any) -> tuple[tuple[str, str, str, str], ...]:
    records: list[tuple[str, str, str, str]] = []
    for line in list(getattr(ax, "lines", ())):
        label = str(line.get_label()).strip()
        if not label or label.startswith("_") or not _visible(line):
            continue
        records.append((
            label, str(line.get_color()), str(line.get_linestyle()),
            str(line.get_marker()),
        ))
    for collection in list(getattr(ax, "collections", ())):
        label = str(getattr(collection, "get_label", lambda: "")()).strip()
        if not label or label.startswith("_") or not _visible(collection):
            continue
        colors: list[str] = []
        for getter_name in ("get_facecolors", "get_edgecolors"):
            try:
                values = getattr(collection, getter_name)()
                if len(values):
                    colors.append(repr(tuple(round(float(v), 6) for v in values[0])))
            except (AttributeError, TypeError, ValueError):
                continue
        color = colors[0] if colors else "unspecified"
        linestyle = "none"
        try:
            styles = collection.get_linestyles()
            normalized_styles = []
            for offset, dashes in styles:
                dash_values = (
                    None if dashes is None
                    else tuple(round(float(value), 6) for value in dashes)
                )
                normalized_styles.append((round(float(offset), 6), dash_values))
            if normalized_styles:
                linestyle = repr(tuple(normalized_styles))
        except (AttributeError, TypeError, ValueError):
            pass
        marker = "collection"
        try:
            paths = collection.get_paths()
            if paths:
                path = paths[0]
                vertices = tuple(
                    tuple(round(float(value), 6) for value in point)
                    for point in path.vertices
                )
                codes = (
                    tuple(int(value) for value in path.codes)
                    if path.codes is not None else None
                )
                marker = repr((vertices, codes))
        except (AttributeError, TypeError, ValueError):
            pass
        records.append((label, color, linestyle, marker))
    return tuple(sorted(records))


def inspect_figure_voids(
    fig: Any,
    axes: Sequence[Any] | None = None,
    *,
    top_k: int = 3,
) -> dict[str, Any]:
    """Report physical panel sizes, empty pockets and duplicate series semantics."""
    fig.canvas.draw()
    axis_list = list(axes) if axes is not None else list(fig.axes)
    panels: list[dict[str, Any]] = []
    groups: dict[tuple[tuple[str, str, str, str], ...], list[int]] = {}
    for index, ax in enumerate(axis_list):
        width_mm, height_mm = _physical_axes_size_mm(ax)
        panels.append({
            "axes_index": index,
            "size_mm": {"width": float(width_mm), "height": float(height_mm)},
            "empty_regions": find_empty_regions(ax, top_k=top_k),
        })
        signature = _series_signature(ax)
        if signature:
            groups.setdefault(signature, []).append(index)
    duplicate_groups = [
        {
            "axes_indices": indices,
            "series": [
                {"label": label, "color": color, "linestyle": linestyle, "marker": marker}
                for label, color, linestyle, marker in signature
            ],
        }
        for signature, indices in groups.items() if len(indices) > 1
    ]
    return {"panels": panels, "duplicate_legend_groups": duplicate_groups}


def _ranked_regions(
    regions: Sequence[dict[str, Any]], preferred_quadrant: str | None,
) -> list[dict[str, Any]]:
    if preferred_quadrant is not None and preferred_quadrant not in {
        "upper left", "upper right", "lower left", "lower right", "center",
    }:
        raise ValueError("preferred_quadrant is not a supported quadrant")
    return sorted(
        regions,
        key=lambda item: (
            item["quadrant"] == preferred_quadrant if preferred_quadrant else False,
            float(item["area_mm2"]), float(item["width_mm"]),
            float(item["height_mm"]), item["bbox_axes"][1],
            item["bbox_axes"][0],
        ),
        reverse=True,
    )


def _font_size(profile: dict[str, Any] | None) -> float:
    if profile is None:
        return 8.0
    from .figure_plotting import _profile_tick_fontsize
    return _profile_tick_fontsize(profile)


def _style_transparent_legend(legend: Any, fontsize: float) -> Any:
    legend.set_frame_on(False)
    frame = legend.get_frame()
    frame.set_alpha(0.0)
    frame.set_facecolor("none")
    frame.set_edgecolor("none")
    for label in legend.get_texts():
        label.set_fontsize(fontsize)
        label.set_fontweight("normal")
    legend.get_title().set_fontweight("normal")
    if legend.get_title().get_text():
        legend.get_title().set_fontsize(fontsize)
    return legend


def place_annotation_in_void(
    ax: Any,
    text: str,
    *,
    preferred_quadrant: str | None = None,
    fontsize: float = 8.0,
    color: str = "#222222",
    pad_mm: float = 1.5,
) -> Any:
    """Place fixed-size normal-weight text in the largest safe empty pocket."""
    if not math.isfinite(float(fontsize)) or float(fontsize) <= 0:
        raise ValueError("fontsize must be finite and positive")
    probe = ax.text(
        0.5, 0.5, str(text), transform=ax.transAxes, fontsize=float(fontsize),
        color=color, fontweight="normal", ha="center", va="center", visible=False,
    )
    ax.figure.canvas.draw()
    probe_box = probe.get_window_extent(renderer=ax.figure.canvas.get_renderer())
    probe.remove()
    text_width_mm = probe_box.width / ax.figure.dpi * 25.4
    text_height_mm = probe_box.height / ax.figure.dpi * 25.4
    regions = _ranked_regions(
        find_empty_regions(ax, pad_mm=pad_mm, top_k=60), preferred_quadrant,
    )
    selected = next((
        item for item in regions
        if item["width_mm"] >= text_width_mm + 2.0 * pad_mm
        and item["height_mm"] >= text_height_mm + 2.0 * pad_mm
    ), None)
    if selected is not None:
        x0, y0, width, height = selected["bbox_axes"]
        return ax.text(
            x0 + width / 2.0, y0 + height / 2.0, str(text),
            transform=ax.transAxes, fontsize=float(fontsize), color=color,
            fontweight="normal", ha="center", va="center",
        )
    from .figure_plotting import ensure_headroom
    ensure_headroom(ax, top_frac=0.25)
    # The reserved data headroom is the deterministic fallback; the font is untouched.
    return ax.text(
        0.5, 0.99, str(text), transform=ax.transAxes, fontsize=float(fontsize),
        color=color, fontweight="normal", ha="center", va="top", clip_on=False,
    )


def place_inset_in_void(
    ax: Any,
    *,
    width_frac: float | None = None,
    height_frac: float | None = None,
    size_mm: float | Sequence[float] | None = None,
    preferred_quadrant: str | None = None,
    pad_mm: float = 1.5,
    frameon: bool = False,
) -> Any:
    """Create an inset wholly inside a padded, data-free rectangle."""
    if size_mm is not None:
        if isinstance(size_mm, Sequence) and not isinstance(size_mm, (str, bytes)):
            if len(size_mm) != 2:
                raise ValueError("size_mm sequence must contain width and height")
            width_mm, height_mm = float(size_mm[0]), float(size_mm[1])
        else:
            width_mm = height_mm = float(size_mm)
        width_frac = width_mm / _physical_axes_size_mm(ax)[0]
        height_frac = height_mm / _physical_axes_size_mm(ax)[1]
    if width_frac is not None and (not math.isfinite(float(width_frac)) or width_frac <= 0):
        raise ValueError("width_frac must be finite and positive")
    if height_frac is not None and (not math.isfinite(float(height_frac)) or height_frac <= 0):
        raise ValueError("height_frac must be finite and positive")
    regions = _ranked_regions(
        find_empty_regions(ax, pad_mm=pad_mm, top_k=60), preferred_quadrant,
    )
    selected = None
    for item in regions:
        width, height = item["bbox_axes"][2:]
        requested_width = float(width_frac) if width_frac is not None else width
        requested_height = float(height_frac) if height_frac is not None else height
        if requested_width <= width and requested_height <= height:
            selected = (item, requested_width, requested_height)
            break
    if selected is None:
        raise ValueError("no empty region can contain the requested inset without overlap")
    item, inset_width, inset_height = selected
    x0, y0, width, height = item["bbox_axes"]
    inset_x = x0 + (width - inset_width) / 2.0
    inset_y = y0 + (height - inset_height) / 2.0
    return ax.inset_axes(
        [inset_x, inset_y, inset_width, inset_height], transform=ax.transAxes,
        zorder=5, facecolor="white", frameon=bool(frameon),
    )


def _legend_payload(
    ax: Any, handles: Sequence[Any] | None, labels: Sequence[str] | None,
) -> tuple[list[Any], list[str]]:
    if handles is None or labels is None:
        current_handles, current_labels = ax.get_legend_handles_labels()
        if handles is None:
            handles = current_handles
        if labels is None:
            labels = current_labels
    paired = [
        (handle, str(label)) for handle, label in zip(handles, labels)
        if str(label).strip() and not str(label).startswith("_")
    ]
    return [item[0] for item in paired], [item[1] for item in paired]


def place_legend_in_void(
    ax: Any,
    *,
    handles: Sequence[Any] | None = None,
    labels: Sequence[str] | None = None,
    profile: dict[str, Any] | None = None,
    preferred_quadrant: str | None = None,
    ncol: int | None = None,
    pad_mm: float = 1.5,
) -> Any:
    """Place a transparent fixed-size legend in a void, then headroom, then outside."""
    legend_handles, legend_labels = _legend_payload(ax, handles, labels)
    if not legend_handles:
        return None
    fontsize = _font_size(profile)
    previous = ax.get_legend()
    if previous is not None:
        previous.remove()
    columns = max(1, int(ncol)) if ncol is not None else max(1, len(legend_labels))
    kwargs = {
        "ncol": columns, "fontsize": fontsize, "frameon": False,
        "handlelength": 1.5, "handletextpad": 0.4, "columnspacing": 0.9,
        "borderpad": 0.0, "borderaxespad": 0.0,
    }
    probe = ax.legend(legend_handles, legend_labels, loc="center", **kwargs)
    _style_transparent_legend(probe, fontsize)
    ax.figure.canvas.draw()
    box = probe.get_window_extent(renderer=ax.figure.canvas.get_renderer())
    legend_width_mm = box.width / ax.figure.dpi * 25.4
    legend_height_mm = box.height / ax.figure.dpi * 25.4
    probe.remove()
    regions = _ranked_regions(
        find_empty_regions(ax, pad_mm=pad_mm, top_k=60), preferred_quadrant,
    )
    selected = next((
        item for item in regions
        if item["width_mm"] >= legend_width_mm + 2.0 * pad_mm
        and item["height_mm"] >= legend_height_mm + 2.0 * pad_mm
    ), None)
    if selected is not None:
        x0, y0, width, height = selected["bbox_axes"]
        legend = ax.legend(
            legend_handles, legend_labels, loc="center",
            bbox_to_anchor=(x0 + width / 2.0, y0 + height / 2.0),
            bbox_transform=ax.transAxes, **kwargs,
        )
        return _style_transparent_legend(legend, fontsize)

    from .figure_plotting import ensure_headroom
    ensure_headroom(ax, top_frac=0.28)
    ax.figure.canvas.draw()
    headroom_legend = ax.legend(
        legend_handles, legend_labels, loc="upper center",
        bbox_to_anchor=(0.5, 0.99), bbox_transform=ax.transAxes, **kwargs,
    )
    _style_transparent_legend(headroom_legend, fontsize)
    ax.figure.canvas.draw()
    headroom_box = headroom_legend.get_window_extent(
        renderer=ax.figure.canvas.get_renderer(),
    )
    if headroom_box.y0 >= ax.get_window_extent().y1 - 0.28 * ax.get_window_extent().height:
        return headroom_legend
    headroom_legend.remove()
    outside = ax.legend(
        legend_handles, legend_labels, loc="lower left",
        bbox_to_anchor=(0.0, 1.02), **kwargs,
    )
    return _style_transparent_legend(outside, fontsize)


def _legend_style_value(value: Any) -> Any:
    """Convert common Matplotlib style values into deterministic hashable values."""
    if callable(getattr(value, "tolist", None)):
        value = value.tolist()
    if isinstance(value, (tuple, list)):
        return tuple(_legend_style_value(item) for item in value)
    if isinstance(value, float):
        return round(value, 6)
    if isinstance(value, (str, int, bool, type(None))):
        return value
    return repr(value)


def _legend_handle_signature(handle: Any) -> tuple[Any, ...]:
    fields: list[tuple[str, Any]] = []
    for name in (
        "get_color", "get_facecolor", "get_facecolors",
        "get_edgecolor", "get_edgecolors", "get_linestyle",
        "get_linestyles", "get_marker", "get_sizes", "get_hatch",
    ):
        getter = getattr(handle, name, None)
        if callable(getter):
            try:
                fields.append((name, _legend_style_value(getter())))
            except (TypeError, ValueError, AttributeError, RuntimeError):
                continue
    paths_getter = getattr(handle, "get_paths", None)
    if callable(paths_getter):
        try:
            paths = []
            for path in paths_getter():
                vertices = tuple(
                    tuple(round(float(value), 6) for value in point)
                    for point in path.vertices
                )
                codes = (
                    tuple(int(value) for value in path.codes)
                    if path.codes is not None else None
                )
                paths.append((vertices, codes))
            fields.append(("paths", tuple(paths)))
        except (TypeError, ValueError, AttributeError, RuntimeError):
            pass
    return (type(handle).__name__, *fields)


def _unique_legend_payload(
    axes: Iterable[Any],
    handles: Sequence[Any] | None,
    labels: Sequence[str] | None,
) -> tuple[list[Any], list[str]]:
    if handles is not None and labels is not None:
        return list(handles), [str(label) for label in labels]
    unique: dict[tuple[str, tuple[Any, ...]], Any] = {}
    for ax in axes:
        axis_handles, axis_labels = ax.get_legend_handles_labels()
        for handle, label in zip(axis_handles, axis_labels):
            normalized_label = str(label).strip()
            if not normalized_label or normalized_label.startswith("_"):
                continue
            key = (normalized_label, _legend_handle_signature(handle))
            unique.setdefault(key, handle)
    return (
        list(unique.values()),
        [label for label, _signature in unique],
    )

def _remove_axis_legends(axes: Iterable[Any]) -> None:
    for ax in axes:
        legend = ax.get_legend()
        if legend is not None:
            legend.remove()


def place_group_legend(
    fig: Any,
    axes_group: Sequence[Any],
    profile: dict[str, Any],
    *,
    handles: Sequence[Any] | None = None,
    labels: Sequence[str] | None = None,
    anchor_ax: Any = None,
    ncol: int | None = None,
) -> Any:
    """Place one compact shared legend above a panel group and clear duplicates."""
    axis_list = list(axes_group)
    if not axis_list:
        raise ValueError("axes_group must not be empty")
    anchor = anchor_ax if anchor_ax is not None else axis_list[0]
    legend_handles, legend_labels = _unique_legend_payload(axis_list, handles, labels)
    _remove_axis_legends(axis_list)
    if not legend_handles:
        return None
    fontsize = _font_size(profile)
    legend = fig.legend(
        legend_handles, legend_labels, loc="lower left",
        bbox_to_anchor=(0.0, 1.02), bbox_transform=anchor.transAxes,
        ncol=max(1, int(ncol)) if ncol is not None else len(legend_labels),
        fontsize=fontsize, frameon=False, handlelength=1.5,
        handletextpad=0.4, columnspacing=0.9, borderpad=0.0,
    )
    return _style_transparent_legend(legend, fontsize)


def merge_dual_axis_legend(
    ax_left: Any,
    ax_right: Any,
    *,
    left_prefix: str = "",
    right_prefix: str = "",
    anchor_ax: Any = None,
    profile: dict[str, Any] | None = None,
) -> Any:
    """Merge left/right axis handles into one compact legend above the anchor axes."""
    anchor = anchor_ax if anchor_ax is not None else ax_left
    # A twinx axes shares the host x-axis and has the same physical box. Matplotlib
    # may attach the host's axes locator to it; publication checks otherwise mistake
    # that overlay for an inset. The grid uses fixed add_axes positions, so clearing
    # this redundant locator preserves the twin's rendered box.
    same_box = all(
        abs(float(left) - float(right)) <= 1e-9
        for left, right in zip(
            ax_left.get_position().bounds, ax_right.get_position().bounds,
        )
    )
    try:
        shares_x = ax_left.get_shared_x_axes().joined(ax_left, ax_right)
    except (AttributeError, TypeError):
        shares_x = False
    get_locator = getattr(ax_right, "get_axes_locator", None)
    if (
        getattr(ax_left, "_spatial_fixed_axes_position", False)
        and same_box and shares_x and callable(get_locator)
        and get_locator() is not None
    ):
        setter = getattr(ax_right, "set_axes_locator", None)
        if callable(setter):
            setter(None)
    left_handles, left_labels = _legend_payload(ax_left, None, None)
    right_handles, right_labels = _legend_payload(ax_right, None, None)
    handles = left_handles + right_handles
    labels = [f"{left_prefix}{label}" for label in left_labels]
    labels.extend(f"{right_prefix}{label}" for label in right_labels)
    _remove_axis_legends((ax_left, ax_right))
    if not handles:
        return None
    fontsize = _font_size(profile)
    legend = anchor.figure.legend(
        handles, labels, loc="lower left",
        bbox_to_anchor=(0.0, 1.02), bbox_transform=anchor.transAxes,
        ncol=max(1, len(labels)), fontsize=fontsize, frameon=False,
        handlelength=1.5, handletextpad=0.4, columnspacing=0.9, borderpad=0.0,
    )
    return _style_transparent_legend(legend, fontsize)


def create_aligned_column_grid(
    rows: int,
    cols: int,
    *,
    width_cm: float = 17.6,
    col_width_ratios: Sequence[float] | None = None,
    row_heights_cm: Sequence[float] | None = None,
    left_pad_mm: float = 15.0,
    right_pad_mm: float = 11.0,
    col_gap_mm: float = 14.0,
    row_gap_mm: float = 11.0,
    top_legend_mm: float = 7.5,
    bottom_pad_mm: float = 12.0,
    panel_labels: str | bool | Sequence[str] = "auto",
    label_order: str = "row",
) -> tuple[Any, list[list[Any]], dict[str, Any]]:
    """Build a fixed physical grid whose axes boxes remain column-aligned."""
    if (
        isinstance(rows, bool) or isinstance(cols, bool)
        or not isinstance(rows, int) or not isinstance(cols, int)
        or rows < 1 or cols < 1
    ):
        raise ValueError("rows and cols must be positive integers")
    if label_order not in {"row", "column"}:
        raise ValueError("label_order must be 'row' or 'column'")
    for name, value in (
        ("width_cm", width_cm), ("left_pad_mm", left_pad_mm),
        ("right_pad_mm", right_pad_mm), ("col_gap_mm", col_gap_mm),
        ("row_gap_mm", row_gap_mm), ("top_legend_mm", top_legend_mm),
        ("bottom_pad_mm", bottom_pad_mm),
    ):
        if not math.isfinite(float(value)) or float(value) < 0:
            raise ValueError(f"{name} must be finite and non-negative")
    if width_cm <= 0:
        raise ValueError("width_cm must be positive")
    if col_width_ratios is None:
        ratios = [1.0] * cols
    else:
        ratios = [float(value) for value in col_width_ratios]
        if len(ratios) != cols or any(
            not math.isfinite(value) or value <= 0 for value in ratios
        ):
            raise ValueError("col_width_ratios must contain one finite positive ratio per column")
    if row_heights_cm is None:
        row_heights = [max(float(width_cm) / 4.5, 3.2)] * rows
    else:
        row_heights = [float(value) for value in row_heights_cm]
        if len(row_heights) != rows or any(
            not math.isfinite(value) or value <= 0 for value in row_heights
        ):
            raise ValueError("row_heights_cm must contain one finite positive height per row")
    total_width_mm = float(width_cm) * 10.0
    content_width_mm = (
        total_width_mm - float(left_pad_mm) - float(right_pad_mm)
        - (cols - 1) * float(col_gap_mm)
    )
    if content_width_mm <= 0:
        raise ValueError("physical pads and column gaps leave no room for axes")
    total_height_mm = (
        sum(row_heights) * 10.0 + (rows - 1) * float(row_gap_mm)
        + float(top_legend_mm) + float(bottom_pad_mm)
    )
    import matplotlib.pyplot as plt

    fig = plt.figure(
        figsize=(float(width_cm) / 2.54, total_height_mm / 25.4),
        constrained_layout=True,
    )
    ratio_sum = sum(ratios)
    column_widths = [content_width_mm * value / ratio_sum for value in ratios]
    x_positions: list[float] = []
    cursor_x = float(left_pad_mm)
    for column_width in column_widths:
        x_positions.append(cursor_x)
        cursor_x += column_width + float(col_gap_mm)
    axes: list[list[Any]] = []
    row_bounds: list[tuple[float, float]] = []
    cursor_top = total_height_mm - float(top_legend_mm)
    for row_index, row_height_cm in enumerate(row_heights):
        row_height_mm = row_height_cm * 10.0
        bottom_mm = cursor_top - row_height_mm
        row_bounds.append((bottom_mm, cursor_top))
        row_axes = []
        for column_index, column_width in enumerate(column_widths):
            ax = fig.add_axes([
                x_positions[column_index] / total_width_mm,
                bottom_mm / total_height_mm,
                column_width / total_width_mm,
                row_height_mm / total_height_mm,
            ])
            ax._spatial_fixed_axes_position = True
            row_axes.append(ax)
        axes.append(row_axes)
        cursor_top = bottom_mm - float(row_gap_mm)

    labels: list[str] = []
    if panel_labels is True or (panel_labels == "auto" and rows * cols > 1):
        labels = [
            chr(ord("a") + index) if index < 26 else f"p{index + 1}"
            for index in range(rows * cols)
        ]
    elif panel_labels not in (False, None, "none"):
        if isinstance(panel_labels, str):
            raise ValueError("panel_labels must be 'auto', false or a sequence of labels")
        labels = [str(value) for value in panel_labels]
        if len(labels) != rows * cols:
            raise ValueError("panel_labels sequence must contain rows * cols labels")
    label_indices = list(range(rows * cols))
    if label_order == "column":
        label_indices = [
            row * cols + column
            for column in range(cols) for row in range(rows)
        ]
    if labels:
        for index, label in zip(label_indices, labels):
            row, column = divmod(index, cols)
            artist = axes[row][column].text(
                0.0, 1.0, label, transform=axes[row][column].transAxes,
                ha="right", va="bottom", fontsize=11, fontweight="bold",
                bbox={"facecolor": "white", "edgecolor": "none", "alpha": 1.0,
                      "boxstyle": "square,pad=0.2"},
                clip_on=False,
            )
            artist._panel_label = True
    info = {
        "figure_size_mm": {"width": total_width_mm, "height": total_height_mm},
        "column_bounds_mm": [
            (float(x), float(x + width))
            for x, width in zip(x_positions, column_widths)
        ],
        "row_bounds_mm": row_bounds,
        "panel_labels": labels,
        "label_order": label_order,
    }
    return fig, axes, info


def _layout_axes_list(fig: Any, axes: Sequence[Any] | None) -> list[Any]:
    """Flatten nested axes inputs without importing NumPy or Matplotlib."""
    if axes is None:
        return list(fig.axes)
    result: list[Any] = []

    def visit(value: Any) -> None:
        if value is None or isinstance(value, (str, bytes)):
            return
        if hasattr(value, "get_window_extent") and getattr(value, "figure", None) is fig:
            if value not in result:
                result.append(value)
            return
        try:
            iterator = iter(value)
        except TypeError:
            return
        for item in iterator:
            visit(item)

    visit(axes)
    return result


def _bbox_overlaps(first: Any, second: Any, pad_px: float = 0.0) -> bool:
    return (
        float(first.x0) - pad_px < float(second.x1)
        and float(first.x1) + pad_px > float(second.x0)
        and float(first.y0) - pad_px < float(second.y1)
        and float(first.y1) + pad_px > float(second.y0)
    )


class _PointBox:
    """Minimal renderer-space rectangle used for marker extents."""

    def __init__(self, x: float, y: float, radius: float) -> None:
        self.x0 = x - radius
        self.x1 = x + radius
        self.y0 = y - radius
        self.y1 = y + radius


def _segment_hits_bbox(
    start: tuple[float, float], end: tuple[float, float], bbox: Any, pad_px: float,
) -> bool:
    """Liang-Barsky segment/rectangle intersection in renderer pixel coordinates."""
    x0, y0 = start
    dx, dy = end[0] - x0, end[1] - y0
    left, right = float(bbox.x0) - pad_px, float(bbox.x1) + pad_px
    bottom, top = float(bbox.y0) - pad_px, float(bbox.y1) + pad_px
    lower, upper = 0.0, 1.0
    for p, q in (
        (-dx, x0 - left), (dx, right - x0),
        (-dy, y0 - bottom), (dy, top - y0),
    ):
        if abs(p) <= 1e-15:
            if q < 0:
                return False
            continue
        ratio = q / p
        if p < 0:
            lower = max(lower, ratio)
        else:
            upper = min(upper, ratio)
        if lower > upper:
            return False
    return True


def _line_hits_bbox(line: Any, bbox: Any, renderer: Any, pad_px: float) -> bool:
    try:
        points = line.get_transform().transform(line.get_path().vertices)
    except (AttributeError, TypeError, ValueError, RuntimeError):
        try:
            return _bbox_overlaps(line.get_window_extent(renderer=renderer), bbox, pad_px)
        except Exception:
            return False
    has_line = str(line.get_linestyle()).lower() not in {"none", "", " "}
    marker = line.get_marker()
    has_marker = marker is not None and str(marker).lower() not in {"none", "", " "}
    dpi = float(line.figure.dpi)
    line_pad = float(line.get_linewidth()) * dpi / 144.0
    marker_pad = float(line.get_markersize()) * dpi / 144.0
    previous = None
    for point in points:
        try:
            current = (float(point[0]), float(point[1]))
        except (TypeError, ValueError, IndexError):
            previous = None
            continue
        if not math.isfinite(current[0]) or not math.isfinite(current[1]):
            previous = None
            continue
        if has_marker and _bbox_overlaps(
            _PointBox(current[0], current[1], marker_pad), bbox, pad_px,
        ):
            return True
        if (
            has_line and previous is not None
            and _segment_hits_bbox(previous, current, bbox, pad_px + line_pad)
        ):
            return True
        previous = current
    return False


def _collection_hits_bbox(
    collection: Any, bbox: Any, renderer: Any, pad_px: float,
) -> bool:
    if type(collection).__name__ == "PathCollection":
        try:
            points = collection.get_offset_transform().transform(collection.get_offsets())
            sizes = collection.get_sizes()
            radius = (
                math.sqrt(max(float(value) for value in sizes) / math.pi)
                * float(collection.figure.dpi) / 72.0
            ) if len(sizes) else 3.0
            for point in points:
                x, y = float(point[0]), float(point[1])
                if math.isfinite(x) and math.isfinite(y) and _bbox_overlaps(
                    _PointBox(x, y, radius), bbox, pad_px,
                ):
                    return True
            return False
        except (AttributeError, TypeError, ValueError, RuntimeError, IndexError):
            pass
    try:
        return _bbox_overlaps(
            collection.get_window_extent(renderer=renderer), bbox, pad_px,
        )
    except (AttributeError, TypeError, ValueError, RuntimeError):
        return False


def _data_artists(ax: Any) -> list[Any]:
    """Visible curves, markers, patches and container-owned data artists."""
    result: list[Any] = []
    seen: set[int] = set()

    def add(artist: Any) -> None:
        if artist is None or id(artist) in seen or not _visible(artist):
            return
        seen.add(id(artist))
        result.append(artist)

    for name in ("lines", "patches", "collections"):
        for artist in list(getattr(ax, name, ())):
            add(artist)
    for container in list(getattr(ax, "containers", ())):
        for artist in getattr(container, "get_children", lambda: [])():
            add(artist)
    return result


def _artist_hits_bbox(artist: Any, bbox: Any, renderer: Any, pad_px: float) -> bool:
    kind = type(artist).__name__
    if kind == "Line2D":
        return _line_hits_bbox(artist, bbox, renderer, pad_px)
    if kind in {"PathCollection", "QuadMesh", "PolyCollection", "LineCollection"}:
        return _collection_hits_bbox(artist, bbox, renderer, pad_px)
    try:
        return _bbox_overlaps(
            artist.get_window_extent(renderer=renderer), bbox, pad_px,
        )
    except (AttributeError, TypeError, ValueError, RuntimeError):
        return False


def _full_background_artists(ax: Any, renderer: Any) -> list[Any]:
    """Image and mesh artists that visually occupy most or all of a panel."""
    axes_box = ax.get_window_extent(renderer=renderer)
    panel_area = max(float(axes_box.width) * float(axes_box.height), 1.0)
    result: list[Any] = list(getattr(ax, "images", ()))
    for artist in list(getattr(ax, "collections", ())):
        if type(artist).__name__ not in {"QuadMesh", "PolyCollection"}:
            continue
        try:
            box = artist.get_window_extent(renderer=renderer)
        except (AttributeError, TypeError, ValueError, RuntimeError):
            continue
        width = max(0.0, min(box.x1, axes_box.x1) - max(box.x0, axes_box.x0))
        height = max(0.0, min(box.y1, axes_box.y1) - max(box.y0, axes_box.y0))
        if width * height / panel_area >= 0.72:
            result.append(artist)
    return [item for item in result if _visible(item)]


def _has_high_contrast_text_patch(text_artist: Any) -> bool:
    patch = getattr(text_artist, "get_bbox_patch", lambda: None)()
    if patch is None or not _visible(patch):
        return False
    try:
        face = patch.get_facecolor()
        return (
            len(face) >= 4 and min(float(face[0]), float(face[1]), float(face[2])) >= 0.94
            and float(face[3]) >= 0.84
        )
    except (TypeError, ValueError, IndexError):
        return False


def _text_axes_position(text_artist: Any, ax: Any) -> tuple[float, float] | None:
    try:
        display = text_artist.get_transform().transform(text_artist.get_position())
        value = ax.transAxes.inverted().transform(display)
        return float(value[0]), float(value[1])
    except (AttributeError, TypeError, ValueError, RuntimeError, IndexError):
        return None


def _is_panel_letter(text_artist: Any, ax: Any, axes_box: Any, renderer: Any) -> bool:
    value = str(text_artist.get_text()).strip()
    if not re.fullmatch(r"[a-z]", value):
        return False
    weight = text_artist.get_fontweight()
    try:
        is_bold = str(weight).lower() == "bold" or float(weight) >= 600
    except (TypeError, ValueError):
        is_bold = str(weight).lower() == "bold"
    try:
        box = text_artist.get_window_extent(renderer=renderer)
        if not axes_box.contains(
            (float(box.x0) + float(box.x1)) / 2.0,
            (float(box.y0) + float(box.y1)) / 2.0,
        ):
            return False
    except (AttributeError, TypeError, ValueError, RuntimeError):
        return False
    position = _text_axes_position(text_artist, ax)
    return is_bold or (
        position is not None and position[0] <= 0.28 and position[1] >= 0.72
    )


def _axis_tick_texts(ax: Any, dimension: str) -> list[Any]:
    axis = ax.xaxis if dimension == "x" else ax.yaxis
    return [
        label for label in axis.get_ticklabels()
        if _visible(label) and str(label.get_text()).strip()
    ]


def _tick_collisions(ax: Any, renderer: Any, pad_px: float) -> list[tuple[str, Any, Any]]:
    collisions: list[tuple[str, Any, Any]] = []
    for dimension in ("x", "y"):
        labels = _axis_tick_texts(ax, dimension)
        try:
            labels = sorted(
                labels,
                key=lambda item: (
                    item.get_window_extent(renderer=renderer).x0
                    if dimension == "x"
                    else item.get_window_extent(renderer=renderer).y0
                ),
            )
        except (AttributeError, TypeError, ValueError, RuntimeError):
            continue
        previous = None
        for label in labels:
            try:
                box = label.get_window_extent(renderer=renderer)
            except (AttributeError, TypeError, ValueError, RuntimeError):
                continue
            if previous is not None:
                prior_label, prior_box = previous
                overlap = (
                    _bbox_overlaps(prior_box, box, pad_px)
                    if dimension == "x"
                    else (
                        float(prior_box.y1) + pad_px > float(box.y0)
                        and float(prior_box.y0) - pad_px < float(box.y1)
                    )
                )
                if overlap:
                    collisions.append((dimension, prior_label, label))
            previous = (label, box)
    return collisions


def _axis_decoration_artists(ax: Any) -> list[Any]:
    result: list[Any] = []
    for artist in (
        ax.title, getattr(ax, "_left_title", None), getattr(ax, "_right_title", None),
        ax.xaxis.label, ax.yaxis.label,
        ax.xaxis.get_offset_text(), ax.yaxis.get_offset_text(),
    ):
        if artist is not None and _visible(artist) and str(artist.get_text()).strip():
            result.append(artist)
    for dimension in ("x", "y"):
        for artist in _axis_tick_texts(ax, dimension):
            if artist not in result:
                result.append(artist)
    return result


def _axes_are_related(first: Any, second: Any) -> bool:
    if first is second or second in list(getattr(first, "child_axes", ())):
        return True
    if first in list(getattr(second, "child_axes", ())):
        return True
    for dimension in ("x", "y"):
        try:
            shared = (
                first.get_shared_x_axes().joined(first, second)
                if dimension == "x"
                else first.get_shared_y_axes().joined(first, second)
            )
            if shared:
                return True
        except (AttributeError, TypeError, RuntimeError):
            continue
    return False




def _class_name_in_mro(artist: Any, name: str) -> bool:
    return any(cls.__name__ == name for cls in type(artist).__mro__)


def _legend_handles(legend: Any) -> list[Any]:
    handles = getattr(legend, "legend_handles", None)
    if handles is None:
        handles = getattr(legend, "legendHandles", ())
    return list(handles or ())


def _path_collection_visibility(handle: Any) -> tuple[float, float | None]:
    """Return the strongest effective marker alpha and largest marker area."""
    alpha_value = None
    getter = getattr(handle, "get_alpha", None)
    if callable(getter):
        try:
            alpha_value = getter()
        except (TypeError, ValueError):
            alpha_value = None
    alpha_values: list[float] = []
    if alpha_value is not None:
        try:
            alpha_values.append(float(alpha_value))
        except (TypeError, ValueError):
            try:
                alpha_values.extend(float(value) for value in alpha_value)
            except (TypeError, ValueError):
                pass
    else:
        for getter_name in ("get_facecolors", "get_edgecolors"):
            try:
                colors = getattr(handle, getter_name)()
                alpha_values.extend(float(color[3]) for color in colors if len(color) > 3)
            except (AttributeError, TypeError, ValueError, IndexError):
                continue
    effective_alpha = min(alpha_values) if alpha_values else 1.0
    try:
        sizes = [float(value) for value in handle.get_sizes()]
    except (AttributeError, TypeError, ValueError):
        sizes = []
    return effective_alpha, max(sizes) if sizes else None


def _is_top_legend(legend: Any, axes_box: Any, renderer: Any) -> bool:
    if not _visible(legend):
        return False
    try:
        box = legend.get_window_extent(renderer=renderer)
    except (AttributeError, TypeError, ValueError, RuntimeError):
        return False
    return (
        float(box.y1) >= float(axes_box.y1) - 2.0
        and (float(box.y0) + float(box.y1)) / 2.0
        >= float(axes_box.y0) + 0.55 * float(axes_box.height)
    )


def _panel_label_candidates(ax: Any, axes_box: Any, renderer: Any) -> list[Any]:
    candidates = []
    for artist in list(getattr(ax, "texts", ())):
        if not _visible(artist):
            continue
        if getattr(artist, "_panel_label", False) or _is_panel_letter(
            artist, ax, axes_box, renderer,
        ):
            candidates.append(artist)
    return candidates


def _panel_label_decoration_artists(
    ax: Any, axes_box: Any, renderer: Any,
) -> list[Any]:
    decorations: list[Any] = []
    y_ticks = _axis_tick_texts(ax, "y")
    if y_ticks:
        try:
            top_tick = max(
                y_ticks,
                key=lambda item: (
                    float(item.get_window_extent(renderer=renderer).y0)
                    + float(item.get_window_extent(renderer=renderer).y1)
                ) / 2.0,
            )
            decorations.append(top_tick)
        except (AttributeError, TypeError, ValueError, RuntimeError):
            pass
    y_title = ax.yaxis.label
    if _visible(y_title) and str(y_title.get_text()).strip():
        decorations.append(y_title)
    legend = ax.get_legend()
    if legend is not None and _is_top_legend(legend, axes_box, renderer):
        decorations.append(legend)
    for figure_legend in list(getattr(ax.figure, "legends", ())):
        if not _is_top_legend(figure_legend, axes_box, renderer):
            continue
        try:
            legend_box = figure_legend.get_window_extent(renderer=renderer)
            if (
                float(legend_box.x1) > float(axes_box.x0)
                and float(legend_box.x0) < float(axes_box.x1)
            ):
                decorations.append(figure_legend)
        except (AttributeError, TypeError, ValueError, RuntimeError):
            continue
    return decorations


def _panel_label_anchor_bounds(ax: Any, renderer: Any) -> tuple[float, float, Any]:
    axes_box = ax.get_window_extent(renderer=renderer)
    left, top = float(axes_box.x0), float(axes_box.y1)
    for tick in _axis_tick_texts(ax, "y"):
        try:
            box = tick.get_window_extent(renderer=renderer)
            center_x = (float(box.x0) + float(box.x1)) / 2.0
            if center_x < (float(axes_box.x0) + float(axes_box.x1)) / 2.0:
                left = min(left, float(box.x0))
                if (
                    (float(box.y0) + float(box.y1)) / 2.0
                    >= float(axes_box.y0) + 0.75 * float(axes_box.height)
                ):
                    top = max(top, float(box.y1))
        except (AttributeError, TypeError, ValueError, RuntimeError):
            continue
    y_title = ax.yaxis.label
    if _visible(y_title) and str(y_title.get_text()).strip():
        try:
            box = y_title.get_window_extent(renderer=renderer)
            if (float(box.x0) + float(box.x1)) / 2.0 < (
                float(axes_box.x0) + float(axes_box.x1)
            ) / 2.0:
                left = min(left, float(box.x0))
                top = max(top, float(box.y1))
        except (AttributeError, TypeError, ValueError, RuntimeError):
            pass
    legend = ax.get_legend()
    if legend is not None and _is_top_legend(legend, axes_box, renderer):
        try:
            box = legend.get_window_extent(renderer=renderer)
            left = min(left, float(box.x0))
            top = max(top, float(box.y1))
        except (AttributeError, TypeError, ValueError, RuntimeError):
            pass
    for figure_legend in list(getattr(ax.figure, "legends", ())):
        if _is_top_legend(figure_legend, axes_box, renderer):
            try:
                box = figure_legend.get_window_extent(renderer=renderer)
                if float(box.x1) > float(axes_box.x0) and float(box.x0) < float(axes_box.x1):
                    left = min(left, float(box.x0))
                    top = max(top, float(box.y1))
            except (AttributeError, TypeError, ValueError, RuntimeError):
                continue
    return left, top, axes_box


def _anchor_panel_letters(axis_list: Sequence[Any]) -> int:
    """Jointly anchor panel labels outside each row's axes/decorations envelope."""
    renderer = axis_list[0].figure.canvas.get_renderer() if axis_list else None
    if renderer is None:
        return 0
    records: list[dict[str, Any]] = []
    for ax in axis_list:
        if not _visible(ax):
            continue
        axes_box = ax.get_window_extent(renderer=renderer)
        for artist in _panel_label_candidates(ax, axes_box, renderer):
            left, top, box = _panel_label_anchor_bounds(ax, renderer)
            records.append({
                "ax": ax, "artist": artist, "left": left, "top": top,
                "center_y": (float(box.y0) + float(box.y1)) / 2.0,
                "height": float(box.height),
            })
    if not records:
        return 0
    rows: list[list[dict[str, Any]]] = []
    for record in sorted(records, key=lambda item: item["center_y"], reverse=True):
        row = next((
            candidate for candidate in rows
            if abs(candidate[0]["center_y"] - record["center_y"])
            <= 0.35 * min(candidate[0]["height"], record["height"])
        ), None)
        if row is None:
            rows.append([record])
        else:
            row.append(record)
    for row in rows:
        row_top = max(item["top"] for item in row)
        for item in row:
            ax, artist = item["ax"], item["artist"]
            target = ax.transAxes.inverted().transform((item["left"] - 5.0, row_top + 3.0))
            artist.set_transform(ax.transAxes)
            artist.set_position((float(target[0]), float(target[1])))
            artist.set_horizontalalignment("right")
            artist.set_verticalalignment("bottom")
            artist.set_clip_on(False)
            artist._panel_label = True
    return len(records)


def _canvas_fill_ratio(fig: Any, axis_list: Sequence[Any], renderer: Any) -> float:
    canvas_box = fig.bbox
    if float(canvas_box.width) <= 0.0 or float(canvas_box.height) <= 0.0:
        return 0.0
    boxes: list[Any] = []
    for ax in axis_list:
        if not _visible(ax):
            continue
        try:
            boxes.append(ax.get_window_extent(renderer=renderer))
        except (AttributeError, TypeError, ValueError, RuntimeError):
            continue
        for artist in _axis_decoration_artists(ax):
            if _visible(artist):
                try:
                    boxes.append(artist.get_window_extent(renderer=renderer))
                except (AttributeError, TypeError, ValueError, RuntimeError):
                    continue
        for artist in list(getattr(ax, "texts", ())):
            if _visible(artist):
                try:
                    boxes.append(artist.get_window_extent(renderer=renderer))
                except (AttributeError, TypeError, ValueError, RuntimeError):
                    continue
        legend = ax.get_legend()
        if legend is not None and _visible(legend):
            try:
                boxes.append(legend.get_window_extent(renderer=renderer))
            except (AttributeError, TypeError, ValueError, RuntimeError):
                continue
    for legend in list(getattr(fig, "legends", ())):
        if _visible(legend):
            try:
                boxes.append(legend.get_window_extent(renderer=renderer))
            except (AttributeError, TypeError, ValueError, RuntimeError):
                continue
    if not boxes:
        return 0.0
    x0 = max(float(canvas_box.x0), min(float(box.x0) for box in boxes))
    y0 = max(float(canvas_box.y0), min(float(box.y0) for box in boxes))
    x1 = min(float(canvas_box.x1), max(float(box.x1) for box in boxes))
    y1 = min(float(canvas_box.y1), max(float(box.y1) for box in boxes))
    if x1 <= x0 or y1 <= y0:
        return 0.0
    return min(1.0, max(0.0, (x1 - x0) * (y1 - y0) / (
        float(canvas_box.width) * float(canvas_box.height)
    )))


def compute_compact_grid_heights(
    row_aspects: Sequence[Any],
    width_cm: float,
    *,
    col_counts: Sequence[int] | None = None,
    extra_top_cm: float = 0.55,
    gap_cm: float = 0.35,
) -> tuple[float, tuple[float, ...]]:
    """Estimate compact figure height and relative GridSpec row height ratios.

    Each row aspect is width/height (or a width-height pair). Row height is
    computed from the per-panel width after dividing the canvas width by its columns.
    """
    if len(row_aspects) == 0:
        raise ValueError("row_aspects must contain at least one row")
    width, extra_top, gap = float(width_cm), float(extra_top_cm), float(gap_cm)
    if not math.isfinite(width) or width <= 0.0:
        raise ValueError("width_cm must be finite and positive")
    if not math.isfinite(extra_top) or extra_top < 0.0:
        raise ValueError("extra_top_cm must be finite and non-negative")
    if not math.isfinite(gap) or gap < 0.0:
        raise ValueError("gap_cm must be finite and non-negative")
    counts = list(col_counts) if col_counts is not None else [1] * len(row_aspects)
    if len(counts) != len(row_aspects):
        raise ValueError("col_counts must have one positive integer per row")
    normalized_counts: list[int] = []
    for count in counts:
        if isinstance(count, bool) or int(count) != count or int(count) < 1:
            raise ValueError("col_counts values must be positive integers")
        normalized_counts.append(int(count))
    row_heights: list[float] = []
    for index, aspect in enumerate(row_aspects):
        if isinstance(aspect, (tuple, list)):
            if len(aspect) != 2:
                raise ValueError("aspect pairs must contain width and height")
            aspect_width, aspect_height = float(aspect[0]), float(aspect[1])
            if (
                not math.isfinite(aspect_width) or aspect_width <= 0.0
                or not math.isfinite(aspect_height) or aspect_height <= 0.0
            ):
                raise ValueError("aspect pair values must be finite and positive")
            ratio = aspect_width / aspect_height
        else:
            ratio = float(aspect)
        if not math.isfinite(ratio) or ratio <= 0.0:
            raise ValueError("row aspect ratios must be finite and positive")
        row_heights.append(width / normalized_counts[index] / ratio)
    largest = max(row_heights)
    ratios = tuple(height / largest for height in row_heights)
    total_height = sum(row_heights) + extra_top + gap * (len(row_heights) - 1)
    return float(total_height), ratios


def audit_figure_spatial_layout(
    fig: Any,
    axes: Sequence[Any] | None = None,
    *,
    pad_px: float = 4.0,
) -> dict[str, Any]:
    """Detect renderer-space collisions and geometry defects across a figure.

    Artist references are retained in issues so the autofixer can mutate the
    precise text or legend object without using a project-specific registry.
    """
    if not math.isfinite(float(pad_px)) or float(pad_px) < 0:
        raise ValueError("pad_px must be finite and non-negative")
    fig.canvas.draw()
    renderer = fig.canvas.get_renderer()
    axis_list = _layout_axes_list(fig, axes)
    kinds = (
        "legend_data_collision", "annotation_data_collision",
        "inter_axes_collision", "tick_label_collision", "in_axes_panel_label",
        "panel_label_decoration_collision", "distorted_circle_patch",
        "faint_legend_marker",
    )
    issues: list[dict[str, Any]] = []

    for index, ax in enumerate(axis_list):
        axes_box = ax.get_window_extent(renderer=renderer)
        data_artists = _data_artists(ax)
        backgrounds = _full_background_artists(ax, renderer)
        background_ids = {id(item) for item in backgrounds}
        legend = ax.get_legend()
        if legend is not None and _visible(legend):
            try:
                legend_box = legend.get_window_extent(renderer=renderer)
                if any(
                    _artist_hits_bbox(item, legend_box, renderer, pad_px)
                    for item in data_artists
                ):
                    issues.append({
                        "type": "legend_data_collision", "axes_index": index,
                        "artist": legend, "bbox": tuple(legend_box.bounds),
                    })
                for handle in _legend_handles(legend):
                    if not _class_name_in_mro(handle, "PathCollection"):
                        continue
                    alpha, largest_size = _path_collection_visibility(handle)
                    if alpha < 0.65 or (
                        largest_size is not None and largest_size < 16.0
                    ):
                        issues.append({
                            "type": "faint_legend_marker", "axes_index": index,
                            "artist": handle, "legend": legend,
                            "alpha": alpha, "largest_size": largest_size,
                        })
            except (AttributeError, TypeError, ValueError, RuntimeError):
                pass

        panel_labels = _panel_label_candidates(ax, axes_box, renderer)
        decoration_artists = _panel_label_decoration_artists(ax, axes_box, renderer)
        for panel_label in panel_labels:
            try:
                label_box = panel_label.get_window_extent(renderer=renderer)
            except (AttributeError, TypeError, ValueError, RuntimeError):
                continue
            collisions = []
            for item in decoration_artists:
                if item is panel_label or not _visible(item):
                    continue
                try:
                    decoration_box = item.get_window_extent(renderer=renderer)
                except (AttributeError, TypeError, ValueError, RuntimeError):
                    continue
                if _bbox_overlaps(label_box, decoration_box, pad_px):
                    collisions.append(item)
            if collisions:
                issues.append({
                    "type": "panel_label_decoration_collision",
                    "axes_index": index, "artist": panel_label,
                    "decoration_artists": tuple(collisions),
                    "bbox": tuple(label_box.bounds),
                    "text": str(panel_label.get_text()),
                })

        for patch in list(getattr(ax, "patches", ())):
            if not _visible(patch) or not _class_name_in_mro(patch, "Circle"):
                continue
            try:
                patch_box = patch.get_window_extent(renderer=renderer)
                width, height = float(patch_box.width), float(patch_box.height)
            except (AttributeError, TypeError, ValueError, RuntimeError):
                continue
            if width > 0.0 and height > 0.0 and abs(width / height - 1.0) > 0.08:
                issues.append({
                    "type": "distorted_circle_patch", "axes_index": index,
                    "artist": patch, "bbox": tuple(patch_box.bounds),
                    "pixel_aspect_ratio": width / height,
                })

        for text_artist in list(getattr(ax, "texts", ())):
            if (
                not _visible(text_artist)
                or text_artist in panel_labels
            ):
                continue
            value = str(text_artist.get_text()).strip()
            if (
                len(axis_list) > 1
                and _is_panel_letter(text_artist, ax, axes_box, renderer)
            ):
                continue
            try:
                text_box = text_artist.get_window_extent(renderer=renderer)
            except (AttributeError, TypeError, ValueError, RuntimeError):
                continue
            protected = _has_high_contrast_text_patch(text_artist)
            collision = any(
                _artist_hits_bbox(item, text_box, renderer, pad_px)
                for item in data_artists
                if not (protected and id(item) in background_ids)
            )
            if not collision and not protected:
                collision = any(
                    _bbox_overlaps(
                        image.get_window_extent(renderer=renderer), text_box, pad_px,
                    )
                    for image in backgrounds
                    if callable(getattr(image, "get_window_extent", None))
                )
            if collision:
                issues.append({
                    "type": "annotation_data_collision", "axes_index": index,
                    "artist": text_artist, "bbox": tuple(text_box.bounds),
                    "text": value,
                })

        if len(axis_list) > 1:
            for text_artist in list(getattr(ax, "texts", ())):
                if (
                    _visible(text_artist)
                    and not getattr(text_artist, "_panel_label", False)
                    and _is_panel_letter(text_artist, ax, axes_box, renderer)
                ):
                    box = text_artist.get_window_extent(renderer=renderer)
                    issues.append({
                        "type": "in_axes_panel_label", "axes_index": index,
                        "artist": text_artist, "bbox": tuple(box.bounds),
                        "text": str(text_artist.get_text()),
                    })

        for dimension, first, second in _tick_collisions(ax, renderer, pad_px):
            issues.append({
                "type": "tick_label_collision", "axes_index": index,
                "axis_dimension": dimension, "artists": (first, second),
                "labels": (str(first.get_text()), str(second.get_text())),
            })

    # Compare axis labels/ticks/titles (including colorbar axes) with neighbouring
    # panel bodies and decorations. Shared axes and inset axes are not peers here.
    for first_index, first_ax in enumerate(axis_list):
        first_decorations = _axis_decoration_artists(first_ax)
        for second_index in range(first_index + 1, len(axis_list)):
            second_ax = axis_list[second_index]
            if _axes_are_related(first_ax, second_ax):
                continue
            second_decorations = _axis_decoration_artists(second_ax)
            first_box = first_ax.get_window_extent(renderer=renderer)
            second_box = second_ax.get_window_extent(renderer=renderer)
            collision_artist = None
            collision_bbox = None
            for artist in first_decorations:
                try:
                    box = artist.get_window_extent(renderer=renderer)
                except (AttributeError, TypeError, ValueError, RuntimeError):
                    continue
                hit_body = _bbox_overlaps(box, second_box, pad_px)
                hit_decoration = False
                for other in second_decorations:
                    try:
                        other_box = other.get_window_extent(renderer=renderer)
                    except (AttributeError, TypeError, ValueError, RuntimeError):
                        continue
                    if _visible(other) and _bbox_overlaps(box, other_box, pad_px):
                        hit_decoration = True
                        break
                if hit_body or hit_decoration:
                    collision_artist, collision_bbox = artist, box
                    break
            if collision_artist is None:
                for artist in second_decorations:
                    try:
                        box = artist.get_window_extent(renderer=renderer)
                    except (AttributeError, TypeError, ValueError, RuntimeError):
                        continue
                    if _bbox_overlaps(box, first_box, pad_px):
                        collision_artist, collision_bbox = artist, box
                        break
            if collision_artist is not None:
                issues.append({
                    "type": "inter_axes_collision",
                    "axes_indices": (first_index, second_index),
                    "artist": collision_artist, "bbox": tuple(collision_bbox.bounds),
                })

    counts = {kind: 0 for kind in kinds}
    for issue in issues:
        counts[issue["type"]] += 1
    return {
        "ok": not issues, "issues": issues, "counts": counts,
        "canvas_fill_ratio": _canvas_fill_ratio(fig, axis_list, renderer),
    }


def _move_panel_letter_outside(
    ax: Any, artist: Any, axes: Sequence[Any] | None = None,
) -> None:
    """Move a panel letter outside the joint axes/decorations envelope."""
    _anchor_panel_letters(list(axes) if axes is not None else [ax])
    if not getattr(artist, "_panel_label", False):
        _anchor_panel_letters([ax])


def _fit_region_for_artist(ax: Any, artist: Any, renderer: Any) -> dict[str, Any] | None:
    try:
        box = artist.get_window_extent(renderer=renderer)
        width_mm = float(box.width) / float(ax.figure.dpi) * 25.4
        height_mm = float(box.height) / float(ax.figure.dpi) * 25.4
    except (AttributeError, TypeError, ValueError, RuntimeError):
        return None
    regions = _ranked_regions(find_empty_regions(ax, pad_mm=1.5, top_k=60), None)
    return next((
        item for item in regions
        if item["width_mm"] >= width_mm + 3.0
        and item["height_mm"] >= height_mm + 3.0
    ), None)


def _relocate_legend(ax: Any, legend: Any, profile: dict[str, Any] | None) -> str:
    legend.set_visible(False)
    ax.figure.canvas.draw()
    renderer = ax.figure.canvas.get_renderer()
    region = _fit_region_for_artist(ax, legend, renderer)
    if region is not None:
        x0, y0, width, height = region["bbox_axes"]
        legend.set_bbox_to_anchor(
            (x0 + width / 2.0, y0 + height / 2.0), transform=ax.transAxes,
        )
        legend.set_loc("center")
        legend.set_visible(True)
        return "legend_moved_to_empty_region"

    legend.set_visible(True)
    from .figure_plotting import ensure_headroom
    ensure_headroom(ax, top_frac=0.28)
    ax.figure.canvas.draw()
    legend.set_bbox_to_anchor((0.5, 0.99), transform=ax.transAxes)
    legend.set_loc("upper center")
    ax.figure.canvas.draw()
    box = legend.get_window_extent(renderer=ax.figure.canvas.get_renderer())
    if (
        box.y0 >= ax.get_window_extent().y1 - 0.28 * ax.get_window_extent().height
        and not any(
            _artist_hits_bbox(item, box, ax.figure.canvas.get_renderer(), 2.0)
            for item in _data_artists(ax)
        )
    ):
        return "legend_moved_to_headroom"

    handles = list(
        getattr(legend, "legend_handles", getattr(legend, "legendHandles", ()))
    )
    labels = [str(item.get_text()) for item in legend.get_texts()]
    title = legend.get_title().get_text()
    fontsize = legend.get_texts()[0].get_fontsize() if legend.get_texts() else _font_size(profile)
    columns = int(getattr(legend, "_ncols", max(1, len(labels))))
    frameon = legend.get_frame().get_visible()
    legend.remove()
    ax.legend(
        handles, labels, title=title, loc="lower center",
        bbox_to_anchor=(0.5, 1.02), fontsize=fontsize, ncol=columns,
        frameon=frameon,
    )
    return "legend_docked_above_axes"


def _relocate_annotation(ax: Any, artist: Any) -> str:
    backgrounds = _full_background_artists(ax, ax.figure.canvas.get_renderer())
    if backgrounds:
        artist.set_bbox({
            "facecolor": "white", "alpha": 0.90, "edgecolor": "none",
            "boxstyle": "round,pad=0.25",
        })
        artist.set_zorder(max(float(artist.get_zorder()), 10.0))
        ax.figure.canvas.draw()
        return "annotation_given_high_contrast_white_background"

    visible = artist.get_visible()
    artist.set_visible(False)
    ax.figure.canvas.draw()
    region = _fit_region_for_artist(ax, artist, ax.figure.canvas.get_renderer())
    artist.set_visible(visible)
    if region is not None:
        x0, y0, width, height = region["bbox_axes"]
        artist.set_transform(ax.transAxes)
        artist.set_position((x0 + width / 2.0, y0 + height / 2.0))
        artist.set_horizontalalignment("center")
        artist.set_verticalalignment("center")
        return "annotation_moved_to_empty_region"

    from .figure_plotting import ensure_headroom
    ensure_headroom(ax, top_frac=0.28)
    artist.set_transform(ax.transAxes)
    artist.set_position((0.5, 1.02))
    artist.set_horizontalalignment("center")
    artist.set_verticalalignment("bottom")
    artist.set_clip_on(False)
    return "annotation_moved_to_top_headroom"


def _fix_tick_labels(ax: Any, dimension: str, pass_index: int) -> str:
    import re as regex

    labels = ax.get_xticklabels() if dimension == "x" else ax.get_yticklabels()
    texts = [str(item.get_text()) for item in labels]
    if pass_index == 0:
        wrapped = []
        changed = False
        for value in texts:
            words = value.strip().split()
            if len(words) > 1:
                split_at = min(
                    range(1, len(words)),
                    key=lambda index: abs(
                        len(" ".join(words[:index])) - len(" ".join(words[index:]))
                    ),
                )
                replacement = (
                    " ".join(words[:split_at]) + "\n" + " ".join(words[split_at:])
                )
            else:
                replacement = regex.sub(r"(?<=\w)-(?=\w)", "-\n", value)
            changed = changed or replacement != value
            wrapped.append(replacement)
        if changed:
            locations = ax.get_xticks() if dimension == "x" else ax.get_yticks()
            if dimension == "x":
                ax.set_xticks(locations, labels=wrapped)
            else:
                ax.set_yticks(locations, labels=wrapped)
            return "tick_labels_wrapped_to_two_lines"

    if pass_index >= 2 and len(texts) > 7 and all(
        regex.fullmatch(r"[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?", value.strip())
        for value in texts
    ):
        from matplotlib.ticker import MaxNLocator
        locator = MaxNLocator(nbins=max(3, len(texts) // 2))
        (ax.xaxis if dimension == "x" else ax.yaxis).set_major_locator(locator)
        return "dense_numeric_ticks_downsampled"

    if dimension == "x":
        ax.tick_params(axis="x", labelrotation=35)
        for label in ax.get_xticklabels():
            label.set_horizontalalignment("right")
        return "tick_labels_rotated_35_degrees"
    ax.tick_params(axis="y", pad=8.0)
    for label in ax.get_yticklabels():
        label.set_horizontalalignment("right")
    return "vertical_tick_label_padding_adjusted"

def _increase_inter_axes_spacing(
    fig: Any, axes: Sequence[Any], pass_index: int, *, compact: bool = True,
) -> str:
    engine = getattr(fig, "get_layout_engine", lambda: None)()
    constrained = engine is not None and _class_name_in_mro(
        engine, "ConstrainedLayoutEngine",
    )
    if (
        engine is not None and callable(getattr(engine, "set", None))
        and (not compact or constrained)
    ):
        if compact:
            try:
                current = engine.get()
            except (AttributeError, TypeError, ValueError):
                current = {}
            if not isinstance(current, dict):
                current = {}
            engine.set(
                w_pad=float(current.get("w_pad", 0.04)) + 0.03,
                h_pad=float(current.get("h_pad", 0.04)) + 0.03,
                wspace=float(current.get("wspace", 0.05)) + 0.03,
                hspace=float(current.get("hspace", 0.06)) + 0.03,
            )
        else:
            pad = 0.12 + 0.08 * pass_index
            engine.set(
                w_pad=pad, h_pad=pad, wspace=0.12 + 0.08 * pass_index,
                hspace=0.12 + 0.08 * pass_index,
            )
        return "constrained_layout_padding_increased"
    if axes and all(
        callable(getattr(ax, "get_subplotspec", None))
        and ax.get_subplotspec() is None for ax in axes
    ):
        return "manual_axes_spacing_needed"
    current_w = float(getattr(fig.subplotpars, "wspace", 0.2))
    current_h = float(getattr(fig.subplotpars, "hspace", 0.2))
    increment_w = 0.08
    increment_h = 0.08
    fig.subplots_adjust(
        wspace=current_w + increment_w, hspace=current_h + increment_h,
    )
    # Explicit GridSpec spacing overrides subplotpars, so update those grids too.
    seen: set[int] = set()
    for ax in axes:
        try:
            spec = ax.get_subplotspec()
            grid = spec.get_gridspec() if spec is not None else None
        except (AttributeError, TypeError, RuntimeError):
            grid = None
        if grid is None or id(grid) in seen:
            continue
        seen.add(id(grid))
        updates = {}
        grid_w = getattr(grid, "wspace", None)
        grid_h = getattr(grid, "hspace", None)
        if grid_w is not None:
            updates["wspace"] = float(grid_w) + increment_w
        if grid_h is not None:
            updates["hspace"] = float(grid_h) + increment_h
        if updates:
            grid.update(**updates)
    return "subplot_spacing_increased"


def auto_fix_figure_layout(
    fig: Any,
    axes: Sequence[Any] | None = None,
    *,
    profile: dict[str, Any] | None = None,
    max_passes: int = 3,
    compact: bool = True,
) -> dict[str, Any]:
    """Run bounded audit/repair/redraw passes without reducing type sizes."""
    if isinstance(max_passes, bool) or int(max_passes) < 0:
        raise ValueError("max_passes must be a non-negative integer")
    axis_list = _layout_axes_list(fig, axes)
    actions: list[dict[str, Any]] = []
    engine = getattr(fig, "get_layout_engine", lambda: None)()
    constrained = engine is not None and _class_name_in_mro(
        engine, "ConstrainedLayoutEngine",
    )
    if compact and constrained and callable(getattr(engine, "set", None)):
        engine.set(w_pad=0.04, h_pad=0.04, wspace=0.05, hspace=0.06)
    if int(max_passes) > 0:
        fig.canvas.draw()
        anchored = _anchor_panel_letters(axis_list)
        if anchored:
            actions.append({
                "type": "panel_letters_jointly_anchored",
                "count": anchored, "pass": 0,
            })
        fig.canvas.draw()
    for pass_index in range(int(max_passes)):
        report = audit_figure_spatial_layout(fig, axis_list)
        if report["ok"]:
            break
        adjusted_spacing = False
        handled: set[tuple[str, int, int]] = set()
        for issue in report["issues"]:
            kind = issue["type"]
            pair = issue.get("axes_indices")
            index = int(issue["axes_index"] if "axes_index" in issue else pair[0])
            ax = axis_list[index] if index < len(axis_list) else None
            artist = issue.get("artist")
            marker = (kind, index, id(artist))
            if marker in handled:
                continue
            handled.add(marker)
            action = None
            if kind in {
                "in_axes_panel_label", "panel_label_decoration_collision",
            } and ax is not None and artist is not None:
                _move_panel_letter_outside(ax, artist, axis_list)
                action = "panel_letter_jointly_anchored_outside_decorations"
            elif kind == "distorted_circle_patch" and ax is not None:
                ax.set_aspect("equal", adjustable="box")
                action = "circle_geometry_aspect_locked_equal"
            elif kind == "faint_legend_marker" and artist is not None:
                setter_alpha = getattr(artist, "set_alpha", None)
                setter_sizes = getattr(artist, "set_sizes", None)
                if callable(setter_alpha):
                    setter_alpha(0.95)
                if callable(setter_sizes):
                    setter_sizes([24.0])
                action = "legend_scatter_marker_visibility_increased"
            elif kind == "legend_data_collision" and ax is not None and artist is not None:
                action = _relocate_legend(ax, artist, profile)
            elif kind == "annotation_data_collision" and ax is not None and artist is not None:
                action = _relocate_annotation(ax, artist)
            elif kind == "tick_label_collision" and ax is not None:
                action = _fix_tick_labels(
                    ax, str(issue.get("axis_dimension", "x")), pass_index,
                )
            elif kind == "inter_axes_collision" and not adjusted_spacing:
                indices = tuple(pair or (index, index))
                pair_axes = [axis_list[item] for item in indices if item < len(axis_list)]
                action = _increase_inter_axes_spacing(
                    fig, pair_axes, pass_index, compact=compact,
                )
                adjusted_spacing = action != "manual_axes_spacing_needed"
            if action is not None:
                actions.append({
                    "type": action, "issue": kind, "axes_index": index,
                    "pass": pass_index + 1,
                })
        fig.canvas.draw()
    final_report = audit_figure_spatial_layout(fig, axis_list)
    remaining = final_report["issues"]
    return {
        "ok": not remaining, "actions": actions, "remaining_issues": remaining,
        "canvas_fill_ratio": final_report["canvas_fill_ratio"],
    }
