"""Offline tests for compact, domain-neutral microscopy image layouts."""
from __future__ import annotations

import pytest


def _deps():
    np = pytest.importorskip("numpy")
    pytest.importorskip("matplotlib")
    return np


def _gap_pixels(fig, left_ax, right_ax):
    fig.canvas.draw()
    left = left_ax.get_window_extent()
    right = right_ax.get_window_extent()
    return right.x0 - left.x1


def test_crop_footer_roi_and_centered_target_aspect():
    np = _deps()
    from data_analysis.microscopy_montage import crop_microscopy_image

    image = np.zeros((100, 200), dtype=np.uint8)
    image[80:, :] = 255
    cropped = crop_microscopy_image(
        image, trim_footer_frac=0.2, roi=(0.1, 0.0, 0.9, 1.0),
        target_aspect=1.0,
    )
    assert cropped.shape == (80, 80)
    assert np.all(cropped == 0)



def test_crop_reads_an_image_path_without_changing_the_source(tmp_path):
    np = _deps()
    image_module = pytest.importorskip("PIL.Image")
    from data_analysis.microscopy_montage import crop_microscopy_image

    source = np.full((24, 36), 127, dtype=np.uint8)
    path = tmp_path / "synthetic.png"
    image_module.fromarray(source).save(path)
    cropped = crop_microscopy_image(path, target_aspect=1.0)
    assert cropped.shape == (24, 24)
    assert np.all(cropped == 127)
    with image_module.open(path) as saved:
        assert saved.size == (36, 24)

def test_crop_automatically_trims_near_black_frame_but_preserves_all_black_images():
    np = _deps()
    from data_analysis.microscopy_montage import crop_microscopy_image

    framed = np.zeros((100, 150), dtype=np.uint8)
    framed[5:-5, 5:-5] = 180
    cropped = crop_microscopy_image(framed)
    assert cropped.shape == (90, 140)
    black = np.zeros((40, 60), dtype=np.uint8)
    preserved = crop_microscopy_image(black)
    assert preserved.shape == black.shape


def test_crop_accepts_pixel_roi_and_rejects_invalid_ranges():
    np = _deps()
    from data_analysis.microscopy_montage import crop_microscopy_image

    image = np.arange(120 * 160, dtype=np.uint32).reshape(120, 160)
    cropped = crop_microscopy_image(image, roi=(10, 20, 90, 100))
    assert cropped.shape == (80, 80)
    unit_box = crop_microscopy_image(image, roi=(0, 0, 1, 1))
    assert unit_box.shape == image.shape
    with pytest.raises(ValueError):
        crop_microscopy_image(image, roi=(90, 10, 10, 100))
    with pytest.raises(ValueError):
        crop_microscopy_image(image, trim_footer_frac=1.0)


def test_2_by_2_montage_is_row_equal_height_and_has_physical_gaps():
    np = _deps()
    import matplotlib.pyplot as plt

    from data_analysis.microscopy_montage import create_microscopy_montage

    images = [
        np.zeros((100, 200), dtype=np.uint8),
        np.ones((100, 100), dtype=np.uint8) * 255,
        np.zeros((200, 100), dtype=np.uint8),
        np.ones((100, 300), dtype=np.uint8) * 120,
    ]
    fig, axes = create_microscopy_montage(
        images, rows=2, cols=2, width_cm=17.6, gap_mm=1.5,
        outer_margin_mm=1.0,
    )
    fig.canvas.draw()
    boxes = [ax.get_window_extent() for ax in axes]
    assert boxes[0].height == pytest.approx(boxes[1].height, abs=0.5)
    assert boxes[2].height == pytest.approx(boxes[3].height, abs=0.5)
    assert _gap_pixels(fig, axes[0], axes[1]) == pytest.approx(1.5 / 25.4 * fig.dpi, abs=0.5)
    assert _gap_pixels(fig, axes[2], axes[3]) == pytest.approx(1.5 / 25.4 * fig.dpi, abs=0.5)
    assert fig.get_size_inches()[0] * 2.54 == pytest.approx(17.6)
    assert fig.get_size_inches()[1] * 2.54 == pytest.approx(fig._microscopy_height_cm)
    for ax, image in zip(axes, images):
        box = ax.get_window_extent()
        assert box.width / box.height == pytest.approx(image.shape[1] / image.shape[0], rel=1e-3)
        assert all(not spine.get_visible() for spine in ax.spines.values())
        assert ax.get_aspect() in ("equal", 1.0)
        label = next(text for text in ax.texts if getattr(text, "_microscopy_corner_label", False))
        assert label.get_fontsize() == pytest.approx(9.5)
        assert label.get_fontweight() == "bold"
    assert axes[0].texts[0].get_color().upper() == "#FFFFFF"
    assert axes[1].texts[0].get_color().upper() == "#000000"
    plt.close(fig)


