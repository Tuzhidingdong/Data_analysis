from __future__ import annotations

import json
from pathlib import Path

import pytest


def _matplotlib():
    return pytest.importorskip("matplotlib")


def _save_png(fig, path: Path, *, dpi: int = 300) -> Path:
    fig.savefig(path, format="png", dpi=dpi)
    return path


def _run_gate_or_assert_failure(fig, png_path: Path, check_id: str):
    from data_analysis.figure_preflight import VisualQAGateError, run_visual_qa_gate

    with pytest.raises(VisualQAGateError) as captured:
        run_visual_qa_gate(fig, png_path, strict=True)
    error = captured.value
    assert check_id in error.failure_ids
    check = next(item for item in error.report["checks"] if item["id"] == check_id)
    assert check["status"] == "FAIL"
    return error


def test_legend_bbox_overlapping_annotation_is_a_hard_failure(tmp_path: Path):
    _matplotlib()
    import matplotlib.pyplot as plt

    from data_analysis.figure_preflight import run_visual_qa_gate

    fig, ax = plt.subplots(figsize=(4, 3))
    ax.plot([0, 1, 2], [0, 1, 0], label="series")
    legend = ax.legend(loc="upper left")
    fig.canvas.draw()
    legend_bbox = legend.get_window_extent(renderer=fig.canvas.get_renderer())
    x, y = fig.transFigure.inverted().transform((legend_bbox.x0 + 4, legend_bbox.y0 + 4))
    ax.annotate(
        "annotation frame",
        xy=(x, y),
        xycoords=fig.transFigure,
        xytext=(x, y),
        textcoords=fig.transFigure,
        annotation_clip=False,
        fontsize=9,
        bbox={"boxstyle": "round", "facecolor": "white"},
    )
    png = _save_png(fig, tmp_path / "legend-overlap.png")
    error = _run_gate_or_assert_failure(fig, png, "legend_text_overlap")
    assert any(
        "annotation frame" in str(element.get("text"))
        for item in error.collisions
        for element in item["elements"]
    )
    plt.close(fig)


def test_two_numeric_labels_overlapping_are_a_hard_failure(tmp_path: Path):
    _matplotlib()
    import matplotlib.pyplot as plt

    fig, ax = plt.subplots(figsize=(4, 3))
    ax.plot([0, 1], [0, 1])
    ax.text(0.5, 0.5, "1.234", fontsize=10)
    ax.text(0.5, 0.5, "5.678", fontsize=10)
    png = _save_png(fig, tmp_path / "text-overlap.png")
    error = _run_gate_or_assert_failure(fig, png, "text_text_overlap")
    assert any(
        {"1.234", "5.678"}.issubset({str(element.get("text")) for element in item["elements"]})
        for item in error.collisions
        if len(item["elements"]) == 2
    )
    plt.close(fig)


def test_numeric_label_overlapping_x_tick_label_is_a_hard_failure(tmp_path: Path):
    _matplotlib()
    import matplotlib.pyplot as plt

    fig, ax = plt.subplots(figsize=(4, 3))
    ax.set_xticks([0, 0.5, 1], labels=["0.0", "0.5", "1.0"])
    fig.canvas.draw()
    renderer = fig.canvas.get_renderer()
    tick_line_bbox = ax.xaxis.get_major_ticks()[1].tick1line.get_window_extent(
        renderer=renderer
    )
    spine_bbox = ax.spines["bottom"].get_window_extent(renderer=renderer)
    figure_x, figure_y = fig.transFigure.inverted().transform((
        (tick_line_bbox.x0 + tick_line_bbox.x1) / 2,
        (spine_bbox.y0 + spine_bbox.y1) / 2,
    ))
    fig.text(figure_x, figure_y, "12.345", fontsize=9, ha="center", va="center")
    png = _save_png(fig, tmp_path / "axis-overlap.png")
    error = _run_gate_or_assert_failure(fig, png, "text_axis_overlap")
    assert any(
        any(element.get("text") == "12.345" for element in item["elements"])
        and any(element.get("artist_type") in {"spine", "tick_line"} for element in item["elements"])
        for item in error.collisions
    )
    plt.close(fig)


def test_long_figure_title_outside_canvas_is_a_hard_failure(tmp_path: Path):
    _matplotlib()
    import matplotlib.pyplot as plt

    fig, _ = plt.subplots(figsize=(4, 3))
    fig.suptitle(
        "A deliberately long publication title extending beyond the canvas",
        x=1.08,
        y=0.98,
        ha="left",
        fontsize=10,
    )
    png = _save_png(fig, tmp_path / "clipped-title.png")
    error = _run_gate_or_assert_failure(fig, png, "canvas_clipping")
    assert error.clipping
    assert any(
        "overflow_px" in item and any(item["overflow_px"].values())
        for item in error.clipping
    )
    plt.close(fig)


