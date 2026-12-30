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


# Wave 1 visual integrity upgrades. These definitions intentionally supersede
# the earlier basic implementations while preserving their public signatures.
def _data_entries(fig: Any, renderer: Any) -> list[dict[str, Any]]:
    """Display-space geometry for data artists, error bars and inset frames."""
    from matplotlib.patches import Rectangle
    from matplotlib.transforms import Bbox

    entries: list[dict[str, Any]] = []
    inset_axes: list[tuple[int, Any, Any]] = []
    for index, ax in enumerate(fig.axes):
        parent = next((candidate for candidate in fig.axes
                       if ax in getattr(candidate, "child_axes", [])), None)
        is_inset = parent is not None or getattr(ax, "_axes_locator", None) is not None
        if is_inset:
            inset_axes.append((index, ax, parent))
            entries.append({
                "kind": "inset_axes_frame", "axes": index,
                "parent_axes": fig.axes.index(parent) if parent in fig.axes else None,
                "bbox": ax.bbox,
            })

        for line in ax.lines:
            if not line.get_visible():
                continue
            points = line.get_transform().transform(line.get_xydata())
            for first, second in zip(points[:-1], points[1:]):
                entries.append({
                    "kind": "line", "axes": index,
                    "segment": (tuple(map(float, first)), tuple(map(float, second))),
                    "bbox": Bbox.from_extents(min(first[0], second[0]),
                                              min(first[1], second[1]),
                                              max(first[0], second[0]),
                                              max(first[1], second[1])),
                })
        for collection in ax.collections:
            if not collection.get_visible():
                continue
            offsets = collection.get_offsets()
            if len(offsets) == 0:
                continue
            points = collection.get_offset_transform().transform(offsets)
            entries.append({
                "kind": "markers", "axes": index,
                "bbox": Bbox.from_extents(min(p[0] for p in points),
                                          min(p[1] for p in points),
                                          max(p[0] for p in points),
                                          max(p[1] for p in points)),
            })
        for container in getattr(ax, "containers", []):
            for patch in getattr(container, "patches", []):
                if isinstance(patch, Rectangle) and patch.get_visible():
                    entries.append({
                        "kind": "bar", "axes": index,
                        "bbox": patch.get_window_extent(renderer=renderer),
                    })
            parts = getattr(container, "lines", None)
            if isinstance(parts, tuple) and len(parts) == 3:
                _data_line, caplines, barlinecols = parts
                for capline in caplines:
                    if not capline.get_visible():
                        continue
                    points = capline.get_transform().transform(capline.get_xydata())
                    if len(points) == 1:
                        entries.append({
                            "kind": "errorbar_cap", "axes": index,
                            "bbox": capline.get_window_extent(renderer=renderer),
                        })
                    for first, second in zip(points[:-1], points[1:]):
                        entries.append({
                            "kind": "errorbar_cap", "axes": index,
                            "segment": (tuple(map(float, first)), tuple(map(float, second))),
                            "bbox": Bbox.from_extents(min(first[0], second[0]),
                                                      min(first[1], second[1]),
                                                      max(first[0], second[0]),
                                                      max(first[1], second[1])),
                        })
                for bar_collection in barlinecols:
                    if not bar_collection.get_visible():
                        continue
                    for segment in bar_collection.get_segments():
                        points = bar_collection.get_transform().transform(segment)
                        if len(points) < 2:
                            continue
                        for first, second in zip(points[:-1], points[1:]):
                            entries.append({
                                "kind": "errorbar_bar", "axes": index,
                                "segment": (tuple(map(float, first)), tuple(map(float, second))),
                                "bbox": Bbox.from_extents(min(first[0], second[0]),
                                                          min(first[1], second[1]),
                                                          max(first[0], second[0]),
                                                          max(first[1], second[1])),
                            })
    for inset_index, _inset_ax, parent in inset_axes:
        if parent is None:
            continue
        for spine_name, spine in parent.spines.items():
            if spine.get_visible():
                entries.append({
                    "kind": "inset_parent_spine", "axes": fig.axes.index(parent),
                    "inset_axes": inset_index, "spine": spine_name,
                    "bbox": spine.get_window_extent(renderer=renderer),
                })
    # Axes.inset_axes() stores inset axes in parent.child_axes rather than
    # fig.axes on supported Matplotlib versions. Walk those children explicitly.
    seen_insets = {id(inset_ax) for _index, inset_ax, _parent in inset_axes}
    child_number = 0
    for parent_index, parent in enumerate(fig.axes):
        for child in getattr(parent, "child_axes", []):
            if id(child) in seen_insets:
                continue
            seen_insets.add(id(child))
            inset_index = len(fig.axes) + child_number
            child_number += 1
            entries.append({
                "kind": "inset_axes_frame", "axes": inset_index,
                "parent_axes": parent_index, "bbox": child.bbox,
            })
            for spine_name, spine in parent.spines.items():
                if spine.get_visible():
                    entries.append({
                        "kind": "inset_parent_spine", "axes": parent_index,
                        "inset_axes": inset_index, "spine": spine_name,
                        "bbox": spine.get_window_extent(renderer=renderer),
                    })
    return entries