def test_1_by_3_montage_handles_very_different_aspect_ratios():
    np = _deps()
    import matplotlib.pyplot as plt

    from data_analysis.microscopy_montage import create_microscopy_montage

    images = [
        np.zeros((60, 240), dtype=np.uint8),
        np.zeros((120, 120), dtype=np.uint8),
        np.zeros((240, 60), dtype=np.uint8),
    ]
    fig, axes = create_microscopy_montage(
        images, rows=1, cols=3, width_cm=8.5, gap_mm=1.5,
    )
    fig.canvas.draw()
    heights = [ax.get_window_extent().height for ax in axes]
    assert max(heights) - min(heights) <= 0.5
    assert _gap_pixels(fig, axes[0], axes[1]) == pytest.approx(1.5 / 25.4 * fig.dpi, abs=0.5)
    assert _gap_pixels(fig, axes[1], axes[2]) == pytest.approx(1.5 / 25.4 * fig.dpi, abs=0.5)
    from data_analysis.figure_publication_gates import panel_label_consistency_gate
    report = panel_label_consistency_gate(fig, axes=axes)
    assert report["ok"], report["failures"]
    plt.close(fig)


def test_badge_labels_are_white_backed_and_can_be_disabled():
    np = _deps()
    import matplotlib.pyplot as plt

    from data_analysis.microscopy_montage import create_microscopy_montage

    fig, axes = create_microscopy_montage(
        [np.zeros((40, 50)), np.ones((40, 50))],
        rows=1, cols=2, label_style="badge", panel_labels="auto",
    )
    first = axes[0].texts[0]
    assert first.get_color().upper() == "#000000"
    assert first.get_bbox_patch().get_facecolor()[:3] == pytest.approx((1, 1, 1))
    plt.close(fig)

    fig, axes = create_microscopy_montage(
        [np.zeros((40, 50))], panel_labels=None,
    )
    assert len(axes[0].texts) == 0
    plt.close(fig)



def test_uint16_images_use_their_native_intensity_range_for_label_contrast():
    np = _deps()
    import matplotlib.pyplot as plt

    from data_analysis.microscopy_montage import create_microscopy_montage

    dark = np.zeros((32, 48), dtype=np.uint16)
    bright = np.full((32, 48), 65535, dtype=np.uint16)
    fig, axes = create_microscopy_montage([dark, bright], rows=1, cols=2)
    assert axes[0].texts[0].get_color().upper() == "#FFFFFF"
    assert axes[1].texts[0].get_color().upper() == "#000000"
    assert axes[1].images[0].get_cmap().name == "gray"
    assert axes[1].images[0].norm.vmin == pytest.approx(0.0)
    assert axes[1].images[0].norm.vmax == pytest.approx(65535.0)
    plt.close(fig)


