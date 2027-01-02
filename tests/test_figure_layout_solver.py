"""Offline renderer-level regressions for the measured figure layout solver."""

from __future__ import annotations

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt
from matplotlib.cm import ScalarMappable
from matplotlib.colors import Normalize

from data_analysis.figure_layout_solver import ColNode, PanelNode, RowNode, solve_figure_layout
from data_analysis.figure_style import load_style_profile


def _overlap(first, second) -> bool:
    return (min(first.x1, second.x1) > max(first.x0, second.x0) and
            min(first.y1, second.y1) > max(first.y0, second.y0))


def _colorbar(fig, rect=(0.8, 0.2, 0.025, 0.55), label="Scale"):
    cax = fig.add_axes(rect)
    bar = fig.colorbar(ScalarMappable(norm=Normalize(0, 1), cmap="viridis"), cax=cax)
    bar.set_label(label, rotation=270, labelpad=10)
    return bar


def test_inner_rotated_colorbar_title_clears_neighbor_ylabel() -> None:
    fig, (left, right) = plt.subplots(1, 2)
    left.plot([0, 1, 2], [0, 1, 0])
    right.plot([0, 1, 2], [1, 0, 1])
    right.set_ylabel("Neighbor vertical axis title")
    bar = _colorbar(fig, label="Long inner color scale title")
    result = solve_figure_layout(fig, RowNode([PanelNode(left, "a", cbar=bar), PanelNode(right, "b")]))
    renderer = fig.canvas.get_renderer()
    colorbar_label = bar.ax.yaxis.label.get_window_extent(renderer)
    neighbor_ylabel = right.yaxis.label.get_window_extent(renderer)
    assert result["converged"] is True
    assert result["sibling_overlaps"] == 0
    assert result["in_bounds"] is True
    assert not _overlap(colorbar_label, neighbor_ylabel)
    plt.close(fig)


def test_rightmost_colorbar_long_rotated_title_stays_inside_canvas() -> None:
    fig, ax = plt.subplots()
    ax.plot([0, 1, 2], [1, 2, 1])
    bar = _colorbar(fig, label="A deliberately long rotated colorbar title")
    result = solve_figure_layout(fig, RowNode([PanelNode(ax, "a", cbar=bar)]))
    renderer = fig.canvas.get_renderer()
    title_box = bar.ax.yaxis.label.get_window_extent(renderer)
    assert result["in_bounds"] is True
    assert title_box.x1 <= fig.bbox.x1
    plt.close(fig)


def test_3d_colorbar_is_placed_outside_z_axis_tight_bbox() -> None:
    fig = plt.figure()
    ax = fig.add_subplot(111, projection="3d")
    ax.plot([0, 1, 0], [0, 0, 1], [0, 1, 0], alpha=0.7)
    ax.set_zlabel("Vertical coordinate")
    bar = _colorbar(fig, label="3D scale")
    result = solve_figure_layout(fig, RowNode([PanelNode(ax, "a", cbar=bar)]))
    renderer = fig.canvas.get_renderer()
    ax_tight = ax.get_tightbbox(renderer)
    cbar_core = bar.ax.get_window_extent(renderer)
    assert result["converged"] is True
    assert cbar_core.x0 >= ax_tight.x1
    assert not _overlap(ax_tight, bar.ax.get_tightbbox(renderer))
    plt.close(fig)


def test_equal_aspect_nested_row_aligns_with_flexible_neighbor() -> None:
    fig, (equal_ax, flex_ax) = plt.subplots(1, 2)
    equal_ax.plot([0, 1], [0, 1])
    equal_ax.set_aspect("equal")
    flex_ax.bar([0, 1, 2], [2, 1, 3])
    result = solve_figure_layout(
        fig,
        RowNode([ColNode([PanelNode(equal_ax, "a")]), ColNode([PanelNode(flex_ax, "b")])]),
    )
    equal_box = equal_ax.get_window_extent(fig.canvas.get_renderer())
    flex_box = flex_ax.get_window_extent(fig.canvas.get_renderer())
    assert abs(equal_box.height - flex_box.height) < 1.0
    assert result["sibling_overlaps"] == 0
    assert result["in_bounds"] is True
    plt.close(fig)


