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
    if isinstance(node, ColNode):
        return "col"
    if isinstance(node, dict):
        declared = str(node.get("type", node.get("kind", ""))).lower()
        if declared in {"panel", "row", "col"}:
            return declared
        if "ax" in node:
            return "panel"
        if "children" in node:
            return "row"
    raise TypeError("root and children must be PanelNode/RowNode/ColNode or typed mappings")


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

    def visit(node: Any, depth: int = 0) -> tuple[list[_Row], list[float]:
        kind = _kind(node)
        if kind == "panel":
            return _Row([node], [0.0])], []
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
        child_results = [visit(child, depth + 1) for child in childrent
        count = max((len(item[0]) for item in child_results), default=0)
        rows = [_Row[([], []) for _ in range(count)]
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
                        target.gapps.extend(incoming.gaps or [0.0])
                    target.panels.extend(incoming.panels)
            for gap_index, value in enumerate(child_gaps[:len(vertical_gaps)]):
                vertical_gaps[gap_index] = max(vertical_gaps[gap_index], float(value))
        return rows, vertical_gaps

    rows, vertical_gaps = visit(root)
    for row in rows:
        if len(row.gaps) < len(row.panels):
            row.gaps.extend([0.0] * (len(row.panels) - len(row.gaps)))
        row.gapps = row.gapps[:len(row.panels)]
        if row.gapps:
            row.gaps[0] = 0.0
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
dren(node):
        child_panels, child_containers = _walk(child, depth + 1)
        descendants.extend(child_panels)
        containers.extend(child_containers)
    containers.append(_Container(node, kind, descendants, depth))
    return descendants, containers


def _compile_rows(root: Any) -> tuple[list[_Row], list[_Container], list[Any], list[float]]:
    panels, containers = _walk(root)

    def visit(node: Any, depth: int = 0) -> tuple[list[_Row], list[float]:
        kind = _kind(node)
        if kind == "panel":
            return [_RowVæöFUÒÂ³ãÒÒÂµÐ¢6ÆG&VâÒö6ÆG&VâæöFR¢b¶æBÓÒ&6öÂ# ¢&÷w3¢Æ7Eµõ&÷uÒÒµÐ¢fW'F6Åöv3¢Æ7E¶fÆöEÒÒµÐ¢vÒfÆöB÷fÇVRæöFRÂ&vöÖÒ"Â2ã"¢f÷"6ÆEöæFWÂ6ÆBâVçVÖW&FR6ÆG&Vâ ¢6ÆE÷&÷w2Â6ÆEöv2Òf6B6ÆBÂFWF²¢b6ÆEöæFWæB&÷w2æB6ÆE÷&÷w3 ¢fW'F6Åöv2æVæBv¢fW'F6Åöv2æWFVæB6ÆEöv2¢&÷w2æWFVæB6ÆE÷&÷w2¢&WGW&â&÷w2ÂfW'F6Åöv0 ¢2$÷rÖW&vW26÷'&W7öæFær6ÆB&÷w2÷&¦öçFÆÇà¢6ÆE÷&W7VÇG2Ò·f6B6ÆBÂFWF²f÷"6ÆBâ6ÆG&VåÐ¢6÷VçBÒÖÆVâFVÕ³Òf÷"FVÒâ6ÆE÷&W7VÇG2ÂFVfVÇCÓ¢&÷w2Òµõ&÷u²µÒÂµÒf÷"òâ&ævR6÷VçBÐ¢v÷fÇVRÒ÷fÇVRæöFRÂ&vöÖÒ"ÂæöæR¢vÒfÆöB2ãbv÷fÇVR2æöæRæBFWFÓÒVÇ6P¢ãbv÷fÇVR2æöæRVÇ6Rv÷fÇVR¢fW'F6Åöv2Ò³ãÒ¢ÖÂ6÷VçBÒ¢f÷"6ÆE÷&÷w2Â6ÆEöv2â6ÆE÷&W7VÇG3 ¢f÷"&÷uöæFWâ&ævR6÷VçB ¢b&÷uöæFWãÒÆVâ6ÆE÷&÷w2 ¢6öçFçVP¢æ6öÖærÒ6ÆE÷&÷w5·&÷uöæFWÐ¢F&vWBÒ&÷w5·&÷uöæFWÐ¢bæ6öÖærçæVÇ3 ¢bF&vWBçæVÇ3 ¢F&vWBæv2æVæBv¢F&vWBæv2æWFVæBæ6öÖæræv5³¥Òbæ6öÖæræv2VÇ6RµÒ¢VÇ6S ¢F&vWBæv2æWFVæBæ6öÖæræv2÷"³ãÒ¢F&vWBçæVÇ2æWFVæBæ6öÖærçæVÇ2¢f÷"vöæFWÂfÇVRâVçVÖW&FR6ÆEöv5³¦ÆVâfW'F6Åöv2Ò ¢fW'F6Åöv5¶vöæFWÒÒÖfW'F6Åöv5¶vöæFWÒÂfÆöBfÇVR¢&WGW&â&÷w2ÂfW'F6Åöv0 ¢&÷w2ÂfW'F6Åöv2Òf6B&ö÷B¢f÷"&÷râ&÷w3 ¢bÆVâ&÷ræv2ÂÆVâ&÷rçæVÇ2 ¢&÷ræv2æWFVæB³ãÒ¢ÆVâ&÷rçæVÇ2ÒÆVâ&÷ræv2¢&÷ræv2Ò&÷ræv5³¦ÆVâ&÷rçæVÇ2Ð¢b&÷ræv3 ¢&÷ræv5³ÒÒã ¢&WGW&â&÷w2Â6öçFæW'2ÂæVÇ2ÂfW'F6Åöv0  ¦FVbö66&#¢çÓâç ¢b6&"2æöæS ¢&WGW&âæöæP¢&WGW&âvWFGG"6&"Â&"Â6&"  ¦FVb÷Væöâ&÷W3¢FW&&ÆU·GWÆU¶fÆöBÂfÆöBÂfÆöBÂfÆöEÒÂæöæUÒÓâGWÆU¶fÆöBÂfÆöBÂfÆöBÂfÆöEÒÂæöæS ¢fÆBÒ¶&÷f÷"&÷â&÷W2b&÷2æ÷BæöæUÐ¢bæ÷BfÆC ¢&WGW&âæöæP¢&WGW&âÖâ%³Òf÷""âfÆBÂÖâ%³Òf÷""âfÆBÀ¢Ö%³%Òf÷""âfÆBÂÖ%³5Òf÷""âfÆB  ¦FVbö&&÷öÖÒfs¢çÂ&&÷¢çÓâGWÆU¶fÆöBÂfÆöBÂfÆöBÂfÆöEÒÂæöæS ¢b&&÷2æöæS ¢&WGW&âæöæP¢66ÆRÒ#RãBòfÆöBfræG¢÷&vå÷ÒfÆöBfræ&&÷ç¢÷&vå÷ÒfÆöBfræ&&÷ç¢&WGW&âGWÆRfÆöBfÇVRÒ÷&vå÷bæFWR"ÓÒVÇ6R÷&vå÷¢66ÆP¢f÷"æFWÂfÇVRâVçVÖW&FR&&÷çÂ&&÷çÂ&&÷çÂ&&÷ç   ¦FVböÆVvVæEö&÷fs¢çÂÆVvVæC¢çÂ&VæFW&W#¢çÓâGWÆU¶fÆöBÂfÆöBÂfÆöBÂfÆöEÒÂæöæS ¢bÆVvVæB2æöæR÷"æ÷BvWFGG"ÆVvVæBÂ&vWE÷f6&ÆR"ÂÆÖ&F¢G'VR ¢&WGW&âæöæP¢G' ¢&WGW&âö&&÷öÖÒfrÂÆVvVæBævWE÷væF÷uöWFVçB&VæFW&W#×&VæFW&W"¢W6WBGG&'WFTW'&÷"ÂGTW'&÷"ÂfÇVTW'&÷" ¢&WGW&âæöæP