def test_scale_bar_selects_black_white_and_keeps_eight_point_bold_text():
    np = _deps()
    import matplotlib.pyplot as plt
    from matplotlib.lines import Line2D

    from data_analysis.microscopy_montage import add_scale_bar, create_microscopy_montage

    fig, axes = create_microscopy_montage(
        [np.zeros((80, 100), dtype=np.uint8), np.full((80, 100), 255, dtype=np.uint8)],
        rows=1, cols=2,
    )
    dark = add_scale_bar(axes[0], length_label="200 nm")
    light = add_scale_bar(axes[1], length_label="200 nm", fontsize=6)
    assert isinstance(dark["bar"], Line2D)
    assert dark["bar"].get_color().upper() == "#FFFFFF"
    assert light["bar"].get_color().upper() == "#000000"
    assert dark["label"].get_fontsize() == pytest.approx(8.0)
    assert light["label"].get_fontsize() == pytest.approx(8.0)
    assert dark["label"].get_fontweight() == "bold"
    rect = add_scale_bar(axes[0], length_label="100 nm", bar_height_px=3)
    assert rect["bar"].get_height() == pytest.approx(3 / 80)
    plt.close(fig)


def test_auto_text_and_scale_bar_remain_contrasting_on_mid_gray():
    np = _deps()
    import matplotlib.pyplot as plt

    from data_analysis.figure_publication_gates import text_contrast_gate
    from data_analysis.microscopy_montage import add_scale_bar, create_microscopy_montage

    image = np.full((80, 120), 0.48, dtype=float)
    fig, axes = create_microscopy_montage([image])
    assert axes[0].texts[0].get_color().upper() == "#000000"
    artists = add_scale_bar(axes[0], length_label="1 um")
    assert artists["bar"].get_color().upper() == "#000000"
    assert artists["label"].get_color().upper() == "#000000"
    assert artists["backing"] is None
    report = text_contrast_gate(fig)
    assert report["ok"], report["failures"]
    plt.close(fig)


def test_scale_bar_adds_backing_for_complex_local_texture():
    np = _deps()
    import matplotlib.pyplot as plt

    from data_analysis.microscopy_montage import add_scale_bar, create_microscopy_montage

    image = np.indices((100, 140)).sum(axis=0) % 2
    fig, axes = create_microscopy_montage([image], rows=1, cols=1)
    artists = add_scale_bar(axes[0], length_label="1 um", box_alpha=0.18)
    assert artists["backing"] is not None
    assert artists["label"].get_bbox_patch() is not None
    plt.close(fig)


def test_flush_colorbar_matches_image_axes_height():
    np = _deps()
    import matplotlib.pyplot as plt

    from data_analysis.microscopy_montage import attach_flush_colorbar

    fig, ax = plt.subplots(figsize=(4, 3))
    image = ax.imshow(np.arange(100).reshape(10, 10))
    bar = attach_flush_colorbar(fig, ax, image, label="Height (nm)")
    fig.canvas.draw()
    main_box = ax.get_window_extent()
    color_box = bar.ax.get_window_extent()
    assert color_box.height == pytest.approx(main_box.height, abs=0.5)
    assert bar.ax.yaxis.label.get_fontsize() == pytest.approx(8.0)
    assert all(label.get_color().lower() in {"black", "#000000"} for label in bar.ax.get_yticklabels())
    plt.close(fig)


def test_roi_zoom_is_a_dashed_unfilled_vector_rectangle():
    np = _deps()
    import matplotlib.pyplot as plt

    from data_analysis.microscopy_montage import add_roi_zoom, create_microscopy_montage

    fig, axes = create_microscopy_montage([np.zeros((80, 120))])
    patch = add_roi_zoom(axes[0], (0.2, 0.25, 0.7, 0.8), label="b")
    assert patch.get_fill() is False
    assert patch.get_linestyle() in {"--", (0, (3.7, 1.6))}
    assert patch.get_edgecolor()[:3] == pytest.approx((1, 1, 1))
    assert getattr(patch, "_microscopy_roi_box", False)
    plt.close(fig)



def test_roi_zoom_accepts_pixel_coordinates():
    np = _deps()
    import matplotlib.pyplot as plt

    from data_analysis.microscopy_montage import add_roi_zoom, create_microscopy_montage

    fig, axes = create_microscopy_montage([np.zeros((100, 200), dtype=np.uint8)])
    patch = add_roi_zoom(axes[0], (20, 10, 80, 40))
    assert patch.get_xy() == pytest.approx((0.1, 0.6))
    assert patch.get_width() == pytest.approx(0.3)
    assert patch.get_height() == pytest.approx(0.3)
    plt.close(fig)


