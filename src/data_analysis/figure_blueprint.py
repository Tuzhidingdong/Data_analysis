"""Information-budgeted, physical-millimetre figure planning and construction.

The planner is deliberately independent of Matplotlib. Rendering dependencies are
loaded only by :func:\`build_figure_from_blueprint\` and the legend helper.
"""
from __future__ import annotations

from dataclasses import dataclass, fields
import copy
import math
from collections.abc import Mapping, Sequence
from typing import Any


_PT_MM = 0.35278
_CHAR_WIDTH = 0.56
_DEFAULT_MARGIN = (1.8, 1.8, 1.8, 1.8)


@dataclass(frozen=True)
class PanelSpec:
    """A leaf axes declaration; aspect is width divided by height."""

    panel_id: str | None = None
    aspect: float | tuple[float, float] = (1.15, 1.65)
    info_weight: float = 1.0
    min_core_mm: tuple[float, float] = (22.0, 18.0)
    x_ticks: Sequence[str] | int = 0
    y_ticks: Sequence[str] | int = 0
    x_label: str = ""
    y_label: str = ""
    right_y_label: str = ""
    right_y_ticks: Sequence[str] | int = 0
    title: str = ""
    legend_items: Sequence[str] = ()
    legend_position: str = "top"
    colorbar: dict[str, Any] | None = None
    projection: str | None = None
    equal_mm_coords: bool = False
    categorical_x: bool = False
    categorical_y: bool = False


@dataclass(frozen=True)
class RowSpec:
    """A horizontal recursive container."""

    children: Sequence[Any]
    gap_mm: float | None = None
    align: str = "equal_core_height"
    panel_id: str | None = None
    shared_legend: Sequence[str] = ()
    shared_colorbar: dict[str, Any] | None = None


@dataclass(frozen=True)
class ColSpec:
    """A vertical recursive container with equal child slot widths."""

    children: Sequence[Any]
    gap_mm: float = 3.2
    panel_id: str | None = None
    shared_legend: Sequence[str] = ()
    shared_colorbar: dict[str, Any] | None = None


def _plain(spec: Any) -> dict[str, Any]:
    if isinstance(spec, Mapping):
        return dict(spec)
    if hasattr(spec, "__dataclass_fields__"):
        return {item.name: getattr(spec, item.name) for item in fields(spec)}
    raise TypeError("figure blueprint nodes must be mappings or dataclass instances")


def _is_container(spec: Any, data: Mapping[str, Any] | None = None) -> str | None:
    if isinstance(spec, RowSpec):
        return "row"
    if isinstance(spec, ColSpec):
        return "col"
    payload = data if data is not None else _plain(spec)
    kind = str(payload.get("type", payload.get("kind", ""))).casefold()
    if kind in {"row", "rowspec"}:
        return "row"
    if kind in {"col", "column", "colspec"}:
        return "col"
    if "children" in payload:
        return str(payload.get("layout", "row")).casefold() if payload.get(
            "layout"
        ) in {"row", "col"} else "row"
    return None


def _labels(value: Any) -> list[str]:
    if isinstance(value, int):
        return ["" for _ in range(max(0, value))]
    if value is None:
        return []
    if isinstance(value, str):
        return [value] if value else []
    return [str(item) for item in value]


def _tick_stats(value: Any, char_mm: float) -> tuple[int, float, float]:
    labels = _labels(value)
    if isinstance(value, int):
        max_chars = 2 if value else 0
        total = value * max_chars * char_mm
    else:
        max_chars = max((len(item) for item in labels), default=0)
        total = sum(max(1, len(item)) * char_mm for item in labels)
    return len(labels), max_chars * char_mm, total + max(0, len(labels) - 1) * 1.0


def _legend_layout(items: Sequence[str], available_mm: float, font_mm: float) -> tuple[int, int, float]:
    labels = [str(item) for item in items]
    if not labels:
        return 0, 0, 0.0
    widths = [max(font_mm * 2.2, len(item) * font_mm * _CHAR_WIDTH + 6.0) for item in labels]
    candidates: list[tuple[int, float, int]] = []
    for columns in range(1, len(labels) + 1):
        column_widths = [
            max(widths[index::columns], default=0.0)
            for index in range(columns)
        ]
        total_width = sum(column_widths) + (columns - 1) * 2.2
        rows = math.ceil(len(labels) / columns)
        if total_width <= max(available_mm, max(widths)):
            candidates.append((rows, total_width, columns))
    if candidates:
        rows, _, columns = min(candidates)
    else:
        columns, rows = 1, len(labels)
    row_height = max(2.8, font_mm * 1.45)
    return columns, rows, rows * row_height + 1.2


def _colorbar_chrome(colorbar: Mapping[str, Any] | None, tick_mm: float, body_mm: float):
    if not colorbar:
        return (0.0, 0.0, 0.0, 0.0)
    position = str(colorbar.get("position", "right")).casefold()
    tick_count, tick_max, _ = _tick_stats(colorbar.get("ticks", 0), tick_mm * _CHAR_WIDTH)
    if position == "right":
        return (0.0, 1.5 + 2.2 + (tick_max if tick_count else 0.0) + (
            body_mm * 1.5 if colorbar.get("label") else 0.0
        ), 0.0, 0.0)
    if position == "bottom":
        return (0.0, 0.0, 0.0, 1.5 + 2.2 + (tick_mm * 1.7 if tick_count else 0.0) + (
            body_mm * 1.8 if colorbar.get("label") else 0.0
        ))
    raise ValueError("colorbar position must be 'right' or 'bottom'")