def test_png_saved_at_72_dpi_is_rejected(tmp_path: Path):
    _matplotlib()
    import matplotlib.pyplot as plt

    fig, ax = plt.subplots(figsize=(4, 3))
    ax.plot([0, 1], [0, 1])
    png = _save_png(fig, tmp_path / "low-dpi.png", dpi=72)
    error = _run_gate_or_assert_failure(fig, png, "min_dpi")
    dpi_check = next(item for item in error.report["checks"] if item["id"] == "min_dpi")
    assert dpi_check["embedded_dpi"][0] == pytest.approx(72, abs=0.1)
    plt.close(fig)


def test_four_point_visible_text_is_rejected(tmp_path: Path):
    _matplotlib()
    import matplotlib.pyplot as plt

    fig, ax = plt.subplots(figsize=(4, 3))
    ax.plot([0, 1], [0, 1])
    ax.text(0.5, 0.5, "too small", fontsize=4)
    png = _save_png(fig, tmp_path / "small-font.png")
    error = _run_gate_or_assert_failure(fig, png, "min_font_size")
    font_check = next(item for item in error.report["checks"] if item["id"] == "min_font_size")
    assert any(item["font_size_pt"] == pytest.approx(4) for item in font_check["items"])
    plt.close(fig)


def test_clean_300_dpi_figure_with_pdf_companion_passes(tmp_path: Path):
    _matplotlib()
    import matplotlib.pyplot as plt

    from data_analysis.figure_preflight import run_visual_qa_gate

    fig, ax = plt.subplots(figsize=(4, 3), constrained_layout=True)
    ax.plot([0, 1, 2, 3], [0, 1, 0.5, 1.5], linewidth=1.2)
    ax.set_xlabel("Potential (V)", fontsize=9)
    ax.set_ylabel("Response (a.u.)", fontsize=9)
    ax.set_title("Clean figure", fontsize=10)
    png = _save_png(fig, tmp_path / "clean.png", dpi=300)
    pdf = tmp_path / "clean.pdf"
    fig.savefig(pdf, format="pdf")
    report_path = tmp_path / "qa" / "visual-qa.json"

    report = run_visual_qa_gate(
        fig,
        png,
        vector_path=pdf,
        min_dpi=300,
        min_font_size_pt=7,
        strict=True,
        report_path=report_path,
    )
    assert report["schema"] == "visual_qa_report.v1.0.0"
    assert report["passed"] is True
    assert report["summary"]["collision_count"] == 0
    assert report["summary"]["clipping_count"] == 0
    assert json.loads(report_path.read_text(encoding="utf-8")) == report
    plt.close(fig)


def test_non_strict_mode_returns_failure_report_without_raising(tmp_path: Path):
    _matplotlib()
    import matplotlib.pyplot as plt

    from data_analysis.figure_preflight import run_visual_qa_gate

    fig, ax = plt.subplots(figsize=(4, 3))
    ax.text(0.5, 0.5, "small", fontsize=4)
    png = _save_png(fig, tmp_path / "non-strict.png")
    report = run_visual_qa_gate(fig, png, strict=False)
    assert report["passed"] is False
    assert "min_font_size" in report["summary"]["failure_ids"]
    plt.close(fig)


def test_text_text_overlap_is_detected_across_independent_axes(tmp_path: Path):
    _matplotlib()
    import matplotlib.pyplot as plt

    fig = plt.figure(figsize=(4, 3))
    first = fig.add_axes([0.1, 0.1, 0.8, 0.8])
    second = fig.add_axes([0.1, 0.1, 0.8, 0.8], frameon=False)
    first.text(0.5, 0.5, "left-axis 1.23", transform=first.transAxes, fontsize=10)
    second.text(0.5, 0.5, "right-axis 4.56", transform=second.transAxes, fontsize=10)
    png = _save_png(fig, tmp_path / "cross-axes-overlap.png")
    error = _run_gate_or_assert_failure(fig, png, "text_text_overlap")
    assert any(
        {0, 1}.issubset({element.get("axes_index") for element in item["elements"]})
        for item in error.collisions
        if len(item["elements"]) == 2
        and all(element.get("axes_index") is not None for element in item["elements"])
    )
    plt.close(fig)


