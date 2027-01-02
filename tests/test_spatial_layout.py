"""Offline contracts for spatial layout and typography locking."""
from __future__ import annotations

import json
from pathlib import Path

import pytest


def _plotting():
    pytest.importorskip("matplotlib")
    import matplotlib
    matplotlib.use("Agg", force=True)
    import matplotlib.pyplot as plt
    return plt


def _profile():
    return json.loads(
        Path("configs/figure_styles/default_v1.json").read_text(encoding="utf-8")
    )


def _assert_artist_clear_of_curves(ax, artist):
    ax.figure.canvas.draw()
    renderer = ax.figure.canvas.get_renderer()
    artist_box = artist.get_window_extent(renderer=renderer)
    for line in ax.lines:
        line_box = line.get_window_extent(renderer=renderer)
        assert not artist_box.overlaps(line_box), (
            f"placed artist overlaps data line {line.get_label()!r}"
        )


def _axis_metadata(axes):
    return [
        {
            "x": {"label": "Position", "unit": "mm"},
            "y": {"label": "Response", "unit": "a.u."},
        }
        for _ in axes
    ]


def test_find_empty_regions_reports_clear_quadrants():
    plt = _plotting()
    from data_analysis.spatial_layout import find_empty_regions

    fig, ax = plt.subplots(figsize=(6.0, 4.0))
    ax.set_xlim(0, 1)
    ax.set_ylim(0, 1)
    ax.plot([0.05, 0.35], [0.72, 0.96], linewidth=2)
    ax.plot([0.4, 0.95], [0.5, 0.5], linewidth=2)
    regions = find_empty_regions(ax, grid_size=60, pad_mm=1.0, top_k=8)
    quadrants = {item["quadrant"] for item in regions}
    assert "upper right" in quadrants
    assert "lower right" in quadrants
    assert all(item["width_mm"] > 0 and item["height_mm"] > 0 for item in regions)
    assert all(0 <= item["bbox_axes"][0] <= 1 for item in regions)
    plt.close(fig)


def test_inset_and_annotation_use_void_without_changing_font_size():
    plt = _plotting()
    from data_analysis.spatial_layout import (
        find_empty_regions,
        place_annotation_in_void,
        place_inset_in_void,
    )

    fig, ax = plt.subplots(figsize=(6.0, 4.0))
    ax.set_xlim(0, 1)
    ax.set_ylim(0, 1)
    ax.plot([0.05, 0.4], [0.84, 0.95], linewidth=2)
    ax.plot([0.4, 0.95], [0.5, 0.5], linewidth=2)
    regions = find_empty_regions(ax, pad_mm=1.0, top_k=20)
    assert regions
    inset = place_inset_in_void(
        ax, width_frac=0.22, height_frac=0.22,
        preferred_quadrant="lower right", pad_mm=1.0,
    )
    note = place_annotation_in_void(
        ax, "fixed-size note", preferred_quadrant="upper right", fontsize=8.0,
    )
    assert inset.get_position().width / ax.get_position().width == pytest.approx(
        0.22, abs=0.02,
    )
    assert note.get_fontsize() == 8.0
    assert note.get_fontweight() == "normal"
    _assert_artist_clear_of_curves(ax, inset)
    _assert_artist_clear_of_curves(ax, note)
    plt.close(fig)


def test_empty_space_fallback_keeps_annotation_and_legend_font_size():
    plt = _plotting()
    from data_analysis.spatial_layout import place_annotation_in_void, place_legend_in_void

    fig, ax = plt.subplots(figsize=(3.0, 2.0))
    ax.set_xlim(0, 1)
    ax.set_ylim(0, 1)
    ax.plot([0, 1], [0, 1], label="diagonal")
    ax.plot([0, 1], [1, 0], label="counter")
    note = place_annotation_in_void(
        ax, "unavoidable note", fontsize=8.0, pad_mm=8.0,
    )
    legend = place_legend_in_void(ax, profile=_profile(), pad_mm=8.0)
    assert note.get_fontsize() == 8.0
    assert note.get_fontweight() == "normal"
    assert ax.get_ylim()[1] > 1.0
    assert legend is not None
    assert all(label.get_fontsize() >= 7.5 for label in legend.get_texts())
    assert legend.get_frame().get_alpha() == 0.0
    plt.close(fig)


