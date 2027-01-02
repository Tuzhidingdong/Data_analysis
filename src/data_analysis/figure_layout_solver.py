"""Measured, renderer-driven physical layout for already-rendered Matplotlib figures.

The module intentionally imports no plotting or numeric package at import time.  A
layout pass follows Measure -> Solve -> Commit: renderer bboxes are converted to
millimetres, core rectangles are solved against a fixed figure width, and the
resulting positions are committed in one pass before the next measurement.
"""

from __future__ import annotations

from dataclasses import dataclass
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
        legend = _value(node, "legend")
        external_legend = (
            legend is not None and
            _value(node, "legend_position", "top") in {"top", "bottom"}
        )
        was_visible = getattr(legend, "get_visible", lambda: True)() if external_legend else None
        if external_legend and was_visible:
            legend.set_visible(False)
        try:
            boxes = [_bbox_mm(fig, ax.get_tightbbox(renderer))]
            if twin is not None:
                boxes.append(_bbox_mm(fig, twin.get_tightbbox(renderer)))
            tight = _union(boxes) or core
        finally:
            if external_legend and was_visible:
                legend.set_visible(True)
        locked, bounds = _aspect(node, ax, core)
        if legend is not None:
            _lighten_legend(legend)
            if external_legend:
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
        x0 = max(core[2], tight[2])
        rect = (x0 + gap, core[1], x0 + gap + thickness, core[3])
    elif position == "bottom":
        rect = (core[0], tight[1] - gap - thickness, core[2], tight[1] - gap)
    else:
        raise ValueError("cbar_position must be right or bottom")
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


def _descendant_panels(node: Any) -> list[Any]:
    if _kind(node) == "panel":
        return [node]
    return [panel for child in _children(node) for panel in _descendant_panels(child)]


def _panel_horizontal(item: _PanelMeasure) -> tuple[float, float]:
    left, right = item.left, item.right
    if item.cax is not None and _value(item.node, "cbar_position", "right") == "right":
        right += float(_value(item.node, "cbar_gap_mm", 1.5))
        right += float(_value(item.node, "cbar_width_mm", 2.2)) + item.cbar_right_extra
    return left, right


def _panel_vertical(item: _PanelMeasure) -> tuple[float, float]:
    top, bottom = item.top, item.bottom
    if item.legend is not None:
        pos = _value(item.node, "legend_position", "top")
        gap = float(_value(item.node, "legend_gap_mm", 1.2))
        if pos == "top":
            top = max(top, item.top + gap + item.legend_height)
        elif pos == "bottom":
            bottom = max(bottom, item.bottom + gap + item.legend_height)
    if item.cax is not None:
        pos = _value(item.node, "cbar_position", "right")
        if pos == "right":
            top = max(top, item.top + item.cbar_top_extra)
            bottom = max(bottom, item.bottom + item.cbar_bottom_extra)
        elif pos == "bottom":
            bottom = max(bottom, item.bottom + float(_value(item.node, "cbar_gap_mm", 1.5))
                         + float(_value(item.node, "cbar_width_mm", 2.2))
                         + item.cbar_bottom_extra)
    return top, bottom


def _container_right(node: Any, fig: Any, renderer: Any) -> float:
    cbar = _value(node, "shared_cbar")
    if cbar is None or _value(node, "shared_cbar_position", "right") != "right":
        return 0.0
    extra = _cbar_overflow(fig, _cax(cbar), renderer)[1]
    return (float(_value(node, "shared_cbar_gap_mm", 1.5))
            + float(_value(node, "shared_cbar_width_mm", 2.2)) + extra)


def _container_bottom(node: Any, fig: Any, renderer: Any) -> float:
    cbar = _value(node, "shared_cbar")
    if cbar is None or _value(node, "shared_cbar_position", "right") != "bottom":
        return 0.0
    extra = _cbar_overflow(fig, _cax(cbar), renderer)[3]
    return (float(_value(node, "shared_cbar_gap_mm", 1.5))
            + float(_value(node, "shared_cbar_width_mm", 2.2)) + extra)


