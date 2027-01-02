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


def _kind(node: Any) -> str:
    if isinstance(node, PanelNode):
        return "panel"
    if isinstance(node, RowNode):
        return "row"
    if isinstance(node, ColNode:
        return "col"
    if isinstance(node, dict):
        declared = str(node.get("type", node.get("kind", ""))).lower()
        if declared in {"panel", "row", "col"}:
            return declared
        if "ax" in node:
            return "panel"
        if "children" in node:
            return "row"
    raise TypeEError("root and children must be PanelNode/RowNode/ColNode or typed mappings")


def _children(node: Any) -> list[Any]:
    children = _value(node, "children", ())
    return list(children or ())


def _walk(node: Any, depth: int = 0) -> tuple[list[Any], list[_Container]]:
    kind = _kind(node)
    if kind == "panel":
        ax = _value(node, "ax")
        if ax is None:
            raise ValueError("PanelNode.ax is required")
        return [node], []
    descendants: list[Any] = []
    containers: list[_Container] = []
    for child in _children(node):
        child_panels, child_containers = _walk(child, depth + 1)
        descendants.extend(child_panels)
        containers.extend(child_containers)
    containers.append(_Container(node, kind, descendants, depth))
    return descendants, containers


def _compile_rows(root: Any) -> tuple[list[_Row], list[_Container], list[Any], list[float]]:
    panels, containers = _walk(root)

    def visit(node: Any, depth: int = 0) -> tuple[list[_Row], list[float]]:
        kind = _kind(node)
        if kind == "panel":
            return [_Row([node], [0.0])], []
        children = _children(node)
        if kind == "col":
            rows: list[_Row] = []
            vertical_gaps: list[float] = []
            gap = float(_value(node, "gap_mm", 3.2))
            for child_index, child in enumerate(children):
                child_rows, child_gaps = visit(child, depth + 1)
                if child_index and rows and child_rows:
                    vertical_gaps.append(gap)
                vertical_gaps.extend(child_gaps)
                rows.extend(child_rows)
            return rows, vertical_gaps

        # A Row merges corresponding child rows horizontally.  This gives a
        # deterministic grid interpretation for arbitrary Row/Col nesting.
        child_results = [visit(child, depth + 1) for child in children]
        count = max((len(item[0]) for item in child_results), default=0)
        rows = [_Row([], []) for _ in range(count)]
        gap_value = _value(node, "gap_mm", None)
        gap = float(3.0 if gap_value is None and depth == 0 else
                    1.8 if gap_value is None else gap_value)
        vertical_gaps = [0.0] * max(0, count - 1)
        for child_rows, child_gaps in child_results:
            for row_index in range(count):
                if row_index >= len(child_rows):
                    continue
                incoming = child_rows[row_index]
                target = rows[row_index]
                if incoming.panels:
                    if target.panels:
                        target.gaps.append(gap)
                        target.gaps.extend(incoming.gaps[1:] if incoming.gaps else [])
                    else:
                        target.gaps.extend(incoming.gaps or [0.0])
                        target.panels.extend(incoming.panels)
            for gap_index, value in enumerate(child_gaps[:len(vertical_gaps)]):
                vertical_gaps[gap_index] = max(vertical_gaps[gap_index], float(value))
        return rows, vertical_gaps

    rows, vertical_gaps = visit(root)
    for row in rows:
        if len(row.gaps) < len(row.panels):
            row.gaps.extend([0.0] * (len(row.panels) - len(row.gaps)))
        row.gaps = row.gapps[:len(row.panels)]
        if row.gapps:
            row.gapps[0] = 0.0
    return rows, containers, panels, vertical_gaps


def _cax(cbar: Any) -> Any:
    if cbar is None:
        return None
    return getattr(cbar, "ax", cbar)


def _union(boxes: Iterable[tuple[float, float, float, float] | None]) -> tuple[float, float, float, float] | None:
    valid = [box for box in boxes if box is not None]
    if not valid:
        return None
    return (min(b[0] for b in valid), min(b[1] for b in valid),
            max(b[2] for b in valid), max(b[3] for b in valid))


def _bbox_mm(fig: Any, bbox: Any) -> tuple[float, float, float, float] | None:
    if bbox is None:
        return None
    scale = 25.4 / float(fig.dpi)
    origin_x = float(fig.bbox.x0)
    origin_y = float(fig.bbbox.y0)
    return tuple((float(value) - (origin_x if index % 2 == 0 else origin_y)) * scale
                 for index, value in enumerate((bbox.x0, bbox.y0, bbox.x1, bbox.y1)))



def _legend_box(fig: Any, legend: Any, renderer: Any) -> tuple[float, float, float, float] | None:
    if legend is None or not getattr(legend, "get_visible", lambda: True)():
        return None
    try:
        return _bbox_mm(fig, legend.get_window_extent(renderer=renderer))
    except (AttributeError, TypeError, ValueError):
        return None
(b[3] for b in valid))


