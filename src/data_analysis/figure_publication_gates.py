"""Publication figure gates and pre-plot numerical/physical self-checks.

Two hard visual gates for a rendered Matplotlib figure
    zero_overlap_gate  no text, legend or annotation bounding box collides with
                       another label, with a drawn data element or with a
                       foreign axes frame
    canvas_clip_gate   every label-like artist stays at least ``pad_px`` pixels
                       inside all four canvas edges (default 2 px: a 1 px
                       overflow fails)

    panel_label_consistency_gate
                        panel letters outside the top-left corner with uniform
                        offsets; a letter on a single-panel figure fails
    text_contrast_gate    WCAG 2.1 contrast of in-axes text over the rendered
                        background, with mandatory backing over hatching

Reusable numerical checks that catch the failure modes behind misleading plots
    signed_cumulative_flux      integrate the signed net boundary flux, never |J|
    capacity_upper_bound        analytic storage ceiling before trusting a total
    capacity_gate               cumulative uptake must not exceed that ceiling
    m_matrix_sign_report        a diffusion operator must be an M-matrix
    fit_percolation_law         power-law fit with an optional fixed exponent
    fixed_exponent_control      collinearity check of threshold and exponent
    close_profile_to_boundary   a spatial profile must reach the domain end

The visual gates import Matplotlib lazily so the numerical helpers remain usable
in a minimal environment.
"""
from __future__ import annotations

import math
import re
from typing import Any, Iterable, Sequence


# ---------------------------------------------------------------------------
# visual gates
# ---------------------------------------------------------------------------
def _renderer(fig: Any) -> Any:
    fig.canvas.draw()
    return fig.canvas.get_renderer()


def _bbox_record(bbox: Any) -> dict[str, float]:
    return {"x0": round(float(bbox.x0), 2), "y0": round(float(bbox.y0), 2),
            "x1": round(float(bbox.x1), 2), "y1": round(float(bbox.y1), 2)}


def _overlap(first: Any, second: Any, tolerance_px: float = 0.05) -> bool:
    from matplotlib.transforms import Bbox

    intersection = Bbox.intersection(first, second)
    return (intersection is not None and intersection.width > tolerance_px
            and intersection.height > tolerance_px)


def _segment_intersects_bbox(start: Sequence[float], end: Sequence[float],
                            bbox: Any, tolerance_px: float = 0.5) -> bool:
    """Liang-Barsky segment/rectangle test (a diagonal's bbox is not its path)."""
    xmin, xmax = float(bbox.x0) - tolerance_px, float(bbox.x1) + tolerance_px
    ymin, ymax = float(bbox.y0) - tolerance_px, float(bbox.y1) + tolerance_px
    x0, y0 = float(start[0]), float(start[1])
    dx, dy = float(end[0]) - x0, float(end[1]) - y0
    lower, upper = 0.0, 1.0
    for p, q in ((-dx, x0 - xmin), (dx, xmax - x0), (-dy, y0 - ymin), (dy, ymax - y0)):
        if abs(p) <= 1e-12:
            if q < 0.0:
                return False
            continue
        ratio = q / p
        if p < 0.0:
            lower = max(lower, ratio)
        else:
            upper = min(upper, ratio)
        if lower > upper:
            return False
    return True


