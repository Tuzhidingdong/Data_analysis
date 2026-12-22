"""Domain-neutral publication mechanism schematics and Table-of-Contents figures.

Matplotlib is imported only inside rendering/export functions. NumPy is not
needed by this module, and every visual primitive is tagged with an explicit
semantic role before its locked style is applied.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path
from types import MappingProxyType
import math
from typing import Any


ROLE_STYLES = MappingProxyType({
    "primary": MappingProxyType({
        "color": "#155E75", "edgecolor": "#155E75", "facecolor": "#E6F4F7",
        "textcolor": "#123B4A", "linewidth": 2.4, "linestyle": "solid",
        "alpha": 1.0, "fontsize": 11.0, "fontweight": "bold",
        "mutation_scale": 16.0,
    }),
    "secondary": MappingProxyType({
        "color": "#64748B", "edgecolor": "#8291A5", "facecolor": "#F1F5F9",
        "textcolor": "#475569", "linewidth": 1.45, "linestyle": "solid",
        "alpha": 0.86, "fontsize": 9.5, "fontweight": "medium",
        "mutation_scale": 12.0,
    }),
    "background": MappingProxyType({
        "color": "#AAB4C0", "edgecolor": "#C4CDD6", "facecolor": "#F7F9FB",
        "textcolor": "#52606D", "linewidth": 0.85, "linestyle": "dashed",
        "alpha": 0.48, "fontsize": 8.5, "fontweight": "normal",
        "mutation_scale": 9.0,
    }),
})


def _style(role: str) -> Mapping[str, Any]:
    try:
        return ROLE_STYLES[role]
    except KeyError as exc:
        raise ValueError(f"role must be one of {tuple(ROLE_STYLES)}") from exc


def _tag_role(artist: Any, role: str) -> Any:
    """Attach inspectable semantic role metadata to every rendered primitive."""
    _style(role)
    artist._schematic_role = role
    artist.set_gid(f"schematic-role-{role}")
    return artist


def _label(value: Any, fallback: str = "Item") -> str:
    if isinstance(value, Mapping):
        for key in ("short_label", "label", "title", "name", "species", "text"):
            candidate = value.get(key)
            if candidate is not None and str(candidate).strip():
                return str(candidate).strip()
        return fallback
    if value is None:
        return fallback
    return str(value).strip() or fallback


def _node_labels(spec: Any, fallback: str) -> list[str]:
    if isinstance(spec, Mapping):
        values = spec.get("nodes", spec.get("steps", spec.get("items")))
        if isinstance(values, Sequence) and not isinstance(values, (str, bytes)):
            labels = [_label(item, fallback) for item in values]
            if labels:
                return labels[:3]
    return [_label(spec, fallback)]


def _get_axes(ax_or_fig: Any) -> tuple[Any, Any]:
    """Return (figure, axes), accepting either a Figure or an Axes."""
    if hasattr(ax_or_fig, "figure") and hasattr(ax_or_fig, "transAxes"):
        fig, ax = ax_or_fig.figure, ax_or_fig
    elif hasattr(ax_or_fig, "add_subplot") and hasattr(ax_or_fig, "canvas"):
        fig = ax_or_fig
        ax = fig.axes[0] if fig.axes else fig.add_subplot(111)
    else:
        raise TypeError("expected a Matplotlib Figure or Axes")
    ax.set_xlim(0.0, 1.0)
    ax.set_ylim(0.0, 1.0)
    ax.set_axis_off()
    return fig, ax


def _draw_text(ax: Any, text: str, xy: tuple[float, float], role: str,
               *, fontsize: float | None = None, ha: str = "center",
               va: str = "center", weight: str | None = None,
               text_alpha: float = 1.0) -> Any:
    style = _style(role)
    artist = ax.text(
        xy[0], xy[1], text, transform=ax.transAxes, ha=ha, va=va,
        color=style["textcolor"], fontsize=fontsize or style["fontsize"],
        fontweight=weight or style["fontweight"], alpha=float(text_alpha),
        clip_on=False,
    )
    return _tag_role(artist, role)


def _draw_box(ax: Any, xy: tuple[float, float], width: float, height: float,
              role: str, *, radius: float = 0.035) -> Any:
    from matplotlib.patches import FancyBboxPatch

    style = _style(role)
    patch = FancyBboxPatch(
        xy, width, height,
        boxstyle=f"round,pad=0.012,rounding_size={radius}",
        transform=ax.transAxes, facecolor=style["facecolor"],
        edgecolor=style["edgecolor"], linewidth=style["linewidth"],
        linestyle=style["linestyle"], alpha=style["alpha"],
        clip_on=False, zorder=2,
    )
    ax.add_patch(patch)
    return _tag_role(patch, role)


def _draw_arrow(ax: Any, start: tuple[float, float], end: tuple[float, float],
                role: str, *, connectionstyle: str = "arc3,rad=0.0",
                shrink: float = 12.0) -> Any:
    from matplotlib.patches import FancyArrowPatch

    style = _style(role)
    arrow = FancyArrowPatch(
        start, end, transform=ax.transAxes, arrowstyle="-|>",
        mutation_scale=style["mutation_scale"], linewidth=style["linewidth"],
        linestyle=style["linestyle"], color=style["color"],
        alpha=style["alpha"], connectionstyle=connectionstyle,
        shrinkA=shrink, shrinkB=shrink, clip_on=False, zorder=3,
    )
    ax.add_patch(arrow)
    return _tag_role(arrow, role)


def _discover_roles(fig: Any) -> set[str]:
    roles: set[str] = set()
    artists = list(fig.texts)
    for ax in fig.axes:
        artists.extend(ax.get_children())
    for artist in artists:
        role = getattr(artist, "_schematic_role", None)
        if role not in ROLE_STYLES:
            gid = getattr(artist, "get_gid", lambda: None)()
            if isinstance(gid, str) and gid.startswith("schematic-role-"):
                role = gid.removeprefix("schematic-role-")
        if role in ROLE_STYLES:
            roles.add(role)
    return roles


def _contract_metadata(fig: Any, template: str, panels: Sequence[str],
                       *, file_path: str | None = None) -> dict[str, Any]:
    from .figure_publication_gates import schematic_clarity_gate
    from .figure_table_contract import build_figure_contract_entry

    fig._schematic_template = template
    fig._schematic_panels = list(panels)
    roles = _discover_roles(fig)
    gate = schematic_clarity_gate(
        fig, max_words_per_label=6, max_labels_per_axes=8,
        min_whitespace_ratio=0.30, require_hierarchy=True, roles_present=roles,
    )
    figure_id = f"schematic-{template}"
    contract = build_figure_contract_entry(
        figure_id, file_path or f"figures/{figure_id}.svg",
        preflight_report={"status": "PASS" if gate["ok"] else "FAIL"},
        coordinate_system="schematic", panels=list(panels),
    )
    return {
        "figure_kind": "schematic", "template": template,
        "roles_present": sorted(roles), "clarity_gate": gate,
        "figure_table_contract": contract,
    }


def build_contrast_panel(
    ax_or_fig: Any, *, control_spec: Any, proposed_spec: Any,
    title_left: str = "Conventional", title_right: str = "Proposed",
) -> dict[str, Any]:
    """Draw a muted control / high-emphasis proposed comparison on one canvas."""
    fig, ax = _get_axes(ax_or_fig)
    panels = (
        (0.035, "background", title_left, _node_labels(control_spec, "Control")),
        (0.525, "primary", title_right, _node_labels(proposed_spec, "Proposed")),
    )
    for x0, role, heading, labels in panels:
        _draw_box(ax, (x0, 0.12), 0.44, 0.76, role, radius=0.025)
        _draw_text(ax, heading, (x0 + 0.22, 0.79), role, fontsize=10.0)
        count = min(len(labels), 3)
        node_width, node_height = 0.34, 0.12
        positions = [0.50] if count == 1 else [
            0.67 - index * (0.34 / (count - 1)) for index in range(count)
        ]
        center_x = x0 + 0.22
        for index, label in enumerate(labels[:3]):
            y = positions[index]
            _draw_box(ax, (center_x - node_width / 2, y - node_height / 2),
                      node_width, node_height, role, radius=0.02)
            _draw_text(ax, label, (center_x, y), role, fontsize=8.8)
            if index < count - 1:
                next_y = positions[index + 1]
                _draw_arrow(
                    ax, (center_x, y - node_height / 2),
                    (center_x, next_y + node_height / 2), role, shrink=0.0,
                )
    return _contract_metadata(fig, "contrast-panel", ["control", "proposed"])


def build_pathway_flow(
    ax: Any, steps: Sequence[Any], *, direction: str = "horizontal",
) -> dict[str, Any]:
    """Draw an evenly spaced, one-way path containing three to five short steps."""
    if isinstance(steps, (str, bytes)) or not isinstance(steps, Sequence) or not 3 <= len(steps) <= 5:
        raise ValueError("steps must contain between three and five items")
    if direction not in {"horizontal", "vertical"}:
        raise ValueError("direction must be 'horizontal' or 'vertical'")
    fig, plot_ax = _get_axes(ax)
    labels = [_label(item, f"Step {index + 1}") for index, item in enumerate(steps)]
    lane = (0.055, 0.40, 0.89, 0.20) if direction == "horizontal" else (0.31, 0.08, 0.38, 0.84)
    _draw_box(plot_ax, (lane[0], lane[1]), lane[2], lane[3], "background")
    count = len(labels)
    if direction == "horizontal":
        positions = [(0.12 + index * (0.76 / (count - 1)), 0.50) for index in range(count)]
    else:
        positions = [(0.50, 0.88 - index * (0.76 / (count - 1))) for index in range(count)]
    node_w, node_h = (0.15, 0.19) if direction == "horizontal" else (0.35, 0.105)
    for index, ((x, y), label, step) in enumerate(zip(positions, labels, steps)):
        _draw_box(plot_ax, (x - node_w / 2, y - node_h / 2), node_w, node_h, "primary")
        tag = _label(step.get("tag") if isinstance(step, Mapping) else None,
                     f"Step {index + 1}")
        # Keep the top short tag and node name in one annotation so a five-step
        # pathway stays within the default eight-label-per-axes clarity limit.
        _draw_text(plot_ax, f"{tag}\n{label}", (x, y), "primary", fontsize=7.7)
        if index < count - 1:
            nx, ny = positions[index + 1]
            if direction == "horizontal":
                start, end = (x + node_w / 2, y), (nx - node_w / 2, ny)
            else:
                start, end = (x, y - node_h / 2), (nx, ny + node_h / 2)
            _draw_arrow(plot_ax, start, end, "primary", shrink=0.0)
    return _contract_metadata(fig, "pathway-flow", [f"step-{i + 1}" for i in range(count)])


def build_interface_cross_section(
    ax: Any, layers: Sequence[Any], *, callout: Any = None,
) -> dict[str, Any]:
    """Draw a layered interface with restrained fills and an optional local-detail callout."""
    if isinstance(layers, (str, bytes)) or not isinstance(layers, Sequence) or not 2 <= len(layers) <= 5:
        raise ValueError("layers must contain between two and five items")
    fig, plot_ax = _get_axes(ax)
    labels = [_label(layer, f"Layer {index + 1}") for index, layer in enumerate(layers)]
    left, bottom, width, total_height = 0.08, 0.13, 0.66, 0.74
    layer_height = total_height / len(labels)
    for index, label in enumerate(labels):
        y = bottom + index * layer_height
        _draw_box(plot_ax, (left, y), width, layer_height - 0.006, "background",
                  radius=0.008)
        _draw_text(plot_ax, label, (left + width / 2, y + layer_height / 2),
                   "secondary", fontsize=8.8)
        if index < len(labels) - 1:
            role = "primary" if index == len(labels) // 2 - 1 else "secondary"
            line = plot_ax.plot(
                [left, left + width], [y + layer_height, y + layer_height],
                transform=plot_ax.transAxes, color=_style(role)["color"],
                linewidth=_style(role)["linewidth"],
                linestyle=_style(role)["linestyle"], alpha=_style(role)["alpha"],
                solid_capstyle="round", zorder=4,
            )[0]
            _tag_role(line, role)
    if callout is not None:
        callout_label = _label(callout, "Local detail")
        _draw_box(plot_ax, (0.78, 0.38), 0.19, 0.23, "primary")
        _draw_text(plot_ax, callout_label, (0.875, 0.495), "primary", fontsize=8.0)
        _draw_arrow(plot_ax, (0.72, 0.50), (0.78, 0.50), "primary", shrink=0.0)
    else:
        _draw_text(plot_ax, "Interface", (0.86, 0.50), "secondary", fontsize=8.0)
    return _contract_metadata(fig, "interface-cross-section", [
        f"layer-{index + 1}" for index in range(len(labels))
    ])


def build_cycle_diagram(
    ax: Any, nodes: Sequence[Any], *, center_label: str | None = None,
    side_branches: Sequence[Any] = (),
) -> dict[str, Any]:
    """Draw a closed primary cycle and de-emphasized optional side branches."""
    if isinstance(nodes, (str, bytes)) or not isinstance(nodes, Sequence) or not 3 <= len(nodes) <= 5:
        raise ValueError("nodes must contain between three and five items")
    fig, plot_ax = _get_axes(ax)
    labels = [_label(node, f"Node {index + 1}") for index, node in enumerate(nodes)]
    count = len(labels)
    angles = [math.pi / 2 - 2 * math.pi * index / count for index in range(count)]
    positions = [(0.5 + 0.32 * math.cos(angle), 0.5 + 0.32 * math.sin(angle))
                 for angle in angles]
    node_w, node_h = 0.20, 0.115
    for index, ((x, y), label) in enumerate(zip(positions, labels)):
        _draw_box(plot_ax, (x - node_w / 2, y - node_h / 2),
                  node_w, node_h, "primary")
        _draw_text(plot_ax, label, (x, y), "primary", fontsize=8.5)
        nx, ny = positions[(index + 1) % count]
        dx, dy = nx - x, ny - y

        def edge_point(
            center: tuple[float, float], direction: tuple[float, float],
            half_width: float, half_height: float, sign: float,
        ) -> tuple[float, float]:
            horizontal = half_width / abs(direction[0]) if abs(direction[0]) > 1e-12 else math.inf
            vertical = half_height / abs(direction[1]) if abs(direction[1]) > 1e-12 else math.inf
            scale = min(horizontal, vertical)
            return (
                center[0] + sign * direction[0] * scale,
                center[1] + sign * direction[1] * scale,
            )

        start = edge_point((x, y), (dx, dy), node_w / 2, node_h / 2, 1.0)
        end = edge_point((nx, ny), (dx, dy), node_w / 2, node_h / 2, -1.0)
        _draw_arrow(
            plot_ax, start, end, "primary",
            # Route the cycle outside its node ring, keeping the centre label clear.
            connectionstyle="arc3,rad=-0.12",
        )
    if center_label:
        _draw_text(plot_ax, str(center_label), (0.5, 0.5), "secondary", fontsize=9.0)
    branches = list(side_branches)[:3]
    for index, branch in enumerate(branches):
        branch_label = _label(branch, f"Side {index + 1}")
        source_index = (
            int(branch.get("source_index", 0)) % count
            if isinstance(branch, Mapping) else index % count
        )
        x, y = positions[source_index]
        bx = min(0.90, max(0.10, x + (0.22 if x < 0.5 else -0.22)))
        by = min(0.91, max(0.09, y + (0.20 if y < 0.5 else -0.20)))
        branch_width, branch_height = 0.15, 0.09
        _draw_box(
            plot_ax, (bx - branch_width / 2, by - branch_height / 2),
            branch_width, branch_height, "background",
        )
        _draw_text(plot_ax, branch_label, (bx, by), "background", fontsize=7.7)
        dx, dy = bx - x, by - y
        start = edge_point((x, y), (dx, dy), node_w / 2, node_h / 2, 1.0)
        end = edge_point(
            (bx, by), (dx, dy), branch_width / 2, branch_height / 2, -1.0,
        )
        _draw_arrow(
            plot_ax, start, end, "background",
            connectionstyle="arc3,rad=0.12",
        )
    return _contract_metadata(fig, "cycle-diagram", [
        f"cycle-{index + 1}" for index in range(count)
    ])


def export_schematic(fig: Any, output_stem: str | Path, *, dpi: int = 600) -> dict[str, Any]:
    """Write a high-resolution PNG and editable-text SVG, returning handoff metadata."""
    if isinstance(dpi, bool) or not isinstance(dpi, int) or dpi <= 0:
        raise ValueError("dpi must be a positive integer")
    import matplotlib

    stem = Path(output_stem)
    if stem.suffix:
        stem = stem.with_suffix("")
    stem.parent.mkdir(parents=True, exist_ok=True)
    png_path = stem.with_suffix(".png")
    svg_path = stem.with_suffix(".svg")
    with matplotlib.rc_context({"svg.fonttype": "none"}):
        fig.savefig(png_path, dpi=dpi, format="png")
        fig.savefig(svg_path, format="svg")
    metadata = _contract_metadata(
        fig, getattr(fig, "_schematic_template", "schematic"),
        getattr(fig, "_schematic_panels", ["main"]),
        file_path=png_path.name,
    )
    return {
        "png": str(png_path), "svg": str(svg_path), "dpi": dpi,
        "figure_table_contract": metadata["figure_table_contract"],
        "clarity_gate": metadata["clarity_gate"],
    }


__all__ = [
    "ROLE_STYLES", "build_contrast_panel", "build_pathway_flow",
    "build_interface_cross_section", "build_cycle_diagram", "export_schematic",
]