def zero_overlap_gate(fig: Any, *, tolerance_px: float = 0.05) -> dict[str, Any]:
    """No label/label, label/data or inset-frame collision in rendered pixels."""
    renderer = _renderer(fig)
    labels = _label_entries(fig, renderer)
    data = _data_entries(fig, renderer)
    collisions: list[dict[str, Any]] = []
    segment_kinds = {"line", "errorbar_cap", "errorbar_bar"}

    for position, first in enumerate(labels):
        for second in labels[position + 1:]:
            if _overlap(first["bbox"], second["bbox"], tolerance_px):
                collisions.append({
                    "kind": "label_label",
                    "first": {"kind": first["kind"], "label": first["label"],
                              "bbox_px": _bbox_record(first["bbox"])},
                    "second": {"kind": second["kind"], "label": second["label"],
                               "bbox_px": _bbox_record(second["bbox"])},
                })
        for element in data:
            if element["kind"] == "inset_parent_spine":
                continue
            if element["kind"] == "inset_axes_frame" and first["axes"] == element["axes"]:
                continue
            collided = (
                _segment_intersects_bbox(*element["segment"], first["bbox"])
                if element["kind"] in segment_kinds and "segment" in element
                else _overlap(first["bbox"], element["bbox"], tolerance_px)
            )
            if collided:
                collisions.append({
                    "kind": "label_data", "label": first["label"],
                    "data_kind": element["kind"],
                    "bbox_px": _bbox_record(first["bbox"]),
                    "data_bbox_px": _bbox_record(element["bbox"]),
                })

    frames = [item for item in data if item["kind"] == "inset_axes_frame"]
    for frame in frames:
        for label in labels:
            if label["axes"] == frame["axes"]:
                continue
            if _overlap(frame["bbox"], label["bbox"], tolerance_px):
                collisions.append({
                    "kind": "inset_axes_collision", "inset_axes": frame["axes"],
                    "other_kind": label["kind"], "other_label": label["label"],
                    "inset_bbox_px": _bbox_record(frame["bbox"]),
                    "other_bbox_px": _bbox_record(label["bbox"]),
                })
        for other in data:
            if other is frame or other["kind"] in {"inset_axes_frame", "inset_parent_spine"}:
                continue
            # An inset commonly overlays the parent's plot area by design; the
            # frame is audited against decorations/spines, not the parent's data.
            if other["axes"] == frame["parent_axes"]:
                continue
            if other["axes"] == frame["axes"]:
                continue
            collided = (
                _segment_intersects_bbox(*other["segment"], frame["bbox"])
                if other["kind"] in segment_kinds and "segment" in other
                else _overlap(frame["bbox"], other["bbox"], tolerance_px)
            )
            if collided:
                collisions.append({
                    "kind": "inset_axes_collision", "inset_axes": frame["axes"],
                    "other_kind": other["kind"], "other_axes": other["axes"],
                    "inset_bbox_px": _bbox_record(frame["bbox"]),
                    "other_bbox_px": _bbox_record(other["bbox"]),
                })
        for spine in (item for item in data
                      if item["kind"] == "inset_parent_spine"
                      and item["inset_axes"] == frame["axes"]):
            if _overlap(frame["bbox"], spine["bbox"], tolerance_px):
                collisions.append({
                    "kind": "inset_axes_collision", "inset_axes": frame["axes"],
                    "other_kind": "parent_spine", "spine": spine["spine"],
                    "inset_bbox_px": _bbox_record(frame["bbox"]),
                    "other_bbox_px": _bbox_record(spine["bbox"]),
                })

    return {
        "gate": "zero_overlap_gate", "ok": not collisions,
        "tolerance_px": tolerance_px, "n_labels": len(labels),
        "n_data_elements": len(data), "collisions": collisions,
    }


