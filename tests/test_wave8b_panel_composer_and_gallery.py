"""Regression tests for hole-free panel composition and headless gallery selection."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

matplotlib = pytest.importorskip("matplotlib")
matplotlib.use("Agg", force=True)
import matplotlib.pyplot as plt

from data_analysis.figure_gallery_selector import select_gallery_reference
from data_analysis.figure_plotting import (
    create_panel_grid,
    ensure_headroom,
    export_figure,
    normalize_figure_legends,
    place_panel_legends,
    recommend_panel_layout,
    plot_dual_axis,
    style_axes,
)


_PROFILE = {
    "canvas": {"width_cm": {"one_third": 5.8, "half": 8.6, "full": 17.6}},
    "rendering": {
        "background": "white", "layout_engine": "constrained",
        "axes_linewidth_pt": 0.8, "tick_width_pt": 0.8,
    },
    "typography": {
        "panel_label_pt": 11, "legend_pt": 8, "text_color": "#222222",
        "tick_pt": 8, "body_pt": 9,
    },
    "legend": {"shared_ncol": 4},
}


@pytest.mark.parametrize("panel_count", range(1, 7))
def test_create_panel_grid_returns_exact_number_of_axes(panel_count: int) -> None:
    fig, axes = create_panel_grid(panel_count, _PROFILE)
    try:
        assert len(axes) == panel_count
        assert len(fig.axes) == panel_count
        assert all(ax in fig.axes for ax in axes)
        assert (len(fig.texts) + sum(len(ax.texts) for ax in axes)) == (panel_count if panel_count > 1 else 0)
    finally:
        plt.close(fig)




def test_three_panel_grid_weights_set_relative_column_widths() -> None:
    weights = [1.0, 1.2, 0.8]
    fig, axes = create_panel_grid(3, _PROFILE, panel_weights=weights)
    try:
        assert len(axes) == 3
        assert axes[0].get_subplotspec().get_gridspec().get_width_ratios() == weights
    finally:
        plt.close(fig)


def test_explicit_top2_bottom1_falls_back_to_one_row_when_not_declared_dense() -> None:
    fig, axes = create_panel_grid(3, _PROFILE, layout="top2_bottom1")
    try:
        assert len(axes) == 3
        specs = [ax.get_subplotspec() for ax in axes]
        assert specs[0].get_gridspec().get_geometry() == (1, 3)
        assert all(spec.rowspan.start == 0 for spec in specs)
    finally:
        plt.close(fig)


def test_recommend_panel_layout_uses_half_width_for_two_to_four_bar_categories() -> None:
    recommendation = recommend_panel_layout([
        {"chart_type": "bar", "category_count": 3}
    ])
    assert recommendation["layout"] == "auto"
    assert recommendation["width_class"] == "half"
    assert recommendation["width_cm"] == pytest.approx(8.5)
    assert recommendation["bottom_panel_dense"] is False


def test_recommend_panel_layout_uses_weighted_one_by_three_for_compact_panels() -> None:
    recommendation = recommend_panel_layout([
        {"chart_type": "bar", "category_count": 2},
        {"chart_type": "line", "series_count": 2},
        {"chart_type": "bar", "category_count": 4},
    ])
    assert recommendation["layout"] == "1x3"
    assert recommendation["width_cm"] == pytest.approx(17.6)
    assert len(recommendation["panel_weights"]) == 3
    assert all(weight > 0 for weight in recommendation["panel_weights"])
    assert recommendation["bottom_panel_dense"] is False


def test_recommend_panel_layout_moves_dense_forest_to_bottom_panel_order() -> None:
    recommendation = recommend_panel_layout([
        {"chart_type": "horizontal_forest_plot", "category_count": 9},
        {"chart_type": "bar", "category_count": 3},
        {"chart_type": "line", "series_count": 2},
    ])
    assert recommendation["layout"] == "top2_bottom1"
    assert recommendation["panel_order"] == [1, 2, 0]
    assert recommendation["bottom_panel_dense"] is True


def test_recommend_panel_layout_detects_dense_heatmap_or_long_time_series() -> None:
    heatmap = recommend_panel_layout([
        {"chart_type": "bar", "category_count": 2},
        {"chart_type": "bar", "category_count": 3},
        {"chart_type": "wide_heatmap", "category_count": 10},
    ])
    time_series = recommend_panel_layout([
        {"chart_type": "bar", "category_count": 2},
        {"chart_type": "bar", "category_count": 3},
        {"chart_type": "long_time_series", "category_count": 40},
    ])
    assert heatmap["layout"] == "top2_bottom1"
    assert heatmap["bottom_panel_dense"] is True
    assert time_series["layout"] == "top2_bottom1"
    assert time_series["bottom_panel_dense"] is True


def test_recommend_panel_layout_reserves_full_width_bottom_for_dense_forest() -> None:
    recommendation = recommend_panel_layout([
        {"chart_type": "bar", "category_count": 3},
        {"chart_type": "line", "series_count": 2},
        {"chart_type": "horizontal_forest_plot", "category_count": 10},
    ])
    assert recommendation["layout"] == "top2_bottom1"
    assert recommendation["bottom_panel_dense"] is True
    assert recommendation["panel_order"] == [0, 1, 2]
    assert recommendation["width_cm"] == pytest.approx(17.6)

def test_three_panel_auto_layout_is_one_row_without_empty_cells() -> None:
    fig, axes = create_panel_grid(3, _PROFILE)
    try:
        assert len(axes) == 3
        specs = [ax.get_subplotspec() for ax in axes]
        assert specs[0].get_gridspec().get_geometry() == (1, 3)
        assert sorted((spec.colspan.start, spec.colspan.stop) for spec in specs) == [
            (0, 1), (1, 2), (2, 3)
        ]
    finally:
        plt.close(fig)


def test_three_panel_top2_bottom1_uses_full_width_lower_panel() -> None:
    fig, axes = create_panel_grid(3, _PROFILE, layout="top2_bottom1", bottom_panel_dense=True)
    try:
        assert len(axes) == 3
        fig.canvas.draw()
        bottom = min(axes, key=lambda ax: ax.get_position().y0)
        spec = bottom.get_subplotspec()
        assert spec.get_gridspec().get_geometry() == (2, 2)
        assert spec.colspan.start == 0
        assert spec.colspan.stop == 2
        assert sorted((ax.get_subplotspec().colspan.start, ax.get_subplotspec().colspan.stop)
                      for ax in axes[:2]) == [(0, 1), (1, 2)]
    finally:
        plt.close(fig)


def test_five_panel_grid_tiles_its_grid_without_empty_cells() -> None:
    fig, axes = create_panel_grid(5, _PROFILE)
    try:
        fig.canvas.draw()
        assert len(axes) == 5
        specs = [ax.get_subplotspec() for ax in axes]
        assert specs[0].get_gridspec().get_geometry() == (2, 6)
        upper = sorted(
            (spec.colspan.start, spec.colspan.stop)
            for spec in specs if spec.rowspan.start == 0
        )
        lower = sorted(
            (spec.colspan.start, spec.colspan.stop)
            for spec in specs if spec.rowspan.start == 1
        )
        assert upper == [(0, 2), (2, 4), (4, 6)]
        assert lower == [(0, 3), (3, 6)]
    finally:
        plt.close(fig)


def test_same_panel_series_semantics_create_one_shared_legend() -> None:
    fig, axes = create_panel_grid(2, _PROFILE, add_panel_labels=False)
    try:
        for ax in axes:
            ax.plot([0, 1], [0, 1], color="#0072B2", label="control")
            ax.plot([0, 1], [1, 0], color="#D55E00", label="treated")
        report = place_panel_legends(fig, axes, _PROFILE)
        assert report["mode"] == "shared"
        assert len(fig.legends) == 1
        assert all(ax.get_legend() is None for ax in axes)
        assert [text.get_text() for text in fig.legends[0].get_texts()] == ["control", "treated"]
    finally:
        plt.close(fig)


def test_different_panel_series_semantics_keep_local_legends() -> None:
    fig, axes = create_panel_grid(2, _PROFILE, add_panel_labels=False)
    try:
        axes[0].plot([0, 1], [0, 1], color="#0072B2", label="capacity")
        axes[0].plot([0, 1], [1, 0], color="#D55E00", label="efficiency")
        axes[1].plot([0, 1], [0, 1], color="#009E73", label="temperature")
        axes[1].plot([0, 1], [1, 0], color="#CC79A7", label="pressure")
        report = place_panel_legends(fig, axes, _PROFILE)
        assert report["mode"] == "local"
        assert len(fig.legends) == 2
        assert [text.get_text() for text in fig.legends[0].get_texts()] == [
            "capacity", "efficiency"
        ]
        assert [text.get_text() for text in fig.legends[1].get_texts()] == [
            "temperature", "pressure"
        ]
        assert fig.legends[0]._loc == 3
        assert fig.legends[1]._loc == 3
        assert all(ax.get_legend() is None for ax in axes)
    finally:
        plt.close(fig)


def test_gallery_selector_uses_builtin_recipe_without_environment(monkeypatch) -> None:
    monkeypatch.delenv("AGENT_FIGURE_GALLERY_ROOT", raising=False)
    monkeypatch.delenv("DRAWING_KB_ROOT", raising=False)
    result = select_gallery_reference(chart_types=["line", "scatter"], panel_count=5)
    assert result["source"] == "builtin_recipe"
    assert result["selected_id"].startswith("builtin:")
    assert result["layout_hint"]["mode"] == "grid_spec"
    assert result["layout_hint"]["grid_spec"]["nrows"] == 2
    assert result["layout_hint"]["grid_spec"]["ncols"] == 6
    assert result["palette_hint"]["family"] == "nature_soft"
    assert result["code_path"] is None


def test_gallery_selector_picks_highest_scoring_matplotlib_candidate(tmp_path: Path, monkeypatch) -> None:
    root = tmp_path / "gallery"
    data_dir = root / "data"
    code_dir = root / "code"
    data_dir.mkdir(parents=True)
    code_dir.mkdir()
    (code_dir / "best.py").write_text(
        "import matplotlib.pyplot as plt\nfig, ax = plt.subplots()\n", encoding="utf-8"
    )
    (code_dir / "wrong_type.py").write_text(
        "import matplotlib.pyplot as plt\n", encoding="utf-8"
    )
    (code_dir / "no_matplotlib.py").write_text("print('not a plotting source')\n", encoding="utf-8")
    index = {
        "results": [
            {
                "candidate_id": "wrong-type",
                "plot_type": "bar_chart",
                "panel_count": 2,
                "journal_style": "nature",
                "script_path": "code/wrong_type.py",
            },
            {
                "candidate_id": "missing-code",
                "plot_type": "line_chart",
                "panel_count": 2,
                "journal_style": "nature",
                "script_path": "code/no_matplotlib.py",
            },
            {
                "candidate_id": "best-match",
                "plot_type": "line_plot",
                "panel_count": 2,
                "journal_style": "nature",
                "script_path": "code/best.py",
                "layout_hint": {"template": "two-column"},
                "palette_hint": {"family": "custom", "colors": ["#123456"]},
            },
        ]
    }
    (data_dir / "reference_candidate_index.json").write_text(
        json.dumps(index), encoding="utf-8"
    )
    monkeypatch.setenv("AGENT_FIGURE_GALLERY_ROOT", str(root))
    result = select_gallery_reference(chart_types=["line"], panel_count=2, journal_style="nature")
    assert result["source"] == "agent_figure_gallery"
    assert result["selected_id"] == "best-match"
    assert result["code_path"] == str((code_dir / "best.py").resolve())
    assert result["layout_hint"] == {"template": "two-column"}
    assert result["palette_hint"]["family"] == "custom"
    assert result["score"] == pytest.approx(1.0)


def test_gallery_selector_rejects_paths_outside_gallery_root(tmp_path: Path) -> None:
    root = tmp_path / "gallery"
    (root / "data").mkdir(parents=True)
    outside = tmp_path / "external.py"
    outside.write_text("import matplotlib.pyplot as plt\n", encoding="utf-8")
    (root / "data" / "reference_candidate_index.json").write_text(
        json.dumps({
            "candidates": [{
                "candidate_id": "outside",
                "plot_type": "line",
                "panel_count": 1,
                "journal_style": "nature",
                "script_path": str(outside),
            }]
        }),
        encoding="utf-8",
    )
    result = select_gallery_reference(chart_types=["line"], gallery_root=root)
    assert result["source"] == "agent_figure_gallery"
    assert result["selected_id"] == "outside"
    assert result["code_path"] is None


def test_create_panel_grid_defaults_to_despined_cartesian_axes() -> None:
    fig, axes = create_panel_grid(2, _PROFILE, add_panel_labels=False)
    try:
        for ax in axes:
            assert not ax.spines["top"].get_visible()
            assert not ax.spines["right"].get_visible()
    finally:
        plt.close(fig)


def test_style_axes_preserves_right_spine_for_twinx() -> None:
    fig, axes = create_panel_grid(1, _PROFILE, add_panel_labels=False)
    try:
        base = axes[0]
        twin = base.twinx()
        style_axes([base, twin], _PROFILE, despine=True)
        assert not base.spines["top"].get_visible()
        assert not base.spines["right"].get_visible()
        assert twin.spines["right"].get_visible()
        assert twin.yaxis.get_ticks_position() == "right"
    finally:
        plt.close(fig)



def test_plot_dual_axis_keeps_only_the_right_twin_spine() -> None:
    fig, axes = create_panel_grid(1, _PROFILE, add_panel_labels=False)
    try:
        twin, _ = plot_dual_axis(
            axes[0],
            [0, 1],
            [0, 1],
            [1, 0],
            left_label="Current (A)",
            right_label="Capacity (mAh)",
            left_color="#0072B2",
            right_color="#D55E00",
        )
        assert not twin.spines["top"].get_visible()
        assert not twin.spines["left"].get_visible()
        assert twin.spines["right"].get_visible()
    finally:
        plt.close(fig)


def test_shared_top_legend_stays_tight_to_panels_without_large_white_band() -> None:
    fig, axes = create_panel_grid(2, _PROFILE, add_panel_labels=False)
    try:
        for ax in axes:
            ax.plot([0, 1], [0, 1], color="#0072B2", label="control")
            ax.plot([0, 1], [1, 0], color="#D55E00", label="treated")
        report = place_panel_legends(fig, axes, _PROFILE, shared_location="top")
        fig.canvas.draw()
        assert report["mode"] == "shared"
        legend = fig.legends[0]
        legend_box = legend.get_window_extent(fig.canvas.get_renderer())
        axes_top = max(ax.get_position().y1 for ax in axes)
        legend_bottom = legend_box.y0 / fig.bbox.height
        legend_top = legend_box.y1 / fig.bbox.height
        assert -0.02 <= legend_bottom - axes_top <= 0.12
        assert legend_top >= 0.90
        assert axes_top >= 0.72
    finally:
        plt.close(fig)



def test_normalize_and_export_force_transparent_frames_and_profile_font(tmp_path: Path) -> None:
    from data_analysis.figure_plotting import normalize_figure_legends

    profile = {
        **_PROFILE,
        "export": {
            "draft": {"dpi": 120, "formats": ["tiff", "svg"]},
            "publication": {
                "dpi": 600, "formats": ["tiff", "svg"], "tiff_compression": "tiff_lzw",
            },
        },
    }
    fig, axes = create_panel_grid(1, profile, add_panel_labels=False)
    try:
        axes[0].plot([0, 1, 2], [1, 2, 1], label="Measurement")
        manual = axes[0].legend(frameon=True, facecolor="white", fontsize=5)
        normalize_figure_legends(fig, profile)
        assert manual.get_frame_on() is False
        assert manual.get_frame().get_facecolor()[-1] == pytest.approx(0.0)
        assert all(text.get_fontsize() == pytest.approx(8.0) for text in manual.get_texts())

        export_figure(
            fig, tmp_path / "normalized-legend", profile,
            mode="draft", formats_override=("png", "svg"),
        )
        assert manual.get_frame_on() is False
        assert all(text.get_fontsize() == pytest.approx(8.0) for text in manual.get_texts())
    finally:
        plt.close(fig)


@pytest.mark.parametrize("mode", ["dock_top", "headroom_inside"])
@pytest.mark.parametrize("yscale", ["linear", "log"])
def test_dense_errorbar_panels_preflight_without_legend_collisions(
    tmp_path: Path, mode: str, yscale: str,
) -> None:
    from data_analysis.figure_preflight import preflight_figure
    from data_analysis.figure_style import load_style_profile

    profile = load_style_profile()
    fig, axes = create_panel_grid(
        2, profile, width_cm=float(profile["canvas"]["width_cm"]["full"]),
        height_cm=9.0, add_panel_labels=True,
    )
    try:
        x_values = list(range(1, 11))
        for index, ax in enumerate(axes):
            scale_factor = float(index + 1)
            y_values = [scale_factor * (1.0 + 0.18 * value) for value in x_values]
            errors = [0.06 * value for value in y_values]
            ax.set_yscale(yscale)
            ax.errorbar(
                x_values, y_values, yerr=errors, fmt="o-", capsize=3,
                label=f"Measurement {chr(ord('A') + index)}",
            )
            ax.plot(
                x_values, [value * 0.92 for value in y_values], linestyle="--",
                label=f"Baseline {chr(ord('A') + index)}",
            )
            ax.set_xlabel("Time (s)")
            ax.set_ylabel("Signal (V)")
        style_axes(axes, profile)
        placement = place_panel_legends(fig, axes, profile, mode=mode)
        assert placement["legend_count"] == 2
        assert all(
            label.get_color() == profile["typography"]["text_color"]
            for ax in axes for label in ax.texts
        )
        if mode == "headroom_inside":
            for ax in axes:
                _, upper = ax.get_ylim()
                assert upper > max(max(line.get_ydata()) for line in ax.lines if line.get_ydata() is not None)

        outputs = export_figure(
            fig, tmp_path / f"{mode}-{yscale}", profile,
            mode="draft", formats_override=("png", "svg"),
        )
        metadata = [
            {
                "x": {"label": "Time", "unit": "s"},
                "y": {"label": "Signal", "unit": "V"},
            }
            for _ in axes
        ]
        report = preflight_figure(
            fig, axes, outputs, profile,
            axis_metadata=metadata,
            font_info={"font_status": "OK", "resolved_font": "DejaVu Sans"},
            export_mode="draft",
            required_formats=("png", "svg"),
        )
        by_id = {item["id"]: item for item in report["checks"]}
        contrast_check = by_id["publication_text_contrast"]
        contrast_failures = [
            {
                key: failure.get(key)
                for key in ("kind", "label", "axes_index", "contrast", "text_color", "background_rgb", "backing_bbox")
            }
            for failure in contrast_check["failures"]
        ]
        if contrast_failures:
            fig.canvas.draw()
            renderer = fig.canvas.get_renderer()
            geometry = {
                "figure_facecolor": tuple(round(float(value), 4) for value in fig.get_facecolor()),
                "axes": [
                    {
                        "bbox": tuple(round(float(value), 2) for value in ax.get_window_extent(renderer).bounds),
                        "facecolor": tuple(round(float(value), 4) for value in ax.patch.get_facecolor()),
                    }
                    for ax in axes
                ],
                "panel_labels": [
                    {
                        "text": label.get_text(),
                        "position": tuple(round(float(value), 5) for value in label.get_position()),
                        "color": label.get_color(),
                        "bbox": tuple(round(float(value), 2) for value in label.get_window_extent(renderer).bounds),
                    }
                    for ax in axes for label in ax.texts
                ],
                "figure_legends": [
                    {
                        "bbox": tuple(round(float(value), 2) for value in legend.get_window_extent(renderer).bounds),
                        "texts": [item.get_text() for item in legend.get_texts()],
                        "frame": tuple(round(float(value), 4) for value in legend.get_frame().get_facecolor()),
                    }
                    for legend in fig.legends
                ],
            }
            assert not contrast_failures, repr({
                "contrast_failures": contrast_failures,
                "pixel_geometry": geometry,
            })
        failures = [item for item in report["checks"] if item["status"] == "FAIL"]
        assert report["status"] == "PASS", failures
        assert report["summary"]["failure_count"] == 0
        for check_id in (
            "publication_zero_overlap",
            "publication_canvas_clip",
            "publication_panel_label_consistency",
            "layout_within_canvas",
        ):
            assert by_id[check_id]["status"] == "PASS", by_id[check_id]
    finally:
        plt.close(fig)


def test_ensure_headroom_uses_errorbar_vertices_for_linear_and_log_axes() -> None:
    fig, axes = create_panel_grid(2, _PROFILE, add_panel_labels=False)
    try:
        linear, logarithmic = axes
        x_values = [1, 2, 3, 4]
        y_values = [2.0, 3.0, 5.0, 8.0]
        linear.errorbar(x_values, y_values, yerr=[0.2, 0.3, 0.4, 1.0], capsize=4)
        log_values = [2.0, 3.0, 5.0, 8.0]
        logarithmic.set_yscale("log")
        logarithmic.errorbar(x_values, log_values, yerr=[0.2, 0.3, 0.4, 1.0], capsize=4)

        linear_limits = ensure_headroom(linear, top_frac=0.28)
        log_limits = ensure_headroom(logarithmic, top_frac=0.28)
        assert linear_limits[1] > 9.0
        assert log_limits[1] > 9.0
    finally:
        plt.close(fig)