def _measure(
    spec: Any,
    profile: Mapping[str, Any],
    path: str,
    canvas_width_mm: float,
    parent_kind: str | None = None,
):
    data = _plain(spec)
    kind = _is_container(spec, data)
    typography = profile.get("typography", {})
    body_pt = float(typography.get("body_pt", 7.0))
    tick_pt = float(typography.get("tick_pt", 8.0))
    legend_pt = float(typography.get("legend_pt", 8.0))
    body_mm = body_pt * _PT_MM
    tick_mm = tick_pt * _PT_MM
    legend_mm = legend_pt * _PT_MM
    panel_pt = float(typography.get("panel_label_pt", 11.0))
    label_band = panel_pt * _PT_MM + 1.2 if data.get("panel_id") else 0.0

    if kind:
        if kind == "row" and data.get("align", "equal_core_height") != "equal_core_height":
            raise ValueError("RowSpec align must be equal_core_height")
        children_spec = list(data.get("children", ()))
        if not children_spec:
            raise ValueError(f"{path} must contain at least one child")
        gap_value = data.get("gap_mm")
        default_gap = 2.0 if kind == "row" and parent_kind == "row" else 3.2
        gap = float(default_gap if gap_value is None else gap_value)
        if not math.isfinite(gap) or gap < 0:
            raise ValueError("container gap_mm must be finite and non-negative")
        children = [
            _measure(child, profile, f"{path}/{index}", canvas_width_mm, kind)
            for index, child in enumerate(children_spec)
        ]
        shared_legend = [str(item) for item in data.get("shared_legend", ())]
        ncol, nrows, legend_height = _legend_layout(
            shared_legend, canvas_width_mm, legend_mm
        )
        cb = data.get("shared_colorbar")
        cb_chrome = _colorbar_chrome(cb, tick_mm, body_mm)
        left = cb_chrome[0]
        right = cb_chrome[1]
        top = legend_height
        bottom = cb_chrome[3]
        if kind == "row":
            min_w = left + right + sum(item["min_width"] for item in children) + (
                len(children) - 1
            ) * gap
            min_h = max(item["min_height"] for item in children) + top + bottom
            ratio = sum(item["ratio"] for item in children)
        else:
            min_w = left + right + max(item["min_width"] for item in children)
            min_h = sum(item["min_height"] for item in children) + (
                len(children) - 1
            ) * gap + top + bottom
            ratio = 1.0 / max(
                1e-12, sum(1.0 / max(item["ratio"], 1e-12) for item in children)
            )
        return {
            "kind": kind,
            "data": data,
            "path": path,
            "children": children,
            "gap": gap,
            "chrome": (left, right, top, bottom),
            "label_band": label_band,
            "legend_items": shared_legend,
            "legend_ncol": ncol,
            "legend_nrows": nrows,
            "legend_height": legend_height,
            "colorbar": dict(cb) if cb else None,
            "min_width": min_w,
            "min_height": min_h,
            "ratio": ratio,
        }

    aspect = data.get("aspect", (1.15, 1.65))
    if isinstance(aspect, (tuple, list)):
        if len(aspect) != 2:
            raise ValueError(f"{path}.aspect must be a float or a two-value interval")
        amin, amax = float(aspect[0]), float(aspect[1])
        if not (math.isfinite(amin) and math.isfinite(amax) and 0 < amin <= amax):
            raise ValueError(f"{path}.aspect interval must be finite, positive and ordered")
        ratio = (amin + amax) / 2.0
        flexible = amax > amin
    else:
        ratio = float(aspect)
        amin = amax = ratio
        flexible = False
        if not math.isfinite(ratio) or ratio <= 0:
            raise ValueError(f"{path}.aspect must be finite and positive")
    info_weight = float(data.get("info_weight", 1.0))
    if not math.isfinite(info_weight) or info_weight <= 0:
        raise ValueError(f"{path}.info_weight must be finite and positive")
    min_core = data.get("min_core_mm", (22.0, 18.0))
    min_w, min_h = float(min_core[0]), float(min_core[1])
    if not (math.isfinite(min_w) and math.isfinite(min_h) and min_w > 0 and min_h > 0):
        raise ValueError(f"{path}.min_core_mm must contain two finite positive values")

    y_tick_count, y_tick_max, _ = _tick_stats(
        data.get("y_ticks", 0), tick_mm * _CHAR_WIDTH
    )
    right_tick_count, right_tick_max, _ = _tick_stats(
        data.get("right_y_ticks", 0), tick_mm * _CHAR_WIDTH
    )
    left = 1.6 + y_tick_max if y_tick_count or data.get("y_label") else 0.0
    if data.get("y_label"):
        left += body_mm * 1.8 + 1.2
    right_axis_chrome = (
        1.6 + right_tick_max if right_tick_count or data.get("right_y_label") else 0.0
    )
    if data.get("right_y_label"):
        right_axis_chrome += body_mm * 1.8 + 1.2
    if str(data.get("projection") or "").casefold() == "3d":
        left = max(left, 5.0)
        right_axis_chrome = max(right_axis_chrome, 12.5)
    right = right_axis_chrome

    tick_count, max_tick_w, total_tick_w = _tick_stats(
        data.get("x_ticks", 0), tick_mm * _CHAR_WIDTH
    )
    if not tick_count:
        tick_mode = "horizontal"
        tick_height = 1.0
    elif total_tick_w <= min_w * 0.88:
        tick_mode = "horizontal"
        tick_height = tick_mm * 1.8 + 1.0
    elif max_tick_w <= min_w * 0.52:
        tick_mode = "wrap"
        tick_height = tick_mm * 3.0 + 1.4
    else:
        tick_mode = "rotate_35"
        tick_height = max_tick_w * math.sin(math.radians(35.0)) + tick_mm * 1.7 + 1.2
    bottom = 1.6 + (tick_height if tick_count else 0.0)
    if data.get("x_label"):
        bottom += body_mm * 2.0 + 1.2
    if str(data.get("projection") or "").casefold() == "3d":
        bottom = max(bottom, 6.0)

    title_height = body_mm * 1.75 + 1.2 if data.get("title") else 0.0
    legend_items = [str(item) for item in data.get("legend_items", ())]
    legend_position = str(data.get("legend_position", "top")).casefold()
    if legend_position not in {"top", "inside", "none"}:
        raise ValueError(f"{path}.legend_position must be top, inside or none")
    ncol, nrows, legend_height = _legend_layout(legend_items, min_w, legend_mm)
    if legend_position != "top":
        legend_height = 0.0
    top = title_height + legend_height
    cb = data.get("colorbar")
    cb_chrome = _colorbar_chrome(cb, tick_mm, body_mm)
    left += cb_chrome[0]
    right += cb_chrome[1]
    top += cb_chrome[2]
    bottom += cb_chrome[3]
    chrome = (left, right, top, bottom)
    return {
        "kind": "panel",
        "data": data,
        "path": path,
        "children": [],
        "chrome": chrome,
        "label_band": label_band,
        "min_width": left + right + min_w,
        "min_height": top + bottom + min_h,
        "right_axis_chrome": right_axis_chrome,
        "min_core_w": min_w,
        "min_core_h": min_h,
        "aspect_min": amin,
        "aspect_max": amax,
        "flexible": flexible,
        "info_weight": info_weight,
        "ratio": ratio,
        "tick_mode": tick_mode,
        "legend_items": legend_items,
        "legend_position": legend_position,
        "legend_ncol": ncol,
        "legend_nrows": nrows,
        "legend_height": legend_height,
        "title_height": title_height,
        "colorbar": dict(cb) if cb else None,
    }


def _assign_row_ratios(meta: dict[str, Any]) -> None:
    if meta["kind"] == "panel":
        return
    for child in meta["children"]:
        _assign_row_ratios(child)
    if meta["kind"] == "row":
        flexible = [
            child for child in meta["children"]
            if child["kind"] == "panel" and child["flexible"]
        ]
        weight_sum = sum(child["info_weight"] for child in flexible)
        for child in flexible:
            fraction = child["info_weight"] / weight_sum
            child["ratio"] = child["aspect_min"] + (
                child["aspect_max"] - child["aspect_min"]
            ) * fraction
        meta["ratio"] = sum(child["ratio"] for child in meta["children"])
    else:
        meta["ratio"] = 1.0 / max(
            1e-12,
            sum(1.0 / max(child["ratio"], 1e-12) for child in meta["children"]),
        )


def _apply_default_column_gap(meta: dict[str, Any], row_gap_mm: float) -> None:
    if meta["kind"] == "col" and math.isclose(meta["gap"], 3.2):
        meta["gap"] = row_gap_mm
    for child in meta["children"]:
        _apply_default_column_gap(child, row_gap_mm)


def _apply_row_constraints(
    meta: dict[str, Any], min_height: float, max_height: float
) -> None:
    if meta["kind"] == "row":
        meta["min_row_core_mm"] = min_height
        meta["max_row_core_mm"] = max_height
    for child in meta["children"]:
        _apply_row_constraints(child, min_height, max_height)


def _min_core_height(meta: Mapping[str, Any]) -> float:
    if meta["kind"] == "panel":
        return max(meta["min_core_h"], meta["min_core_w"] / meta["ratio"])
    if meta["kind"] == "row":
        return max(
            float(meta.get("min_row_core_mm", 0.0)),
            max(_min_core_height(child) for child in meta["children"]),
        )
    return sum(_min_core_height(child) for child in meta["children"]) + (
        len(meta["children"]) - 1
    ) * meta["gap"]


def _required_core_width(meta: Mapping[str, Any], height: float) -> float:
    left, right, _, _ = meta["chrome"]
    if meta["kind"] == "panel":
        core_h = max(height, meta["min_core_h"], meta["min_core_w"] / meta["ratio"])
        return left + right + core_h * meta["ratio"]
    if meta["kind"] == "row":
        target_height = max(height, _min_core_height(meta))
        if target_height > float(meta.get("max_row_core_mm", float("inf"))) + 1e-7:
            raise ValueError("row core height exceeds max_row_core_mm")
        return left + right + sum(
            _required_core_width(child, target_height) for child in meta["children"]
        ) + (len(meta["children"]) - 1) * meta["gap"]

    target_height = max(height, _min_core_height(meta))
    low = max(
        child["chrome"][0] + child["chrome"][1] + child.get("min_core_w", 0.0)
        if child["kind"] == "panel" else child["min_width"]
        for child in meta["children"]
    )
    low = max(low, 1.0)

    def stacked_height(slot_width: float) -> float:
        return sum(
            _core_height_at_width(child, slot_width)
            for child in meta["children"]
        ) + (len(meta["children"]) - 1) * meta["gap"]

    low_height = stacked_height(low)
    if low_height > target_height + 1e-7:
        raise ValueError("column minimum core height exceeds its allocated row height")
    high = max(low + 1.0, target_height)
    while stacked_height(high) < target_height:
        high *= 2.0
        if high > 1e7:
            raise ValueError("could not solve column width for its allocated height")
    for _ in range(56):
        mid = (low + high) / 2.0
        if stacked_height(mid) < target_height:
            low = mid
        else:
            high = mid
    return left + right + (low + high) / 2.0