def test_missing_vector_companion_is_rejected(tmp_path: Path):
    _matplotlib()
    import matplotlib.pyplot as plt

    from data_analysis.figure_preflight import run_visual_qa_gate

    fig, ax = plt.subplots(figsize=(4, 3))
    ax.plot([0, 1], [0, 1])
    png = _save_png(fig, tmp_path / "missing-vector.png")
    error = None
    from data_analysis.figure_preflight import VisualQAGateError
    with pytest.raises(VisualQAGateError) as captured:
        run_visual_qa_gate(
            fig,
            png,
            vector_path=tmp_path / "missing.pdf",
            strict=True,
        )
    error = captured.value
    assert "vector_companion" in error.failure_ids
    plt.close(fig)


def test_numeric_label_covering_scatter_marker_is_a_hard_failure(tmp_path: Path):
    _matplotlib()
    import matplotlib.pyplot as plt

    fig, ax = plt.subplots(figsize=(4, 3))
    ax.scatter([0.5], [0.5], s=180, color="tab:blue")
    ax.text(0.5, 0.5, "1.234", ha="center", va="center", fontsize=10)
    png = _save_png(fig, tmp_path / "scatter-label-overlap.png")
    error = _run_gate_or_assert_failure(fig, png, "text_data_overlap")
    check = next(
        item for item in error.report["checks"] if item["id"] == "text_data_overlap"
    )
    assert any(
        any(element.get("artist_type") == "scatter_marker" for element in collision["elements"])
        and any(element.get("text") == "1.234" for element in collision["elements"])
        for collision in check["items"]
    )
    assert any(
        any(element.get("artist_type") == "scatter_marker" for element in collision["elements"])
        and any(element.get("text") == "1.234" for element in collision["elements"])
        for collision in error.collisions
    )
    plt.close(fig)


def test_annotation_box_covering_bar_body_is_a_hard_failure(tmp_path: Path):
    _matplotlib()
    import matplotlib.pyplot as plt

    fig, ax = plt.subplots(figsize=(4, 3))
    ax.bar([0], [1.0], width=0.65, color="tab:blue")
    ax.annotate(
        "important note",
        xy=(0, 0.5),
        xycoords="data",
        xytext=(0, 0.5),
        textcoords="data",
        ha="center",
        va="center",
        fontsize=9,
        bbox={"boxstyle": "round", "facecolor": "white"},
    )
    png = _save_png(fig, tmp_path / "bar-annotation-overlap.png")
    error = _run_gate_or_assert_failure(fig, png, "text_data_overlap")
    check = next(
        item for item in error.report["checks"] if item["id"] == "text_data_overlap"
    )
    assert any(
        any(element.get("artist_type") == "bar_or_rectangle" for element in item["elements"])
        and any(element.get("text") == "important note" for element in item["elements"])
        for item in check["items"]
    )
    plt.close(fig)


def test_two_independent_curves_without_legend_are_rejected(tmp_path: Path):
    _matplotlib()
    import matplotlib.pyplot as plt

    fig, ax = plt.subplots(figsize=(4, 3))
    ax.plot([0, 1, 2], [0, 1, 0])
    ax.plot([0, 1, 2], [1, 0, 1])
    png = _save_png(fig, tmp_path / "two-curves-no-legend.png")
    error = _run_gate_or_assert_failure(fig, png, "missing_legend_multi_series")
    check = next(
        item for item in error.report["checks"]
        if item["id"] == "missing_legend_multi_series"
    )
    assert check["items"][0]["series_count"] == 2
    plt.close(fig)


def test_grouped_bar_containers_without_legend_are_rejected(tmp_path: Path):
    _matplotlib()
    import matplotlib.pyplot as plt

    fig, ax = plt.subplots(figsize=(4, 3))
    ax.bar([0, 1], [1.0, 1.5], width=0.35)
    ax.bar([0.35, 1.35], [0.8, 1.2], width=0.35)
    assert len(ax.containers) == 2
    png = _save_png(fig, tmp_path / "grouped-bars-no-legend.png")
    error = _run_gate_or_assert_failure(fig, png, "missing_legend_multi_series")
    check = next(
        item for item in error.report["checks"]
        if item["id"] == "missing_legend_multi_series"
    )
    assert check["items"][0]["series_count"] == 2
    assert {item["kind"] for item in check["items"][0]["series"]} == {"bar"}
    plt.close(fig)