def test_microscopy_subgrid_respects_gap_and_does_not_move_neighbor_axis():
    np = _deps()
    import matplotlib.pyplot as plt

    from data_analysis.microscopy_montage import add_microscopy_subgrid

    fig = plt.figure(figsize=(8, 4))
    spec = fig.add_gridspec(1, 2, wspace=0.25)
    neighbor = fig.add_subplot(spec[0, 0])
    neighbor.plot([0, 1], [0, 1])
    before = neighbor.get_position().frozen()
    region = spec[0, 1].get_position(fig)
    axes = add_microscopy_subgrid(
        fig, spec[0, 1],
        [np.zeros((80, 120)), np.ones((120, 80))],
        gap_mm=1.5, panel_labels="auto",
    )
    fig.canvas.draw()
    after = neighbor.get_position()
    assert len(axes) == 2
    assert after.bounds == pytest.approx(before.bounds)
    for image_ax in axes:
        box = image_ax.get_window_extent()
        region_box = region.transformed(fig.transFigure)
        assert box.x0 >= region_box.x0 - 0.5
        assert box.x1 <= region_box.x1 + 0.5
        assert box.y0 >= region_box.y0 - 0.5
        assert box.y1 <= region_box.y1 + 0.5
    assert _gap_pixels(fig, axes[0], axes[1]) == pytest.approx(1.5 / 25.4 * fig.dpi, abs=0.8)
    assert all(ax.get_aspect() in ("equal", 1.0) for ax in axes)
    plt.close(fig)


def test_preflight_figure_accepts_inside_microscopy_corner_labels(tmp_path):
    np = _deps()
    import matplotlib.pyplot as plt
    from data_analysis.figure_style import (
        FigureStyleError, load_style_profile, publication_style, resolve_font_family,
    )
    from data_analysis.figure_plotting import export_figure
    from data_analysis.figure_preflight import preflight_figure
    from data_analysis.microscopy_montage import add_microscopy_subgrid

    profile = load_style_profile()
    try:
        resolve_font_family(profile)
    except FigureStyleError:
        pytest.skip("Arial or authorized Liberation Sans is not installed")
    with publication_style(profile) as font_info:
        fig = plt.figure(
            figsize=(8.5 / 2.54, 7.0 / 2.54), constrained_layout=True,
        )
        subspec = fig.add_gridspec(1, 1)[0, 0]
        axes = add_microscopy_subgrid(
            fig, subspec,
            [np.full((80, 100), 0.15), np.full((100, 80), 0.85)],
            gap_mm=1.5, panel_labels="auto", label_style="auto",
        )
        outputs = export_figure(fig, tmp_path / "microscopy-preflight", profile, mode="draft")
        metadata = [
            {"x": {"label": "Image width", "unit": "px"},
             "y": {"label": "Image height", "unit": "px"}}
            for _ in axes
        ]
        report = preflight_figure(
            fig, axes, outputs, profile,
            axis_metadata=metadata, font_info=font_info, export_mode="draft",
        )
        assert report["status"] == "PASS", report["issues"]
    plt.close(fig)


def test_instrument_footer_detection_is_opt_in_and_rejects_texture_and_white_roi():
    np = _deps()
    from data_analysis.microscopy_montage import (
        crop_microscopy_image, detect_instrument_footer,
    )

    rng = np.random.default_rng(17)
    image = rng.integers(50, 210, size=(120, 180), dtype=np.uint8)
    image[-16:, :] = 12
    assert detect_instrument_footer(image) == 16
    assert crop_microscopy_image(image).shape == image.shape
    assert crop_microscopy_image(image, auto_trim_footer=True).shape == (104, 180)

    textured = rng.integers(0, 230, size=(120, 180), dtype=np.uint8)
    assert detect_instrument_footer(textured) == 0
    white_roi = image.copy()
    white_roi[-1, 4:-4] = 255
    assert detect_instrument_footer(white_roi) == 0
    assert crop_microscopy_image(white_roi, auto_trim_footer=True).shape == white_roi.shape

    normalized = np.full((100, 120), 0.6, dtype=float)
    normalized[-12:, :] = 0.04
    assert detect_instrument_footer(normalized) == 12
    assert crop_microscopy_image(normalized, auto_trim_footer=True).shape == (88, 120)

    hard_black_footer = np.full((100, 120), 0.62, dtype=float)
    hard_black_footer[-12:, :] = 0.0
    assert detect_instrument_footer(hard_black_footer) == 12
    assert crop_microscopy_image(hard_black_footer).shape == hard_black_footer.shape
    assert crop_microscopy_image(hard_black_footer, auto_trim_footer=True).shape == (88, 120)