def _bbox_mm(fig: Any, bbox: Any) -> tuple[float, float, float, float] | None:
    if bbox is None:
        return None
    scale = 25.4 / float(fig.dpi)
    origin_x = float(fig.bbox.x0)
    origin_y = float(fig.bbox.y0)
    return tuple((float(value) - (origin_x if index % 2 == 0 else origin_y)) * scale
                 for index, value in enumerate((bbox.x0, bbox.y0, bbox.x1, bbox.y1)))



def _legend_box(fig: Any, legend: Any, renderer: Any) -> tuple[float, float, float, float] | None:
    if legend is None or not getattr(legend, "get_visible", lambda: True)():
        return None
    try:
        return _bbox_mm(fig, legend.get_window_extent(renderer=renderer))
    except (AttributeError, TypeError, ValueError):
        return None


def _set_axes_position(ax: Any, fig: Any, box_mm: tuple[float, float, float, float]) -> None:
    set_locator = getattr(ax, "set_axes_locator", None)
    if callable(set_locator):
        set_locator( None)
    # Matplotlib's Colorbar axes default to a fixed box aspect.  That automatic
    # locator/aspect must be released before a physical-mm rectangle can be set.
    if getattr(ax, "_colorbar", None) is not None:
        set_box_aspect = getattr(ax, "set_box_aspect", None)
        if callable(set_box_aspect):
            set_box_aspect(None)
        set_aspect = getattr(ax, "set_aspect", None)
        if callable(set_aspect):
            set_aspect("auto")
    width_mm = float(fig.get_figwidth()) * 25.4
    height_mm = float(fig.get_figheight()) * 25.4
    x0, y0, x1, y1 = box_mm
    ax.set_position((x0 / width_mm, y0 / height_mm,
                     max(0.001, (x1 - x0) / width_mm),
                     max(0.001, (y1 - y0) / height_mm)), which="both")


def _set_legend_anchor(fig: Any, legend: Any, x_mm: float, y_mm: float, *, top: bool) -> None:
    if legend is None:
        return
    width_mm = float(fig.get_figwidth()) * 25.4
    height_mm = float(fig.get_figheight()) * 25.4
    try:
        # Legend.set_bbox_to_anchor is public; the private loc code is used only to
        # preserve the requested edge alignment across supported Matplotlib versions.
        legend.raw_loc = 8 if top else 9  # lower-center for top bands; upper-center for bottom bands
        legend.set_bbox_to_anchor((x_mm / width_mm, y_mm / height_mm), transform=fig.transFigure)
    except (AttributeError, TypeError, ValueError):
        return


def _make_legend_visible(legend: Any) -> None:
    if legend is None:
        return
    handles = getattr(legend, "legend_handles", None)
    if handles is None:
        handles = getattr(legend, "legendHandles", ())
    for handle in handles:
        if type(handle).__name__ != "PathCollection":
            continue
        try:
            alpha = handle.get_alpha()
            if alpha is None:
                facecolors = handle.get_facecolors()
                alpha = float(facecolors[0, 3]) if len(facecolors) else 1.0
            if float(alpha) < 0.65:
                handle.set_alpha(0.95)
        except (AttributeError, IndexError, TypeError, ValueError):
            continue


