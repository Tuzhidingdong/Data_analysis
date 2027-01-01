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