def test_inspection_suggests_duplicate_legend_groups():
    plt = _plotting()
    from data_analysis.spatial_layout import inspect_figure_voids

    fig, axes = plt.subplots(1, 2, figsize=(6.0, 3.0))
    for ax in axes:
        ax.plot([0, 1], [0.2, 0.8], color="#0072B2", label="shared series")
    report = inspect_figure_voids(fig, axes, top_k=2)
    assert len(report["panels"]) == 2
    assert report["duplicate_legend_groups"][0]["axes_indices"] == [0, 1]
    assert report["panels"][0]["size_mm"]["width"] > 0
    plt.close(fig)


def test_typography_normalization_and_export_keep_panel_label_bold(tmp_path: Path):
    plt = _plotting()
    from data_analysis.figure_plotting import (
        export_figure,
        normalize_figure_typography,
    )

    profile = _profile()
    fig, ax = plt.subplots(figsize=(4.0, 3.0))
    annotation = ax.text(
        0.5, 0.5, "annotation", transform=ax.transAxes,
        fontsize=5, fontweight="bold",
    )
    panel = ax.text(-0.1, 1.05, "A", transform=ax.transAxes,
                    fontsize=5, fontweight="bold")
    panel._panel_label = True
    panel.set_fontsize(5)
    allowed_bold = ax.text(0.5, 0.3, "approved", fontsize=5, fontweight="bold")
    allowed_bold._allow_bold = True
    normalize_figure_typography(fig, profile)
    assert annotation.get_fontsize() == 8.0
    assert annotation.get_fontweight() == "normal"
    assert panel.get_fontsize() == 5
    assert panel.get_fontweight() == "bold"
    assert allowed_bold.get_fontsize() == 8.0
    assert allowed_bold.get_fontweight() == "bold"
    annotation.set_fontsize(5)
    annotation.set_fontweight("bold")
    export_figure(
        fig, tmp_path / "typography", profile,
        mode="draft", formats_override=("png", "svg"),
    )
    assert annotation.get_fontsize() == 8.0
    assert annotation.get_fontweight() == "normal"
    assert panel.get_fontweight() == "bold"
    plt.close(fig)