def axes_bounds_gate(fig: Any, *, pad_px: float = 0.0) -> dict[str, Any]:
    """Check non-axis annotation/text and legends against their owning axes."""
    from matplotlib.text import Text

    fig.canvas.draw()
    renderer = fig.canvas.get_renderer()
    failures: list[dict[str, Any]] = []
    checked = 0
    for axes_index, ax in enumerate(fig.axes):
        excluded = {
            id(ax.title), id(ax.xaxis.label), id(ax.yaxis.label),
            id(ax._left_title), id(ax._right_title),
        }
        for axis in (ax.xaxis, ax.yaxis):
            for tick in axis.get_major_ticks() + axis.get_minor_ticks():
                excluded.update((id(tick.label1), id(tick.label2)))
        for artist in ax.texts:
            if not isinstance(artist, Text) or not artist.get_visible():
                continue
            label = str(artist.get_text()).strip()
            if not label or id(artist) in excluded:
                continue
            bbox = artist.get_window_extent(renderer=renderer)
            is_external_panel_letter = (
                re.fullmatch(r"[a-z]", label) is not None
                and bbox.x1 <= ax.bbox.x0 + float(pad_px)
                and bbox.y0 >= ax.bbox.y1 - float(pad_px)
            )
            if is_external_panel_letter:
                continue
            checked += 1
            bounds = ax.bbox
            inside = (
                bbox.x0 >= bounds.x0 - float(pad_px)
                and bbox.y0 >= bounds.y0 - float(pad_px)
                and bbox.x1 <= bounds.x1 + float(pad_px)
                and bbox.y1 <= bounds.y1 + float(pad_px)
            )
            if not inside:
                failures.append({
                    "kind": "text_outside_axes", "axes_index": axes_index,
                    "label": label, "bbox_px": _bbox_record(bbox),
                    "axes_bbox_px": _bbox_record(bounds),
                })
        legend = ax.get_legend()
        if legend is not None and legend.get_visible():
            bbox = legend.get_window_extent(renderer=renderer)
            checked += 1
            bounds = ax.bbox
            if not (
                bbox.x0 >= bounds.x0 - float(pad_px)
                and bbox.y0 >= bounds.y0 - float(pad_px)
                and bbox.x1 <= bounds.x1 + float(pad_px)
                and bbox.y1 <= bounds.y1 + float(pad_px)
            ):
                failures.append({
                    "kind": "legend_outside_axes", "axes_index": axes_index,
                    "bbox_px": _bbox_record(bbox), "axes_bbox_px": _bbox_record(bounds),
                })
        for inset_index, child in enumerate(getattr(ax, "child_axes", [])):
            child_bbox = child.get_window_extent(renderer=renderer)
            checked += 1
            parent_bbox = ax.bbox
            if not (
                child_bbox.x0 >= parent_bbox.x0 - float(pad_px)
                and child_bbox.y0 >= parent_bbox.y0 - float(pad_px)
                and child_bbox.x1 <= parent_bbox.x1 + float(pad_px)
                and child_bbox.y1 <= parent_bbox.y1 + float(pad_px)
            ):
                failures.append({
                    "kind": "inset_axes_outside_parent",
                    "axes_index": axes_index, "inset_index": inset_index,
                    "bbox_px": _bbox_record(child_bbox),
                    "axes_bbox_px": _bbox_record(parent_bbox),
                })
    return {
        "gate": "axes_bounds_gate", "ok": not failures,
        "pad_px": float(pad_px), "checked_artists": checked, "failures": failures,
    }


def _split_mathtext(text: str) -> tuple[str, list[str], bool]:
    """Return ordinary text, math segments, and whether dollar delimiters are balanced."""
    dollars: list[int] = []
    for index, char in enumerate(text):
        if char != "$":
            continue
        slash_count = 0
        cursor = index - 1
        while cursor >= 0 and text[cursor] == "\\":
            slash_count += 1
            cursor -= 1
        if slash_count % 2 == 0:
            dollars.append(index)
    balanced = len(dollars) % 2 == 0
    plain_parts: list[str] = []
    math_parts: list[str] = []
    cursor = 0
    for start, end in zip(dollars[0::2], dollars[1::2]):
        plain_parts.append(text[cursor:start])
        math_parts.append(text[start + 1:end])
        cursor = end + 1
    plain_parts.append(text[cursor:])
    return " ".join(plain_parts), math_parts, balanced


def _sentence_case_source(source: str) -> bool:
    tail = source.rsplit(".", 1)[-1]
    return (tail in {"xlabel", "ylabel", "title", "left_title", "right_title", "legend"}
            or source.startswith("figure.text") or source.startswith("figure.legend"))


def _garbled_question_mark(text: str) -> bool:
    """Detect replacement-like question marks, but allow ordinary sentence-final '?'."""
    return bool(re.search(
        r"(?:^|[\s([{])\?(?=[A-Za-z0-9µμÅ°])"
        r"|(?<=[A-Za-z0-9])\?(?=[A-Za-z0-9])"
        r"|(?<=[A-Za-z])\?(?=[+\-0-9])",
        text,
    ))