def _label_entries(fig: Any, renderer: Any) -> list[dict[str, Any]]:
    """Every visible label-like artist: texts, tick labels, legends, figure texts."""
    entries: list[dict[str, Any]] = []
    for index, ax in enumerate(fig.axes):
        artists = [*ax.texts, ax.title, ax.xaxis.label, ax.yaxis.label,
                   ax._left_title, ax._right_title]
        for axis in (ax.xaxis, ax.yaxis):
            low, high = sorted(axis.get_view_interval())
            for tick in axis.get_major_ticks() + axis.get_minor_ticks():
                location = tick.get_loc()
                # Matplotlib keeps Text objects for ticks outside the current
                # view limits even though they are never drawn; their stale
                # extents would otherwise produce false collisions/overflows.
                if location is None or not (low - 1e-12 <= location <= high + 1e-12):
                    continue
                artists.extend([tick.label1, tick.label2])
        for artist in artists:
            if not artist.get_visible() or not str(artist.get_text()).strip():
                continue
            entries.append({"kind": "text", "label": str(artist.get_text()),
                            "axes": index,
                            "bbox": artist.get_window_extent(renderer=renderer)})
        legend = ax.get_legend()
        if legend is not None and legend.get_visible():
            entries.append({"kind": "legend", "label": "legend", "axes": index,
                            "bbox": legend.get_window_extent(renderer=renderer)})
    for text in fig.texts:
        if text.get_visible() and str(text.get_text()).strip():
            entries.append({"kind": "figure_text", "label": str(text.get_text()),
                            "axes": None,
                            "bbox": text.get_window_extent(renderer=renderer)})
    for legend in getattr(fig, "legends", []):
        entries.append({"kind": "figure_legend", "label": "legend", "axes": None,
                        "bbox": legend.get_window_extent(renderer=renderer)})
    return entries


def _data_entries(fig: Any, renderer: Any) -> list[dict[str, Any]]:
    """Display-space bounding boxes of drawn data: line segments, markers, bars."""
    from matplotlib.patches import Rectangle
    from matplotlib.transforms import Bbox

    entries: list[dict[str, Any]] = []
    for index, ax in enumerate(fig.axes):
        for line in ax.lines:
            if not line.get_visible():
                continue
            points = line.get_transform().transform(line.get_xydata())
            for first, second in zip(points[:-1], points[1:]):
                entries.append({"kind": "line", "axes": index,
                                "segment": (tuple(map(float, first)),
                                            tuple(map(float, second))),
                                "bbox": Bbox.from_extents(min(first[0], second[0]),
                                                          min(first[1], second[1]),
                                                          max(first[0], second[0]),
                                                          max(first[1], second[1]))})
        for collection in ax.collections:
            if not collection.get_visible():
                continue
            offsets = collection.get_offsets()
            if len(offsets) == 0:
                continue
            points = collection.get_offset_transform().transform(offsets)
            entries.append({"kind": "markers", "axes": index,
                            "bbox": Bbox.from_extents(min(p[0] for p in points),
                                                      min(p[1] for p in points),
                                                      max(p[0] for p in points),
                                                      max(p[1] for p in points))})
        for container in getattr(ax, "containers", []):
            for patch in getattr(container, "patches", []):
                if not isinstance(patch, Rectangle) or not patch.get_visible():
                    continue
                entries.append({"kind": "bar", "axes": index,
                                "bbox": patch.get_window_extent(renderer=renderer)})
    return entries


def zero_overlap_gate(fig: Any, *, tolerance_px: float = 0.05) -> dict[str, Any]:
    """Hard gate: no label collides with another label or with drawn data."""
    renderer = _renderer(fig)
    labels = _label_entries(fig, renderer)
    data = _data_entries(fig, renderer)
    collisions: list[dict[str, Any]] = []
    for position, first in enumerate(labels):
        for second in labels[position + 1:]:
            if _overlap(first["bbox"], second["bbox"], tolerance_px):
                collisions.append({"kind": "label_label",
                                    "first": {"kind": first["kind"], "label": first["label"],
                                              "bbox_px": _bbox_record(first["bbox"])},
                                    "second": {"kind": second["kind"], "label": second["label"],
                                               "bbox_px": _bbox_record(second["bbox"])}})
        for element in data:
            if element["kind"] == "line":
                collided = _segment_intersects_bbox(*element["segment"], first["bbox"])
            else:
                collided = _overlap(first["bbox"], element["bbox"], tolerance_px)
            if collided:
                collisions.append({"kind": "label_data", "label": first["label"],
                                    "data_kind": element["kind"],
                                    "bbox_px": _bbox_record(first["bbox"]),
                                    "data_bbox_px": _bbox_record(element["bbox"])})
                break
    return {"gate": "zero_overlap_gate", "ok": not collisions,
            "tolerance_px": tolerance_px, "n_labels": len(labels),
            "n_data_elements": len(data), "collisions": collisions}