def test_badge_letters_use_fixed_physical_square_and_location_options():
    np = _deps()
    import matplotlib.pyplot as plt
    from data_analysis.microscopy_montage import create_microscopy_montage

    fig, axes = create_microscopy_montage(
        [np.zeros((80, 120)), np.zeros((80, 120))],
        rows=1, cols=2, panel_labels=["i", "k"], label_style="badge",
    )
    fig.canvas.draw()
    artists = [next(t for t in ax.texts if getattr(t, "_microscopy_corner_label", False)) for ax in axes]
    sizes = []
    for ax, artist in zip(axes, artists):
        patch = artist._microscopy_badge_patch
        box = ax.get_window_extent()
        sizes.append((patch.get_width() * box.width, patch.get_height() * box.height))
        assert artist.get_ha() == "center"
        assert artist.get_va() == "center"
    assert sizes[0] == pytest.approx(sizes[1], abs=0.1)
    assert sizes[0][0] == pytest.approx(4.2 / 25.4 * fig.dpi, abs=0.1)
    assert sizes[0][1] == pytest.approx(4.2 / 25.4 * fig.dpi, abs=0.1)
    plt.close(fig)

    for location in ("upper left", "upper right", "outside upper left"):
        fig, axes = create_microscopy_montage(
            [np.zeros((30, 40))], panel_labels=["a"],
            label_style="badge", label_loc=location,
        )
        label = next(t for t in axes[0].texts if getattr(t, "_microscopy_corner_label", False))
        assert label is not None
        plt.close(fig)


def test_scale_bar_is_a_thin_vector_with_text_outline_and_no_filled_backing():
    np = _deps()
    import matplotlib.pyplot as plt
    from matplotlib.lines import Line2D

    from data_analysis.microscopy_montage import add_scale_bar, create_microscopy_montage

    image = np.indices((100, 140)).sum(axis=0) % 2
    fig, axes = create_microscopy_montage([image])
    result = add_scale_bar(axes[0], length_label="1 um", location="upper left")
    assert isinstance(result["bar"], Line2D)
    assert result["bar"].get_linewidth() < 2.0
    assert result["label"].get_path_effects()
    assert result["backing"] is None or not result["backing"].get_visible()
    if result["label"].get_bbox_patch() is not None:
        assert result["label"].get_bbox_patch().get_facecolor()[3] == pytest.approx(0.0)
    plt.close(fig)


def test_shared_colorbar_is_single_right_side_bar_with_equal_row_height():
    np = _deps()
    import matplotlib.pyplot as plt

    from data_analysis.microscopy_montage import create_microscopy_montage

    images = [
        np.arange(1200, dtype=float).reshape(30, 40),
        np.arange(600, dtype=float).reshape(30, 20),
        np.arange(900, dtype=float).reshape(30, 30),
    ]
    fig, axes = create_microscopy_montage(
        images, rows=1, cols=3, shared_colorbar=True,
        colorbar_label="AFM height (nm)", colorbar_vmin=0, colorbar_vmax=1200,
    )
    fig.canvas.draw()
    assert len(axes) == 3
    assert len(fig._microscopy_shared_colorbars) == 1
    colorbar = fig._microscopy_shared_colorbars[0]
    assert colorbar.ax.yaxis.label.get_text() == "AFM height (nm)"
    assert colorbar.mappable.norm.vmin == pytest.approx(0)
    assert colorbar.mappable.norm.vmax == pytest.approx(1200)
    image_boxes = [ax.get_window_extent() for ax in axes]
    cbar_box = colorbar.ax.get_window_extent()
    assert max(box.height for box in image_boxes) - min(box.height for box in image_boxes) <= 0.5
    assert cbar_box.height == pytest.approx(image_boxes[0].height, abs=0.5)
    assert cbar_box.x0 > image_boxes[-1].x1
    label_box = colorbar.ax.yaxis.label.get_window_extent()
    assert label_box.x1 <= fig.bbox.x1 + 0.5
    assert len(fig.axes) == 4
    plt.close(fig)