def test_clean_two_series_figure_with_legend_passes(tmp_path: Path):
    _matplotlib()
    import matplotlib.pyplot as plt

    from data_analysis.figure_preflight import run_visual_qa_gate

    fig, ax = plt.subplots(figsize=(4, 3), constrained_layout=True)
    ax.plot([0, 1, 2], [0, 1, 0], label="series A")
    ax.plot([0, 1, 2], [1, 0, 1], label="series B")
    ax.set_xlabel("x (a.u.)")
    ax.set_ylabel("y (a.u.)")
    ax.legend(loc="upper right")
    png = _save_png(fig, tmp_path / "two-series-with-legend.png")
    report = run_visual_qa_gate(fig, png, strict=True)
    assert report["passed"] is True
    assert next(
        item for item in report["checks"]
        if item["id"] == "missing_legend_multi_series"
    )["status"] == "PASS"
    plt.close(fig)


def test_bar_top_label_with_clearance_is_not_a_collision(tmp_path: Path):
    _matplotlib()
    import matplotlib.pyplot as plt

    from data_analysis.figure_preflight import run_visual_qa_gate

    fig, ax = plt.subplots(figsize=(4, 3))
    ax.bar([0], [1.0], width=0.65)
    ax.text(0, 1.04, "1.00", ha="center", va="bottom", fontsize=9)
    png = _save_png(fig, tmp_path / "bar-top-label-clearance.png")
    report = run_visual_qa_gate(fig, png, strict=True)
    check = next(
        item for item in report["checks"] if item["id"] == "text_data_overlap"
    )
    assert check["status"] == "PASS"
    assert check["count"] == 0
    plt.close(fig)


def test_reference_line_covered_by_annotation_is_detected(tmp_path: Path):
    _matplotlib()
    import matplotlib.pyplot as plt

    fig, ax = plt.subplots(figsize=(4, 3))
    ax.plot([0, 1], [0.2, 0.8], label="curve")
    ax.axhline(0.5, color="black", linewidth=1.5, label="threshold")
    ax.annotate(
        "threshold note",
        xy=(0.5, 0.5),
        xycoords="data",
        xytext=(0.5, 0.5),
        textcoords="data",
        ha="center",
        va="center",
        fontsize=9,
        bbox={"boxstyle": "round", "facecolor": "white"},
    )
    png = _save_png(fig, tmp_path / "reference-line-covered.png")
    error = _run_gate_or_assert_failure(fig, png, "text_data_overlap")
    check = next(
        item for item in error.report["checks"] if item["id"] == "text_data_overlap"
    )
    assert any(
        any(element.get("artist_type") == "reference_line" for element in item["elements"])
        and any(element.get("text") == "threshold note" for element in item["elements"])
        for item in check["items"]
    )
    plt.close(fig)


def test_explicit_allow_unlegended_axes_exempts_multi_series_panel(tmp_path: Path):
    _matplotlib()
    import matplotlib.pyplot as plt

    from data_analysis.figure_preflight import run_visual_qa_gate

    fig, ax = plt.subplots(figsize=(4, 3))
    ax.plot([0, 1], [0, 1])
    ax.plot([0, 1], [1, 0])
    png = _save_png(fig, tmp_path / "allowed-unlegended.png")
    report = run_visual_qa_gate(
        fig,
        png,
        strict=True,
        allow_unlegended_axes=[0],
    )
    check = next(
        item for item in report["checks"]
        if item["id"] == "missing_legend_multi_series"
    )
    assert check["status"] == "PASS"
    assert check["count"] == 0
    plt.close(fig)


def test_two_scatter_collections_without_legend_are_rejected(tmp_path: Path):
    _matplotlib()
    import matplotlib.pyplot as plt

    fig, ax = plt.subplots(figsize=(4, 3))
    ax.scatter([0.1, 0.2], [0.2, 0.3], label="scatter A")
    ax.scatter([0.7, 0.8], [0.6, 0.7], label="scatter B")
    png = _save_png(fig, tmp_path / "two-scatter-groups-no-legend.png")
    error = _run_gate_or_assert_failure(fig, png, "missing_legend_multi_series")
    check = next(
        item for item in error.report["checks"]
        if item["id"] == "missing_legend_multi_series"
    )
    assert check["items"][0]["series_count"] == 2
    assert {item["kind"] for item in check["items"][0]["series"]} == {"scatter"}
    plt.close(fig)


def test_figure_level_legend_satisfies_multi_series_axes(tmp_path: Path):
    _matplotlib()
    import matplotlib.pyplot as plt

    from data_analysis.figure_preflight import run_visual_qa_gate

    fig, ax = plt.subplots(figsize=(4, 3), constrained_layout=True)
    first, = ax.plot([0, 1, 2], [0, 1, 0], label="series A")
    second, = ax.plot([0, 1, 2], [1, 0, 1], label="series B")
    ax.set_xlabel("x (a.u.)")
    ax.set_ylabel("y (a.u.)")
    fig.legend([first, second], ["series A", "series B"], loc="upper center")
    png = _save_png(fig, tmp_path / "figure-level-legend.png")
    report = run_visual_qa_gate(fig, png, strict=True)
    check = next(
        item for item in report["checks"]
        if item["id"] == "missing_legend_multi_series"
    )
    assert check["status"] == "PASS"
    plt.close(fig)


