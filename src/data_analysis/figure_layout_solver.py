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