def figure_text_integrity_gate(
    fig: Any,
    *,
    allow_formulas: Iterable[str] = (),
    allow_identifiers: Iterable[str] = (),
    allow_lowercase: Iterable[str] = (),
    allow_garbled: Iterable[str] = (),
    allow_missing_glyphs: Iterable[str] = (),
    allow_unit_exponents: Iterable[str] = (),
    allow_ion_charges: Iterable[str] = (),
    allow_raw_carets: Iterable[str] = (),
    allow_malformed_mathtext: Iterable[str] = (),
    preserve_tokens: Sequence[str] = (),
) -> dict[str, Any]:
    """Enforce scientific figure text, mathtext, unit, capitalization and glyph integrity.

    All allow-lists are explicit per-figure exceptions. Ordinary text is checked
    against the actual resolved font file; math segments are checked separately
    because Matplotlib mathtext owns their glyph fallback and syntax.
    """
    import unicodedata
    from matplotlib import font_manager
    from matplotlib.ft2font import FT2Font
    from matplotlib.text import Text

    formulas_allowed = set(allow_formulas)
    identifiers_allowed = set(allow_identifiers)
    lowercase_allowed = set(allow_lowercase)
    garbled_allowed = set(allow_garbled)
    glyphs_allowed = set(allow_missing_glyphs)
    units_allowed = set(allow_unit_exponents)
    ions_allowed = set(allow_ion_charges)
    carets_allowed = set(allow_raw_carets)
    mathtext_allowed = set(allow_malformed_mathtext)

    formula_re = re.compile(r"\b(?:[A-Z][a-z]?\d*)+\b")
    identifier_re = re.compile(r"\b[A-Za-z]+_[A-Za-z0-9_]+\b")
    code_scientific_notation_re = re.compile(
        r"(?<![A-Za-z0-9])[-+]?(?:\d+(?:\.\d*)?|\.\d+)[eE][-+]?\d+(?![A-Za-z0-9])"
    )
    figure_pipeline_jargon_re = re.compile(
        r"(?i:<NA>|(?<!\w)NaN(?!\w)|(?<!\w)None(?!\w)|"
        r"(?<!\w)w5\s+prior(?!\w)|(?<!\w)PASS(?!\w)|"
        r"(?<!\w)drop\s+study(?!\w))|"
        r"(?<![A-Za-z0-9])v[12](?![A-Za-z0-9])"
    )
    footer_color_pseudolegend_re = re.compile(
        r"(?i)\b(?:blue|red|orange|grey|gray|green)\s*:\s*[^;\n]+;\s*"
        r"(?:blue|red|orange|grey|gray|green)\s*:"
    )
    unit_re = re.compile(
        r"(?:\(\s*A\s*\)|\b(?:eV|meV|keV|J|kJ|nm|pm|cm|mm|m)\s*/\s*A\b|/\s*A\b)"
    )
    unit_exponent_re = re.compile(
        r"(?<![A-Za-z0-9])(?:mAh|mA|cm|mm|nm|pm|km|m|s|L|mol|K|g|M|Pa|kPa|MPa|Hz|W|J|C|A|V|F|S|Ohm|Ω)\s*-\s*\d+\b"
        r"|(?<![A-Za-z0-9])10-\d+\b"
        r"|(?<![A-Za-z0-9])(?:cm|mm|nm|m)\d+/\s*[A-Za-zµμ]+"
    )
    ion_charge_re = re.compile(
        r"(?<![A-Za-z0-9])(?:Zn2\+|Fe3\+|Cu2\+|Li\+|Na\+|H\+|OH-|SO42-|PO43-)(?![A-Za-z0-9])"
    )
    unsupported_macro_re = re.compile(r"\\(?:text|AA|degree)\b")
    unbraced_script_re = re.compile(r"(?<!\\)[_^](?:-[A-Za-z0-9]+|[A-Za-z0-9]{2,})")

    failures: list[dict[str, Any]] = []
    scanned: list[dict[str, Any]] = []
    seen: set[int] = set()
    font_cache: dict[str, Any] = {}

    def fail(kind: str, token: str, raw: str, source: str, **details: Any) -> None:
        failures.append({"kind": kind, "token": token, "text": raw, "source": source, **details})

    def inspect(artist: Any, source: str) -> None:
        if id(artist) in seen or not isinstance(artist, Text):
            return
        seen.add(id(artist))
        if not artist.get_visible():
            return
        raw = str(artist.get_text()).strip()
        if not raw:
            return
        plain, math_parts, dollars_balanced = _split_mathtext(raw)
        plain = plain.strip()
        scanned.append({"text": raw, "source": source})

        # Scientific values must use mathematical notation, never code-style e notation.
        for match in code_scientific_notation_re.finditer(raw):
            token = match.group(0)
            if token not in identifiers_allowed and raw not in identifiers_allowed:
                fail("code_scientific_notation", token, raw, source)
        # Internal pipeline states and dataframe placeholders are not figure language.
        for match in figure_pipeline_jargon_re.finditer(raw):
            token = match.group(0)
            if token not in identifiers_allowed and raw not in identifiers_allowed:
                fail("figure_pipeline_jargon", token, raw, source)

        if not dollars_balanced and raw not in mathtext_allowed:
            fail("malformed_mathtext", "unpaired_dollar", raw, source)
        for segment in math_parts:
            if unsupported_macro_re.search(segment) and raw not in mathtext_allowed:
                match = unsupported_macro_re.search(segment)
                fail("malformed_mathtext", match.group(0), raw, source)
            if unbraced_script_re.search(segment) and raw not in mathtext_allowed:
                match = unbraced_script_re.search(segment)
                fail("malformed_mathtext", match.group(0), raw, source)
            depth = 0
            for char in segment:
                if char == "{":
                    depth += 1
                elif char == "}":
                    depth -= 1
                if depth < 0:
                    break
            if depth != 0 and raw not in mathtext_allowed:
                fail("malformed_mathtext", "unbalanced_braces", raw, source)
        # The unsupported-macro guard also catches accidental LaTeX commands
        # pasted into ordinary text before they reach Matplotlib's math parser.
        if unsupported_macro_re.search(raw) and raw not in mathtext_allowed:
            match = unsupported_macro_re.search(raw)
            if not any(item.get("token") == match.group(0) and item.get("text") == raw
                       for item in failures if item.get("kind") == "malformed_mathtext"):
                fail("malformed_mathtext", match.group(0), raw, source)

        if _sentence_case_source(source) and raw not in lowercase_allowed:
            from .figure_labels import normalize_sentence_case
            first_line = raw.split("\n", 1)[0]
            normalized = normalize_sentence_case(first_line, preserve_tokens=preserve_tokens)
            if normalized != first_line:
                first_word = re.match(r"""^[\s"'“‘([{]*([A-Za-z]{2,})""", first_line)
                fail("lowercase_leading_word", first_word.group(1) if first_word else first_line,
                     raw, source)

        for index, char in enumerate(raw):
            if char == "\uFFFD":
                token = f"U+{ord(char):04X}"
                if raw not in garbled_allowed and token not in garbled_allowed:
                    fail("garbled_text", token, raw, source)
        for char in plain:
            if unicodedata.category(char) == "Cc" and char not in "\t\r\n" and raw not in garbled_allowed:
                fail("garbled_text", f"U+{ord(char):04X}", raw, source)
        if _garbled_question_mark(plain) and raw not in garbled_allowed:
            fail("garbled_text", "unexpected_question_mark", raw, source)

        for match in formula_re.finditer(plain):
            token = match.group(0)
            if any(character.isdigit() for character in token) and token not in formulas_allowed:
                fail("unsubscripted_formula", token, raw, source)
        if unit_re.search(plain):
            fail("ascii_angstrom", "A", raw, source)
        for match in identifier_re.finditer(plain):
            token = match.group(0)
            if token not in identifiers_allowed:
                fail("code_identifier", token, raw, source)
        for match in unit_exponent_re.finditer(plain):
            token = match.group(0).strip()
            if raw not in units_allowed and token not in units_allowed:
                fail("unformatted_unit_exponent", token, raw, source)
        for match in ion_charge_re.finditer(plain):
            token = match.group(0)
            if raw not in ions_allowed and token not in ions_allowed:
                fail("unformatted_ion_charge", token, raw, source)
        if "^" in plain and raw not in carets_allowed:
            fail("raw_caret_outside_math", "^", raw, source)

        if plain:
            try:
                font_path = font_manager.findfont(artist.get_fontproperties())
                font = font_cache.get(font_path)
                if font is None:
                    font = FT2Font(font_path)
                    font_cache[font_path] = font
                missing = sorted({
                    char for char in plain
                    if not char.isspace() and font.get_char_index(ord(char)) == 0
                }, key=ord)
                for char in missing:
                    token = f"U+{ord(char):04X}"
                    if char not in glyphs_allowed and token not in glyphs_allowed and raw not in glyphs_allowed:
                        fail("missing_font_glyph", token, raw, source, character=char)
            except (OSError, RuntimeError, ValueError) as exc:
                fail("missing_font_glyph", "font_load_error", raw, source, error=str(exc))

    def figure_y_for_text(artist: Any) -> float | None:
        try:
            display_xy = artist.get_transform().transform(artist.get_position())
            figure_xy = fig.transFigure.inverted().transform(display_xy)
            return float(figure_xy[1])
        except (AttributeError, TypeError, ValueError):
            return None

    visible_axes = [ax for ax in fig.axes if ax.get_visible()]
    lowest_main_axes_bottom = (
        min(float(ax.get_position().y0) for ax in visible_axes)
        if visible_axes else None
    )

    def inspect_footer_text(artist: Any, source: str) -> None:
        if not artist.get_visible():
            return
        raw = str(artist.get_text()).strip()
        if not raw:
            return
        word_count = len(re.findall(r"\b[\w]+(?:[-'][\w]+)*\b", raw))
        color_match = footer_color_pseudolegend_re.search(raw)
        reasons = []
        if word_count > 15:
            reasons.append("more_than_15_words")
        if color_match:
            reasons.append("color_pseudo_legend")
        if reasons:
            fail(
                "figure_footer_text_dump", ",".join(reasons), raw, source,
                word_count=word_count,
            )

    # Figure-level text is always scanned for footer-like prose; axes text is
    # checked only when its anchor lies below the bottom of every visible axes.
    for index, artist in enumerate(fig.texts):
        inspect_footer_text(artist, f"figure.text[{index}]")
    if lowest_main_axes_bottom is not None:
        for axes_index, ax in enumerate(fig.axes):
            for text_index, artist in enumerate(ax.texts):
                artist_y = figure_y_for_text(artist)
                if artist_y is not None and artist_y < lowest_main_axes_bottom - 1e-6:
                    inspect_footer_text(
                        artist, f"axes[{axes_index}].footer_text[{text_index}]"
                    )

    def visible_labels(ax: Any) -> set[str]:
        candidates = [*ax.lines, *ax.collections, *ax.patches, *ax.artists, *ax.images]
        visible_container_labels = set()
        for container in getattr(ax, "containers", []):
            parts = []
            for part in getattr(container, "lines", ()) or ():
                if isinstance(part, (tuple, list)):
                    parts.extend(part)
                elif part is not None:
                    parts.append(part)
            parts.extend(getattr(container, "patches", ()) or ())
            if any(getattr(part, "get_visible", lambda: False)() for part in parts):
                label = str(getattr(container, "get_label", lambda: "")())
                if label and not label.startswith("_"):
                    visible_container_labels.add(label)
            candidates.extend(parts)
        result: set[str] = set()
        for item in candidates:
            getter = getattr(item, "get_label", None)
            if callable(getter) and getattr(item, "get_visible", lambda: False)():
                label = str(getter())
                if label and not label.startswith("_"):
                    result.add(label)
        return result | visible_container_labels

    for axes_index, ax in enumerate(fig.axes):
        for artist in ax.texts:
            inspect(artist, f"axes[{axes_index}].text")
        for axis_name, axis in (("x", ax.xaxis), ("y", ax.yaxis)):
            for tick in axis.get_major_ticks() + axis.get_minor_ticks():
                inspect(tick.label1, f"axes[{axes_index}].{axis_name}tick")
                inspect(tick.label2, f"axes[{axes_index}].{axis_name}tick")
        for source, artist in (
            ("xlabel", ax.xaxis.label), ("ylabel", ax.yaxis.label),
            ("title", ax.title), ("left_title", ax._left_title),
            ("right_title", ax._right_title),
        ):
            inspect(artist, f"axes[{axes_index}].{source}")
        legend = ax.get_legend()
        if legend is not None and legend.get_visible():
            labels = visible_labels(ax)
            inspect(legend.get_title(), f"axes[{axes_index}].legend")
            for text_artist in legend.get_texts():
                inspect(text_artist, f"axes[{axes_index}].legend")
                label = str(text_artist.get_text()).strip()
                if label and label not in labels:
                    failures.append({
                        "kind": "ghost_legend_item", "axes_index": axes_index,
                        "label": label,
                    })
    for index, artist in enumerate(fig.texts):
        inspect(artist, f"figure.text[{index}]")
    all_labels = set().union(*(visible_labels(ax) for ax in fig.axes)) if fig.axes else set()
    for legend_index, legend in enumerate(getattr(fig, "legends", [])):
        inspect(legend.get_title(), f"figure.legend[{legend_index}]")
        for text_artist in legend.get_texts():
            inspect(text_artist, f"figure.legend[{legend_index}]")
            label = str(text_artist.get_text()).strip()
            if label and label not in all_labels:
                failures.append({
                    "kind": "ghost_legend_item", "legend_index": legend_index,
                    "label": label,
                })
    return {
        "gate": "figure_text_integrity_gate", "ok": not failures,
        "checked_text_count": len(scanned), "texts": scanned, "failures": failures,
    }