def _core_height_at_width(meta: Mapping[str, Any], width: float) -> float:
    left, right, _, _ = meta["chrome"]
    inner_width = width - left - right
    if inner_width <= 0:
        raise ValueError("allocated width is smaller than the declared horizontal chrome")
    if meta["kind"] == "panel":
        if inner_width < meta["min_core_w"] - 1e-7:
            raise ValueError("allocated width is below a panel's minimum core width")
        core_w = max(inner_width, meta["min_core_w"])
        return max(meta["min_core_h"], core_w / meta["ratio"])
    if meta["kind"] == "col":
        return sum(
            _core_height_at_width(child, inner_width)
            for child in meta["children"]
        ) + (len(meta["children"]) - 1) * meta["gap"]

    minimum = _min_core_height(meta)
    maximum = float(meta.get("max_row_core_mm", 72.0))
    if _required_core_width(meta, minimum) > width + 1e-7:
        raise ValueError("allocated width is below a row's minimum physical width")
    low = minimum
    high = maximum
    if _required_core_width(meta, high) < width - 1e-7:
        raise ValueError("allocated width requires a row taller than max_row_core_mm")
    for _ in range(56):
        mid = (low + high) / 2.0
        if _required_core_width(meta, mid) < width:
            low = mid
        else:
            high = mid
    return (low + high) / 2.0


def _reflow_legend_chrome(
    meta: dict[str, Any],
    width: float,
    core_height: float | None,
    legend_mm: float,
) -> None:
    """Recompute legend bands using the solved physical width of each node."""
    left, right, _, bottom = meta["chrome"]
    inner_width = width - left - right
    if inner_width <= 0:
        raise ValueError(f"{meta['path']} has no width for legend layout")

    if meta["kind"] == "panel":
        ncol, nrows, height = _legend_layout(
            meta["legend_items"], inner_width, legend_mm
        )
        meta["legend_ncol"] = ncol
        meta["legend_nrows"] = nrows
        meta["legend_height"] = height if meta["legend_position"] == "top" else 0.0
        meta["chrome"] = (
            left,
            right,
            meta["title_height"] + meta["legend_height"],
            bottom,
        )
        return

    if meta["kind"] == "row":
        if core_height is None:
            core_height = _core_height_at_width(meta, width)
        for child in meta["children"]:
            child_width = _required_core_width(child, core_height)
            _reflow_legend_chrome(child, child_width, core_height, legend_mm)
    else:
        for child in meta["children"]:
            child_height = _core_height_at_width(child, inner_width)
            _reflow_legend_chrome(child, inner_width, child_height, legend_mm)

    ncol, nrows, height = _legend_layout(
        meta["legend_items"], inner_width, legend_mm
    )
    meta["legend_ncol"] = ncol
    meta["legend_nrows"] = nrows
    meta["legend_height"] = height
    meta["chrome"] = (left, right, height, bottom)


def _reflow_tick_chrome(
    meta: dict[str, Any],
    width: float,
    core_height: float | None,
    tick_mm: float,
    body_mm: float,
) -> None:
    """Re-evaluate tick orientation from each node's solved physical core width."""
    left, right, top, _ = meta["chrome"]
    inner_width = width - left - right
    if inner_width <= 0:
        raise ValueError(f"{meta['path']} has no width for tick layout")

    if meta["kind"] == "panel":
        data = meta["data"]
        core_width = inner_width
        if core_height is not None and not meta["flexible"]:
            core_width = min(
                inner_width,
                max(meta["min_core_w"], core_height * meta["ratio"]),
            )
        tick_count, max_tick_w, total_tick_w = _tick_stats(
            data.get("x_ticks", 0), tick_mm * _CHAR_WIDTH
        )
        labels = _labels(data.get("x_ticks", 0))
        can_wrap = any(" " in label or "-" in label for label in labels)
        if not tick_count:
            tick_mode = "horizontal"
            tick_height = 1.0
        elif total_tick_w <= core_width * 0.90:
            tick_mode = "horizontal"
            tick_height = tick_mm * 1.8 + 1.0
        elif max_tick_w <= core_width * 0.55 and can_wrap:
            tick_mode = "wrap"
            tick_height = tick_mm * 3.0 + 1.4
        else:
            tick_mode = "rotate_35"
            tick_height = (
                max_tick_w * math.sin(math.radians(35.0))
                + tick_mm * 1.7 + 1.2
            )

        bottom = 1.6 + (tick_height if tick_count else 0.0)
        if data.get("x_label"):
            bottom += body_mm * 2.0 + 1.2
        if str(data.get("projection") or "").casefold() == "3d":
            bottom = max(bottom, 6.0)
        bottom += _colorbar_chrome(meta["colorbar"], tick_mm, body_mm)[3]
        meta["tick_mode"] = tick_mode
        meta["chrome"] = (left, right, top, bottom)
        return

    if meta["kind"] == "row":
        if core_height is None:
            core_height = _core_height_at_width(meta, width)
        for child in meta["children"]:
            child_width = _required_core_width(child, core_height)
            _reflow_tick_chrome(
                child, child_width, core_height, tick_mm, body_mm
            )
    else:
        for child in meta["children"]:
            child_height = _core_height_at_width(child, inner_width)
            _reflow_tick_chrome(
                child, inner_width, child_height, tick_mm, body_mm
            )


def _box(x: float, y: float, width: float, height: float) -> dict[str, float]:
    return {
        "x_mm": float(x),
        "y_mm": float(y),
        "width_mm": float(width),
        "height_mm": float(height),
    }


def _cbar_key(owner_key: str, colorbar: Mapping[str, Any]) -> str:
    field_id = colorbar.get("field_id")
    return str(field_id) if field_id else f"{owner_key}:colorbar"