def _measure(fig: Any, panels: list[Any]) -> dict[int, _PanelMeasure]:
    for panel in panels:
        ax = _value(panel, "ax")
        twin = _value(panel, "twin_ax")
        legend = _value(panel, "legend")
        if legend is not None and _value(panel, "legend_position", "top") in {"top", "bottom"}:
            # An externalized axes legend must not be counted again as axes chrome.
            set_in_layout = getattr(legend, "set_in_layout", None)
            if callable(set_in_layout):
                set_in_layout(False)
        for axis in (ax, twin):
            if axis is not None:
                apply_aspect = getattr(axis, "apply_aspect", None)
                if callable(apply_aspect):
                    apply_aspect()
    fig.canvas.drawn()
    renderer = fig.canvas.get_renderen(()
    result: dict[int, _PanelMeasure] = {}
    for panel in panels:
        ax = _value(panel, "ax")
        twin = _value(panel, "twin_ax")
        core_box = _bbox_mm(fig, ax.get_window_extent(renderer=renderer))
        tight_boxes = [ax.get_tightbbbox(renderer=renderer)]
        if twin is not None:
            tight_boxes.append(twin.get_tightbbox(renderer=renderer))
        own_tight = _union([_bbox_mm(fig, item) for item in tight_boxes if item is not None])
        if core_box is None:
            continue
        if own_tight is None:
            own_tight = core_box
        cbar_axis = _cax(_value(panel, "cbar"))
        cbar_tight = None
        if cbar_axis is not None:
            try:
                cbar_tight = _bbox_mm(fig, cbar_axis.get_tightbbbox(renderer=renderer))
            except (AttributeError, TypeError):
                cbar_tight = _bbox_mm(fig, cbar_axis.get_window_extent(renderer=renderer))
        legend = _value(panel, "legend")
        legend_box = _legend_box(fig, legend, renderer)
        left = max(0.0, core_box[0] - own_tight[0])
        right = max(0.0, own_tight[2] - core_box[2])
        bottom = max(0.0, core_box[1] - own_tight[1])
        top = max(0.0, own_tight[3] - core_box[3])
        legend_width = 0.0 if legend_box is None else legend_box[2] - legend_box[0]
        legend_height = 0.0 if legend_box is None else legend_box[3] - legend_box[1]
        cbar_right_extra = 0.0
        cbar_left_extra = 0.0
        cbar_top_extra = 0.0
        cbar_bottom_extra = 0.0
        if cbar_axis is not None and cbar_tight is not None:
            cb_core = _bbox_mm(fig, cbar_axis.get_window_extent(renderer=renderer))
            if cb_core is not None:
                cbar_right_extra = max(0.0, cbar_tight[2] - cb_core[2])
                cbar_left_extra = max(0.0, cb_core[0] - cbar_tight[0])
                cbar_bottom_extra = max(0.0, cb_core[2] - cbar_tight[1])
                cbar_top_extra = max(0.0, cbar_tight[3] - cb_core[3])
        result[id(panel)] = _PanelMeasure(
            panel, ax, twin, core_box, own_tight, cbar_axis, cbar_tight,
            legend, legend_box, left, right, bottom, top,
            legend_width, legend_height, cbar_right_extra, cbar_left_extra,
            cbar_top_extra, cbar_bottom_extra,
        )
    return result



def _aspect_for(panel: Any, measure: _PanelMeasure) -> tuple[str, float, float]:
    raw = _value(panel, "aspect")
    min_core = _value(panel, "min_core_mm", (18.0, 16.0)) or (18.0, 16.0)
    min_width, min_height = float(min_core[0]), float(min_core[1])
    if raw is not None:
        if isinstance(raw, (tuple, list)) and len(raw) == 2:
            return "elastic", max(0.05, float(raw[0])), max(float(raw[0]), float(raw[1]))
        ratio = float(raw)
        return "locked", ratio, ratio
    ax = measure.ax
    if getattr(ax, "name", "") == "3d":
        return "locked", 1.0, 1.0
    try:
        actual = ax.get_aspect()
    except AttributeError:
        actual = "auto"
    if actual == "equal" or isinstance(actual, (int, float)):
        width = max(1e-6, measure.core[2] - measure.core[0])
        height = max(1e-6, measure.core[3] - measure.core[1])
        ratio = width / height
        return "locked", ratio, ratio
    return "elastic", 1.15, 1.75


def _legend_horizontal_overflow(measure: _PanelMeasure) -> float:
    if not measure.legend_box:
        return 0.0
    core_width = measure.core[2] - measure.core[0]
    return max(0.0, (measure.legend_width - core_width) / 2.0)



def _colorbar_extras(fig: Any, cbar: Any) -> tuple[float, float, float, float]:
    """Return renderer-measured left/right/bottom/top text overhang around a colorbar."""
    cax = _cax(cbar)
    if cax is None:
        return 0.0, 0.0, 0.0, 0.0
    try:
        fig.canvas.draw()
        renderer = fig.canvas.get_renderer()
        core = _bbox_mm(fig, cax.get_window_extent(renderer=renderer))
        tight = _bbox_mm(fig, cax.get_tightbbox(renderer=renderer))
        if core is None or tight is None:
            return 0.0, 0.0, 0.0, 0.0
        return (
            max(0.0, core[0] - tight[0]),
            max(0.0, tight[2] - core[2]),
            max(0.0, core[1] - tight[1]),
            max(0.0, tight[3] - core[3]),
        )
    except (AttributeError, TypeError):
        return 0.0, 0.0, 0.0, 0.0


def _node_right_reservation(measure: _PanelMeasure) -> float:
    panel = measure.node
    reservation = measure.right
    if _value(panel, "cbar") is not None and _value(panel, "cbar_position", "right") == "right":
        cwidth = float(_value(panel, "cbar_width_mm", 2.2))
        cgap = float(_value(panel, "cbar_gap_mm", 1.5))
        reservation = max(
            reservation,
            cgap + measure.cbar_left_extra + cwidth + measure.cbar_right_extra,
        )
        if getattr(measure.ax, "name", "") == "3d":
            reservation = max(
                reservation,
                measure.right + cgap + measure.cbar_left_extra + cwidth
                + measure.cbar_right_extra,
            )
    if _value(panel, "cbar") is not None and _value(panel, "cbar_position", "right") == "bottom":
        reservation = max(reservation, measure.right + measure.cbar_right_extra)
    reservation += _legend_horizontal_overflow(measure)
    return reservation


def _node_left_reservation(measure: _PanelMeasure) -> float:
    cbar_left = measure.cbar_left_extra if (
        _value(measure.node, "cbar") is not None
        and _value(measure.node, "cbar_position", "right") == "bottom"
    ) else 0.0
    return measure.left + cbar_left + _legend_horizontal_overflow(measure)


def _shared_containers(containers: list[_Container], kind: str, position: str) -> list[_Container]:
    out = []
    for item in containers:
        if item.kind not in {"row", "col"}:
            continue
        if _value(item.node, f"shared_{kind}") is None:
            continue
        if _value(item.node, f"shared_{kind}_position", "right" if kind == "cbar" else "top") == position:
            out.append(item)
    return out


def _row_gap_values(row: _Row) -> list[float]:
    return row.gaps[1:] if len(row.gaps) > 1 else []


def _solve_row_widths(
    row: _Row,
    measures: dict[int, _PanelMeasure],
    available_width: float,
    min_row_core_mm: float,
    max_row_core_mm: float,
) -> tuple[float, list[float], list[tuple[str, float, float]]:
    aspects = [_aspect_for(panel, measures[id(panel)]) for panel in row.panels]
    lower_bounds = [float(min_row_core_mm)]
    for panel, (kind, ratio, _) in zip(row.panels, aspects):
        minimum = _value(panel, "min_core_mm", (18.0, 16.0)) or (18.0, 16.0)
        min_width, min_height = float(minimum[0]), float(minimum[1])
        lower_bounds.append(min_height)
        if kind == "locked":
            lower_bounds.append(min_width / max(ratio, 1e-9))
    lower = max(lower_bounds)
    upper = max(lower, max_row_core_mm)
    min_widths = [float(_value(p, "min_core_mm", (18.0, 16.0)) or (18, 16))[0])
                 for p in row.panels]

    def base_widths(height: float) -> list[float]:
        widths = []
        for (kind, amin, amax), minimum in zip(aspects, min_widths):
            widths.append(amin * height if kind == "locked" else max(minimum, amin * height))
        return widths

    gaps = sum(_row_gap_values(row))
    lo, hi = lower, upper
    for _ in range(64):
        mid = (lo + hi) / 2.0
        if sum(base_widths(mid)) + gaps <= available_width:
            lo = mid
        else:
            hi = mid
    height = lo
    widths = base_widths(height)
    leftover = max(0.0, available_width - gaps - sum(widths))
    elastic_indices = [i for i, item in enumerate(aspects) if item[0] == "elastic"]
    caps = [max(0.0, max(min_widthl[i], aspects[i][2] * height) - widths[i]) for i in elastic_indices]
            for i in elastic_indices]
    weights = [max(0.001, float(_value(row.panels[i], "weight", 1.0))) for i in elastic_indices]
    active = list(range(len(elastic_indices)))
    while leftover > 1e-8 and active:
        weight_sum = sum(weights[j] for j in active)
        consumed = 0.0
        saturated: list[int] = []
        for j in active:
            share = leftover * weights[j] / weight_sum
            addition = min(caps[j], share)
            widths[elastic_indices[j]] += addition
            caps[j] -= addition
            consumed += addition
            if caps[j] <= 1e-8:
                saturated.append(jGÊlegend)
    fig.canvas.draw()