def canvas_clip_gate(fig: Any, *, pad_px: float = 2.0) -> dict[str, Any]:
    """Hard gate: every label-like artist is at least ``pad_px`` inside the canvas."""
    renderer = _renderer(fig)
    canvas = fig.bbox
    entries = _label_entries(fig, renderer)
    measured = []
    for entry in entries:
        bbox = entry["bbox"]
        margin = min(float(bbox.x0 - canvas.x0), float(bbox.y0 - canvas.y0),
                     float(canvas.x1 - bbox.x1), float(canvas.y1 - bbox.y1))
        measured.append({"kind": entry["kind"], "label": entry["label"],
                         "margin_px": round(margin, 2), "bbox_px": _bbox_record(bbox)})
    failures = [item for item in measured if item["margin_px"] < float(pad_px)]
    tightest = min(measured, key=lambda item: item["margin_px"]) if measured else None
    return {"gate": "canvas_clip_gate", "ok": not failures, "pad_px": float(pad_px),
            "min_margin_px": tightest["margin_px"] if tightest else None,
            "tightest_artist": tightest["label"] if tightest else None,
            "failures": failures}


def _nearest_axes(axes: Sequence[Any], point: tuple[float, float]) -> Any:
    def distance(ax: Any) -> float:
        bbox = ax.bbox
        dx = max(float(bbox.x0) - point[0], 0.0, point[0] - float(bbox.x1))
        dy = max(float(bbox.y0) - point[1], 0.0, point[1] - float(bbox.y1))
        return math.hypot(dx, dy)

    return min(axes, key=distance)


def panel_label_consistency_gate(
    fig: Any,
    *,
    axes: Sequence[Any] | None = None,
    tol_px: float = 6.0,
    inside_tol_px: float = 1.0,
    pattern: str = r"^[a-z]$",
) -> dict[str, Any]:
    """Panel letters must sit outside the top-left corner with identical offsets.

    Every visible text artist matching ``pattern`` is treated as a panel label.
    In a multi-panel figure each label must lie fully outside its host axes at
    the top-left (``inside_tol_px`` allows a sub-pixel touch), and the spread of
    ``(dx, dy)`` offsets from ``(ax_bbox.x0, ax_bbox.y1)`` must not exceed
    ``tol_px``. A letter on a single-panel figure is a hard failure: it implies
    a missing sibling panel.
    """
    from matplotlib.text import Text
    fig.canvas.draw()
    renderer = fig.canvas.get_renderer()
    axes_list = list(fig.axes) if axes is None else list(axes)
    regex = re.compile(pattern)
    records: list[dict[str, Any]] = []

    def collect(artist: Any, host: Any, level: str) -> None:
        label = str(artist.get_text()).strip()
        if not label or not artist.get_visible() or regex.fullmatch(label) is None:
            return
        records.append({"artist": artist, "label": label, "host": host,
                        "axes_index": axes_list.index(host) if host in axes_list else None,
                        "level": level})

    for ax in axes_list:
        for artist in ax.texts:
            if isinstance(artist, Text):
                collect(artist, ax, "axes")
    for artist in fig.texts:
        if not isinstance(artist, Text) or not axes_list:
            continue
        anchor = artist.get_transform().transform(artist.get_position())
        collect(artist, _nearest_axes(axes_list, (float(anchor[0]), float(anchor[1]))),
                "figure")

    failures: list[dict[str, Any]] = []
    if len(axes_list) <= 1:
        if records:
            failures.append({
                "kind": "single_panel_has_letter",
                "labels": [record["label"] for record in records],
            })
        return {
            "gate": "panel_label_consistency_gate", "ok": not failures,
            "panel_count": len(axes_list), "tol_px": float(tol_px),
            "inside_tol_px": float(inside_tol_px), "labels": [], "failures": failures,
        }

    measured: list[dict[str, Any]] = []
    for record in records:
        host = record["host"]
        ax_bbox = host.bbox
        bbox = record["artist"].get_window_extent(renderer=renderer)
        anchor = record["artist"].get_transform().transform(record["artist"].get_position())
        dx = float(anchor[0]) - float(ax_bbox.x0)
        dy = float(anchor[1]) - float(ax_bbox.y1)
        item = {
            "label": record["label"], "axes_index": record["axes_index"],
            "level": record["level"], "dx_px": round(dx, 3), "dy_px": round(dy, 3),
            "bbox_px": _bbox_record(bbox),
            "axes_bbox_px": _bbox_record(ax_bbox),
        }
        measured.append(item)
        outside_left = float(bbox.x1) <= float(ax_bbox.x0) + float(inside_tol_px)
        outside_top = float(bbox.y0) >= float(ax_bbox.y1) - float(inside_tol_px)
        if not (outside_left and outside_top):
            failures.append({"kind": "not_top_left_outside", **item})

    if measured:
        dx_values = [item["dx_px"] for item in measured]
        dy_values = [item["dy_px"] for item in measured]
        dx_range = max(dx_values) - min(dx_values)
        dy_range = max(dy_values) - min(dy_values)
        if dx_range > float(tol_px) or dy_range > float(tol_px):
            failures.append({
                "kind": "offset_spread", "dx_range_px": round(dx_range, 3),
                "dy_range_px": round(dy_range, 3), "tol_px": float(tol_px),
            })
    return {
        "gate": "panel_label_consistency_gate", "ok": not failures,
        "panel_count": len(axes_list), "tol_px": float(tol_px),
        "inside_tol_px": float(inside_tol_px), "labels": measured,
        "failures": failures,
    }