def _layout(
    meta: dict[str, Any],
    x: float,
    top: float,
    width: float,
    *,
    core_height: float | None = None,
    label_mode: str = "auto",
    state: dict[str, Any],
) -> dict[str, Any]:
    data = meta["data"]
    left, right, top_chrome, bottom_chrome = meta["chrome"]
    label_band = meta["label_band"] if label_mode == "auto" else 0.0
    label_extra = max(0.0, label_band - top_chrome)
    label_y = top - label_band / 2.0 if label_band else None
    if label_band and data.get("panel_id") is not None:
        state["panel_labels"].append({
            "key": str(data["panel_id"]),
            "label": str(data["panel_id"]),
            "x_mm": float(x),
            "y_mm": float(label_y),
            "font_size_pt": float(state["panel_label_pt"]),
        })

    content_top = top - label_extra - top_chrome
    inner_x = x + left
    inner_width = width - left - right
    if inner_width <= 0:
        raise ValueError(f"{meta['path']} has no usable width after horizontal chrome")

    if meta["kind"] == "panel":
        fixed_height = core_height is not None
        if core_height is None:
            core_height = max(
                meta["min_core_h"],
                meta["min_core_w"] / meta["ratio"],
                inner_width / meta["ratio"],
            )
        core_width = inner_width
        if fixed_height and not meta["flexible"]:
            core_width = max(meta["min_core_w"], core_height * meta["ratio"])
            if core_width > inner_width + 1e-7:
                raise ValueError(
                    f"{meta['path']} cannot preserve its locked aspect in the allocated slot"
                )
        core_x = inner_x + max(0.0, (inner_width - core_width) / 2.0)
        core_y = content_top - core_height
        slot_y = core_y - bottom_chrome
        slot_height = top - slot_y
        key = state["keys"].get(meta["path"])
        if key is None:
            key = str(data.get("panel_id") or f"panel_{len(state['panels']) + 1}")
            if key in state["panels"]:
                raise ValueError(f"duplicate panel key: {key}")
            state["keys"][meta["path"]] = key
        core_box = _box(core_x, core_y, core_width, core_height)
        slot_box = _box(x, slot_y, width, slot_height)
        legend_box = None
        if meta["legend_items"]:
            if meta["legend_position"] == "top":
                legend_y = content_top
                legend_box = _box(core_x, legend_y, core_width, meta["legend_height"])
            elif meta["legend_position"] == "inside":
                _, _, legend_inside_height = _legend_layout(
                    meta["legend_items"], core_width, state["legend_mm"]
                )
                legend_box = _box(
                    core_x + 1.0,
                    core_y + core_height - legend_inside_height - 1.0,
                    max(1.0, core_width - 2.0),
                    legend_inside_height,
                )
        colorbar_box = None
        if meta["colorbar"]:
            position = str(meta["colorbar"].get("position", "right")).casefold()
            if position == "right":
                colorbar_box = _box(
                    x + width - right + meta.get("right_axis_chrome", 0.0) + 1.5,
                    core_y,
                    2.2,
                    core_height,
                )
            else:
                colorbar_box = _box(
                    core_x, slot_y + 1.5, core_width, 2.2
                )
        state["panels"][key] = {
            "panel_id": data.get("panel_id"),
            "spec": {
                item: _json_value(data.get(item))
                for item in (
                    "x_ticks", "y_ticks", "categorical_x", "categorical_y",
                    "x_label", "y_label", "right_y_label",
                    "right_y_ticks", "title", "legend_items", "legend_position",
                    "projection", "equal_mm_coords",
                )
            },
            "core_box_mm": core_box,
            "slot_box_mm": slot_box,
            "legend_box_mm": legend_box,
            "colorbar_box_mm": colorbar_box,
            "colorbar": _json_value(meta["colorbar"]),
            "x_tick_mode": meta["tick_mode"],
            "legend_ncol": meta["legend_ncol"],
            "legend_nrows": meta["legend_nrows"],
            "legend_position": meta["legend_position"],
            "projection": data.get("projection"),
            "equal_mm_coords": bool(data.get("equal_mm_coords", False)),
            "min_core_mm": [meta["min_core_w"], meta["min_core_h"]],
            "aspect_ratio": float(meta["ratio"]),
            "chrome_mm": {
                "left": float(left), "right": float(right),
                "top": float(top_chrome), "bottom": float(bottom_chrome),
            },
            "right_mm": float(right),
            "right_axis_mm": float(meta.get("right_axis_chrome", 0.0)),
        }
        if meta["colorbar"] and colorbar_box:
            state["cbar_records"].append({
                "key": _cbar_key(key, meta["colorbar"]),
                "owner_key": key,
                "field_id": meta["colorbar"].get("field_id"),
                "colorbar_box_mm": dict(colorbar_box),
                "colorbar": _json_value(meta["colorbar"]),
                "shared": False,
            })
        if legend_box:
            state["legend_records"].append({
                "key": key,
                "legend_box_mm": dict(legend_box),
                "legend_ncol": meta["legend_ncol"],
                "legend_nrows": meta["legend_nrows"],
                "legend_position": meta["legend_position"],
                "shared": False,
            })
        state["core_area"] += core_width * core_height
        bottom = slot_y
    elif meta["kind"] == "row":
        minimum = _min_core_height(meta)
        maximum = float(meta.get("max_row_core_mm", 72.0))
        if core_height is None:
            target = inner_width
            if _required_core_width(meta, minimum) > target + 1e-7:
                raise ValueError(f"{meta['path']} cannot fit its minimum panel cores")
            low = minimum
            high = maximum
            if _required_core_width(meta, high) < target - 1e-7:
                raise ValueError(f"{meta['path']} exceeds max_row_core_mm")
            for _ in range(56):
                mid = (low + high) / 2.0
                if _required_core_width(meta, mid) < target:
                    low = mid
                else:
                    high = mid
            core_height = (low + high) / 2.0
        else:
            core_height = max(core_height, minimum)
            if core_height > maximum + 1e-7:
                raise ValueError(f"{meta['path']} exceeds max_row_core_mm")
        child_label_h = max(
            (child["label_band"] for child in meta["children"]
             if child["data"].get("panel_id")),
            default=0.0,
        )
        row_top_chrome = max(
            (child["chrome"][2] for child in meta["children"]),
            default=0.0,
        )
        child_label_extra = max(0.0, child_label_h - row_top_chrome)
        child_top = content_top - child_label_extra
        cursor_x = inner_x
        child_bottoms = []
        child_widths = []
        for child in meta["children"]:
            child_width = _required_core_width(child, core_height)
            child_widths.append(child_width)
            child_layout_top = child_top - (
                row_top_chrome - child["chrome"][2]
            )
            child_result = _layout(
                child, cursor_x, child_layout_top, child_width,
                core_height=core_height, label_mode="suppressed", state=state,
            )
            child_bottoms.append(child_result["slot_box_mm"]["y_mm"])
            if child["data"].get("panel_id") is not None and child_label_h:
                state["panel_labels"].append({
                    "key": str(child["data"]["panel_id"]),
                    "label": str(child["data"]["panel_id"]),
                    "x_mm": float(cursor_x),
                    "y_mm": float(content_top - child_label_h / 2.0),
                    "font_size_pt": float(state["panel_label_pt"]),
                })
            cursor_x += child_width + meta["gap"]
        if meta["legend_items"]:
            shared_legend_box = _box(
                inner_x,
                top - label_extra - meta["legend_height"],
                inner_width,
                meta["legend_height"],
            )
            owner = str(data.get("panel_id") or meta["path"])
            state["legend_records"].append({
                "key": owner,
                "legend_box_mm": shared_legend_box,
                "legend_ncol": meta["legend_ncol"],
                "legend_nrows": meta["legend_nrows"],
                "legend_position": "top",
                "shared": True,
            })
        bottom = min(child_bottoms) - bottom_chrome
        slot_box = _box(x, bottom, width, top - bottom)
        core_box = _box(
            inner_x,
            bottom + bottom_chrome,
            inner_width,
            max(0.0, content_top - child_label_extra - row_top_chrome - (
                bottom + bottom_chrome
            )),
        )
        if meta["colorbar"]:
            cb = meta["colorbar"]
            if str(cb.get("position", "right")).casefold() == "right":
                cb_box = _box(x + width - right + 1.5, bottom + bottom_chrome, 2.2,
                              max(1.0, core_box["height_mm"]))
            else:
                cb_box = _box(inner_x, bottom + 1.5, inner_width, 2.2)
            owner = str(data.get("panel_id") or meta["path"])
            state["cbar_records"].append({
                "key": _cbar_key(owner, cb),
                "owner_key": owner,
                "field_id": cb.get("field_id"),
                "colorbar_box_mm": cb_box,
                "colorbar": _json_value(cb),
                "shared": True,
                "member_keys": [
                    panel_key for panel_path, panel_key in state["keys"].items()
                    if panel_path.startswith(meta["path"] + "/")
                ],
            })
        if data.get("panel_id") is not None:
            state["container_panels"][str(data["panel_id"])] = {
                "slot_box_mm": slot_box,
                "core_box_mm": core_box,
            }
    else:
        slot_width = inner_width
        cursor_top = content_top
        child_results = []
        for child in meta["children"]:
            child_core_h = _core_height_at_width(child, slot_width)
            child_result = _layout(
                child, inner_x, cursor_top, slot_width,
                core_height=child_core_h, label_mode="auto", state=state,
            )
            child_results.append(child_result)
            cursor_top = child_result["slot_box_mm"]["y_mm"] - meta["gap"]
        bottom = child_results[-1]["slot_box_mm"]["y_mm"] - bottom_chrome
        slot_box = _box(x, bottom, width, top - bottom)
        core_box = _box(
            inner_x, bottom + bottom_chrome, inner_width,
            max(0.0, content_top - (bottom + bottom_chrome)),
        )
        if meta["legend_items"]:
            shared_legend_box = _box(
                inner_x, top - label_extra - meta["legend_height"],
                inner_width, meta["legend_height"],
            )
            owner = str(data.get("panel_id") or meta["path"])
            state["legend_records"].append({
                "key": owner,
                "legend_box_mm": shared_legend_box,
                "legend_ncol": meta["legend_ncol"],
                "legend_nrows": meta["legend_nrows"],
                "legend_position": "top",
                "shared": True,
            })
        if meta["colorbar"]:
            cb = meta["colorbar"]
            if str(cb.get("position", "right")).casefold() == "right":
                cb_box = _box(x + width - right + 1.5, bottom + bottom_chrome,
                              2.2, max(1.0, core_box["height_mm"]))
            else:
                cb_box = _box(inner_x, bottom + 1.5, inner_width, 2.2)
            owner = str(data.get("panel_id") or meta["path"])
            state["cbar_records"].append({
                "key": _cbar_key(owner, cb),
                "owner_key": owner,
                "field_id": cb.get("field_id"),
                "colorbar_box_mm": cb_box,
                "colorbar": _json_value(cb),
                "shared": True,
                "member_keys": [
                    panel_key for panel_path, panel_key in state["keys"].items()
                    if panel_path.startswith(meta["path"] + "/")
                ],
            })
        if data.get("panel_id") is not None:
            state["container_panels"][str(data["panel_id"])] = {
                "slot_box_mm": slot_box,
                "core_box_mm": core_box,
            }

    if meta["kind"] != "panel" and meta["colorbar"]:
        state["shared_colorbars"].append({
            "key": _cbar_key(str(data.get("panel_id") or meta["path"]), meta["colorbar"]),
            "owner_key": str(data.get("panel_id") or meta["path"]),
        })
    if meta["kind"] != "panel" and meta["legend_items"]:
        state["shared_legends"].append({
            "key": str(data.get("panel_id") or meta["path"]),
        })

    return {
        "slot_box_mm": slot_box if meta["kind"] != "panel" else slot_box,
        "core_box_mm": core_box if meta["kind"] != "panel" else core_box,
        "bottom": bottom,
    }