def test_aligned_asymmetric_grid_with_group_and_dual_axis_legends(tmp_path: Path):
    plt = _plotting()
    from data_analysis.figure_plotting import export_figure
    from data_analysis.figure_preflight import preflight_figure
    from data_analysis.figure_style import resolve_font_family
    from data_analysis.spatial_layout import (
        create_aligned_column_grid,
        merge_dual_axis_legend,
        place_annotation_in_void,
        place_group_legend,
        place_inset_in_void,
        place_legend_in_void,
    )

    profile = _profile()
    font_info = resolve_font_family(profile)
    fig, grid, layout = create_aligned_column_grid(
        3, 2, width_cm=17.6, col_width_ratios=(1.0, 1.65),
        row_heights_cm=(4.1, 4.1, 4.1), row_gap_mm=16.0,
        right_pad_mm=20.0, panel_labels="auto",
    )
    flat = [axis for row in grid for axis in row]
    panel_letters = [
        next(text for text in ax.texts if getattr(text, "_panel_label", False)).get_text()
        for ax in flat
    ]
    assert panel_letters == list("abcdef")
    for index, ax in enumerate(flat):
        ax.set_xlim(0, 1)
        ax.set_ylim(0, 1)
        ax.set_xlabel("Position (mm)")
        ax.set_ylabel("Response (a.u.)")
        ax.tick_params(axis="y", pad=8.0)
        ax.plot([0.05, 0.5], [0.22, 0.38], label="Series A", color="#0072B2")
    grid[1][0].plot([0.55, 0.95], [0.5, 0.5], color="#333333", linewidth=1)
    left_group = [grid[row][0] for row in range(3)]
    place_group_legend(fig, left_group, profile)

    for row in (0, 1):
        twin = grid[row][1].twinx()
        twin.set_ylabel("Secondary response (a.u.)")
        twin.tick_params(axis="y", pad=8.0)
        twin.plot([0.1, 0.9], [0.72, 0.62], label="Series B", color="#D55E00")
        merge_dual_axis_legend(grid[row][1], twin, profile=profile)
        assert twin.get_axes_locator() is None
    inset = place_inset_in_void(
        grid[1][0], width_frac=0.2, height_frac=0.2,
        preferred_quadrant="lower right",
    )
    inset.plot([0, 1], [0.1, 0.9])
    note = place_annotation_in_void(
        grid[2][0], "panel note", preferred_quadrant="upper right",
    )
    bottom_legend = place_legend_in_void(
        grid[2][1], profile=profile, preferred_quadrant="upper right",
    )
    assert inset in grid[1][0].child_axes
    assert note.get_fontsize() == 8.0
    assert bottom_legend is not None
    _assert_artist_clear_of_curves(grid[1][0], inset)
    _assert_artist_clear_of_curves(grid[2][0], note)
    _assert_artist_clear_of_curves(grid[2][1], bottom_legend)

    for column in range(2):
        positions = [grid[row][column].get_position() for row in range(3)]
        assert max(item.x0 for item in positions) - min(item.x0 for item in positions) < 1e-9
        assert max(item.x1 for item in positions) - min(item.x1 for item in positions) < 1e-9
    assert all(axis.get_legend() is None for axis in left_group)
    assert all(grid[row][1].get_legend() is None for row in (0, 1))
    assert layout["column_bounds_mm"][1][0] > layout["column_bounds_mm"][0][1]

    outputs = export_figure(
        fig, tmp_path / "aligned", profile,
        mode="draft", formats_override=("png", "svg"),
    )
    report = preflight_figure(
        fig, flat, outputs, profile, axis_metadata=_axis_metadata(flat),
        font_info=font_info, export_mode="draft",
        required_formats=("png", "svg"),
    )
    failed_checks = [item for item in report["issues"] if item["status"] == "FAIL"]
    warning_checks = [item for item in report["issues"] if item["status"] == "WARN"]
    assert report["summary"]["failure_count"] == 0, repr(failed_checks)
    assert report["summary"]["warning_count"] == 0, repr(warning_checks)
    plt.close(fig)


def test_inspection_distinguishes_scatter_marker_semantics():
    plt = _plotting()
    from data_analysis.spatial_layout import inspect_figure_voids

    fig, axes = plt.subplots(1, 3, figsize=(8.0, 3.0))
    for ax, marker in zip(axes, ("o", "o", "s")):
        ax.scatter([0, 1], [0, 1], marker=marker, color="#0072B2", label="shared")
    report = inspect_figure_voids(fig, axes, top_k=1)
    assert len(report["duplicate_legend_groups"]) == 1
    group = report["duplicate_legend_groups"][0]
    assert group["axes_indices"] == [0, 1]
    assert group["series"][0]["marker"] != "collection"
    plt.close(fig)


def test_segment_crossing_axes_from_outside_occupies_its_visible_path():
    plt = _plotting()
    from data_analysis.spatial_layout import find_empty_regions

    fig, ax = plt.subplots(figsize=(6.0, 4.0))
    ax.set_xlim(0, 1)
    ax.set_ylim(0, 1)
    ax.plot([-1.0, 0.72], [0.5, 0.5], linewidth=2)
    regions = find_empty_regions(ax, grid_size=60, pad_mm=1.0, top_k=30)
    for item in regions:
        x0, y0, width, height = item["bbox_axes"]
        crosses_visible_segment = (
            x0 < 0.72 and x0 + width > 0.0
            and y0 < 0.5 < y0 + height
        )
        assert not crosses_visible_segment
    plt.close(fig)