def _container_legend_pad(node: Any, fig: Any, renderer: Any, position: str) -> float:
    legend = _value(node, "shared_legend")
    if legend is None or _value(node, "shared_legend_position", "top") != position:
        return 0.0
    _, height = _legend_size(fig, legend, renderer)
    return float(_value(node, "shared_legend_gap_mm", 1.2)) + height


def _node_top_overflow_pad(node: Any, measures: dict[int, _PanelMeasure],
                            fig: Any, renderer: Any) -> float:
    kind = _kind(node)
    if kind == "panel":
        return _panel_vertical(measures[id(node)])[0]
    children = _children(node)
    if not children:
        return 0.0
    if kind == "col":
        child_pad = _node_top_overflow_pad(children[0], measures, fig, renderer)
    else:
        child_pad = max((_node_top_overflow_pad(child, measures, fig, renderer)
                         for child in children), default=0.0)
    return child_pad + _container_legend_pad(node, fig, renderer, "top")


def _node_top_label_pad(node: Any, label_heights: dict[int, float],
                        group_heights: dict[int, float]) -> float:
    kind = _kind(node)
    if kind == "panel":
        return label_heights.get(id(node), 0.0) + 2.0 if _value(node, "panel_id") is not None else 0.0
    children = _children(node)
    if not children:
        child_pad = 0.0
    elif kind == "col":
        child_pad = _node_top_label_pad(children[0], label_heights, group_heights)
    else:
        child_pad = max((_node_top_label_pad(child, label_heights, group_heights)
                         for child in children), default=0.0)
    own_pad = group_heights.get(id(node), 0.0) + 2.0 if _value(node, "panel_id") is not None else 0.0
    return max(child_pad, own_pad)


def _node_has_external_top_legend(node: Any) -> bool:
    if _kind(node) == "panel":
        return (_value(node, "legend") is not None
                and _value(node, "legend_position", "top") == "top")
    if (_value(node, "shared_legend") is not None
            and _value(node, "shared_legend_position", "top") == "top"):
        return True
    children = _children(node)
    if not children:
        return False
    visible_children = children[:1] if _kind(node) == "col" else children
    return any(_node_has_external_top_legend(child) for child in visible_children)


def _node_top_pad(node: Any, measures: dict[int, _PanelMeasure], fig: Any, renderer: Any,
                  label_heights: dict[int, float], group_heights: dict[int, float]) -> float:
    label_pad = _node_top_label_pad(node, label_heights, group_heights)
    total = _node_top_overflow_pad(node, measures, fig, renderer) + label_pad
    # Keep the letter box fully above an external legend, rather than only aligning
    # its anchor with the legend's top edge.
    if label_pad and _node_has_external_top_legend(node):
        total += label_pad
    return total


def _node_bottom_pad(node: Any, measures: dict[int, _PanelMeasure], fig: Any, renderer: Any,
                     label_heights: dict[int, float], group_heights: dict[int, float]) -> float:
    kind = _kind(node)
    if kind == "panel":
        return _panel_vertical(measures[id(node)])[1]
    children = _children(node)
    if not children:
        return 0.0
    if kind == "col":
        child_pad = _node_bottom_pad(children[-1], measures, fig, renderer, label_heights, group_heights)
    else:
        child_pad = max((_node_bottom_pad(child, measures, fig, renderer, label_heights, group_heights)
                         for child in children), default=0.0)
    return child_pad + max(
        _container_legend_pad(node, fig, renderer, "bottom"),
        _container_bottom(node, fig, renderer),
    )


def _row_gap(node: Any, depth: int) -> float:
    raw = _value(node, "gap_mm", None)
    return float(3.0 if raw is None and depth == 0 else 1.8 if raw is None else raw)