def test_subgrid_shared_colorbar_preserves_images_and_adds_one_bar():
    np = _deps()
    import matplotlib.pyplot as plt

    from data_analysis.microscopy_montage import add_microscopy_subgrid

    fig = plt.figure(figsize=(8, 4))
    spec = fig.add_gridspec(1, 1)[0, 0]
    images = [
        np.arange(600, dtype=float).reshape(20, 30),
        np.arange(400, dtype=float).reshape(20, 20),
    ]
    axes = add_microscopy_subgrid(
        fig, spec, images, shared_colorbar=True, colorbar_label="Height (nm)",
    )
    fig.canvas.draw()
    assert len(axes) == 2
    assert len(fig._microscopy_shared_colorbars) == 1
    colorbar = fig._microscopy_shared_colorbars[0]
    assert colorbar.ax.yaxis.label.get_text() == "Height (nm)"
    assert colorbar.ax.get_window_extent().height == pytest.approx(
        axes[0].get_window_extent().height, abs=0.5,
    )
    parent_box = spec.get_position(fig)
    label_box = colorbar.ax.yaxis.label.get_window_extent()
    assert label_box.x1 <= parent_box.x1 * fig.bbox.width + 0.5
    plt.close(fig)


def test_compute_row_height_ratios_handles_mixed_plot_and_image_rows():
    from data_analysis.microscopy_montage import compute_row_height_ratios

    rows = [
        {"items": [{"aspect_ratio": 1.5}]},
        {"items": [{"aspect_ratio": 2.0}, {"aspect_ratio": 1.0}, {"aspect_ratio": 1.0}]},
        {"aspect_ratios": [1.25, 0.75], "gap_mm": 1.0},
    ]
    ratios = compute_row_height_ratios(rows, width_cm=12.0)
    assert ratios[0] == pytest.approx(1.0)
    assert ratios[1] == pytest.approx(0.375)
    assert ratios[2] > 0.5
    assert all(value > 0 for value in ratios)


def test_dock_top_legends_are_kept_inside_canvas_for_one_or_two_rows():
    np = _deps()
    import matplotlib.pyplot as plt

    from data_analysis.figure_plotting import place_panel_legends

    for nrows in (1, 2):
        fig = plt.figure(figsize=(5, 2.8))
        axes = []
        for row in range(nrows):
            for col in range(2):
                ax = fig.add_axes([
                    0.08 + col * 0.46,
                    0.12 + (nrows - row - 1) * (0.80 / nrows),
                    0.36,
                    0.80 / nrows,
                ])
                ax.plot([0, 1], [row, row + 1], label=f"series-{row}-{col}")
                axes.append(ax)
        for ax in axes[:2]:
            pos = ax.get_position()
            ax.set_position([pos.x0, 1.0 - pos.height, pos.width, pos.height])
        place_panel_legends(fig, axes, {"tick_fontsize": 8}, mode="dock_top")
        fig.canvas.draw()
        renderer = fig.canvas.get_renderer()
        for legend in fig.legends:
            box = legend.get_window_extent(renderer=renderer)
            assert box.y0 >= -0.5
            assert box.y1 <= fig.bbox.y1 + 0.5
        plt.close(fig)


