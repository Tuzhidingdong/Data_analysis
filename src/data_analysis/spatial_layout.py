"""Spatially aware figure layout helpers with lazy plotting dependencies."""
from __future__ import annotations

import math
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