def _node_min_height(node: Any, measures: dict[int, _PanelMeasure], fig: Any, renderer: Any,
                     labels: dict[int, float], group_labels: dict[int, float],
                     min_row_core_mm: float) -> float:
    kind = _kind(node)
    if kind == "panel":
        minimum = _value(node, "min_core_mm", (18.0, 16.0))
        return max(float(minimum[1]), float(minimum[0]) / _ratio(measures[id(node)]))
    children = _children(node)
    if kind == "row":
        return max(float(min_row_core_mm), max(
            (_node_min_height(child, measures, fig, renderer, labels, group_labels, min_row_core_mm)
             for child in children), default=0.0))
    total = sum(_node_min_height(child, measures, fig, renderer, labels, group_labels, min_row_core_mm)
                for child in children)
    for first, second in zip(children, children[1:]):
        total += _node_bottom_pad(first, measures, fig, renderer, labels, group_labels)
        total += _node_top_pad(second, measures, fig, renderer, labels, group_labels)
        total += float(_value(node, "gap_mm", 3.2))
    return total


def _node_required_width(node: Any, target_h: float, measures: dict[int, _PanelMeasure],
                         fig: Any, renderer: Any, depth: int, labels: dict[int, float],
                         group_labels: dict[int, float], min_row_core_mm: float,
                         max_row_core_mm: float) -> float:
    kind = _kind(node)
    if kind == "panel":
        item = measures[id(node)]
        left, right = _panel_horizontal(item)
        minimum = _value(node, "min_core_mm", (18.0, 16.0))
        height = max(target_h, float(minimum[1]), float(minimum[0]) / _ratio(item))
        return left + right + _ratio(item) * height
    children = _children(node)
    if kind == "row":
        child_width = sum(_node_required_width(
            child, target_h, measures, fig, renderer, depth + 1, labels, group_labels,
            min_row_core_mm, max_row_core_mm) for child in children)
        return child_width + _row_gap(node, depth) * max(0, len(children) - 1) + _container_right(node, fig, renderer)

    reserve = _container_right(node, fig, renderer)
    def stack_height(slot_width: float) -> float:
        try:
            return _node_core_height(node, slot_width + reserve, measures, fig, renderer, depth,
                                    labels, group_labels, min_row_core_mm, max_row_core_mm)
        except ValueError:
            return math.inf

    # Width grows with core height. First find the smallest feasible slot width;
    # then bisect the increasing stack-height function to the requested row height.
    low, high = 0.0, 1.0
    while not math.isfinite(stack_height(high)) and high < 1e6:
        high *= 2.0
    if not math.isfinite(stack_height(high)):
        raise ValueError("nested column has no feasible slot width")
    for _ in range(80):
        middle = (low + high) / 2.0
        if math.isfinite(stack_height(middle)):
            high = middle
        else:
            low = middle
    feasible_width = high
    minimum_height = stack_height(feasible_width)
    if minimum_height > target_h + 1e-5:
        raise ValueError("nested column minimum height exceeds the requested row core height")
    if minimum_height >= target_h - 1e-5:
        return feasible_width + reserve

    low = feasible_width
    high = max(feasible_width + 1.0, feasible_width * 2.0)
    while stack_height(high) < target_h and high < 1e6:
        high *= 2.0
    if stack_height(high) < target_h - 1e-5:
        raise ValueError("nested column cannot reach the requested row core height")
    for _ in range(80):
        middle = (low + high) / 2.0
        if stack_height(middle) < target_h:
            low = middle
        else:
            high = middle
    return (low + high) / 2.0 + reserve