def test_shared_dock_top_legend_reserves_canvas_headroom():
    import matplotlib.pyplot as plt

    from data_analysis.figure_plotting import place_panel_legends

    fig = plt.figure(figsize=(5, 2.8))
    ax = fig.add_axes([0.10, 0.10, 0.80, 0.89])
    ax.plot([0, 1], [0, 1], label="shared series")
    place_panel_legends(fig, [ax], {"tick_fontsize": 8}, mode="dock_top")
    fig.canvas.draw()
    renderer = fig.canvas.get_renderer()
    legend = fig.legends[0]
    legend_box = legend.get_window_extent(renderer=renderer)
    axes_box = ax.get_window_extent(renderer=renderer)
    assert legend_box.y1 <= fig.bbox.y1 + 0.5
    assert axes_box.y1 < legend_box.y0
    plt.close(fig)


def test_scale_bar_default_does_not_add_a_filled_black_rectangle():
    np = _deps()
    import matplotlib.pyplot as plt
    from matplotlib.patches import Rectangle

    from data_analysis.microscopy_montage import add_scale_bar, create_microscopy_montage

    image = np.indices((100, 140)).sum(axis=0) % 2
    fig, axes = create_microscopy_montage([image])
    result = add_scale_bar(axes[0], length_label="1 um")
    assert result["backing"] is None
    assert not any(
        isinstance(patch, Rectangle)
        and patch.get_visible()
        and patch.get_facecolor()[3] > 0
        and patch.get_facecolor()[:3] == pytest.approx((0.0, 0.0, 0.0))
        for patch in axes[0].patches
    )
    assert result["label"].get_fontsize() == pytest.approx(8.0)
    assert result["label"].get_fontweight() == "bold"
    assert result["label"].get_path_effects()
    plt.close(fig)


