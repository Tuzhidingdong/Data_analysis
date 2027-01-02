"""Measured, renderer-driven physical layout for already-rendered Matplotlib figures.

The module intentionally imports no plotting or numeric package at import time.  A
layout pass follows Measure -> Solve -> Commit: renderer bboxes are converted to
millimetres, core rectangles are solved against a fixed figure width, and the
resulting positions are committed in one pass before the next measurement.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import math
from typing import Any, Iterable, Sequence


@dataclass
class PanelNode:
    """A rendered axes and its optional physical-layout decorations."""

    ax: Any
    panel_id: str | None = None
    aspect: float | tuple[float, float] | None = None
    weight: float = 1.0
    min_core_mm: tuple[float, float] = (18.0, 16.0)
    twin_ax: Any = None
    cbar: Any = None
    cbar_position: str = "right"
    cbar_width_mm: float = 2.2
    cbar_gap_mm: float = 1.5
    legend: Any = None
    legend_position: str = "top"
    legend_gap_mm: float = 1.2


@dataclass
class RowNode:
    """Horizontal composition.  An omitted gap resolves to 3.0/1.8 mm by depth."""

    children: Sequence[Any]
    gap_mm: float | None = None
    panel_id: str | None = None
    shared_cbar: Any = None
    shared_cbar_position: str = "right"
    shared_cbar_width_mm: float = 2.2
    shared_cbar_gap_mm: float = 1.5
    shared_legend: Any = None
    shared_legend_position: str = "top"
    shared_legend_gap_mm: float = 1.2


@dataclass
class ColNode:
    """Vertical composition with a default physical gap of 3.2 mm."""

    children: Sequence[Any]
    gap_mm: float = 3.2
    panel_id: str | None = None
    shared_cbar: Any = None
    shared_cbar_position: str = "right"
    shared_cbar_width_mm: float = 2.2
    shared_cbar_gap_mm: float = 1.5
    shared_legend: Any = None
    shared_legend_position: str = "top"
    shared_legend_gap_mm: float = 1.2


@dataclass
class _PanelMeasure:
    node: Any
    ax: Any
    twin: Any
    core: tuple[float, float, float, float]
    tight: tuple[float, float, float, float]
    cax: Any = None
    cbar_tight: tuple[float, float, float, float] | None = None
    legend: Any = None
    legend_box: tuple[float, float, float, float] | None = None
    left: float = 0.0
    right: float = 0.0
    bottom: float = 0.0
    top: float = 0.0
    legend_width: float = 0.0
    legend_height: float = 0.0
    cbar_right_extra: float = 0.0
    cbar_left_extra: float = 0.0
    cbar_top_extra: float = 0.0
    cbar_bottom_extra: float = 0.0


@dataclass
class _Row:
    panels: list[Any] = field(default_factory=list)
    gaps: list[float] = field(default_factory=list)


@dataclass
class _Container:
    node: Any
    kind: str
    panels: list[Any]
    depth: int



def _value(node: Any, name: str, default: Any = None) -> Any:
    if isinstance(node, dict):
        return node.get(name, default)
    return getattr(node, name, default)


def _set_panel_label_artist(fig: Any, registry: dict[int, Any], key: int,
                            label: Any, typography: dict[str, Any]) -> Any:
    style = {
        "fontsize": float(typography.get("panel_label_pt", 11.0)),
        "fontweight": typography.get("panel_label_weight", "bold"),
        "fontfamily": typography.get("panel_label_family", "Arial"),
        "color": typography.get("text_color", "#000000"),
    }
    artist = registry.get(key)
    if artist is None:
        artist = fig.text(0.0, 0.0, str(label), ha="left", va="top", **style)
        registry[key] = artist
    else:
        artist.set_text(str(label))
        artist.set_ha("left")
        artist.set_va("top")
        artist.set_fontsize(style["fontsize"])
        artist.set_fontweight(style["fontweight"])
        artist.set_fontfamily(style["fontfamily"])
        artist.set_color(style["color"])
    artist._panel_label = True
    return artist


def _kind(node: Any) -> str:
    if isinstance(node, PanelNode):
        return "panel"
    if isinstance(node, RowNode):
        return "row"
    if isinstance(node, ColNode):
        return "col"
    if isinstance(node, dict):
        kind = str(node.get("type", node.get("kind", ""))).lower()
        if kind in {"panel", "row", "col"}:
            return kind
        if "ax" in node:
            return "panel"
        if "children" in node:
            return "row"
    raise TypeError("root and children must be PanelNode/RowNode/ColNode or typed mappings")


def _children(node: Any) -> list[Any]:
    return list(_value(node, "children", ()) or ())


def _walk(node: Any, depth: int = 0) -> tuple[list[Any], list[_Container]]:
    kind = _kind(node)
    if kind == "panel":
        if _value(node, "ax") is None:
            raise ValueError("PanelNode.ax is required")
        return [node], []
    panels: list[Any] = []
    groups: list[_Container] = []
    for child in _children(node):
        child_panels, child_groups = _walk(child, depth + 1)
        panels.extend(child_panels)
        groups.extend(child_groups)
    groups.append(_Container(node, kind, panels, depth))
    return panels, groups


def _compile_rows(root: Any) -> tuple[list[_Row], list[_Container], list[Any], list[float]]:
    panels, groups = _walk(root)

    def visit(node: Any, depth: int = 0) -> tuple[list[_Row], list[float]]:
        kind = _kind(node)
        if kind == "panel":
            return [_Row([node], [])], []
        children = _children(node)
        if kind == "col":
            rows: list[_Row] = []
            vertical: list[float] = []
            gap = float(_value(node, "gap_mm", 3.2))
            for child_index, child in enumerate(children):
                child_rows, child_gaps = visit(child, depth + 1)
                if rows and child_rows:
                    vertical.append(gap)
                rows.extend(child_rows)
                vertical.extend(child_gaps)
            return rows, vertical[:max(0, len(rows) - 1)]

        child_results = [visit(child, depth + 1) for child in children]
        count = max((len(result[0]) for result in child_results), default=0)
        rows = [_Row([], []) for _ in range(count)]
        raw_gap = _value(node, "gap_mm", None)
        gap = float(3.0 if raw_gap is None and depth == 0 else
                    1.8 if raw_gap is None else raw_gap)
        vertical = [0.0] * max(0, count - 1)
        for child_rows, child_gaps in child_results:
            for row_index, incoming in enumerate(child_rows):
                target = rows[row_index]
                if not incoming.panels:
                    continue
                if target.panels:
                    target.gaps.append(gap)
                target.gaps.extend(incoming.gaps)
                target.panels.extend(incoming.panels)
            for index, value in enumerate(child_gaps[:len(vertical)]):
                vertical[index] = max(vertical[index], float(value))
        for row in rows:
            row.gaps = row.gaps[:max(0, len(row.panels) - 1)]
            while len(row.gaps) < max(0, len(row.panels) - 1):
                row.gaps.append(0.0)
        return rows, vertical

    rows, vertical_gaps = visit(root)
    return rows, groups, panels, vertical_gaps


def _cax(cbar: Any) -> Any:
    return None if cbar is None else getattr(cbar, "ax", cbar)


def _bbox_mm(fig: Any, bbox: Any) -> tuple[float, float, float, float] | None:
    if bbox is None:
        return None
    scale = 25.4 / float(fig.dpi)
    ox, oy = float(fig.bbox.x0), float(fig.bbox.y0)
    return tuple((float(v) - (ox if i % 2 == 0 else oy)) * scale
                 for i, v in enumerate((bbox.x0, bbox.y0, bbox.x1, bbox.y1)))


def _union(boxes: Iterable[tuple[float, float, float, float] | None]
           ) -> tuple[float, float, float, float] | None:
    valid = [box for box in boxes if box is not None]
    if not valid:
        return None
    return (min(box[0] for box in valid), min(box[1] for box in valid),
            max(box[2] for box in valid), max(box[3] for box in valid))


def _overflow(core: tuple[float, float, float, float],
              tight: tuple[float, float, float, float]) -> tuple[float, float, float, float]:
    return (max(0.0, core[0] - tight[0]), max(0.0, tight[2] - core[2]),
            max(0.0, tight[3] - core[3]), max(0.0, core[1] - tight[1]))


def _cbar_overflow(fig: Any, cax: Any, renderer: Any) -> tuple[float, float, float, float]:
    if cax is None:
        return (0.0, 0.0, 0.0, 0.0)
    try:
        core = _bbox_mm(fig, cax.get_window_extent(renderer))
        tight = _bbox_mm(fig, cax.get_tightbbox(renderer))
    except Exception:
        return (0.0, 0.0, 0.0, 0.0)
    return _overflow(core, tight) if core and tight else (0.0, 0.0, 0.0, 0.0)


def _legend_size(fig: Any, legend: Any, renderer: Any) -> tuple[float, float]:
    if legend is None or not getattr(legend, "get_visible", lambda: True)():
        return (0.0, 0.0)
    try:
        box = legend.get_window_extent(renderer)
    except Exception:
        return (0.0, 0.0)
    scale = 25.4 / float(fig.dpi)
    return (max(0.0, box.width * scale), max(0.0, box.height * scale))


def _lighten_legend(legend: Any) -> None:
    if legend is None:
        return
    try:
        from matplotlib.collections import PathCollection
    except ImportError:
        return
    handles = getattr(legend, "legend_handles", getattr(legend, "legendHandles", ()))
    for handle in handles or ():
        if not isinstance(handle, PathCollection):
            continue
        alpha = handle.get_alpha()
        if alpha is None:
            colors = handle.get_facecolors()
            alpha = float(colors[0, 3]) if len(colors) else 1.0
        if alpha < 0.65:
            handle.set_alpha(0.95)


def _aspect(node: Any, ax: Any, core: tuple[float, float, float, float]
            ) -> tuple[float | None, tuple[float, float] | None]:
    value = _value(node, "aspect")
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if float(value) <= 0:
            raise ValueError("aspect must be positive")
        return float(value), None
    if isinstance(value, (tuple, list)) and len(value) == 2:
        low, high = map(float, value)
        if low <= 0 or high < low:
            raise ValueError("aspect bounds must satisfy 0 < min <= max")
        return None, (low, high)
    if value is not None:
        raise TypeError("aspect must be a positive number, a pair, or None")
    if getattr(ax, "name", "") == "3d":
        return 1.0, None
    current = ax.get_aspect()
    if current == "equal" or isinstance(current, (int, float)):
        return max((core[2] - core[0]) / max(core[3] - core[1], 1e-9), 1e-6), None
    return None, (1.15, 1.75)


def _measure(fig: Any, panels: list[Any]) -> dict[int, _PanelMeasure]:
    for node in panels:
        for ax in (_value(node, "ax"), _value(node, "twin_ax")):
            if ax is not None and callable(getattr(ax, "apply_aspect", None)):
                ax.apply_aspect()
    fig.canvas.draw()
    renderer = fig.canvas.get_renderer()
    result: dict[int, _PanelMeasure] = {}
    for node in panels:
        ax, twin = _value(node, "ax"), _value(node, "twin_ax")
        core = _bbox_mm(fig, ax.get_window_extent(renderer))
        if core is None:
            raise RuntimeError("axes core extent unavailable")
        boxes = [_bbox_mm(fig, ax.get_tightbbox(renderer))]
        if twin is not None:
            boxes.append(_bbox_mm(fig, twin.get_tightbbox(renderer)))
        tight = _union(boxes) or core
        locked, bounds = _aspect(node, ax, core)
        legend = _value(node, "legend")
        if legend is not None:
            _lighten_legend(legend)
            if _value(node, "legend_position", "top") in {"top", "bottom"}:
                legend.set_in_layout(False)
        cax = _cax(_value(node, "cbar"))
        item = _PanelMeasure(node, ax, twin, core, tight)
        item.cax = cax
        item.legend = legend
        item.left, item.right, item.top, item.bottom = _overflow(core, tight)
        item.cbar_left_extra, item.cbar_right_extra, item.cbar_top_extra, item.cbar_bottom_extra = (
            _cbar_overflow(fig, cax, renderer))
        item.locked_aspect = locked
        item.aspect_bounds = bounds
        item.legend_width, item.legend_height = _legend_size(fig, legend, renderer)
        result[id(node)] = item
    return result


def _ratio(item: _PanelMeasure) -> float:
    if item.locked_aspect is not None:
        return item.locked_aspect
    low, high = item.aspect_bounds or (1.15, 1.75)
    weight = float(_value(item.node, "weight", 1.0))
    if weight <= 0:
        raise ValueError("panel weight must be positive")
    return min(high, max(low, math.sqrt(low * high) * weight))


def _set_position(ax: Any, fw: float, fh: float,
                  box: tuple[float, float, float, float]) -> None:
    x0, y0, x1, y1 = box
    ax.set_position((x0 / fw, y0 / fh, (x1 - x0) / fw, (y1 - y0) / fh), which="both")


def _translate_tight(item: _PanelMeasure,
                     core: tuple[float, float, float, float]) -> tuple[float, float, float, float]:
    left, right, top, bottom = _overflow(item.core, item.tight)
    return (core[0] - left, core[1] - bottom, core[2] + right, core[3] + top)


def _place_legend(legend: Any, fig: Any, fw: float, fh: float,
                  center: float, y: float, position: str) -> None:
    if legend is None or position == "inside":
        return
    setter = getattr(legend, "set_loc", None)
    if callable(setter):
        setter("lower center" if position == "top" else "upper center")
    else:
        legend._loc = 8 if position == "top" else 9
    legend.set_bbox_to_anchor((center / fw, y / fh), transform=fig.transFigure)


def _panel_cbar(fig: Any, item: _PanelMeasure, core: tuple[float, float, float, float],
                tight: tuple[float, float, float, float], fw: float, fh: float) -> None:
    cax = item.cax
    if cax is None:
        return
    node = item.node
    gap = float(_value(node, "cbar_gap_mm", 1.5))
    thickness = float(_value(node, "cbar_width_mm", 2.2))
    position = _value(node, "cbar_position", "right")
    if position == "right":
        x0 = max(core[2], tight[2]) if getattr(item.ax, "name", "") == "3d" else core[2]
        rect = (x0 + gap, core[1], x0 + gap + thickness, core[3])
    elif position == "bottom":
        rect = (core[0], tight[1] - gap - thickness, core[2], tight[1] - gap)
    else:
        raise ValueError("cbar_position must be right or bottom")
    _set_position(cax, fw, fh, rect)


def _shared_cbar(fig: Any, group: _Container, members: list[_PanelMeasure],
                 core_boxes: dict[int, tuple[float, float, float, float]],
                 fw: float, fh: float) -> None:
    node = group.node
    cax = _cax(_value(node, "shared_cbar"))
    if cax is None or not members:
        return
    cores = [core_boxes[id(item.node)] for item in members]
    tight_boxes = [_translate_tight(item, core_boxes[id(item.node)]) for item in members]
    x0 = min(box[0] for box in cores)
    x1 = max(box[2] for box in cores)
    y0 = min(box[1] for box in cores)
    y1 = max(box[3] for box in cores)
    gap = float(_value(node, "shared_cbar_gap_mm", 1.5))
    width = float(_value(node, "shared_cbar_width_mm", 2.2))
    if _value(node, "shared_cbar_position", "right") == "right":
        right = max(box[2] for box in tight_boxes)
        rect = (right + gap, y0, right + gap + width, y1)
    else:
        bottom = min(box[1] for box in tight_boxes)
        rect = (x0, bottom - gap - width, x1, bottom - gap)
    _set_position(cax, fw, fh, rect)


def _intersection(a: tuple[float, float, float, float],
                  b: tuple[float, float, float, float]) -> bool:
    return min(a[2], b[2]) - max(a[0], b[0]) > 1e-4 and min(a[3], b[3]) - max(a[1], b[1]) > 1e-4


def _total_box(fig: Any, item: _PanelMeasure, renderer: Any) -> tuple[float, float, float, float]:
    boxes = [_bbox_mm(fig, item.ax.get_tightbbox(renderer))]
    if item.twin is not None:
        boxes.append(_bbox_mm(fig, item.twin.get_tightbbox(renderer)))
    if item.cax is not None:
        boxes.append(_bbox_mm(fig, item.cax.get_tightbbox(renderer)))
    if item.legend is not None:
        boxes.append(_bbox_mm(fig, item.legend.get_window_extent(renderer)))
    return _union(boxes) or item.core


def solve_figure_layout(fig: Any, root: Any, *, width_cm: float = 17.6,
                        margin_mm: tuple[float, float, float, float] = (2.0, 2.0, 2.0, 2.0),
                        profile: Any = None, max_iters: int = 5, tol_mm: float = 0.15,
                        min_row_core_mm: float = 20.0, max_row_core_mm: float = 80.0) -> dict[str, Any]:
    """Measure renderer bboxes, solve physical-mm geometry, and commit until stable.

    margin_mm is ordered (left, right, top, bottom). Profile is accepted for caller
    metadata and intentionally does not introduce project-specific layout rules.
    """
    if width_cm <= 0 or max_iters < 1 or tol_mm < 0:
        raise ValueError("width_cm/max_iters must be positive and tol_mm non-negative")
    if len(margin_mm) != 4 or any(float(v) < 0 for v in margin_mm):
        raise ValueError("margin_mm must contain four non-negative values")
    if profile is None:
        from .figure_style import load_style_profile
        profile = load_style_profile()
    typography = _value(profile, "typography", {}) or {}
    rows, groups, panels, vertical_gaps = _compile_rows(root)
    if not panels:
        raise ValueError("layout root must contain at least one PanelNode")
    disable_layout = getattr(fig, "set_layout_engine", None)
    if callable(disable_layout):
        disable_layout(None)
    fw = float(width_cm) * 10.0
    ml, mr, mt, mb = map(float, margin_mm)
    previous: dict[int, tuple[float, float, float, float]] | None = None
    converged = False
    max_delta = math.inf
    measures: dict[int, _PanelMeasure] = {}
    fh = max(30.0, fw * 0.45)
    iteration = 0
    label_artists = getattr(fig, "_layout_solver_labels", None)
    if label_artists is None:
        label_artists = {}
        setattr(fig, "_layout_solver_labels", label_artists)
    group_label_artists = getattr(fig, "_layout_solver_group_labels", None)
    if group_label_artists is None:
        group_label_artists = {}
        setattr(fig, "_layout_solver_group_labels", group_label_artists)

    for iteration in range(1, max_iters + 1):
        measures = _measure(fig, panels)
        for panel in panels:
            label = _value(panel, "panel_id")
            if label is not None:
                _set_panel_label_artist(fig, label_artists, id(panel), label, typography)
        for group in groups:
            label = _value(group.node, "panel_id")
            if label is not None:
                _set_panel_label_artist(fig, group_label_artists, id(group.node), label, typography)
        if label_artists or group_label_artists:
            fig.canvas.draw()
        renderer = fig.canvas.get_renderer()
        panel_label_heights = {}
        for panel in panels:
            artist = label_artists.get(id(panel))
            if artist is not None:
                box = artist.get_window_extent(renderer)
                panel_label_heights[id(panel)] = box.height * 25.4 / fig.dpi
        group_label_heights = {}
        for group in groups:
            artist = group_label_artists.get(id(group.node))
            if artist is not None:
                box = artist.get_window_extent(renderer)
                group_label_heights[id(group)] = box.height * 25.4 / fig.dpi
        group_first_rows: dict[int, int] = {}
        group_label_heights_by_row: dict[int, list[float]] = {}
        group_right = [0.0] * len(rows)
        group_top = [0.0] * len(rows)
        group_bottom = [0.0] * len(rows)
        for group in groups:
            indexes = [i for i, row in enumerate(rows)
                       if any(panel in group.panels for panel in row.panels)]
            if not indexes:
                continue
            first_row = min(indexes)
            group_first_rows[id(group)] = first_row
            if id(group) in group_label_heights:
                group_label_heights_by_row.setdefault(first_row, []).append(
                    group_label_heights[id(group)])
            cbar = _value(group.node, "shared_cbar")
            if cbar is not None and _value(group.node, "shared_cbar_position", "right") == "right":
                overflow = _cbar_overflow(fig, _cax(cbar), renderer)[1]
                reserve = float(_value(group.node, "shared_cbar_gap_mm", 1.5)) + \
                          float(_value(group.node, "shared_cbar_width_mm", 2.2)) + overflow
                for i in indexes:
                    group_right[i] += reserve
            legend = _value(group.node, "shared_legend")
            pos = _value(group.node, "shared_legend_position", "top")
            top = bottom = 0.0
            if legend is not None and pos in {"top", "bottom"}:
                _, legend_h = _legend_size(fig, legend, renderer)
                gap = float(_value(group.node, "shared_legend_gap_mm", 1.2))
                member_measures = [measures[id(p)] for p in group.panels]
                if pos == "top":
                    own = max((m.top for m in member_measures), default=0.0)
                    top = own + gap + legend_h
                else:
                    own = max((m.bottom for m in member_measures), default=0.0)
                    bottom = own + gap + legend_h
            if cbar is not None and _value(group.node, "shared_cbar_position", "right") == "bottom":
                _, _, _, over = _cbar_overflow(fig, _cax(cbar), renderer)
                own = max((measures[id(p)].bottom for p in group.panels), default=0.0)
                bottom = max(bottom, own + float(_value(group.node, "shared_cbar_gap_mm", 1.5)) +
                             float(_value(group.node, "shared_cbar_width_mm", 2.2)) + over)
            if top:
                group_top[min(indexes)] += top
            if bottom:
                group_bottom[max(indexes)] += bottom

        row_specs = []
        for row_index, row in enumerate(rows):
            items = [measures[id(panel)] for panel in row.panels]
            left = [m.left for m in items]
            right = [m.right for m in items]
            cbar_reserve = [
                float(_value(m.node, "cbar_gap_mm", 1.5)) +
                float(_value(m.node, "cbar_width_mm", 2.2)) + m.cbar_right_extra
                if m.cax is not None and _value(m.node, "cbar_position", "right") == "right" else 0.0
                for m in items
            ]
            tops, bottoms = [], []
            label_heights = list(group_label_heights_by_row.get(row_index, ()))
            for m in items:
                top, bottom = m.top, m.bottom
                if m.legend is not None and _value(m.node, "legend_position", "top") in {"top", "bottom"}:
                    gap = float(_value(m.node, "legend_gap_mm", 1.2))
                    if _value(m.node, "legend_position", "top") == "top":
                        top = max(top, m.top + gap + m.legend_height)
                    else:
                        bottom = max(bottom, m.bottom + gap + m.legend_height)
                if m.cax is not None and _value(m.node, "cbar_position", "right") == "bottom":
                    bottom = max(bottom, m.bottom + float(_value(m.node, "cbar_gap_mm", 1.5)) +
                                 float(_value(m.node, "cbar_width_mm", 2.2)) + m.cbar_bottom_extra)
                tops.append(top)
                bottoms.append(bottom)
                if _value(m.node, "panel_id") is not None:
                    label_heights.append(panel_label_heights.get(id(m.node), 0.0))
            top_extra = max([*tops, group_top[row_index], 0.0])
            if label_heights:
                top_extra += max(label_heights) + 2.0
            bottom_extra = max([*bottoms, group_bottom[row_index], 0.0])
            gap_mm = sum(row.gaps)
            fixed = sum(left) + sum(right) + sum(cbar_reserve) + gap_mm + group_right[row_index]
            net = fw - ml - mr - fixed
            if net <= 0:
                raise ValueError("measured text/decorations leave no positive core width")
            ratios = []
            for m in items:
                if m.locked_aspect is not None:
                    ratios.append(m.locked_aspect)
                else:
                    low, high = m.aspect_bounds or (1.15, 1.75)
                    weight = float(_value(m.node, "weight", 1.0))
                    if weight <= 0:
                        raise ValueError("panel weight must be positive")
                    ratios.append(min(high, max(low, math.sqrt(low * high) * weight)))
            # Monotonic one-dimensional bisection: sum(ratio_i * h) == net width.
            low_h, high_h = 0.0, max_row_core_mm * 2.0
            for _ in range(72):
                mid = (low_h + high_h) / 2.0
                if sum(ratios) * mid < net:
                    low_h = mid
                else:
                    high_h = mid
            height = max((low_h + high_h) / 2.0, min_row_core_mm,
                         max(float(_value(m.node, "min_core_mm", (18.0, 16.0))[1]) for m in items),
                         max(float(_value(m.node, "min_core_mm", (18.0, 16.0))[0]) / r
                             for m, r in zip(items, ratios)))
            height = min(height, max_row_core_mm)
            widths = [r * height for r in ratios]
            if sum(widths) > net + 1e-5:
                flexible = [i for i, m in enumerate(items) if m.aspect_bounds is not None]
                fixed_width = sum(widths[i] for i in range(len(widths)) if i not in flexible)
                remaining = net - fixed_width
                if not flexible or remaining <= 0:
                    raise ValueError("fixed aspect/minimum core constraints exceed available width")
                total_weight = sum(max(float(_value(items[i].node, "weight", 1.0)), 1e-6)
                                   for i in flexible)
                for i in flexible:
                    weight = max(float(_value(items[i].node, "weight", 1.0)), 1e-6)
                    widths[i] = remaining * weight / total_weight
            row_specs.append((items, left, right, cbar_reserve, tops, bottoms,
                              top_extra, bottom_extra, gap_mm, height, widths))

        fh = mt + mb + sum(spec[6] + spec[9] + spec[7] for spec in row_specs) + sum(vertical_gaps)
        fig.set_size_inches(fw / 25.4, fh / 25.4, forward=True)
        core_boxes: dict[int, tuple[float, float, float, float]] = {}
        y_top = fh - mt
        for ri, row in enumerate(rows):
            items, left, right, cbar_reserve, tops, bottoms, top_extra, bottom_extra, _, height, widths = row_specs[ri]
            y1 = y_top - top_extra
            y0 = y1 - height
            x = ml
            for i, item in enumerate(items):
                x0 = x + left[i]
                x1 = x0 + widths[i]
                core = (x0, y0, x1, y1)
                _set_position(item.ax, fw, fh, core)
                if item.twin is not None:
                    _set_position(item.twin, fw, fh, core)
                core_boxes[id(item.node)] = core
                tight = _translate_tight(item, core)
                _panel_cbar(fig, item, core, tight, fw, fh)
                pos = _value(item.node, "legend_position", "top")
                if item.legend is not None and pos in {"top", "bottom"}:
                    anchor = (tight[3] + float(_value(item.node, "legend_gap_mm", 1.2))
                              if pos == "top" else tight[1] - float(_value(item.node, "legend_gap_mm", 1.2)))
                    _place_legend(item.legend, fig, fw, fh, (x0 + x1) / 2.0, anchor, pos)
                x = x1 + right[i] + cbar_reserve[i]
                if i < len(row.gaps):
                    x += row.gaps[i]
            y_top = y0 - bottom_extra
            if ri < len(vertical_gaps):
                y_top -= vertical_gaps[ri]

        for group in groups:
            members = [measures[id(p)] for p in group.panels if id(p) in measures]
            if not members:
                continue
            _shared_cbar(fig, group, members, core_boxes, fw, fh)
            legend = _value(group.node, "shared_legend")
            pos = _value(group.node, "shared_legend_position", "top")
            if legend is not None and pos in {"top", "bottom"}:
                x0 = min(core_boxes[id(p)][0] for p in group.panels)
                x1 = max(core_boxes[id(p)][2] for p in group.panels)
                if pos == "top":
                    anchor_y = max(core_boxes[id(p)][3] + measures[id(p)].top for p in group.panels) + \
                               float(_value(group.node, "shared_legend_gap_mm", 1.2))
                else:
                    anchor_y = min(core_boxes[id(p)][1] - measures[id(p)].bottom for p in group.panels) - \
                               float(_value(group.node, "shared_legend_gap_mm", 1.2))
                _place_legend(legend, fig, fw, fh, (x0 + x1) / 2.0, anchor_y, pos)

        # All labels assigned to a row share its measured top baseline.
        row_top_y: dict[int, float] = {}
        for ri, row in enumerate(rows):
            items, _, _, _, _, _, top_extra, _, _, _, _ = row_specs[ri]
            top_y = max(core_boxes[id(m.node)][3] for m in items) + top_extra
            row_top_y[ri] = top_y
            for item in items:
                if _value(item.node, "panel_id") is None:
                    continue
                artist = label_artists[id(item.node)]
                visible_left = core_boxes[id(item.node)][0] - item.left
                x_label = max(ml, visible_left)
                artist.set_position((x_label / fw, top_y / fh))

        for group in groups:
            label = _value(group.node, "panel_id")
            if label is None or not group.panels:
                continue
            first_row = group_first_rows.get(id(group))
            if first_row is None:
                continue
            artist = group_label_artists[id(group.node)]
            visible_left = min(core_boxes[id(p)][0] - measures[id(p)].left
                               for p in group.panels if id(p) in core_boxes)
            x_label = max(ml, visible_left)
            artist.set_position((x_label / fw, row_top_y[first_row] / fh))

        fig.canvas.draw()
        renderer = fig.canvas.get_renderer()
        positions: dict[int, tuple[float, float, float, float]] = {}
        axes = []
        for panel in panels:
            axes.extend((_value(panel, "ax"), _value(panel, "twin_ax"), _cax(_value(panel, "cbar"))))
        for group in groups:
            axes.append(_cax(_value(group.node, "shared_cbar")))
        for ax in axes:
            if ax is None:
                continue
            x0, y0, w, h = ax.get_position().bounds
            positions[id(ax)] = (x0 * fw, y0 * fh, (x0 + w) * fw, (y0 + h) * fh)
        if previous is not None:
            max_delta = max((max(abs(a - b) for a, b in zip(positions[k], previous[k]))
                             for k in positions), default=0.0)
            if max_delta < tol_mm:
                converged = True
                measures = _measure(fig, panels)
                break
        else:
            max_delta = math.inf
        previous = positions
        measures = _measure(fig, panels)

    fig.canvas.draw()
    renderer = fig.canvas.get_renderer()
    all_boxes = []
    for ax in fig.axes:
        if getattr(ax, "get_visible", lambda: True)():
            try:
                box = _bbox_mm(fig, ax.get_tightbbox(renderer))
            except Exception:
                box = None
            if box is not None:
                all_boxes.append(box)
    for artist in fig.texts:
        if getattr(artist, "get_visible", lambda: True)():
            all_boxes.append(_bbox_mm(fig, artist.get_window_extent(renderer)))
    bounds = _bbox_mm(fig, fig.bbox)
    in_bounds = all(
        box[0] >= -1e-6 and box[1] >= -1e-6 and
        box[2] <= bounds[2] + 1e-6 and box[3] <= bounds[3] + 1e-6
        for box in all_boxes if box is not None
    )
    overlaps = 0
    for row in rows:
        boxes = [_total_box(fig, measures[id(panel)], renderer) for panel in row.panels]
        for i in range(len(boxes)):
            for j in range(i + 1, len(boxes)):
                overlaps += int(_intersection(boxes[i], boxes[j]))
    core_area = 0.0
    for panel in panels:
        box = _bbox_mm(fig, _value(panel, "ax").get_window_extent(renderer))
        if box is not None:
            core_area += max(0.0, box[2] - box[0]) * max(0.0, box[3] - box[1])
    efficiency = core_area / (fw * fh) if fw * fh else 0.0
    return {
        "converged": bool(converged),
        "iterations": int(iteration),
        "canvas_cm": [float(width_cm), float(fh / 10.0)],
        "canvas_mm": {"width": float(fw), "height": float(fh)},
        "fill_efficiency": float(efficiency),
        "max_delta_mm": float(max_delta if math.isfinite(max_delta) else 0.0),
        "in_bounds": bool(in_bounds),
        "sibling_overlaps": int(overlaps),
    }


__all__ = ["PanelNode", "RowNode", "ColNode", "solve_figure_layout"]