def _node_core_height(node: Any, width: float, measures: dict[int, _PanelMeasure],
                      fig: Any, renderer: Any, depth: int, labels: dict[int, float],
                      group_labels: dict[int, float], min_row_core_mm: float,
                      max_row_core_mm: float) -> float:
    kind = _kind(node)
    if kind == "panel":
        item = measures[id(node)]
        left, right = _panel_horizontal(item)
        inner = width - left - right
        minimum = _value(node, "min_core_mm", (18.0, 16.0))
        if inner + 1e-6 < float(minimum[0]):
            raise ValueError("available panel width is below min_core_mm")
        return max(inner / _ratio(item), float(minimum[1]))
    children = _children(node)
    if kind == "col":
        slot_width = width - _container_right(node, fig, renderer)
        if slot_width <= 0:
            raise ValueError("container decorations leave no positive slot width")
        total = 0.0
        for index, child in enumerate(children):
            total += _node_core_height(child, slot_width, measures, fig, renderer, depth + 1,
                                       labels, group_labels, min_row_core_mm, max_row_core_mm)
            if index + 1 < len(children):
                next_child = children[index + 1]
                total += _node_bottom_pad(child, measures, fig, renderer, labels, group_labels)
                total += float(_value(node, "gap_mm", 3.2))
                total += _node_top_pad(next_child, measures, fig, renderer, labels, group_labels)
        return total

    minimum = max(float(min_row_core_mm),
                  _node_min_height(node, measures, fig, renderer, labels, group_labels, min_row_core_mm))
    high = max(float(max_row_core_mm), minimum * 2.0)
    required = _node_required_width(node, minimum, measures, fig, renderer, depth, labels,
                                    group_labels, min_row_core_mm, max_row_core_mm)
    if required > width + 1e-5:
        raise ValueError("measured decorations and minimum core sizes exceed available row width")
    if _node_required_width(node, high, measures, fig, renderer, depth, labels,
                            group_labels, min_row_core_mm, max_row_core_mm) <= width:
        return high
    low = minimum
    for _ in range(80):
        mid = (low + high) / 2.0
        needed = _node_required_width(node, mid, measures, fig, renderer, depth, labels,
                                     group_labels, min_row_core_mm, max_row_core_mm)
        if needed < width:
            low = mid
        else:
            high = mid
    return (low + high) / 2.0


def _set_label_position(artist: Any, x: float, y: float, fw: float, fh: float) -> None:
    if artist is not None:
        artist.set_position((max(0.0, x) / fw, y / fh))


def _place_shared_decorations(fig: Any, node: Any, members: list[Any],
                              measures: dict[int, _PanelMeasure],
                              core_boxes: dict[int, tuple[float, float, float, float]],
                              label_heights: dict[int, float], group_heights: dict[int, float],
                              fw: float, fh: float) -> None:
    if not members:
        return
    boxes = [core_boxes[id(panel)] for panel in members]
    x0, x1 = min(box[0] for box in boxes), max(box[2] for box in boxes)
    y0, y1 = min(box[1] for box in boxes), max(box[3] for box in boxes)
    cbar = _cax(_value(node, "shared_cbar"))
    if cbar is not None:
        gap = float(_value(node, "shared_cbar_gap_mm", 1.5))
        thickness = float(_value(node, "shared_cbar_width_mm", 2.2))
        if _value(node, "shared_cbar_position", "right") == "right":
            right = max(_translate_tight(measures[id(panel)], core_boxes[id(panel)])[2] for panel in members)
            rect = (right + gap, y0, right + gap + thickness, y1)
        else:
            bottom = min(core_boxes[id(panel)][1] - measures[id(panel)].bottom for panel in members)
            rect = (x0, bottom - gap - thickness, x1, bottom - gap)
        _set_position(cbar, fw, fh, rect)
    legend = _value(node, "shared_legend")
    pos = _value(node, "shared_legend_position", "top")
    if legend is not None and pos in {"top", "bottom"}:
        gap = float(_value(node, "shared_legend_gap_mm", 1.2))
        if pos == "top":
            label_pad = _node_top_label_pad(node, label_heights, group_heights)
            y = (max(core_boxes[id(panel)][3] + measures[id(panel)].top for panel in members)
                 + label_pad + gap)
        else:
            y = min(core_boxes[id(panel)][1] - measures[id(panel)].bottom for panel in members) - gap
        _place_legend(legend, fig, fw, fh, (x0 + x1) / 2.0, y, pos)