def panel_label_consistency_gate(
    fig: Any,
    *,
    axes: Sequence[Any] | None = None,
    tol_px: float = 6.0,
    inside_tol_px: float = 1.0,
    pattern: str = r"^[a-z]$",
    homogeneous_grid: bool = False,
) -> dict[str, Any]:
    """Validate panel letters outside data axes or inside microscopy image axes."""
    from matplotlib.text import Text

    fig.canvas.draw()
    renderer = fig.canvas.get_renderer()
    axes_list = list(fig.axes) if axes is None else list(axes)
    regex = re.compile(pattern)
    records: list[dict[str, Any]] = []

    def microscopy_axis(host: Any) -> bool:
        images = getattr(host, "images", ())
        spines = getattr(host, "spines", {})
        return bool(images) and bool(spines) and all(
            not spine.get_visible() for spine in spines.values()
        )

    def collect(artist: Any, host: Any, level: str) -> None:
        label = str(artist.get_text()).strip()
        if getattr(artist, "_microscopy_roi_label", False):
            return
        if label and artist.get_visible() and regex.fullmatch(label):
            records.append({
                "artist": artist, "label": label, "host": host,
                "axes_index": axes_list.index(host) if host in axes_list else None,
                "level": level,
                "microscopy": bool(getattr(artist, "_microscopy_corner_label", False))
                or microscopy_axis(host),
            })

    for ax in axes_list:
        for artist in ax.texts:
            if isinstance(artist, Text):
                collect(artist, ax, "axes")
    for artist in fig.texts:
        if isinstance(artist, Text) and axes_list:
            point = artist.get_transform().transform(artist.get_position())
            collect(
                artist,
                _nearest_axes(axes_list, (float(point[0]), float(point[1]))),
                "figure",
            )

    failures: list[dict[str, Any]] = []
    ordinary_records = [record for record in records if not record["microscopy"]]
    if len(axes_list) <= 1 and ordinary_records:
        failures.append({
            "kind": "single_panel_has_letter",
            "labels": [record["label"] for record in ordinary_records],
        })
        return {
            "gate": "panel_label_consistency_gate", "ok": False,
            "panel_count": len(axes_list), "tol_px": float(tol_px),
            "inside_tol_px": float(inside_tol_px), "labels": [], "failures": failures,
        }
    if homogeneous_grid and len(records) == 1:
        failures.append({
            "kind": "isolated_panel_label", "label": records[0]["label"],
            "axes_index": records[0]["axes_index"],
        })

    measured: list[dict[str, Any]] = []
    for record in records:
        host = record["host"]
        axes_bbox = host.bbox
        artist_bbox = record["artist"].get_window_extent(renderer=renderer)
        anchor = record["artist"].get_transform().transform(
            record["artist"].get_position()
        )
        microscopy = bool(record["microscopy"])
        if microscopy:
            dx = float(artist_bbox.x0) - float(axes_bbox.x0)
            dy = float(axes_bbox.y1) - float(artist_bbox.y1)
        else:
            dx = float(anchor[0]) - float(axes_bbox.x0)
            dy = float(anchor[1]) - float(axes_bbox.y1)
        item = {
            "label": record["label"], "axes_index": record["axes_index"],
            "level": record["level"], "dx_px": round(dx, 3),
            "dy_px": round(dy, 3), "microscopy_corner": microscopy,
            "bbox_px": _bbox_record(artist_bbox),
            "axes_bbox_px": _bbox_record(axes_bbox),
        }
        measured.append(item)
        if microscopy:
            inside_top_left = (
                float(artist_bbox.x0) >= float(axes_bbox.x0) - float(inside_tol_px)
                and float(artist_bbox.y0) >= float(axes_bbox.y0) - float(inside_tol_px)
                and float(artist_bbox.x1) <= float(axes_bbox.x1) + float(inside_tol_px)
                and float(artist_bbox.y1) <= float(axes_bbox.y1) + float(inside_tol_px)
                and float(artist_bbox.x0) <= float(axes_bbox.x0) + 0.5 * float(axes_bbox.width)
                and float(artist_bbox.y1) >= float(axes_bbox.y1) - 0.5 * float(axes_bbox.height)
            )
            if not inside_top_left:
                failures.append({"kind": "microscopy_label_not_inside_top_left", **item})
        elif not (
            float(artist_bbox.x1) <= float(axes_bbox.x0) + float(inside_tol_px)
            and float(artist_bbox.y0) >= float(axes_bbox.y1) - float(inside_tol_px)
        ):
            failures.append({"kind": "not_top_left_outside", **item})

    for microscopy in (False, True):
        group = [item for item in measured if item["microscopy_corner"] is microscopy]
        if group:
            dxs = [item["dx_px"] for item in group]
            dys = [item["dy_px"] for item in group]
            if max(dxs) - min(dxs) > float(tol_px) or max(dys) - min(dys) > float(tol_px):
                failures.append({
                    "kind": "microscopy_offset_spread" if microscopy else "offset_spread",
                    "microscopy_corner": microscopy,
                    "dx_range_px": round(max(dxs) - min(dxs), 3),
                    "dy_range_px": round(max(dys) - min(dys), 3),
                    "tol_px": float(tol_px),
                })
    return {
        "gate": "panel_label_consistency_gate", "ok": not failures,
        "panel_count": len(axes_list), "tol_px": float(tol_px),
        "inside_tol_px": float(inside_tol_px), "labels": measured,
        "failures": failures,
    }