def test_mixed_row_figure_fills_photo_rows_and_keeps_labels_and_legends_inside_canvas(tmp_path):
    np = _deps()
    import matplotlib.pyplot as plt

    from data_analysis.figure_plotting import export_figure, place_panel_legends
    from data_analysis.figure_preflight import preflight_figure
    from data_analysis.figure_style import (
        FigureStyleError, load_style_profile, resolve_font_family,
    )
    from data_analysis.microscopy_montage import create_mixed_row_figure

    rng = np.random.default_rng(23)
    tem_images = [
        rng.integers(20, 220, size=(70, 150), dtype=np.uint8),
        rng.integers(20, 220, size=(80, 110), dtype=np.uint8),
        rng.integers(20, 220, size=(90, 100), dtype=np.uint8),
        rng.integers(20, 220, size=(65, 170), dtype=np.uint8),
    ]
    afm_images = [
        np.linspace(0, 1, 80 * 140).reshape(80, 140),
        np.linspace(0, 1, 90 * 110).reshape(90, 110),
        np.linspace(0, 1, 70 * 160).reshape(70, 160),
        np.linspace(0, 1, 85 * 120).reshape(85, 120),
    ]
    rows = [
        {"kind": "data", "cols": 4, "height_cm": 4.2},
        {"kind": "photo", "images": tem_images, "gap_mm": 1.5},
        {
            "kind": "photo", "images": afm_images, "gap_mm": 1.5,
            "shared_colorbar": True, "colorbar_label": "Height (nm)",
            "colorbar_vmin": 0.0, "colorbar_vmax": 1.0,
        },
    ]
    fig, axes_by_row, meta = create_mixed_row_figure(rows, panel_labels="auto")
    data_axes, tem_axes, afm_axes = axes_by_row
    assert [len(items) for items in axes_by_row] == [4, 4, 4]
    assert fig.get_size_inches()[0] * 2.54 == pytest.approx(17.6)
    assert fig.get_size_inches()[1] * 2.54 == pytest.approx(meta["height_cm"])
    assert type(fig.get_layout_engine()).__name__ == "ConstrainedLayoutEngine"

    for index, ax in enumerate(data_axes):
        x = np.linspace(0, 1, 20)
        for series in range(4):
            ax.plot(x, np.sin(x * (series + 1)), label=f"{index}{series}")
        ax.set_xlabel("Time (s)")
        ax.set_ylabel("Response (a.u.)")
    profile = load_style_profile()
    try:
        font_info = resolve_font_family(profile)
    except FigureStyleError:
        plt.close(fig)
        pytest.skip("Arial or authorized Liberation Sans is not installed")
    place_panel_legends(fig, data_axes, profile, mode="dock_top")

    fig.canvas.draw()
    renderer = fig.canvas.get_renderer()
    for row_axes, record, sources in (
        (tem_axes, meta["row_records"][1], tem_images),
        (afm_axes, meta["row_records"][2], afm_images),
    ):
        boxes = [ax.get_window_extent(renderer) for ax in row_axes]
        heights = [box.height for box in boxes]
        assert max(heights) - min(heights) <= 0.5
        expected_width_px = record["photo_width_mm"] / 25.4 * fig.dpi
        gaps_px = 1.5 / 25.4 * fig.dpi * (len(boxes) - 1)
        occupied_px = sum(box.width for box in boxes) + gaps_px
        assert occupied_px / expected_width_px >= 0.90
        for ax, source in zip(row_axes, sources):
            box = ax.get_window_extent(renderer)
            assert box.width / box.height == pytest.approx(
                source.shape[1] / source.shape[0], rel=1e-3,
            )

    assert len(meta["shared_colorbars"]) == 1
    assert len(fig._microscopy_shared_colorbars) == 1
    colorbar = meta["shared_colorbars"][0]
    assert colorbar.ax.get_window_extent(renderer).height == pytest.approx(
        afm_axes[0].get_window_extent(renderer).height, abs=0.5,
    )
    assert colorbar.ax.get_window_extent(renderer).x0 > afm_axes[-1].get_window_extent(renderer).x1

    for host, photo_ax in zip(meta["label_hosts"], tem_axes + afm_axes):
        label = next(t for t in host.texts if getattr(t, "_mixed_row_panel_label", False))
        label_box = label.get_window_extent(renderer)
        photo_box = photo_ax.get_window_extent(renderer)
        assert label_box.x1 <= photo_box.x0 + 0.5
        assert label_box.y0 >= photo_box.y1 - 0.5

    for legend in fig.legends:
        legend_box = legend.get_window_extent(renderer)
        assert legend_box.y0 >= -0.5
        assert legend_box.y1 <= fig.bbox.y1 - 0.5

    all_axes = [ax for row in axes_by_row for ax in row]
    outputs = export_figure(fig, tmp_path / "mixed-row-layout", profile, mode="draft")
    axis_metadata = [
        {"x": {"label": "Position", "unit": "mm"},
         "y": {"label": "Response", "unit": "a.u."}}
        for _ in all_axes
    ]
    report = preflight_figure(
        fig, all_axes, outputs, profile,
        axis_metadata=axis_metadata, font_info=font_info, export_mode="draft",
    )
    clip_check = next(
        (item for item in report["issues"] if item["id"] == "publication_canvas_clip"),
        None,
    )
    assert report["status"] == "PASS", {
        "issues": report["issues"],
        "canvas_clip_failures": [] if clip_check is None else clip_check.get("failures", []),
    }
    assert report["summary"]["warning_count"] == 0, report["issues"]
    assert report["summary"]["failure_count"] == 0, report["issues"]
    assert all(
        check["panel_grid_rows"] == 3 and check["panel_grid_columns"] == 4
        for check in report["checks"] if check["id"].startswith("axes_area_")
    )
    plt.close(fig)


def test_mixed_row_inside_photo_labels_remain_square_badges():
    np = _deps()
    import matplotlib.pyplot as plt

    from data_analysis.microscopy_montage import create_mixed_row_figure

    fig, axes_by_row, meta = create_mixed_row_figure(
        [{"kind": "photo", "images": [np.zeros((40, 50)), np.zeros((40, 50))],
          "label_loc": "upper left"}],
    )
    for ax in axes_by_row[0]:
        label = next(t for t in ax.texts if getattr(t, "_microscopy_corner_label", False))
        assert getattr(label, "_microscopy_badge_size_mm") == pytest.approx(4.2)
        patch = label._microscopy_badge_patch
        assert patch.get_width() * ax.get_window_extent().width == pytest.approx(
            4.2 / 25.4 * fig.dpi, abs=0.1,
        )
    assert not meta["label_hosts"]
    plt.close(fig)