def test_group_legend_deduplicates_only_visually_identical_series():
    plt = _plotting()
    from data_analysis.spatial_layout import place_group_legend

    fig, axes = plt.subplots(1, 2, figsize=(6.0, 3.0))
    axes[0].plot([0, 1], [0.2, 0.8], color="#0072B2", label="shared label")
    axes[1].plot([0, 1], [0.8, 0.2], color="#D55E00", label="shared label")
    legend = place_group_legend(fig, axes, _profile())
    assert legend is not None
    assert [label.get_text() for label in legend.get_texts()] == [
        "shared label", "shared label",
    ]
    assert all(axis.get_legend() is None for axis in axes)
    plt.close(fig)


def test_images_and_existing_insets_are_marked_as_occupied():
    plt = _plotting()
    from data_analysis.spatial_layout import find_empty_regions

    fig, image_ax = plt.subplots(figsize=(4.0, 3.0))
    image_ax.set_xlim(0, 1)
    image_ax.set_ylim(0, 1)
    image_ax.imshow([[0, 1], [1, 0]], extent=(0, 1, 0, 1), origin="lower")
    image_ax.set_aspect("auto")
    assert find_empty_regions(image_ax, grid_size=24, pad_mm=0.5, top_k=3) == []
    plt.close(fig)

    fig, ax = plt.subplots(figsize=(5.0, 3.0))
    ax.set_xlim(0, 1)
    ax.set_ylim(0, 1)
    ax.plot([0.0, 0.2], [0.2, 0.8])
    inset = ax.inset_axes([0.55, 0.55, 0.35, 0.35])
    inset.plot([0, 1], [0, 1])
    regions = find_empty_regions(ax, grid_size=40, pad_mm=0.5, top_k=30)
    inset_box = inset.get_window_extent()
    parent_box = ax.get_window_extent()
    for item in regions:
        x0, y0, width, height = item["bbox_axes"]
        region_box = (
            parent_box.x0 + x0 * parent_box.width,
            parent_box.y0 + y0 * parent_box.height,
            parent_box.x0 + (x0 + width) * parent_box.width,
            parent_box.y0 + (y0 + height) * parent_box.height,
        )
        assert not (
            region_box[0] < inset_box.x1 and region_box[2] > inset_box.x0
            and region_box[1] < inset_box.y1 and region_box[3] > inset_box.y0
        )
    plt.close(fig)




def test_spatial_audit_and_autofix_relocate_bar_legend():
    plt = _plotting()
    from data_analysis.spatial_layout import audit_figure_spatial_layout, auto_fix_figure_layout

    fig, ax = plt.subplots(figsize=(4.5, 3.0))
    ax.bar([0, 1, 2], [3, 4, 5], label="observations")
    ax.legend(loc="center", bbox_to_anchor=(0.5, 0.55))
    before = audit_figure_spatial_layout(fig)
    assert any(item["type"] == "legend_data_collision" for item in before["issues"])
    fixed = auto_fix_figure_layout(fig)
    assert fixed["ok"], fixed["remaining_issues"]
    assert any("legend_" in item["type"] for item in fixed["actions"])
    plt.close(fig)


def test_spatial_audit_and_autofix_repair_line_and_full_image_annotations():
    plt = _plotting()
    from data_analysis.spatial_layout import audit_figure_spatial_layout, auto_fix_figure_layout

    fig, axes = plt.subplots(1, 2, figsize=(7.0, 3.0))
    axes[0].plot([0, 1], [0, 1], linewidth=3)
    axes[0].text(0.5, 0.5, "line note", transform=axes[0].transAxes)
    axes[0].text(
        0.5, 0.5, "a", transform=axes[0].transAxes,
        fontsize=8, fontweight="normal",
    )
    axes[1].imshow([[0.0, 1.0], [1.0, 0.0]], extent=(0, 1, 0, 1), origin="lower")
    axes[1].set_aspect("auto")
    axes[1].text(0.5, 0.5, "image note", transform=axes[1].transAxes)
    before = audit_figure_spatial_layout(fig)
    assert sum(
        item["type"] == "annotation_data_collision" for item in before["issues"]
    ) >= 2
    fixed = auto_fix_figure_layout(fig)
    assert fixed["ok"], fixed["remaining_issues"]
    assert axes[1].texts[0].get_bbox_patch() is not None
    plt.close(fig)