def _json_value(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(key): _json_value(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_json_value(item) for item in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


def _shift_geometry(value: Any, dy: float) -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            if key in {"y_mm"} and isinstance(item, (int, float)):
                value[key] = float(item + dy)
            elif key.endswith("_box_mm") and isinstance(item, dict):
                if "y_mm" in item:
                    item["y_mm"] = float(item["y_mm"] + dy)
            else:
                _shift_geometry(item, dy)
    elif isinstance(value, list):
        for item in value:
            _shift_geometry(item, dy)


def _profile_or_default(profile: Mapping[str, Any] | None) -> dict[str, Any]:
    if profile is not None:
        return dict(profile)
    from .figure_style import load_style_profile

    return load_style_profile()


def _entity_id(entity: Any) -> str:
    if isinstance(entity, str):
        return entity
    data = _plain(entity) if hasattr(entity, "__dataclass_fields__") or isinstance(
        entity, Mapping
    ) else {}
    value = data.get("entity_id", data.get("id"))
    if value is None:
        raise ValueError("each visual entity must declare entity_id or id")
    return str(value)


def plan_figure_blueprint(
    root: Any,
    *,
    width_cm: float = 17.6,
    profile: Mapping[str, Any] | None = None,
    entities: Sequence[Any] = (),
    continuous_fields: Sequence[Any] = (),
    neutral_entities: Sequence[str] = (),
    margin_mm: tuple[float, float, float, float] = _DEFAULT_MARGIN,
    row_gap_mm: float = 3.2,
    min_row_core_mm: float = 24.0,
    max_row_core_mm: float = 72.0,
) -> dict[str, Any]:
    """Compute a JSON-safe physical layout in two passes before any drawing."""
    if not math.isfinite(width_cm) or width_cm <= 0:
        raise ValueError("width_cm must be finite and positive")
    if len(margin_mm) != 4:
        raise ValueError("margin_mm must be (left, right, top, bottom)")
    margin = tuple(float(item) for item in margin_mm)
    if any(not math.isfinite(item) or item < 0 for item in margin):
        raise ValueError("margin_mm values must be finite and non-negative")
    if not math.isfinite(row_gap_mm) or row_gap_mm < 0:
        raise ValueError("row_gap_mm must be finite and non-negative")
    if not (0 < min_row_core_mm <= max_row_core_mm):
        raise ValueError("row core height bounds must be positive and ordered")

    resolved_profile = _profile_or_default(profile)
    width_mm = float(width_cm) * 10.0
    usable_width = width_mm - margin[0] - margin[1]
    if usable_width <= 0:
        raise ValueError("margins leave no usable canvas width")
    meta = _measure(root, resolved_profile, "root", width_mm)
    _assign_row_ratios(meta)
    _apply_default_column_gap(meta, float(row_gap_mm))
    _apply_row_constraints(meta, float(min_row_core_mm), float(max_row_core_mm))

    if meta["kind"] == "row":
        minimum = max(_min_core_height(meta), float(min_row_core_mm))
        if minimum > max_row_core_mm:
            raise ValueError("minimum panel cores exceed max_row_core_mm")
        if _required_core_width(meta, minimum) > usable_width + 1e-7:
            raise ValueError("figure width cannot satisfy the minimum information budget")
        low, high = minimum, float(max_row_core_mm)
        if _required_core_width(meta, high) < usable_width - 1e-7:
            raise ValueError("figure width would require a row taller than max_row_core_mm")
        for _ in range(64):
            mid = (low + high) / 2.0
            if _required_core_width(meta, mid) < usable_width:
                low = mid
            else:
                high = mid
        solved_height = (low + high) / 2.0
    elif meta["kind"] == "panel":
        solved_height = None
    else:
        solved_height = _core_height_at_width(meta, usable_width)

    typography = resolved_profile.get("typography", {})
    legend_mm = float(typography.get("legend_pt", 8.0)) * _PT_MM
    tick_mm = float(typography.get("tick_pt", 8.0)) * _PT_MM
    body_mm = float(typography.get("body_pt", 7.0)) * _PT_MM
    _reflow_legend_chrome(meta, usable_width, solved_height, legend_mm)
    _reflow_tick_chrome(
        meta, usable_width, solved_height, tick_mm, body_mm
    )

    state: dict[str, Any] = {
        "panels": {},
        "container_panels": {},
        "panel_labels": [],
        "cbar_records": [],
        "shared_colorbars": [],
        "legend_records": [],
        "shared_legends": [],
        "keys": {},
        "core_area": 0.0,
        "panel_label_pt": float(resolved_profile.get("typography", {}).get(
            "panel_label_pt", 11.0
        )),
        "legend_mm": legend_mm,
    }
    layout = _layout(
        meta, margin[0], 0.0, usable_width,
        core_height=solved_height, label_mode="auto", state=state,
    )
    root_y = layout["slot_box_mm"]["y_mm"]
    height_mm = margin[2] + margin[3] - root_y
    if height_mm <= 0:
        raise ValueError("blueprint produced a non-positive canvas height")
    shift_y = margin[3] - root_y
    for value in (
        state["panels"], state["container_panels"], state["panel_labels"],
        state["cbar_records"], state["legend_records"],
    ):
        _shift_geometry(value, shift_y)

    # Container labels are also useful in the public panel index, although they
    # do not create a Matplotlib axes of their own.
    for key, value in state["container_panels"].items():
        state["panels"].setdefault(key, {
            "panel_id": key,
            "core_box_mm": value["core_box_mm"],
            "slot_box_mm": value["slot_box_mm"],
            "legend_box_mm": None,
            "colorbar_box_mm": None,
            "container": True,
        })

    labels = state["panel_labels"]
    if len({item["key"] for item in labels}) != len(labels):
        raise ValueError("panel_id values must be unique across the blueprint")

    palette = resolved_profile.get("palette", {})
    categorical = list(palette.get("categorical", ()))
    fills = list(palette.get("categorical_fills", ()))
    entity_colors: dict[str, dict[str, str]] = {}
    neutral_values = (
        [neutral_entities] if isinstance(neutral_entities, str)
        else neutral_entities
    )
    neutral_keys = {str(item).strip().casefold() for item in neutral_values}

    def entity_data(entity: Any) -> dict[str, Any]:
        if isinstance(entity, Mapping) or hasattr(entity, "__dataclass_fields__"):
            return _plain(entity)
        return {}

    def explicit_entity_style(data: Mapping[str, Any]):
        raw = data.get("color")
        style = dict(raw) if isinstance(raw, Mapping) else {}
        if raw is not None and not isinstance(raw, Mapping):
            style.update({"fill": raw, "edge": raw, "line": raw})
        for target, aliases in {
            "fill": ("fill", "facecolor"),
            "edge": ("edge", "edgecolor"),
            "line": ("line",),
        }.items():
            for alias in aliases:
                if data.get(alias) is not None:
                    style[target] = data[alias]
                    break
        if not style:
            return None
        fill = style.get("fill", style.get("edge", style.get("line")))
        edge = style.get("edge", style.get("line", fill))
        line = style.get("line", edge)
        return {"fill": str(fill), "edge": str(edge), "line": str(line)}

    def looks_neutral(entity_key: str, data: Mapping[str, Any]) -> bool:
        values = [entity_key]
        values.extend(
            str(data.get(field, ""))
            for field in ("label", "name", "role", "category", "type")
        )
        for value in values:
            normalized = "".join(
                character for character in value.casefold() if character.isalnum()
            )
            if normalized in {
                "na", "none", "null", "missing", "unknown", "blank",
                "background", "control", "notavailable", "notapplicable",
            }:
                return True
            words = value.casefold().replace("-", " ").replace("_", " ").split()
            if any(
                word in {"missing", "control", "background", "blank"}
                for word in words
            ):
                return True
        return False

    palette_index = 0
    for entity in sorted(entities, key=_entity_id):
        entity_key = _entity_id(entity)
        if entity_key in entity_colors:
            raise ValueError(f"duplicate visual entity id: {entity_key}")
        data = entity_data(entity)
        explicit_style = explicit_entity_style(data)
        forced_neutral = entity_key.casefold() in neutral_keys
        if forced_neutral or (explicit_style is None and looks_neutral(entity_key, data)):
            entity_colors[entity_key] = {
                "fill": "#E8ECEF", "edge": "#9AA5B1", "line": "#9AA5B1"
            }
            continue
        if explicit_style is not None:
            entity_colors[entity_key] = explicit_style
            continue
        if not categorical:
            raise ValueError("style profile does not define categorical colours")
        edge = str(categorical[palette_index % len(categorical)])
        if fills and len(fills) == len(categorical):
            fill = str(fills[palette_index % len(fills)])
        else:
            rgb = [int(edge[pos:pos + 2], 16) for pos in (1, 3, 5)]
            fill = "#" + "".join(
                f"{round(channel * 0.28 + 255 * 0.72):02X}" for channel in rgb
            )
        entity_colors[entity_key] = {"fill": fill, "edge": edge, "line": edge}
        palette_index += 1

    declared_fields: dict[str, Any] = {}
    for item in continuous_fields:
        if isinstance(item, str):
            field_id, field_data = item, {}
        else:
            field_data = _plain(item) if isinstance(item, Mapping) or hasattr(
                item, "__dataclass_fields__"
            ) else {}
            field_id = str(field_data.get("field_id", field_data.get("id", "")))
        if not field_id:
            raise ValueError("each continuous field must declare field_id or id")
        declared_fields[field_id] = field_data
    cbar_by_field = {
        str(item["field_id"]): item
        for item in state["cbar_records"]
        if item.get("field_id") is not None
    }
    continuous_plan: dict[str, dict[str, Any]] = {}
    maps = ("airy_teal", "airy_blue", "airy_rose", "airy_amber")
    for index, field_id in enumerate(sorted(declared_fields)):
        if field_id not in cbar_by_field:
            raise ValueError(
                f"continuous field {field_id!r} has no matching colorbar slot"
            )
        field_data = declared_fields[field_id]
        requested = str(field_data.get("colormap", "")).casefold()
        diverging = bool(field_data.get("diverging", False)) or requested == "diverging"
        colormap = "diverging" if diverging else (
            requested if requested in maps else maps[index % len(maps)]
        )
        continuous_plan[field_id] = {
            "colormap": colormap,
            "colorbar_key": cbar_by_field[field_id]["key"],
        }

    panel_records = state["panels"]
    for panel_key, record in panel_records.items():
        if record.get("container"):
            continue
        colorbar = record.get("colorbar") or {}
        field_id = colorbar.get("field_id")
        if field_id is not None:
            record["colorbar_key"] = _cbar_key(panel_key, colorbar)
    core_area = state["core_area"]
    shared_legends = {
        item["key"]: item for item in state["legend_records"] if item["shared"]
    }
    return {
        "canvas_cm": [float(width_cm), float(height_mm / 10.0)],
        "canvas_mm": {"width": width_mm, "height": float(height_mm)},
        "panels": panel_records,
        "shared_colorbars": state["cbar_records"],
        "shared_legends": list(shared_legends.values()),
        "panel_labels": labels,
        "visual_plan": {
            "entities": entity_colors,
            "continuous_fields": continuous_plan,
        },
        "fill_efficiency": float(core_area / (width_mm * height_mm)),
        "profile_id": resolved_profile.get("profile_id", "custom"),
        "margin_mm": list(margin),
        "layout": _json_value(_plain(root)),
    }


def _normalise_ticks(
    axis: Any, value: Any, *, axis_name: str, categorical: bool = False
) -> None:
    if isinstance(value, int):
        if value > 0:
            from matplotlib.ticker import MaxNLocator

            locator = MaxNLocator(nbins=value)
            getattr(axis, f"{axis_name}axis").set_major_locator(locator)
        return
    if not categorical:
        return
    labels = _labels(value)
    if labels:
        setter = getattr(axis, f"set_{axis_name}ticks")
        setter(list(range(len(labels))), labels=labels)


def build_figure_from_blueprint(
    blueprint: Mapping[str, Any],
    *,
    profile: Mapping[str, Any] | None = None,
    dpi: int = 180,
) -> dict[str, Any]:
    """Create fixed-position axes from a solved blueprint without layout engines."""
    resolved_profile = _profile_or_default(profile)
    try:
        import matplotlib.pyplot as plt
    except ImportError as exc:
        raise RuntimeError("figure construction requires Matplotlib; install .[plotting]") from exc

    width_mm = float(blueprint["canvas_mm"]["width"])
    height_mm = float(blueprint["canvas_mm"]["height"])
    fig = plt.figure(
        figsize=(width_mm / 25.4, height_mm / 25.4),
        dpi=dpi,
        layout=None,
    )
    if hasattr(fig, "set_layout_engine"):
        fig.set_layout_engine(None)
    fig.patch.set_facecolor(
        resolved_profile.get("rendering", {}).get("background", "#FFFFFF")
    )
    axes: dict[str, Any] = {}
    twins: dict[str, Any] = {}
    caxes: dict[str, Any] = {}
    figure_width, figure_height = width_mm, height_mm

    for key, panel in blueprint["panels"].items():
        if panel.get("container"):
            continue
        box = panel["core_box_mm"]
        rect = [
            box["x_mm"] / figure_width,
            box["y_mm"] / figure_height,
            box["width_mm"] / figure_width,
            box["height_mm"] / figure_height,
        ]
        projection = panel.get("projection")
        ax = fig.add_axes(rect, projection=projection) if projection else fig.add_axes(rect)
        spec = panel.get("spec", {})
        ax.set_xlabel(str(spec.get("x_label", "")))
        ax.set_ylabel(str(spec.get("y_label", "")))
        if spec.get("title"):
            ax.set_title(str(spec["title"]))
        _normalise_ticks(
            ax, spec.get("x_ticks", 0), axis_name="x",
            categorical=bool(spec.get("categorical_x", False)),
        )
        _normalise_ticks(
            ax, spec.get("y_ticks", 0), axis_name="y",
            categorical=bool(spec.get("categorical_y", False)),
        )
        if panel.get("x_tick_mode") == "rotate_35":
            for tick in ax.get_xticklabels():
                tick.set_rotation(35)
                tick.set_horizontalalignment("right")
        elif panel.get("x_tick_mode") == "wrap":
            for tick in ax.get_xticklabels():
                label = tick.get_text()
                separator = " " if " " in label else "-"
                if separator not in label:
                    continue
                words = label.split(separator)
                midpoint = max(1, len(words) // 2)
                first = separator.join(words[:midpoint])
                second = separator.join(words[midpoint:])
                if separator == "-":
                    first += "-"
                tick.set_text(first + "\n" + second)
        if panel.get("equal_mm_coords"):
            ax.set_aspect("equal", adjustable="box")
            ax.set_xlim(0.0, box["width_mm"])
            ax.set_ylim(0.0, box["height_mm"])
            ax.set_xticks([])
            ax.set_yticks([])
            for spine in ax.spines.values():
                spine.set_visible(False)
        axes[key] = ax
        if spec.get("right_y_label") or spec.get("right_y_ticks"):
            if projection == "3d":
                # mplot3d explicitly rejects twinx(); use a transparent 2D
                # overlay so the secondary scale remains independent.
                twin = fig.add_axes(rect, frameon=False)
                twin.patch.set_alpha(0.0)
                twin.set_zorder(ax.get_zorder() + 1)
                twin.xaxis.set_visible(False)
                twin.yaxis.tick_right()
                twin.yaxis.set_label_position("right")
                twin.tick_params(
                    axis="y", left=False, labelleft=False,
                    right=True, labelright=True,
                )
                for side in ("left", "bottom", "top"):
                    twin.spines[side].set_visible(False)
                twin._blueprint_overlay_axis = True
            else:
                twin = ax.twinx()
            twin.set_ylabel(str(spec.get("right_y_label", "")))
            _normalise_ticks(
                twin, spec.get("right_y_ticks", 0), axis_name="y",
                categorical=bool(spec.get("categorical_y", False)),
            )
            twins[key] = twin

    for record in blueprint.get("shared_colorbars", ()):
        box = record["colorbar_box_mm"]
        key = str(record.get("key", record.get("owner_key", "colorbar")))
        if key in caxes:
            key = f"{key}:{len(caxes)}"
        caxes[key] = fig.add_axes([
            box["x_mm"] / figure_width,
            box["y_mm"] / figure_height,
            box["width_mm"] / figure_width,
            box["height_mm"] / figure_height,
        ])

    import matplotlib as mpl
    from .figure_plotting import style_axes

    # style_axes updates rcParams internally; scope that update so a blueprint
    # build cannot alter typography or rendering defaults in the caller.
    with mpl.rc_context():
        style_axes([*axes.values(), *twins.values()], resolved_profile)
    for twin in twins.values():
        if getattr(twin, "_blueprint_overlay_axis", False):
            twin.set_facecolor("none")
            twin.patch.set_alpha(0.0)
    typography = resolved_profile.get("typography", {})
    for label in blueprint.get("panel_labels", ()):
        artist = fig.text(
            label["x_mm"] / figure_width,
            label["y_mm"] / figure_height,
            str(label["label"]),
            ha="left",
            va="center",
            fontsize=float(label.get("font_size_pt", typography.get("panel_label_pt", 11))),
            fontfamily=typography.get("panel_label_family", typography.get("font_family", "Arial")),
            fontweight="bold",
            color=typography.get("text_color", "#000000"),
        )
        artist._panel_label = True
        artist._panel_label_key = str(label["key"])

    return {
        "fig": fig,
        "axes": axes,
        "twin_axes": twins,
        "caxes": caxes,
        "blueprint": blueprint,
        "visual_plan": blueprint["visual_plan"],
    }


def sync_blueprint_colorbars(
    built: Mapping[str, Any], *, gap_mm: float = 1.5, width_mm: float = 2.2
) -> Mapping[str, Any]:
    """Align blueprint colorbars to rendered axes after their aspect is applied."""
    gap_mm = float(gap_mm)
    width_mm = float(width_mm)
    if not math.isfinite(gap_mm) or gap_mm < 0:
        raise ValueError("gap_mm must be finite and non-negative")
    if not math.isfinite(width_mm) or width_mm <= 0:
        raise ValueError("width_mm must be finite and positive")

    fig = built["fig"]
    blueprint = built["blueprint"]
    axes = built["axes"]
    twins = built.get("twin_axes", {})
    caxes = list(built.get("caxes", {}).values())
    records = list(blueprint.get("shared_colorbars", ()))
    if len(caxes) != len(records):
        raise ValueError("built colorbar axes do not match blueprint colorbar records")
    figure_width_mm, figure_height_mm = (
        float(value) * 25.4 for value in fig.get_size_inches()
    )

    for record, cax in zip(records, caxes):
        owner_key = str(record.get("owner_key", ""))
        if record.get("shared"):
            member_keys = list(record.get("member_keys", ()))
            members = [
                (str(key), axes[str(key)])
                for key in member_keys if str(key) in axes
            ]
        else:
            members = [(owner_key, axes[owner_key])] if owner_key in axes else []
        if not members:
            raise ValueError(
                f"cannot resolve data axes for blueprint colorbar {record.get('key')!r}"
            )

        aligned_axes = []
        for member_key, axis in members:
            axis.apply_aspect()
            aligned_axes.append(axis)
            twin = twins.get(member_key)
            if twin is not None:
                twin.apply_aspect()
                aligned_axes.append(twin)
        positions = [axis.get_position() for axis in aligned_axes]
        x0 = min(position.x0 for position in positions)
        x1 = max(position.x1 for position in positions)
        y0 = min(position.y0 for position in positions)
        y1 = max(position.y1 for position in positions)
        colorbar_position = str(
            (record.get("colorbar") or {}).get("position", "right")
        ).casefold()
        if colorbar_position == "right":
            rect = [
                x1 + gap_mm / figure_width_mm,
                y0,
                width_mm / figure_width_mm,
                y1 - y0,
            ]
        elif colorbar_position == "bottom":
            rect = [
                x0,
                y0 - (gap_mm + width_mm) / figure_height_mm,
                x1 - x0,
                width_mm / figure_height_mm,
            ]
        else:
            raise ValueError("colorbar position must be 'right' or 'bottom'")
        cax.set_position(rect)
    return built


def sync_blueprint_layout(
    built: Mapping[str, Any],
    *,
    cbar_gap_mm: float = 1.5,
    cbar_width_mm: float = 2.2,
    label_pad_mm: float = 1.5,
) -> Mapping[str, Any]:
    """Synchronize colorbars and panel letters to the rendered axes boundaries."""
    label_pad_mm = float(label_pad_mm)
    if not math.isfinite(label_pad_mm) or label_pad_mm < 0:
        raise ValueError("label_pad_mm must be finite and non-negative")

    sync_blueprint_colorbars(
        built, gap_mm=cbar_gap_mm, width_mm=cbar_width_mm
    )
    fig = built["fig"]
    blueprint = built["blueprint"]
    axes = built["axes"]
    figure_width_mm = float(fig.get_size_inches()[0]) * 25.4
    if figure_width_mm <= 0 or fig.bbox.width <= 0:
        raise ValueError("figure must have positive physical and rendered width")

    for axis in axes.values():
        axis.apply_aspect()
    fig.canvas.draw()
    renderer = fig.canvas.get_renderer()

    artists = [
        artist for artist in fig.texts
        if getattr(artist, "_panel_label", False)
    ]
    labels = list(blueprint.get("panel_labels", ()))
    artists_by_key = {
        str(getattr(artist, "_panel_label_key", "")): artist
        for artist in artists
        if getattr(artist, "_panel_label_key", None) is not None
    }
    if not artists_by_key and len(artists) == len(labels):
        artists_by_key = {
            str(label["key"]): artist
            for label, artist in zip(labels, artists)
        }

    margin = blueprint.get("margin_mm", (0.0, 0.0, 0.0, 0.0))
    left_margin_mm = float(margin[0]) if margin else 0.0
    margin_left_px = left_margin_mm / figure_width_mm * fig.bbox.width
    padding_px = label_pad_mm / figure_width_mm * fig.bbox.width
    figure_height_mm = float(fig.get_size_inches()[1]) * 25.4

    for label in labels:
        key = str(label["key"])
        artist = artists_by_key.get(key)
        if artist is None:
            continue
        panel = blueprint.get("panels", {}).get(key, {})
        if key in axes:
            candidates = [axes[key]]
        else:
            box = panel.get("core_box_mm") or {}
            x0 = float(box.get("x_mm", 0.0)) / figure_width_mm
            y0 = float(box.get("y_mm", 0.0)) / figure_height_mm
            x1 = x0 + float(box.get("width_mm", 0.0)) / figure_width_mm
            y1 = y0 + float(box.get("height_mm", 0.0)) / figure_height_mm
            candidates = []
            for axis in axes.values():
                position = axis.get_position()
                center_x = (position.x0 + position.x1) / 2.0
                center_y = (position.y0 + position.y1) / 2.0
                if (
                    x0 - 1e-7 <= center_x <= x1 + 1e-7
                    and y0 - 1e-7 <= center_y <= y1 + 1e-7
                ):
                    candidates.append(axis)
            candidates.sort(key=lambda axis: axis.get_position().x0)
            if candidates:
                candidates = candidates[:1]
        if not candidates:
            continue

        axis = candidates[0]
        axis.apply_aspect()
        axis_left_px = fig.transFigure.transform(
            (axis.get_position().x0, axis.get_position().y0)
        )[0]
        visible_left_edges = [axis_left_px]
        for tick_label in axis.yaxis.get_ticklabels():
            if tick_label.get_visible() and tick_label.get_text():
                visible_left_edges.append(
                    tick_label.get_window_extent(renderer).x0
                )
        y_label = axis.yaxis.label
        if y_label.get_visible() and y_label.get_text():
            visible_left_edges.append(y_label.get_window_extent(renderer).x0)
        offset = axis.yaxis.get_offset_text()
        if offset.get_visible() and offset.get_text():
            visible_left_edges.append(offset.get_window_extent(renderer).x0)
        visible_left_px = min(visible_left_edges)

        label_extent = artist.get_window_extent(renderer)
        minimum_anchor_px = (
            fig.bbox.x0 + margin_left_px + label_extent.width
        )
        anchor_px = max(visible_left_px - padding_px, minimum_anchor_px)
        _, old_y = artist.get_position()
        artist.set_ha("right")
        artist.set_position((
            (anchor_px - fig.bbox.x0) / fig.bbox.width,
            old_y,
        ))

    fig.canvas.draw()
    return built


def _rgb_channels(color: str | Sequence[float]) -> tuple[float, float, float]:
    if isinstance(color, str):
        value = color.strip()
        if len(value) != 7 or not value.startswith("#"):
            raise ValueError("colors must use #RRGGBB notation")
        try:
            channels = tuple(
                int(value[offset:offset + 2], 16) / 255.0
                for offset in (1, 3, 5)
            )
        except ValueError as exc:
            raise ValueError("colors must use #RRGGBB notation") from exc
        return channels  # type: ignore[return-value]
    try:
        values = list(color)
    except TypeError as exc:
        raise ValueError(
            "background color must be #RRGGBB or an RGB/RGBA sequence"
        ) from exc
    if len(values) not in {3, 4}:
        raise ValueError("RGB/RGBA sequences must contain three or four channels")
    channels = tuple(float(value) for value in values[:3])
    if any(
        not math.isfinite(value) or value < 0.0 or value > 1.0
        for value in channels
    ):
        raise ValueError("RGB/RGBA channels must be finite values between zero and one")
    return channels  # type: ignore[return-value]


def _relative_luminance(color: str | Sequence[float]) -> float:
    channels = _rgb_channels(color)
    linear = tuple(
        value / 12.92 if value <= 0.04045
        else ((value + 0.055) / 1.055) ** 2.4
        for value in channels
    )
    return (
        0.2126 * linear[0]
        + 0.7152 * linear[1]
        + 0.0722 * linear[2]
    )


def contrast_text_color(
    bg_color: str | Sequence[float],
    *,
    dark: str = "#1A1A1A",
    light: str = "#FFFFFF",
) -> str:
    """Choose whichever supplied text color has the greater WCAG contrast ratio."""
    background_luminance = _relative_luminance(bg_color)
    dark_luminance = _relative_luminance(dark)
    light_luminance = _relative_luminance(light)

    def contrast(first: float, second: float) -> float:
        lighter, darker = max(first, second), min(first, second)
        return (lighter + 0.05) / (darker + 0.05)

    return (
        dark if contrast(background_luminance, dark_luminance)
        >= contrast(background_luminance, light_luminance)
        else light
    )


def format_blueprint_colorbar(
    cbar: Any,
    *,
    label: str = "",
    ticks: Sequence[float] | None = None,
    profile: Mapping[str, Any] | None = None,
    labelpad: float = 4.0,
) -> Any:
    """Apply consistent typography, fine tick marks and label spacing to a colorbar."""
    labelpad = float(labelpad)
    if not math.isfinite(labelpad) or labelpad < 0:
        raise ValueError("labelpad must be finite and non-negative")
    resolved_profile = _profile_or_default(profile)
    typography = resolved_profile.get("typography", {})
    colorbar_profile = resolved_profile.get("colorbar", {})
    tick_size = float(typography.get("tick_pt", 8.0))
    label_size = float(
        typography.get("colorbar_label_pt", typography.get("body_pt", 7.0))
    )
    tick_pad = float(
        colorbar_profile.get(
            "tick_pad_pt", typography.get("colorbar_tick_pad_pt", 2.0)
        )
    )

    cbar.set_label(str(label), labelpad=labelpad)
    if ticks is not None:
        cbar.set_ticks(list(ticks))
    cbar.ax.tick_params(
        axis="both",
        which="both",
        width=0.6,
        labelsize=tick_size,
        pad=tick_pad,
    )
    label_axis = (
        cbar.ax.yaxis
        if getattr(cbar, "orientation", "vertical") == "vertical"
        else cbar.ax.xaxis
    )
    label_axis.label.set_fontsize(label_size)
    return cbar


def draw_blueprint_legend(
    fig_or_ax: Any,
    blueprint: Mapping[str, Any],
    key: str,
    handles: Sequence[Any],
    labels: Sequence[str],
    *,
    profile: Mapping[str, Any] | None = None,
):
    """Draw one legend into its precomputed physical slot."""
    resolved_profile = _profile_or_default(profile)
    panels = blueprint.get("panels", {})
    record = next(
        (
            item for item in blueprint.get("shared_legends", ())
            if item["key"] == key
        ),
        None,
    )
    if record is None:
        record = panels.get(key)
    if record is None:
        raise KeyError(f"no legend reservation exists for {key!r}")
    box = record.get("legend_box_mm")
    if box is None:
        raise ValueError(f"panel {key!r} has no external legend reservation")
    from matplotlib.collections import PathCollection

    fig = fig_or_ax if hasattr(fig_or_ax, "transFigure") else fig_or_ax.figure
    copied_handles = []
    for handle in handles:
        duplicate = copy.copy(handle)
        if isinstance(duplicate, PathCollection):
            duplicate.set_alpha(0.95)
            for getter, setter in (
                (duplicate.get_facecolors, duplicate.set_facecolors),
                (duplicate.get_edgecolors, duplicate.set_edgecolors),
            ):
                colors = getter()
                if getattr(colors, "size", 0):
                    colors = colors.copy()
                    colors[:, 3] = 0.95
                    setter(colors)
            duplicate.set_sizes([32.0])
        copied_handles.append(duplicate)
    width = float(blueprint["canvas_mm"]["width"])
    height = float(blueprint["canvas_mm"]["height"])
    anchor = (
        box["x_mm"] / width,
        box["y_mm"] / height,
        box["width_mm"] / width,
        box["height_mm"] / height,
    )
    ncol = int(record.get("legend_ncol", 1))
    fontsize = float(resolved_profile.get("typography", {}).get("legend_pt", 8.0))
    kwargs = {
        "handles": copied_handles,
        "labels": list(labels),
        "ncol": ncol,
        "frameon": False,
        "loc": "center",
        "bbox_to_anchor": anchor,
        "bbox_transform": fig.transFigure,
        "fontsize": fontsize,
        "handlelength": 1.4,
        "handletextpad": 0.45,
        "columnspacing": 0.9,
        "borderaxespad": 0.0,
        "mode": None,
    }
    if hasattr(fig_or_ax, "transFigure"):
        legend = fig.legend(**kwargs)
    else:
        legend = fig_or_ax.legend(**kwargs)
    legend.set_frame_on(False)
    return legend


def pack_mm_labels(
    items: Sequence[tuple[float, float]],
    *,
    min_gap_mm: float = 1.2,
    y_bounds_mm: tuple[float, float] | None = None,
) -> list[float]:
    """Pack vertical label centres deterministically without physical overlap."""
    if not math.isfinite(min_gap_mm) or min_gap_mm < 0:
        raise ValueError("min_gap_mm must be finite and non-negative")
    normalized = []
    for index, pair in enumerate(items):
        if len(pair) != 2:
            raise ValueError("each label item must be (y_center_mm, height_mm)")
        center, height = float(pair[0]), float(pair[1])
        if not math.isfinite(center) or not math.isfinite(height) or height <= 0:
            raise ValueError("label centres must be finite and heights finite and positive")
        normalized.append((center, height, index))
    if not normalized:
        return []
    normalized.sort(key=lambda item: (item[0], item[2]))
    placed: list[tuple[float, float, int]] = []
    for center, height, index in normalized:
        if placed:
            previous_center, previous_height, _ = placed[-1]
            center = max(center, previous_center + previous_height / 2 + min_gap_mm + height / 2)
        placed.append((center, height, index))
    if y_bounds_mm is not None:
        lower, upper = map(float, y_bounds_mm)
        if not (math.isfinite(lower) and math.isfinite(upper) and lower < upper):
            raise ValueError("y_bounds_mm must be a finite increasing pair")
        shift = max(0.0, placed[-1][0] + placed[-1][1] / 2 - upper)
        if shift:
            placed = [(center - shift, height, index) for center, height, index in placed]
        if placed[0][0] - placed[0][1] / 2 < lower - 1e-9:
            raise ValueError("labels cannot be packed without overlap inside y_bounds_mm")
    result = [0.0] * len(placed)
    for center, _, index in placed:
        result[index] = float(center)
    return result


__all__ = [
    "PanelSpec",
    "RowSpec",
    "ColSpec",
    "plan_figure_blueprint",
    "build_figure_from_blueprint",
    "sync_blueprint_colorbars",
    "sync_blueprint_layout",
    "contrast_text_color",
    "format_blueprint_colorbar",
    "draw_blueprint_legend",
    "pack_mm_labels",
]