def test_shared_colorbar_and_top_legend_align_panel_letters() -> None:
    fig, (left, right) = plt.subplots(1, 2)
    first, = left.plot([0, 1, 2], [1, 2, 1], label="First")
    second, = right.plot([0, 1, 2], [2, 1, 2], label="Second")
    shared_bar = _colorbar(fig, label="Shared scale")
    shared_legend = fig.legend([first, second], ["First", "Second"], loc="upper center")
    result = solve_figure_layout(
        fig,
        RowNode([PanelNode(left, "a"), PanelNode(right, "b")],
                shared_cbar=shared_bar, shared_legend=shared_legend),
    )
    renderer = fig.canvas.get_renderer()
    left_core = left.get_window_extent(renderer)
    right_core = right.get_window_extent(renderer)
    cbar_core = shared_bar.ax.get_window_extent(renderer)
    label_a, label_b = fig.texts[-2:]
    label_a_box = label_a.get_window_extent(renderer)
    label_b_box = label_b.get_window_extent(renderer)
    legend_box = shared_legend.get_window_extent(renderer)
    assert abs(cbar_core.y0 - min(left_core.y0, right_core.y0)) < 1.0
    assert abs(cbar_core.y1 - max(left_core.y1, right_core.y1)) < 1.0
    assert abs(label_a_box.y1 - label_b_box.y1) < 1.0
    assert not _overlap(label_a_box, legend_box)
    assert not _overlap(label_b_box, legend_box)
    assert result["in_bounds"] is True
    plt.close(fig)


def test_two_by_two_col_layout_orders_rows_and_styles_panel_labels() -> None:
    fig, axes = plt.subplots(2, 2)
    for index, ax in enumerate(axes.flat):
        ax.plot([0, 1, 2], [index, index + 1, index])
    profile = load_style_profile()
    result = solve_figure_layout(
        fig,
        ColNode([
            RowNode([PanelNode(axes[0, 0], "a"), PanelNode(axes[0, 1], "b")]),
            RowNode([PanelNode(axes[1, 0], "c"), PanelNode(axes[1, 1], "d")]),
        ]),
        profile=profile,
    )
    renderer = fig.canvas.get_renderer()
    top_row = [axes[0, 0].get_window_extent(renderer),
               axes[0, 1].get_window_extent(renderer)]
    bottom_row = [axes[1, 0].get_window_extent(renderer),
                  axes[1, 1].get_window_extent(renderer)]
    assert min(box.y0 for box in top_row) > max(box.y1 for box in bottom_row)

    labels = {
        artist.get_text(): artist
        for artist in fig.texts
        if getattr(artist, "_panel_label", False)
    }
    assert set(labels) == {"a", "b", "c", "d"}
    typography = profile["typography"]
    for artist in labels.values():
        assert artist.get_fontweight() == "bold"
        assert artist.get_fontsize() == float(typography["panel_label_pt"])
        assert artist.get_fontfamily() == [typography["panel_label_family"]]
        assert artist.get_ha() == "left"
        assert artist.get_va() == "top"
    assert result["in_bounds"] is True
    assert result["sibling_overlaps"] == 0
    plt.close(fig)


def test_nested_row_panel_labels_align_above_shared_legend() -> None:
    fig, (left, right) = plt.subplots(1, 2)
    first, = left.plot([0, 1, 2], [1, 2, 1], label="Left")
    second, = right.plot([0, 1, 2], [2, 1, 2], label="Right")
    shared_legend = fig.legend([first, second], ["L", "R"], loc="upper center")
    result = solve_figure_layout(
        fig,
        RowNode([
            RowNode([PanelNode(left)], panel_id="a"),
            RowNode([PanelNode(right)], panel_id="b", shared_legend=shared_legend),
        ]),
    )
    renderer = fig.canvas.get_renderer()
    labels = {
        artist.get_text(): artist
        for artist in fig.texts
        if getattr(artist, "_panel_label", False)
    }
    assert set(labels) == {"a", "b"}
    label_a = labels["a"].get_window_extent(renderer)
    label_b = labels["b"].get_window_extent(renderer)
    legend_box = shared_legend.get_window_extent(renderer)
    assert abs(label_a.y1 - label_b.y1) < 1.0
    assert not _overlap(label_a, legend_box)
    assert not _overlap(label_b, legend_box)
    for label_box in (label_a, label_b):
        assert label_box.x0 >= fig.bbox.x0
        assert label_box.y0 >= fig.bbox.y0
        assert label_box.x1 <= fig.bbox.x1
        assert label_box.y1 <= fig.bbox.y1
    assert result["in_bounds"] is True
    plt.close(fig)


def test_fixed_point_converges_and_only_scatter_legend_proxy_is_lightened() -> None:
    fig, ax = plt.subplots()
    scatter = ax.scatter([0, 1, 2], [1, 2, 1], alpha=0.25, label="Low opacity")
    legend = ax.legend()
    handle = legend.legend_handles[0]
    result = solve_figure_layout(fig, RowNode([PanelNode(ax, "a", legend=legend)]), max_iters=5)
    assert result["converged"] is True
    assert result["iterations"] <= 5
    assert result["max_delta_mm"] < 0.15
    assert abs(handle.get_alpha() - 0.95) < 1e-9
    assert abs(scatter.get_alpha() - 0.25) < 1e-9
    plt.close(fig)