def test_spatial_audit_and_autofix_move_in_axes_panel_letters_outside():
    plt = _plotting()
    from data_analysis.spatial_layout import audit_figure_spatial_layout, auto_fix_figure_layout

    fig, axes = plt.subplots(1, 2, figsize=(6.0, 3.0))
    labels = []
    for ax, letter in zip(axes, ("a", "b")):
        labels.append(ax.text(
            0.08, 0.92, letter, transform=ax.transAxes,
            fontsize=12, fontweight="bold",
        ))
    before = audit_figure_spatial_layout(fig)
    assert sum(item["type"] == "in_axes_panel_label" for item in before["issues"]) == 2
    fixed = auto_fix_figure_layout(fig)
    assert fixed["ok"], fixed["remaining_issues"]
    for ax, label in zip(axes, labels):
        assert getattr(label, "_panel_label", False)
        assert label.get_horizontalalignment() == "right"
        assert label.get_verticalalignment() == "bottom"
        assert not label.get_clip_on()
        box = label.get_window_extent(renderer=fig.canvas.get_renderer())
        assert box.x1 <= ax.get_window_extent().x0 + 1.0
    plt.close(fig)


def test_spatial_audit_and_autofix_wrap_or_rotate_crowded_horizontal_ticks():
    plt = _plotting()
    from data_analysis.spatial_layout import audit_figure_spatial_layout, auto_fix_figure_layout

    fig, ax = plt.subplots(figsize=(2.8, 2.4))
    ax.bar(range(6), [1, 2, 3, 2, 1, 2])
    labels = [
        "Long item", "Wide item", "Deep item",
        "Plain item", "Short item", "Other item",
    ]
    ax.set_xticks(range(6), labels=labels)
    before = audit_figure_spatial_layout(fig)
    assert any(item["type"] == "tick_label_collision" for item in before["issues"])
    fixed = auto_fix_figure_layout(fig)
    assert fixed["ok"], fixed["remaining_issues"]
    assert any("tick_labels_" in item["type"] for item in fixed["actions"])
    plt.close(fig)


def test_spatial_audit_and_autofix_increase_spacing_for_inter_axes_collision():
    plt = _plotting()
    from data_analysis.spatial_layout import audit_figure_spatial_layout, auto_fix_figure_layout

    fig, axes = plt.subplots(
        1, 2, figsize=(5.0, 3.0), gridspec_kw={"wspace": 0.0},
    )
    axes[1].set_ylabel("A deliberately long vertical axis label")
    before = audit_figure_spatial_layout(fig)
    assert any(item["type"] == "inter_axes_collision" for item in before["issues"])
    fixed = auto_fix_figure_layout(fig, max_passes=3)
    assert fixed["ok"], fixed["remaining_issues"]
    assert any(item["type"] == "subplot_spacing_increased" for item in fixed["actions"])
    plt.close(fig)


def test_panel_label_is_anchored_outside_y_axis_decorations_and_top_legend():
    plt = _plotting()
    from matplotlib.transforms import IdentityTransform
    from data_analysis.spatial_layout import audit_figure_spatial_layout, auto_fix_figure_layout

    fig, ax = plt.subplots(figsize=(4.8, 3.2))
    ax.plot([0, 1], [0, 1], label="trace")
    ax.set_ylabel("Vertical quantity")
    ax.legend(loc="upper center", bbox_to_anchor=(0.5, 1.16), ncol=1)
    fig.canvas.draw()
    renderer = fig.canvas.get_renderer()
    top_tick = max(
        ax.get_yticklabels(),
        key=lambda item: item.get_window_extent(renderer=renderer).y1,
    )
    tick_box = top_tick.get_window_extent(renderer=renderer)
    label = ax.text(
        0, 0, "a", transform=IdentityTransform(),
        fontsize=12, fontweight="bold",
    )
    label.set_position((
        (tick_box.x0 + tick_box.x1) / 2.0,
        (tick_box.y0 + tick_box.y1) / 2.0,
    ))
    label._panel_label = True
    before = audit_figure_spatial_layout(fig)
    assert any(
        item["type"] == "panel_label_decoration_collision"
        for item in before["issues"]
    )
    fixed = auto_fix_figure_layout(fig)
    assert fixed["ok"], fixed["remaining_issues"]
    label_box = label.get_window_extent(renderer=fig.canvas.get_renderer())
    for decoration in (top_tick, ax.yaxis.label, ax.get_legend()):
        if decoration is not None and decoration.get_visible():
            assert not label_box.overlaps(
                decoration.get_window_extent(renderer=fig.canvas.get_renderer())
            )
    plt.close(fig)