def _walk_groups(node: Any) -> list[Any]:
    if _kind(node) == "panel":
        return []
    return [node, *[group for child in _children(node) for group in _walk_groups(child)]]


def _place_node(fig: Any, node: Any, x: float, top: float, width: float, target_h: float,
                measures: dict[int, _PanelMeasure], cores: dict[int, tuple[float, float, float, float]],
                panel_labels: dict[int, Any], group_labels: dict[int, Any], fw: float, fh: float,
                ml: float, renderer: Any, labels: dict[int, float], group_heights: dict[int, float],
                depth: int, inherited_label_y: float | None, min_row_core_mm: float,
                max_row_core_mm: float) -> None:
    kind = _kind(node)
    if kind == "panel":
        item = measures[id(node)]
        left, _ = _panel_horizontal(item)
        core_w = _ratio(item) * target_h
        core = (x + left, top - target_h, x + left + core_w, top)
        _set_position(item.ax, fw, fh, core)
        if item.twin is not None:
            _set_position(item.twin, fw, fh, core)
        cores[id(node)] = core
        tight = _translate_tight(item, core)
        _panel_cbar(fig, item, core, tight, fw, fh)
        pos = _value(node, "legend_position", "top")
        if item.legend is not None and pos in {"top", "bottom"}:
            gap = float(_value(node, "legend_gap_mm", 1.2))
            label_pad = _node_top_label_pad(node, labels, group_heights) if pos == "top" else 0.0
            y = tight[3] + label_pad + gap if pos == "top" else tight[1] - gap
            _place_legend(item.legend, fig, fw, fh, (core[0] + core[2]) / 2.0, y, pos)
        label_y = inherited_label_y
        if label_y is None:
            label_y = top + _node_top_pad(node, measures, fig, renderer, labels, group_heights)
        _set_label_position(panel_labels.get(id(node)), max(ml, core[0] - item.left), label_y, fw, fh)
        return

    children = _children(node)
    members = _descendant_panels(node)
    if kind == "row":
        label_y = inherited_label_y
        if label_y is None:
            label_y = top + _node_top_pad(node, measures, fig, renderer, labels, group_heights)
        cursor_x = x
        gap = _row_gap(node, depth)
        for index, child in enumerate(children):
            child_width = _node_required_width(child, target_h, measures, fig, renderer, depth + 1,
                                               labels, group_heights, min_row_core_mm, max_row_core_mm)
            _place_node(fig, child, cursor_x, top, child_width, target_h, measures, cores,
                        panel_labels, group_labels, fw, fh, ml, renderer, labels, group_heights,
                        depth + 1, label_y, min_row_core_mm, max_row_core_mm)
            cursor_x += child_width + (gap if index + 1 < len(children) else 0.0)
        label = group_labels.get(id(node))
        if label is not None:
            leftmost = min(cores[id(panel)][0] - measures[id(panel)].left for panel in members)
            _set_label_position(label, max(ml, leftmost), label_y, fw, fh)
        _place_shared_decorations(
            fig, node, members, measures, cores, labels, group_heights, fw, fh
        )
        return

    slot_width = width - _container_right(node, fig, renderer)
    label_y = inherited_label_y
    if label_y is None:
        label_y = top + _node_top_pad(node, measures, fig, renderer, labels, group_heights)
    cursor_y = top
    gap = float(_value(node, "gap_mm", 3.2))
    for index, child in enumerate(children):
        child_h = _node_core_height(child, slot_width, measures, fig, renderer, depth + 1,
                                    labels, group_heights, min_row_core_mm, max_row_core_mm)
        child_label_y = label_y if index == 0 else None
        _place_node(fig, child, x, cursor_y, slot_width, child_h, measures, cores,
                    panel_labels, group_labels, fw, fh, ml, renderer, labels, group_heights,
                    depth + 1, child_label_y, min_row_core_mm, max_row_core_mm)
        cursor_y -= child_h
        if index + 1 < len(children):
            following = children[index + 1]
            cursor_y -= (_node_bottom_pad(child, measures, fig, renderer, labels, group_heights)
                         + gap
                         + _node_top_pad(following, measures, fig, renderer, labels, group_heights))
    label = group_labels.get(id(node))
    if label is not None:
        leftmost = min(cores[id(panel)][0] - measures[id(panel)].left for panel in members)
        _set_label_position(label, max(ml, leftmost), label_y, fw, fh)
    _place_shared_decorations(
            fig, node, members, measures, cores, labels, group_heights, fw, fh
        )