def test_ax_owned_external_top_legend_is_not_double_counted() -> None:
    fig, ax = plt.subplots()
    ax.plot([0, 1, 2], [1, 2, 1], label="Measured series")
    legend = ax.legend(loc="upper center", bbox_to_anchor=(0.5, 1.12))
    result = solve_figure_layout(
        fig,
        RowNode([PanelNode(ax, "a", legend=legend, legend_position="top")]),
        max_iters=5,
    )
    renderer = fig.canvas.get_renderer()
    legend_box = legend.get_window_extent(renderer)
    was_visible = legend.get_visible()
    legend.set_visible(False)
    axis_box = ax.get_tightbbox(renderer)
    legend.set_visible(was_visible)
    label = next(
        artist for artist in fig.texts
        if getattr(artist, "_panel_label", False) and artist.get_text() == "a"
    )
    assert result["converged"] is True
    assert result["iterations"] <= 5
    assert result["max_delta_mm"] < 0.15
    assert result["in_bounds"] is True
    assert not _overlap(axis_box, legend_box)
    assert not _overlap(label.get_window_extent(renderer), legend_box)
    plt.close(fig)


def test_asymmetric_row_with_nested_column_aligns_outer_core_edges() -> None:
    fig, axes = plt.subplots(3, 1)
    ax_a, ax_b, ax_c = axes
    for index, ax in enumerate(axes):
        ax.plot([0, 1, 2], [index, index + 1, index])
    result = solve_figure_layout(
        fig,
        RowNode([
            PanelNode(ax_a, "a"),
            ColNode([PanelNode(ax_b, "b"), PanelNode(ax_c, "c")]),
        ]),
    )
    renderer = fig.canvas.get_renderer()
    box_a = ax_a.get_window_extent(renderer)
    box_b = ax_b.get_window_extent(renderer)
    box_c = ax_c.get_window_extent(renderer)
    labels = {
        artist.get_text(): artist.get_window_extent(renderer)
        for artist in fig.texts if getattr(artist, "_panel_label", False)
    }
    assert abs(box_a.y1 - box_b.y1) < 1.5
    assert abs(box_a.y0 - box_c.y0) < 1.5
    assert abs(labels["a"].y1 - labels["b"].y1) < 1.0
    assert result["converged"] is True
    assert result["sibling_overlaps"] == 0
    assert result["in_bounds"] is True
    plt.close(fig)


def test_asymmetric_nested_branches_have_global_collision_detection() -> None:
    from matplotlib.transforms import Bbox

    fig, axes = plt.subplots(3, 1)
    ax_a, ax_b, ax_c = axes
    for index, ax in enumerate(axes):
        ax.plot([0, 1, 2], [index, index + 1, index])
    ax_b.set_ylabel("A deliberately long vertical axis title for branch B")
    ax_b.set_xlabel("A long horizontal axis title for branch B")
    ax_c.set_ylabel("A deliberately long vertical axis title for branch C")
    ax_c.set_xlabel("A long horizontal axis title for branch C")
    bar_b = _colorbar(fig, rect=(0.82, 0.2, 0.025, 0.55), label="Long scale title for B")
    bar_c = _colorbar(fig, rect=(0.88, 0.2, 0.025, 0.55), label="Long scale title for C")
    result = solve_figure_layout(
        fig,
        RowNode([
            PanelNode(ax_a, "a", aspect=1.0),
            ColNode([
                PanelNode(ax_b, "b", aspect=1.0, cbar=bar_b),
                PanelNode(ax_c, "c", aspect=1.0, cbar=bar_c),
            ]),
        ]),
        width_cm=26.0,
    )
    renderer = fig.canvas.get_renderer()
    boxes = [
        ax_a.get_tightbbox(renderer),
        Bbox.union([ax_b.get_tightbbox(renderer), bar_b.ax.get_tightbbox(renderer)]),
        Bbox.union([ax_c.get_tightbbox(renderer), bar_c.ax.get_tightbbox(renderer)]),
    ]
    assert all(
        not _overlap(boxes[i], boxes[j])
        for i in range(len(boxes)) for j in range(i + 1, len(boxes))
    )
    assert result["sibling_overlaps"] == 0
    assert result["in_bounds"] is True
    plt.close(fig)