def palette_semantic_lock_gate(
    panel_entity_colors: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    """Fail when a color is reused for a different entity in another panel."""
    from matplotlib.colors import to_rgba

    owners: dict[Any, tuple[str, str]] = {}
    conflicts: list[dict[str, Any]] = []
    for panel_id, mapping in panel_entity_colors.items():
        for entity, color in mapping.items():
            try:
                normalized = tuple(round(float(value), 6) for value in to_rgba(color))
            except (TypeError, ValueError):
                normalized = (str(color).casefold(),)
            previous = owners.get(normalized)
            if previous is not None and previous[0] != str(panel_id) and previous[1] != str(entity):
                conflicts.append({
                    "kind": "semantic_color_reversal", "color": str(color),
                    "first_panel": previous[0], "first_entity": previous[1],
                    "second_panel": str(panel_id), "second_entity": str(entity),
                })
            else:
                owners[normalized] = (str(panel_id), str(entity))
    return {
        "gate": "palette_semantic_lock_gate", "ok": not conflicts,
        "conflicts": conflicts,
    }


def data_sanity_gate(
    series_map: dict[str, Sequence[float]],
    *,
    noise_threshold: float = 1e-7,
    sign_flip_ratio: float = 0.5,
    allow_zero_keys: Iterable[str] = (),
) -> dict[str, Any]:
    """Reject empty series and high-frequency sign-flipping values near zero."""
    allowed = set(allow_zero_keys)
    if not 0.0 <= float(sign_flip_ratio) <= 1.0:
        raise ValueError("sign_flip_ratio must be between 0 and 1")
    if float(noise_threshold) < 0.0:
        raise ValueError("noise_threshold must be non-negative")
    failures: list[dict[str, Any]] = []
    reports: list[dict[str, Any]] = []
    for key, values in series_map.items():
        try:
            count = len(values)
        except TypeError:
            count = 0
        if count == 0:
            failures.append({"kind": "empty_series", "key": str(key), "length": 0})
            continue
        numeric = [float(value) for value in values]
        maximum = max((abs(value) for value in numeric), default=0.0)
        diffs = [right - left for left, right in zip(numeric[:-1], numeric[1:])]
        signs = [1 if value > 0 else -1 for value in diffs if value != 0]
        flip_count = sum(a != b for a, b in zip(signs[:-1], signs[1:]))
        ratio = flip_count / max(1, len(signs) - 1) if len(signs) >= 2 else 0.0
        noise = (
            str(key) not in allowed and 0.0 < maximum < float(noise_threshold)
            and ratio >= float(sign_flip_ratio) and len(signs) >= 2
        )
        record = {
            "key": str(key), "length": count, "max_abs": maximum,
            "sign_flip_ratio": ratio, "floating_point_noise": noise,
        }
        reports.append(record)
        if noise:
            failures.append({"kind": "floating_point_noise", **record})
    return {
        "gate": "data_sanity_gate", "ok": not failures,
        "noise_threshold": float(noise_threshold), "sign_flip_ratio": float(sign_flip_ratio),
        "series": reports, "failures": failures,
    }



def schematic_clarity_gate(
    fig: Any,
    *,
    max_words_per_label: int = 6,
    max_labels_per_axes: int = 8,
    min_whitespace_ratio: float = 0.30,
    whitespace_luminance: float = 0.92,
    require_hierarchy: bool = False,
    roles_present: Iterable[str] | None = None,
) -> dict[str, Any]:
    """Enforce concise labels, panel label density, whitespace and role hierarchy.

    Axis titles/labels and tick labels are deliberately excluded: this gate is
    for explanatory schematic text, not quantitative-axis annotation.
    """
    import numpy as np

    for name, value in (
        ("max_words_per_label", max_words_per_label),
        ("max_labels_per_axes", max_labels_per_axes),
    ):
        if isinstance(value, bool) or not isinstance(value, int) or value < 1:
            raise ValueError(f"{name} must be a positive integer")
    for name, value in (
        ("min_whitespace_ratio", min_whitespace_ratio),
        ("whitespace_luminance", whitespace_luminance),
    ):
        if not math.isfinite(float(value)) or not 0.0 <= float(value) <= 1.0:
            raise ValueError(f"{name} must be between zero and one")

    fig.canvas.draw()
    labels_by_axes: dict[int, list[str]] = {}
    failures: list[dict[str, Any]] = []

    def add_label(text: Any, axes_index: int) -> None:
        value = str(text).strip()
        if not value:
            return
        labels_by_axes.setdefault(axes_index, []).append(value)
        words = re.findall(r"[A-Za-z0-9]+(?:['’\-][A-Za-z0-9]+)*", value)
        if len(words) > max_words_per_label:
            failures.append({
                "kind": "verbose_label", "axes_index": axes_index,
                "label": value, "word_count": len(words),
                "maximum": max_words_per_label,
            })

    for axes_index, ax in enumerate(fig.axes):
        candidates = list(ax.texts) + [ax.title, ax._left_title, ax._right_title]
        legend = ax.get_legend()
        if legend is not None and legend.get_visible():
            candidates.extend(legend.get_texts())
            if legend.get_title().get_text().strip():
                candidates.append(legend.get_title())
        seen: set[int] = set()
        for artist in candidates:
            if id(artist) in seen or not artist.get_visible():
                continue
            seen.add(id(artist))
            add_label(artist.get_text(), axes_index)

    for artist in fig.texts:
        if artist.get_visible():
            add_label(artist.get_text(), -1)

    label_counts = {str(index): len(values) for index, values in labels_by_axes.items()}
    for axes_index, values in labels_by_axes.items():
        if axes_index >= 0 and len(values) > max_labels_per_axes:
            failures.append({
                "kind": "too_many_labels", "axes_index": axes_index,
                "label_count": len(values), "maximum": max_labels_per_axes,
            })
    if len(labels_by_axes.get(-1, [])) > max_labels_per_axes:
        failures.append({
            "kind": "too_many_labels", "axes_index": None,
            "label_count": len(labels_by_axes[-1]), "maximum": max_labels_per_axes,
        })

    width, height = fig.canvas.get_width_height()
    rgba = np.frombuffer(fig.canvas.buffer_rgba(), dtype=np.uint8).reshape(height, width, 4)
    rgb = rgba[..., :3].astype(np.float64) / 255.0
    alpha = rgba[..., 3:4].astype(np.float64) / 255.0
    rgb = rgb * alpha + (1.0 - alpha)
    linear = np.where(rgb <= 0.04045, rgb / 12.92,
                      ((rgb + 0.055) / 1.055) ** 2.4)
    luminance = (
        0.2126 * linear[..., 0] +
        0.7152 * linear[..., 1] +
        0.0722 * linear[..., 2]
    )
    whitespace_ratio = float(np.mean(luminance >= float(whitespace_luminance)))
    if whitespace_ratio < float(min_whitespace_ratio):
        failures.append({
            "kind": "overcrowded_canvas",
            "whitespace_ratio": round(whitespace_ratio, 5),
            "minimum": float(min_whitespace_ratio),
            "whitespace_luminance": float(whitespace_luminance),
        })

    if roles_present is None:
        discovered: set[str] = set()
        for ax in fig.axes:
            for artist in ax.get_children():
                role = getattr(artist, "_schematic_role", None)
                if role in {"primary", "secondary", "background"}:
                    discovered.add(role)
                gid = getattr(artist, "get_gid", lambda: None)()
                if isinstance(gid, str) and gid.startswith("schematic-role-"):
                    discovered.add(gid.removeprefix("schematic-role-"))
        roles = discovered
    else:
        roles = {str(role) for role in roles_present}
    has_background = "background" in roles or "secondary" in roles
    if require_hierarchy and not ("primary" in roles and has_background):
        failures.append({
            "kind": "missing_visual_hierarchy",
            "roles_present": sorted(roles),
            "required": ["primary", "background_or_secondary"],
        })

    return {
        "gate": "schematic_clarity_gate",
        "ok": not failures,
        "thresholds": {
            "max_words_per_label": max_words_per_label,
            "max_labels_per_axes": max_labels_per_axes,
            "min_whitespace_ratio": float(min_whitespace_ratio),
            "whitespace_luminance": float(whitespace_luminance),
            "require_hierarchy": bool(require_hierarchy),
        },
        "label_counts": label_counts,
        "whitespace_ratio": whitespace_ratio,
        "roles_present": sorted(roles),
        "failures": failures,
    }