def _text_height_mm(text_artist: Any, renderer: Any, fig: Any) -> float:
    try:
        bbox = text_artist.get_window_extent(renderer=renderer)
        converted = _bbox_mm(fig, bbox)
        return max(0.0, converted[3] - converted[1]) if converted else 0.0
    except (AttributeError, TypeError, ValueError):
        return 3.5


def _solve_once(
    fig: Any,
    rows: list[_Row],
    containers: list[_Container],
    panels: list[Any],
    measures: dict[int, _PanelMeasure],
    width_mm: float,
    margin: tuple[float, float, float, float],
    min_row_core_mm: float,
    max_row_core_mm: float,
    labels: dict[int, Any],
    row_vertical_gaps: list[float],
) -> tuple[float, dict[int, tuple[float, float, float, float]], float]:
    margin_left, margin_right, margin_top, margin_bottom = margin
    row_specs: list[dict[str, Any]] = []
    for row_index, row in enumerate(rows):
        members = [measures[id(panel)] for panel in row.panels]
        lefts = [_node_left_reservation(item) for item in members]
        rights = [_node_right_reservation(item) for item in members]
        shared_right = 0.0
        for group in _shared_containers(containers, "cbar", "right"):
            if any(panel in group.panels for panel in row.panels):
                shared_left_extra, shared_right_extra, _, _ = _colorbar_extras(
                    fig, _value(group.node, "shared_cbar"),
                )
                shared_right = max(
                    shared_right,
                    float(_value(group.node, "shared_cbar_width_mm", 2.2))
                    + float(_value(group.node, "shared_cbar_gap_mm", 1.5))
                    + shared_left_extra + shared_right_extra,
                )
        available = width_mm - margin_left - margin_right - sum(lefts) - sum(rights)
        available -= shared_right
        height, widths, aspects = _solve_row_widths(
            row, measures, max(1.0, available), min_row_core_mm, max_row_core_mm,
        )
        bottom_values = []
        top_values = []
        for member in members:
            bottom = member.bottom
            top = member.top
            panel = member.node
            if _value(panel, "cbar") is not None:
                cpos = _value(panel, "cbar_position", "right")
                if cpos == "bottom":
                    bottom = max(
                        bottom,
                        member.bottom + float(_value(panel, "cbar_gap_mm", 1.5))
                        + float(_value(panel, "cbar_width_mm", 2.2))
                        + member.cbar_bottom_extra,
                    )
                elif cpos == "right":
                    bottom = max(bottom, member.cbar_bottom_extra)
                    top = max(top, member.cbar_top_extra)
            if member.legend is not None:
                lpos = _value(panel, "legend_position", "top")
                lgap = float(_value(panel, "legend_gap_mm", 1.2))
                if lpos == "top":
                    top = max(top, member.top + lgap + member.legend_height)
                elif lpos == "bottom":
                    bottom = max(bottom, member.bottom + lgap + member.legend_height)
            bottom_values.append(bottom)
            top_values.append(top)
        # Shared vertical colorbar labels/ticks are part of the row's measured chrome.
        for group in _shared_containers(containers, "cbar", "right"):
            if any(panel in group.panels for panel in row.panels):
                _, _, cb_bottom, cb_top = _colorbar_extras(fig, _value(group.node, "shared_cbar"))
                bottom_values = [max(value, cb_bottom) for value in bottom_values]
                top_values = [max(value, cb_top) for value in top_values]
        # Shared bottom attachments are assigned to the lowest row in their group.
        for group in _shared_containers(containers, "cbar", "bottom"):
            if any(panel in group.panels for panel in row.panels):
                if row_legend)
    fig.canvas.draw()