def test_distorted_circle_patch_is_restored_to_pixel_circle():
    plt = _plotting()
    from matplotlib.patches import Circle
    from data_analysis.spatial_layout import audit_figure_spatial_layout, auto_fix_figure_layout

    fig, ax = plt.subplots(figsize=(5.0, 2.4))
    ax.set_xlim(0, 1)
    ax.set_ylim(0, 1)
    circle = Circle((0.5, 0.5), 0.2, fill=False, linewidth=2)
    ax.add_patch(circle)
    before = audit_figure_spatial_layout(fig)
    assert any(item["type"] == "distorted_circle_patch" for item in before["issues"])
    fixed = auto_fix_figure_layout(fig)
    assert fixed["ok"], fixed["remaining_issues"]
    fig.canvas.draw()
    box = circle.get_window_extent(renderer=fig.canvas.get_renderer())
    assert abs(float(box.width) / float(box.height) - 1.0) < 0.02
    assert ax.get_aspect() == pytest.approx(1.0)
    plt.close(fig)


def test_faint_scatter_legend_handle_is_repaired_without_changing_data_points():
    plt = _plotting()
    from data_analysis.spatial_layout import audit_figure_spatial_layout, auto_fix_figure_layout

    fig, ax = plt.subplots(figsize=(4.8, 3.2))
    points = ax.scatter([0.45, 0.55], [0.45, 0.55], s=8, alpha=0.2, label="faint")
    legend = ax.legend(loc="upper right")
    handles = getattr(legend, "legend_handles", None)
    if handles is None:
        handles = legend.legendHandles
    marker_handle = next(handle for handle in handles if type(handle).__name__ == "PathCollection")
    before = audit_figure_spatial_layout(fig)
    assert any(item["type"] == "faint_legend_marker" for item in before["issues"])
    fixed = auto_fix_figure_layout(fig)
    assert fixed["ok"], fixed["remaining_issues"]
    assert marker_handle.get_alpha() == pytest.approx(0.95)
    assert marker_handle.get_sizes().tolist() == pytest.approx([24.0])
    assert points.get_alpha() == pytest.approx(0.2)
    assert points.get_sizes().tolist() == pytest.approx([8.0])
    plt.close(fig)


def test_compact_grid_height_estimator_and_compact_autofix_fill_ratio():
    plt = _plotting()
    from data_analysis.spatial_layout import (
        audit_figure_spatial_layout,
        auto_fix_figure_layout,
        compute_compact_grid_heights,
    )

    total_height_cm, height_ratios = compute_compact_grid_heights(
        [2.0, (1.0, 1.0)], 12.0, col_counts=[1, 1],
    )
    assert height_ratios[0] < height_ratios[1] * 0.6
    assert total_height_cm == pytest.approx(18.9)

    fig_width = 12.0 / 2.54
    fig_height = total_height_cm / 2.54
    fig, axes = plt.subplots(
        2, 1, figsize=(fig_width, fig_height), constrained_layout=True,
        gridspec_kw={"height_ratios": height_ratios},
    )
    for index, ax in enumerate(axes):
        ax.set_xlabel(f"Horizontal axis {index}")
        ax.set_ylabel(f"Vertical axis {index}")
    fixed = auto_fix_figure_layout(fig, compact=True)
    assert fixed["ok"], fixed["remaining_issues"]
    report = audit_figure_spatial_layout(fig)
    assert report["canvas_fill_ratio"] > 0.65
    assert fixed["canvas_fill_ratio"] == pytest.approx(report["canvas_fill_ratio"])
    plt.close(fig)
