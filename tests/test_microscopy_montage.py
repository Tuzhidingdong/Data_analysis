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
    artists = add_scale_bar(axes[0], length_label="1 um")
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