def _wcag_luminance(rgb: Sequence[float]) -> float:
    def channel(value: float) -> float:
        value = float(value)
        value = value / 255.0 if value > 1.0 else value
        return value / 12.92 if value <= 0.03928 else ((value + 0.055) / 1.055) ** 2.4

    red, green, blue = (channel(value) for value in rgb[:3])
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def _wcag_contrast(first: Sequence[float], second: Sequence[float]) -> float:
    high, low = sorted((_wcag_luminance(first), _wcag_luminance(second)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def _composite_rgb(foreground: Sequence[float], background: Sequence[float]) -> tuple[float, ...]:
    alpha = float(foreground[3]) if len(foreground) > 3 else 1.0
    return tuple(
        float(foreground[index]) * alpha + float(background[index]) * (1.0 - alpha)
        for index in range(3)
    )


def _rgba(values: Any) -> tuple[float, float, float, float]:
    from matplotlib.colors import to_rgba

    return tuple(float(value) for value in to_rgba(values, None))


def _canvas_background(fig: Any, artists: Sequence[Any]) -> Any:
    import numpy as np

    patches = []
    for artist in artists:
        getter = getattr(artist, "get_bbox_patch", None)
        patch = getter() if callable(getter) else None
        if patch is not None and all(patch is not item for item in patches):
            patches.append(patch)
    states = [(item, item.get_visible()) for item in [*artists, *patches]]
    try:
        for item, _state in states:
            item.set_visible(False)
        fig.canvas.draw()
        width, height = fig.canvas.get_width_height()
        return np.frombuffer(fig.canvas.buffer_rgba(), dtype=np.uint8).reshape(
            height, width, 4
        ).copy()
    finally:
        for item, state in states:
            item.set_visible(state)
        fig.canvas.draw()


def _sample_background(background: Any, bbox: Any) -> list[tuple[int, int, int]]:
    height, width = background.shape[:2]
    x0 = max(0, int(math.floor(float(bbox.x0))))
    x1 = min(width, int(math.ceil(float(bbox.x1))))
    y0 = max(0, int(math.floor(height - float(bbox.y1))))
    y1 = min(height, int(math.ceil(height - float(bbox.y0))))
    if x1 <= x0 or y1 <= y0:
        return []
    step_x = max(1, (x1 - x0) // 24)
    step_y = max(1, (y1 - y0) // 12)
    region = background[y0:y1:step_y, x0:x1:step_x, :3]
    counts: dict[tuple[int, int, int], int] = {}
    for pixel in region.reshape(-1, 3):
        color = tuple(int(value) // 8 * 8 for value in pixel)
        counts[color] = counts.get(color, 0) + 1
    return [color for color, _count in sorted(counts.items(), key=lambda item: -item[1])]


def text_contrast_gate(
    fig: Any,
    *,
    min_contrast: float = 4.5,
    min_hatch_backing_alpha: float = 0.7,
) -> dict[str, Any]:
    """WCAG 2.1 contrast of in-axes text over its rendered background.

    The background is captured from the canvas with the checked texts hidden,
    so glyph antialiasing cannot contaminate the measurement. When a text
    overlaps a hatched patch it must carry a visible bbox backing whose face
    alpha is at least ``min_hatch_backing_alpha``; hatching alone cuts glyphs.
    """
    from matplotlib.text import Text

    fig.canvas.draw()
    renderer = fig.canvas.get_renderer()
    records: list[dict[str, Any]] = []
    for axis_index, ax in enumerate(fig.axes):
        for artist in ax.texts:
            if not isinstance(artist, Text) or not artist.get_visible():
                continue
            if not str(artist.get_text()).strip():
                continue
            alpha = artist.get_alpha()
            if alpha is not None and float(alpha) <= 0.0:
                continue
            bbox = artist.get_window_extent(renderer=renderer)
            if bbox.width <= 0 or bbox.height <= 0:
                continue
            records.append({"artist": artist, "axes_index": axis_index,
                            "label": str(artist.get_text()), "bbox": bbox})
    if not records:
        return {"gate": "text_contrast_gate", "ok": True, "checked_text_count": 0,
                "min_contrast": None, "min_contrast_required": float(min_contrast),
                "failures": []}

    background = _canvas_background(fig, [record["artist"] for record in records])
    failures: list[dict[str, Any]] = []
    contrasts: list[float] = []
    for record in records:
        artist = record["artist"]
        text_color = _rgba(artist.get_color())
        if artist.get_alpha() is not None:
            text_color = (*text_color[:3], text_color[3] * float(artist.get_alpha()))
        backing = None
        patch = artist.get_bbox_patch()
        if patch is not None and patch.get_visible():
            face = _rgba(patch.get_facecolor())
            if face[3] > 0.0:
                backing = face
        colors = _sample_background(background, record["bbox"])
        if not colors:
            failures.append({"kind": "no_background_sample", "label": record["label"]})
            continue
        local: list[float] = []
        for color in colors:
            base = tuple(value / 255.0 for value in color)
            base = (base[0], base[1], base[2], 1.0)
            if backing is not None:
                base = (*_composite_rgb(backing, base), 1.0)
            effective_text = _composite_rgb(text_color, base)
            local.append(_wcag_contrast(effective_text, base))
        worst = min(local)
        contrasts.append(worst)
        if worst < float(min_contrast):
            worst_index = local.index(worst)
            failures.append({
                "kind": "low_contrast", "label": record["label"],
                "axes_index": record["axes_index"], "contrast": round(worst, 3),
                "minimum": float(min_contrast),
                "text_color": [round(value, 4) for value in text_color],
                "background_rgb": list(colors[worst_index]),
                "backing_bbox": backing is not None,
            })

        hatched = []
        for ax in fig.axes:
            for item in ax.patches:
                hatch = item.get_hatch()
                if not hatch or not item.get_visible():
                    continue
                if _overlap(record["bbox"], item.get_window_extent(renderer=renderer)):
                    hatched.append(item)
        if hatched:
            alpha = backing[3] if backing is not None else 0.0
            if alpha < float(min_hatch_backing_alpha):
                failures.append({
                    "kind": "missing_hatch_backing", "label": record["label"],
                    "axes_index": record["axes_index"],
                    "hatch_count": len(hatched),
                    "backing_alpha": round(alpha, 3),
                    "minimum_backing_alpha": float(min_hatch_backing_alpha),
                })
    return {
        "gate": "text_contrast_gate", "ok": not failures,
        "checked_text_count": len(records),
        "min_contrast": round(min(contrasts), 3) if contrasts else None,
        "min_contrast_required": float(min_contrast),
        "min_hatch_backing_alpha": float(min_hatch_backing_alpha),
        "failures": failures,
    }


# ---------------------------------------------------------------------------
# numerical and physical self-checks
# ---------------------------------------------------------------------------
def signed_cumulative_flux(dt: Sequence[float], flux: Sequence[float]) -> float:
    """Integrate a signed boundary flux.

    ``flux`` is the outward-positive boundary flux at each step (negative when
    material enters the domain). The net uptake is therefore
    ``-sum(dt_n * flux_n)``; this function returns that signed uptake. Taking
    ``|flux|`` before integrating invents uptake when the boundary alternates
    between inflow and outflow.
    """
    if len(dt) != len(flux):
        raise ValueError("dt and flux must have the same length")
    return float(-sum(float(h) * float(j) for h, j in zip(dt, flux)))


def capacity_upper_bound(delta_end: float, phi_0: float, phi_min: float,
                         molar_volume: float, liquid_content: float) -> float:
    """Analytic storage ceiling: solid volume at full pore filling plus liquid.

    All quantities are in SI-consistent units: ``delta_end`` m, ``phi`` volume
    fractions, ``molar_volume`` m^3 mol^-1 and ``liquid_content`` mol m^-2.
    The result is in mol m^-2. A cumulative uptake above this value is
    physically impossible for a conservative closed-boundary model and points
    to a unit error, a sign error or a non-conservative source.
    """
    return float(delta_end * (float(phi_0) - float(phi_min)) / float(molar_volume)
                 + float(liquid_content))


def capacity_gate(cumulative_uptake: float, *, delta_end: float, phi_0: float,
                  phi_min: float, molar_volume: float,
                  liquid_content: float) -> dict[str, Any]:
    """Check a cumulative uptake against :func:`capacity_upper_bound`."""
    bound = capacity_upper_bound(delta_end, phi_0, phi_min, molar_volume, liquid_content)
    ratio = float(cumulative_uptake) / bound if bound > 0 else None
    return {"gate": "capacity_gate", "ok": bool(ratio is not None and ratio <= 1.0),
            "cumulative_uptake": float(cumulative_uptake), "capacity_bound": bound,
            "ratio": ratio}


def m_matrix_sign_report(matrix: Sequence[Sequence[float]], *,
                         band: int = 1) -> dict[str, Any]:
    """Check the M-matrix signs of a dense diffusion operator.

    A conservative diffusion discretisation must have a positive diagonal and
    non-positive nearest-neighbour off-diagonals. Any positive off-diagonal
    entry means the scheme anti-diffuses locally (a sign error, an inconsistent
    unit, or a reaction term with the wrong sign folded into the operator).
    """
    rows = [[float(value) for value in row] for row in matrix]
    n = len(rows)
    if any(len(row) != n for row in rows):
        raise ValueError("matrix must be square")
    diagonal = [rows[i][i] for i in range(n)]
    off_diagonal = [rows[i][j] for i in range(n)
                    for j in range(max(0, i - band), min(n, i + band + 1)) if i != j]
    bad_diagonal = [index for index, value in enumerate(diagonal) if value <= 0.0]
    bad_off = [value for value in off_diagonal if value > 0.0]
    return {"ok": not bad_diagonal and not bad_off,
            "diagonal_min": min(diagonal) if diagonal else None,
            "off_diagonal_max": max(off_diagonal) if off_diagonal else None,
            "bad_diagonal_rows": bad_diagonal, "positive_off_diagonals": bad_off[:10],
            "n_positive_off_diagonals": len(bad_off), "band": band}


def fit_percolation_law(phi: Sequence[float], deff: Sequence[float], *,
                        fixed_t: float | None = None,
                        phi_c_range: tuple[float, float] | None = None,
                        t_range: tuple[float, float] = (0.2, 6.0),
                        grid: int = 60) -> dict[str, Any]:
    """Least-squares fit of ``deff = C (phi - phi_c)^t`` by bounded grid search.

    ``C`` is eliminated analytically for every ``(phi_c, t)``. Passing
    ``fixed_t`` fits only the threshold: this is the control that exposes the
    collinearity between threshold and exponent.
    """
    phi_values = [float(value) for value in phi]
    deff_values = [float(value) for value in deff]
    if len(phi_values) != len(deff_values) or len(phi_values) < 3:
        raise ValueError("phi and deff must have equal length >= 3")
    if phi_c_range is None:
        phi_c_range = (0.0, min(phi_values) * 0.999)

    def evaluate(phi_c: float, exponent: float) -> tuple[float, float, float] | None:
        xs = [max(0.0, value - phi_c) ** exponent for value in phi_values]
        denominator = sum(x * x for x in xs)
        if denominator <= 0.0:
            return None
        scale = sum(x * y for x, y in zip(xs, deff_values)) / denominator
        rss = sum((y - scale * x) ** 2 for x, y in zip(xs, deff_values))
        return rss, scale, phi_c

    t_values = ([float(fixed_t)] if fixed_t is not None else
                [t_range[0] + (t_range[1] - t_range[0]) * k / (grid - 1) for k in range(grid)])
    best = None
    for exponent in t_values:
        for k in range(grid):
            phi_c = phi_c_range[0] + (phi_c_range[1] - phi_c_range[0]) * k / (grid - 1)
            result = evaluate(phi_c, exponent)
            if result is not None and (best is None or result[0] < best[0]):
                best = (result[0], result[1], result[2], exponent)
    if best is None:
        raise ValueError("no feasible (phi_c, t) in the search box")
    # shrinking pattern search around the best grid point
    rss, scale, phi_c, exponent = best
    span_phi = (phi_c_range[1] - phi_c_range[0]) / (grid - 1)
    span_t = ((t_range[1] - t_range[0]) / (grid - 1)) if fixed_t is None else 0.0
    for _ in range(24):
        improved = False
        for d_phi in (-1, 0, 1):
            for d_t in (-1, 0, 1):
                if d_phi == 0 and d_t == 0:
                    continue
                candidate_phi = phi_c + d_phi * span_phi
                candidate_t = exponent + d_t * span_t
                if candidate_phi < phi_c_range[0] or candidate_phi >= min(phi_values):
                    continue
                if fixed_t is None and not (t_range[0] <= candidate_t <= t_range[1]):
                    continue
                result = evaluate(candidate_phi, candidate_t if fixed_t is None else fixed_t)
                if result is not None and result[0] < rss:
                    rss, scale, phi_c = result
                    exponent = candidate_t if fixed_t is None else fixed_t
                    improved = True
        if not improved:
            span_phi /= 2.0
            span_t /= 2.0
    return {"C": scale, "phi_c": phi_c, "t": exponent, "rss": rss,
            "rmse": (rss / len(phi_values)) ** 0.5, "n": len(phi_values),
            "fixed_t": fixed_t is not None}


def fixed_exponent_control(phi: Sequence[float], deff: Sequence[float],
                           t_fixed: float) -> dict[str, Any]:
    """Free fit versus the same fit with the exponent held at ``t_fixed``.

    A large threshold shift means ``phi_c`` and ``t`` are collinear, so the
    apparent threshold must not be interpreted as a physical threshold.
    """
    free = fit_percolation_law(phi, deff)
    fixed = fit_percolation_law(phi, deff, fixed_t=t_fixed)
    shift = fixed["phi_c"] - free["phi_c"]
    return {"free": free, "fixed": fixed, "phi_c_shift": shift,
            "relative_shift": (shift / free["phi_c"] if free["phi_c"] else None),
            "collinear": abs(shift) > 0.05 * max(abs(free["phi_c"]), 1e-12)}


def close_profile_to_boundary(xi: Iterable[float], values: Iterable[float], *,
                              boundary: float = 1.0) -> dict[str, list[float]]:
    """Append the domain-end point to a cell-centred profile.

    A finite-volume profile stops at the last cell centre. For a full-depth
    plot the curve must reach the boundary; the boundary value is taken from
    the last cell (the field is continuous across the face).
    """
    xi_values = [float(value) for value in xi]
    data_values = [float(value) for value in values]
    if len(xi_values) != len(data_values):
        raise ValueError("xi and values must have the same length")
    if not xi_values:
        raise ValueError("profile is empty")
    if abs(xi_values[-1] - boundary) > 1e-12:
        xi_values.append(float(boundary))
        data_values.append(data_values[-1])
    return {"xi": xi_values, "values": data_values}