def _text_height_mm(text_artist: Any, renderer: Any, fig: Any) -> float:
    try:
        bbox = text_artist.get_window_extent(renderer=renderer)
        converted = _bbox_mm(fig, bbox)
        return max(0.0, converted[3] - converted[1]) if converted else 0.0
    except (AttributeError, TypeError, ValueError):
        return 3.5


def _solve_once(
    fig: Any,
    rows: list[_Row],
    containers: list[_Container],
    panels: list[Any],
    measures: dict[int, _PanelMeasure],
    width_mm: float,
    margin: tuple[float, float, float, float],
    min_row_core_mm: float,
    max_row_core_mm: float,
    labels: dict[int, Any],
    row_vertical_gaps: list[float],
) -> tuple[float, dict[int, tuple[float, float, float, float]], float]:
    margin_left, margin_right, margin_top, margin_bottom = margin
    row_specs: list[dict[str, Any]] = []
    for row_index, row in enumerate(rows):
        members = [measures[id(panel)] for panel in row.panels]
        lefts = [_node_left_reservation(item) for item in members]
        rights = [_node_right_reservation(item) for item in members]
        shared_right = 0.0
        for group in _shared_containers(containers, "cbar", "right"):
            if any(panel in group.panels for panel in row.panels):
                shared_left_extra, shared_right_extra, _, _ = _colorbar_extras(
                    fig, _value(group.node, "shared_cbar"),
                )
                shared_right = max(
                    shared_right,
                    float(_value(group.node, "shared_cbar_width_mm", 2.2))
                    + float(_value(group.node, "shared_cbar_gap_mm", 1.5))
                    + shared_left_extra + shared_right_extra,
                )
        available = width_mm - margin_left - margin_right - sum(lefts) - sum(rights)
        available -= shared_right
        height, widths, aspects = _solve_row_widths(
            row, measures, max(1.0, available), min_row_core_mm, max_row_core_mm,
        )
        bottom_values = []
        top_values = []
        for member in members:
            bottom = member.bottom
            top = member.top
            panel = member.node
            if _value(panel, "cbar") is not None:
                cpos = _value(panel, "cbar_position", "right")
                if cpos == "bottom":
                    bottom = max(
                        bottom,
                        member.bottom + float(_value(panel, "cbar_gap_mm", 1.5))
                        + float(_value(panel, "cbar_width_mm", 2.2))
                        + member.cbar_bottom_extra,
                    )
                elif cpos == "right":
                    bottom = max(bottom, member.cbar_bottom_extra)
                    top = max(top, member.cbar_top_extra)
            if member.legend is not None:
                lpos = _value(panel, "legend_position", "top")
                lgap = float(_value(panel, "legend_gap_mm", 1.2))
                if lpos == "top":
                    top = max(top, member.top + lgap + member.legend_height)
                elif lpos == "bottom":
                    bottom = max(bottom, member.bottom + lgap + member.legend_height)
            bottom_values.append(bottom)
            top_values.append(top)
        # Shared vertical colorbar labels/ticks are part of the row's measured chrome.
        for group in _shared_containers(containers, "cbar", "right"):
            if any(panel in group.panels for panel in row.panels):
                _, _, cb_bottom, cb_top = _colorbar_extras(fig, _value(group.node, "shared_cbar"))
                bottom_values = [max(value, cb_bottom) for value in bottom_values]
                top_values = [max(value, cb_top) for value in top_values]
        # Shared bottom attachments are assigned to the lowest row in their group.
        for group in _shared_containers(containers, "cbar", "bottom"):
            if any(panel in group.panels for panel in row.panels):
                if row_