def test_annotation_crossing_diagonal_line_is_a_hard_failure(tmp_path: Path):
    _matplotlib()
    import matplotlib.pyplot as plt

    fig, ax = plt.subplots(figsize=(4, 3))
    ax.plot([0.1, 0.9], [0.1, 0.9], label="diagonal")
    ax.text(0.5, 0.5, "line crossing", ha="center", va="center", fontsize=9)
    png = _save_png(fig, tmp_path / "diagonal-line-text-overlap.png")
    error = _run_gate_or_assert_failure(fig, png, "text_line_overlap")
    check = next(
        item for item in error.report["checks"] if item["id"] == "text_line_overlap"
    )
    assert any(
        any(element.get("artist_type") == "line2d" for element in item["elements"])
        and any(element.get("text") == "line crossing" for element in item["elements"])
        for item in check["items"]
    )
    plt.close(fig)


def test_overlapping_bar_series_are_a_hard_failure(tmp_path: Path):
    _matplotlib()
    import matplotlib.pyplot as plt

    from data_analysis.figure_preflight import VisualQAGateError, run_visual_qa_gate

    fig, ax = plt.subplots(figsize=(4, 3))
    ax.bar([0], [1.0], width=0.72, label="series A")
    ax.bar([0], [0.8], width=0.72, label="series B")
    ax.legend(loc="upper right")
    png = _save_png(fig, tmp_path / "overlapping-bar-series.png")
    with pytest.raises(VisualQAGateError) as captured:
        run_visual_qa_gate(fig, png, strict=True)
    check = next(
        item for item in captured.value.report["checks"]
        if item["id"] == "bar_bar_overlap"
    )
    assert check["status"] == "FAIL"
    assert check["count"] >= 1
    assert check["items"][0]["intersection_area_px2"] > 2.0
    plt.close(fig)


def test_annotation_crossed_by_diagonal_dashed_line_is_a_hard_failure(tmp_path: Path):
    _matplotlib()
    import matplotlib.pyplot as plt

    fig, ax = plt.subplots(figsize=(4, 3))
    ax.plot([0, 1], [0, 1], linestyle="--", linewidth=1.5)
    ax.text(
        0.5, 0.5, "crossed annotation",
        ha="center", va="center",
        bbox={"boxstyle": "round", "facecolor": "white"},
    )
    png = _save_png(fig, tmp_path / "diagonal-line-text-overlap.png")
    error = _run_gate_or_assert_failure(fig, png, "text_line_overlap")
    check = next(
        item for item in error.report["checks"] if item["id"] == "text_line_overlap"
    )
    assert any(
        any(element.get("artist_type") == "line2d" for element in item["elements"])
        and any(element.get("text") == "crossed annotation" for element in item["elements"])
        for item in check["items"]
    )
    assert error.collisions
    plt.close(fig)


def test_overlapping_bar_series_are_a_hard_failure(tmp_path: Path):
    _matplotlib()
    import matplotlib.pyplot as plt

    fig, ax = plt.subplots(figsize=(4, 3))
    ax.bar([0], [1.0], width=0.8, label="series A")
    ax.bar([0], [0.8], width=0.8, label="series B")
    ax.legend()
    png = _save_png(fig, tmp_path / "overlapping-bar-series.png")
    error = _run_gate_or_assert_failure(fig, png, "bar_bar_overlap")
    check = next(
        item for item in error.report["checks"] if item["id"] == "bar_bar_overlap"
    )
    assert check["count"] == 1
    assert check["items"][0]["intersection_area_px2"] > 2.0
    assert error.collisions
    plt.close(fig)


def test_intentionally_stacked_bars_do_not_count_as_overlap(tmp_path: Path):
    _matplotlib()
    import matplotlib.pyplot as plt

    from data_analysis.figure_preflight import run_visual_qa_gate

    fig, ax = plt.subplots(figsize=(4, 3))
    ax.bar([0], [1.0], width=0.6, label="lower")
    ax.bar([0], [0.5], width=0.6, bottom=[1.0], label="upper")
    ax.legend()
    png = _save_png(fig, tmp_path / "stacked-bars.png")
    report = run_visual_qa_gate(fig, png, strict=True)
    check = next(
        item for item in report["checks"] if item["id"] == "bar_bar_overlap"
    )
    assert check["status"] == "PASS"
    plt.close(fig)