def solve_figure_layout(fig: Any, root: Any, *, width_cm: float = 17.6,
                        margin_mm: tuple[float, float, float, float] = (2.0, 2.0, 2.0, 2.0),
                        profile: Any = None, max_iters: int = 5, tol_mm: float = 0.15,
                        min_row_core_mm: float = 20.0, max_row_core_mm: float = 80.0) -> dict[str, Any]:
    """Measure and recursively solve a PanelNode/RowNode/ColNode layout tree."""
    if width_cm <= 0 or max_iters < 1 or tol_mm < 0:
        raise ValueError("width_cm/max_iters must be positive and tol_mm non-negative")
    if len(margin_mm) != 4 or any(float(value) < 0 for value in margin_mm):
        raise ValueError("margin_mm must contain four non-negative values")
    _kind(root)
    panels = _descendant_panels(root)
    if not panels:
        raise ValueError("layout root must contain at least one PanelNode")
    if any(not _children(group) for group in _walk_groups(root)):
        raise ValueError("RowNode and ColNode containers must contain at least one child")
    if profile is None:
        from .figure_style import load_style_profile
        profile = load_style_profile()
    typography = _value(profile, "typography", {}) or {}
    disable_layout = getattr(fig, "set_layout_engine", None)
    if callable(disable_layout):
        disable_layout(None)

    fw = float(width_cm) * 10.0
    ml, mr, mt, mb = map(float, margin_mm)
    panel_labels = getattr(fig, "_layout_solver_labels", None)
    if panel_labels is None:
        panel_labels = {}
        setattr(fig, "_layout_solver_labels", panel_labels)
    group_labels = getattr(fig, "_layout_solver_group_labels", None)
    if group_labels is None:
        group_labels = {}
        setattr(fig, "_layout_solver_group_labels", group_labels)

    previous: dict[int, tuple[float, float, float, float]] | None = None
    converged, max_delta = False, math.inf
    measures: dict[int, _PanelMeasure] = {}
    labels: dict[int, float] = {}
    group_heights: dict[int, float] = {}
    fh, iteration = max(30.0, fw * 0.45), 0

    for iteration in range(1, max_iters + 1):
        measures = _measure(fig, panels)
        for panel in panels:
            panel_id = _value(panel, "panel_id")
            if panel_id is not None:
                _set_panel_label_artist(fig, panel_labels, id(panel), panel_id, typography)
        for group in _walk_groups(root):
            group_id = _value(group, "panel_id")
            if group_id is not None:
                _set_panel_label_artist(fig, group_labels, id(group), group_id, typography)
        if panel_labels or group_labels:
            fig.canvas.draw()
        renderer = fig.canvas.get_renderer()
        labels = {key: artist.get_window_extent(renderer).height * 25.4 / fig.dpi
                  for key, artist in panel_labels.items()}
        group_heights = {key: artist.get_window_extent(renderer).height * 25.4 / fig.dpi
                         for key, artist in group_labels.items()}

        available_width = fw - ml - mr
        root_h = _node_core_height(root, available_width, measures, fig, renderer, 0,
                                   labels, group_heights, min_row_core_mm, max_row_core_mm)
        top_pad = _node_top_pad(root, measures, fig, renderer, labels, group_heights)
        bottom_pad = _node_bottom_pad(root, measures, fig, renderer, labels, group_heights)
        fh = mt + top_pad + root_h + bottom_pad + mb
        if fh <= 0:
            raise ValueError("computed figure height must be positive")
        fig.set_size_inches(fw / 25.4, fh / 25.4, forward=True)

        core_boxes: dict[int, tuple[float, float, float, float]] = {}
        core_top = fh - mt - top_pad
        _place_node(fig, root, ml, core_top, available_width, root_h, measures, core_boxes,
                    panel_labels, group_labels, fw, fh, ml, renderer, labels, group_heights,
                    0, None, min_row_core_mm, max_row_core_mm)
        fig.canvas.draw()
        positions = {}
        for ax in fig.axes:
            x0, y0, w, h = ax.get_position().bounds
            positions[id(ax)] = (x0 * fw, y0 * fh, (x0 + w) * fw, (y0 + h) * fh)
        if previous is not None:
            max_delta = max((max(abs(a - b) for a, b in zip(positions[key], previous[key]))
                             for key in positions if key in previous), default=0.0)
            if max_delta < tol_mm:
                converged = True
                break
        previous = positions

    fig.canvas.draw()
    renderer = fig.canvas.get_renderer()
    measures = _measure(fig, panels)
    all_boxes = []
    for ax in fig.axes:
        if getattr(ax, "get_visible", lambda: True)():
            try:
                box = _bbox_mm(fig, ax.get_tightbbox(renderer))
            except Exception:
                box = None
            if box is not None:
                all_boxes.append(box)
    for legend in getattr(fig, "legends", ()):
        if getattr(legend, "get_visible", lambda: True)():
            all_boxes.append(_bbox_mm(fig, legend.get_window_extent(renderer)))
    for panel in panels:
        legend = measures[id(panel)].legend
        if legend is not None and getattr(legend, "get_visible", lambda: True)():
            all_boxes.append(_bbox_mm(fig, legend.get_window_extent(renderer)))
    for artist in fig.texts:
        if getattr(artist, "get_visible", lambda: True)():
            all_boxes.append(_bbox_mm(fig, artist.get_window_extent(renderer)))
    bounds = _bbox_mm(fig, fig.bbox)
    in_bounds = all(
        box[0] >= -1e-6 and box[1] >= -1e-6 and
        box[2] <= bounds[2] + 1e-6 and box[3] <= bounds[3] + 1e-6
        for box in all_boxes if box is not None
    )

    leaf_boxes = []
    for panel in panels:
        item = measures[id(panel)]
        box = _total_box(fig, item, renderer)
        label = panel_labels.get(id(panel))
        if label is not None:
            box = _union((box, _bbox_mm(fig, label.get_window_extent(renderer)))) or box
        leaf_boxes.append(box)
    overlaps = sum(int(_intersection(leaf_boxes[i], leaf_boxes[j]))
                   for i in range(len(leaf_boxes)) for j in range(i + 1, len(leaf_boxes)))
    core_area = 0.0
    for panel in panels:
        box = _bbox_mm(fig, _value(panel, "ax").get_window_extent(renderer))
        if box is not None:
            core_area += max(0.0, box[2] - box[0]) * max(0.0, box[3] - box[1])
    return {
        "converged": bool(converged),
        "iterations": int(iteration),
        "canvas_cm": [float(width_cm), float(fh / 10.0)],
        "canvas_mm": {"width": float(fw), "height": float(fh)},
        "fill_efficiency": float(core_area / (fw * fh)) if fw * fh else 0.0,
        "max_delta_mm": float(max_delta if math.isfinite(max_delta) else 0.0),
        "in_bounds": bool(in_bounds),
        "sibling_overlaps": int(overlaps),
    }


__all__ = ["PanelNode", "RowNode", "ColNode", "solve_figure_layout"]

