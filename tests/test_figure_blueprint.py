"""Offline acceptance tests for the information-budgeted figure blueprint."""
from __future__ import annotations

import json

import pytest

from data_analysis.figure_blueprint import (
    ColSpec,
    PanelSpec,
    RowSpec,
    build_figure_from_blueprint,
    draw_blueprint_legend,
    pack_mm_labels,
    plan_figure_blueprint,
    sync_blueprint_colorbars,
    sync_blueprint_layout,
    contrast_text_color,
    format_blueprint_colorbar,
)


def _plotting():
    import matplotlib

    matplotlib.use("Agg", force=True)
    import matplotlib.pyplot as plt

    return plt


def _profile():
    from data_analysis.figure_style import load_style_profile

    return load_style_profile()


def _overlap(first, second):
    return (
        first.x0 < second.x1
        and first.x1 > second.x0
        and first.y0 < second.y1
        and first.y1 > second.y0
    )


def test_mixed_aspect_row_uses_equal_core_height_and_information_weighted_widths():
    blueprint = plan_figure_blueprint(
        RowSpec(children=[
            PanelSpec("a", aspect=1.0),
            PanelSpec("b", aspect=(1.5, 1.8), info_weight=1.0),
        ]),
        width_cm=17.6,
        margin_mm=(0.0, 0.0, 0.0, 0.0),
    )
    first = blueprint["panels"]["a"]
    second = blueprint["panels"]["b"]
    assert first["core_box_mm"]["height_mm"] == pytest.approx(
        second["core_box_mm"]["height_mm"], abs=1e-7
    )
    assert second["core_box_mm"]["width_mm"] > first["core_box_mm"]["width_mm"] * 1.6
    assert first["slot_box_mm"]["x_mm"] == pytest.approx(0.0)
    assert second["slot_box_mm"]["x_mm"] + second["slot_box_mm"]["width_mm"] == pytest.approx(
        176.0, abs=1e-6
    )
    assert blueprint["canvas_mm"]["width"] == pytest.approx(176.0)

    wide = plan_figure_blueprint(
        PanelSpec(
            "wide",
            aspect=3.0,
            legend_items=["A", "B", "C", "D", "E", "F", "G", "H"],
        ),
        width_cm=17.6,
        margin_mm=(0.0, 0.0, 0.0, 0.0),
    )
    assert wide["panels"]["wide"]["legend_ncol"] == 8
    assert wide["panels"]["wide"]["legend_nrows"] == 1
    json.dumps(blueprint)


def test_nested_rows_and_shared_colorbar_reserve_disjoint_in_bounds_geometry():
    root = RowSpec(children=[
        PanelSpec("a", aspect=1.0),
        RowSpec(
            panel_id="b",
            children=[
                PanelSpec(None, aspect=1.15),
                PanelSpec(None, aspect=1.45),
            ],
            gap_mm=3.0,
            shared_colorbar={
                "position": "right",
                "label": "Field",
                "ticks": ["0", "1"],
                "field_id": "nested-field",
            },
            shared_legend=("nested one", "nested two"),
        ),
    ])
    blueprint = plan_figure_blueprint(
        root,
        entities=[{"entity_id": "one"}, {"entity_id": "two"}],
        continuous_fields=["nested-field"],
    )
    boxes = [
        panel["core_box_mm"]
        for panel in blueprint["panels"].values()
        if not panel.get("container")
    ]
    cbar = blueprint["shared_colorbars"][0]["colorbar_box_mm"]
    width = blueprint["canvas_mm"]["width"]
    height = blueprint["canvas_mm"]["height"]

    def inside(box):
        return (
            box["x_mm"] >= -1e-8
            and box["y_mm"] >= -1e-8
            and box["x_mm"] + box["width_mm"] <= width + 1e-6
            and box["y_mm"] + box["height_mm"] <= height + 1e-6
        )

    assert all(inside(box) for box in [*boxes, cbar])
    for index, first in enumerate(boxes):
        for second in boxes[index + 1:]:
            assert not (
                first["x_mm"] < second["x_mm"] + second["width_mm"]
                and first["x_mm"] + first["width_mm"] > second["x_mm"]
                and first["y_mm"] < second["y_mm"] + second["height_mm"]
                and first["y_mm"] + first["height_mm"] > second["y_mm"]
            )
    assert all(
        not (
            box["x_mm"] < cbar["x_mm"] + cbar["width_mm"]
            and box["x_mm"] + box["width_mm"] > cbar["x_mm"]
            and box["y_mm"] < cbar["y_mm"] + cbar["height_mm"]
            and box["y_mm"] + box["height_mm"] > cbar["y_mm"]
        )
        for box in boxes
    )
    assert blueprint["visual_plan"]["continuous_fields"]["nested-field"]["colorbar_key"]

    plt = _plotting()
    built = build_figure_from_blueprint(blueprint, profile=_profile())
    for ax in built["axes"].values():
        ax.plot([0, 1], [0, 1])
    built["fig"].canvas.draw()
    sync_blueprint_colorbars(built)
    shared_record = next(
        record for record in blueprint["shared_colorbars"] if record.get("shared")
    )
    shared_axes = [
        built["axes"][key] for key in shared_record["member_keys"]
    ]
    shared_positions = [axis.get_position() for axis in shared_axes]
    shared_cax = next(iter(built["caxes"].values())).get_position()
    assert shared_cax.y0 == pytest.approx(
        min(position.y0 for position in shared_positions), abs=1e-6
    )
    assert shared_cax.y1 == pytest.approx(
        max(position.y1 for position in shared_positions), abs=1e-6
    )
    from matplotlib.lines import Line2D

    shared_legend = draw_blueprint_legend(
        built["fig"],
        blueprint,
        "b",
        [Line2D([], [], label="nested one"), Line2D([], [], label="nested two")],
        ["nested one", "nested two"],
        profile=_profile(),
    )
    assert shared_legend is not None
    assert len(built["caxes"]) == 1
    plt.close(built["fig"])

    column = plan_figure_blueprint(ColSpec(children=[
        PanelSpec("column-top", aspect=1.2),
        PanelSpec("column-bottom", aspect=1.4),
    ]))
    top_slot = column["panels"]["column-top"]["slot_box_mm"]
    bottom_slot = column["panels"]["column-bottom"]["slot_box_mm"]
    assert top_slot["width_mm"] == pytest.approx(bottom_slot["width_mm"])


def test_row_panel_letters_share_a_pixel_baseline_above_ticks_and_top_legends():
    plt = _plotting()
    blueprint = plan_figure_blueprint(RowSpec(children=[
        PanelSpec(
            "a",
            aspect=1.0,
            y_ticks=["low", "middle", "high"],
            title="Left panel",
            legend_items=["one", "two", "three", "four", "five"],
        ),
        PanelSpec(
            "b",
            aspect=1.6,
            y_ticks=["low", "middle", "high"],
            title="Right panel",
            legend_items=[
                "one", "two", "three", "four", "five",
                "six", "seven", "eight", "nine", "ten",
            ],
        ),
    ]))
    built = build_figure_from_blueprint(blueprint, profile=_profile())
    fig = built["fig"]
    for ax in built["axes"].values():
        ax.plot([0, 1], [0, 1])
    from matplotlib.lines import Line2D

    for key, labels in (
        ("a", ["one", "two", "three", "four", "five"]),
        ("b", ["one", "two", "three", "four", "five",
               "six", "seven", "eight", "nine", "ten"]),
    ):
        draw_blueprint_legend(
            fig,
            blueprint,
            key,
            [Line2D([], [], label=label) for label in labels],
            labels,
            profile=_profile(),
        )
    fig.canvas.draw()
    renderer = fig.canvas.get_renderer()
    letters = [
        artist for artist in fig.texts if getattr(artist, "_panel_label", False)
    ]
    assert len(letters) == 2
    letter_boxes = [artist.get_window_extent(renderer) for artist in letters]
    assert abs(letter_boxes[0].y0 - letter_boxes[1].y0) < 1.0

    for key, letter_box in zip(("a", "b"), letter_boxes):
        ax = built["axes"][key]
        for tick in ax.get_yticklabels():
            if tick.get_visible() and tick.get_text():
                assert not _overlap(letter_box, tick.get_window_extent(renderer))
        legend = fig.legends[0 if key == "a" else 1]
        assert not _overlap(
            letter_box, legend.get_window_extent(renderer)
        )
    plt.close(fig)


def test_3d_continuous_panel_allocates_right_axis_and_colorbar_slots():
    blueprint = plan_figure_blueprint(
        RowSpec(children=[
            PanelSpec(
                "volume",
                aspect=1.0,
                projection="3d",
                right_y_label="Secondary scale",
                right_y_ticks=["0", "1", "2"],
                colorbar={
                    "position": "right",
                    "label": "Intensity",
                    "ticks": ["0", "0.5", "1"],
                    "field_id": "intensity",
                },
            ),
            PanelSpec("adjacent", aspect=(1.5, 1.8)),
        ]),
        continuous_fields=[{"field_id": "intensity"}],
    )
    panel = blueprint["panels"]["volume"]
    assert panel["right_mm"] >= 12.5
    assert panel["right_axis_mm"] >= 12.5
    assert panel["right_axis_mm"] > 0
    assert panel["colorbar_box_mm"] is not None
    core = panel["core_box_mm"]
    assert panel["colorbar_box_mm"]["x_mm"] >= (
        core["x_mm"] + core["width_mm"] + panel["right_axis_mm"] + 1.4
    )
    assert blueprint["visual_plan"]["continuous_fields"]["intensity"]["colormap"]
    built = build_figure_from_blueprint(blueprint, profile=_profile())
    assert built["axes"]["volume"].name == "3d"
    assert "volume" in built["twin_axes"]
    assert len(built["caxes"]) == 1
    first = panel["slot_box_mm"]
    second = blueprint["panels"]["adjacent"]["slot_box_mm"]
    assert first["x_mm"] + first["width_mm"] <= second["x_mm"] + 1e-6
    built["fig"].clf()


def test_equal_millimetre_axes_preserve_circle_and_vertical_labels_do_not_overlap():
    plt = _plotting()
    blueprint = plan_figure_blueprint(PanelSpec(
        "a", aspect=1.0, equal_mm_coords=True, min_core_mm=(30.0, 30.0)
    ))
    built = build_figure_from_blueprint(blueprint, profile=_profile())
    ax = built["axes"]["a"]
    from matplotlib.patches import Circle

    box = blueprint["panels"]["a"]["core_box_mm"]
    circle = Circle(
        (box["width_mm"] / 2.0, box["height_mm"] / 2.0),
        min(box["width_mm"], box["height_mm"]) / 4.0,
        fill=False,
    )
    ax.add_patch(circle)
    built["fig"].canvas.draw()
    extent = circle.get_window_extent(built["fig"].canvas.get_renderer())
    assert abs(extent.width / extent.height - 1.0) < 0.01
    centers = pack_mm_labels(
        [(10.0, 6.0), (11.0, 5.0), (12.0, 4.0), (22.0, 5.0)],
        min_gap_mm=1.2,
        y_bounds_mm=(0.0, 30.0),
    )
    intervals = sorted(
        (center - height / 2.0, center + height / 2.0)
        for center, height in zip(centers, (6.0, 5.0, 4.0, 5.0))
    )
    assert all(
        intervals[index][1] + 1.2 <= intervals[index + 1][0] + 1e-8
        for index in range(len(intervals) - 1)
    )
    plt.close(built["fig"])


def test_faint_scatter_legend_uses_a_visible_copy_without_mutating_data_points():
    plt = _plotting()
    blueprint = plan_figure_blueprint(PanelSpec(
        "scatter", aspect=1.2, legend_items=["faint"], legend_position="top"
    ))
    built = build_figure_from_blueprint(blueprint, profile=_profile())
    ax = built["axes"]["scatter"]
    points = ax.scatter([0.2, 0.8], [0.3, 0.7], s=6, alpha=0.15, label="faint")
    legend = draw_blueprint_legend(
        built["fig"], blueprint, "scatter", [points], ["faint"], profile=_profile()
    )
    handles = getattr(legend, "legend_handles", None)
    if handles is None:
        handles = legend.legendHandles
    marker = next(handle for handle in handles if type(handle).__name__ == "PathCollection")
    assert marker.get_alpha() == pytest.approx(0.95)
    assert marker.get_sizes().tolist() == pytest.approx([32.0])
    assert points.get_alpha() == pytest.approx(0.15)
    assert points.get_sizes().tolist() == pytest.approx([6.0])
    built["fig"].canvas.draw()
    legend_box = legend.get_window_extent(built["fig"].canvas.get_renderer())
    reserved = blueprint["panels"]["scatter"]["legend_box_mm"]
    assert legend_box.x0 >= reserved["x_mm"] / blueprint["canvas_mm"]["width"] * (
        built["fig"].bbox.width
    ) - 1.0
    plt.close(built["fig"])



def test_inside_legend_reservation_is_contained_in_panel_core():
    blueprint = plan_figure_blueprint(
        PanelSpec(
            "a",
            aspect=1.2,
            legend_items=["x", "y"],
            legend_position="inside",
        )
    )
    panel = blueprint["panels"]["a"]
    core = panel["core_box_mm"]
    legend = panel["legend_box_mm"]

    assert legend is not None
    assert legend["x_mm"] >= core["x_mm"]
    assert legend["y_mm"] >= core["y_mm"]
    assert legend["x_mm"] + legend["width_mm"] <= (
        core["x_mm"] + core["width_mm"]
    )
    assert legend["y_mm"] + legend["height_mm"] <= (
        core["y_mm"] + core["height_mm"]
    )


def test_row_core_data_frames_align_with_two_row_top_legend_and_panel_labels():
    blueprint = plan_figure_blueprint(
        RowSpec(children=[
            PanelSpec("a", aspect=1.0),
            PanelSpec(
                "b",
                aspect=1.4,
                legend_items=[
                    "alpha-long", "bravo-long", "charlie-long",
                    "delta-long", "echo-long", "foxtrot-long",
                ],
                legend_position="top",
            ),
        ], panel_id="row"),
        width_cm=17.6,
        margin_mm=(0.0, 0.0, 0.0, 0.0),
    )
    left = blueprint["panels"]["a"]["core_box_mm"]
    right_panel = blueprint["panels"]["b"]
    right = right_panel["core_box_mm"]
    legend = right_panel["legend_box_mm"]
    labels = {
        item["key"]: item
        for item in blueprint["panel_labels"]
    }

    assert right_panel["legend_nrows"] == 2
    assert abs(left["y_mm"] - right["y_mm"]) < 1e-6
    assert abs(
        left["y_mm"] + left["height_mm"]
        - right["y_mm"] - right["height_mm"]
    ) < 1e-6
    assert abs(labels["a"]["y_mm"] - labels["b"]["y_mm"]) < 1e-6
    label_band_mm = 11.0 * 0.35278 + 1.2
    # The row's own label and child labels are centered below their reserved
    # upper boundary so the full glyph remains inside the canvas.
    assert labels["row"]["y_mm"] == pytest.approx(
        blueprint["canvas_mm"]["height"] - label_band_mm / 2.0, abs=1e-6
    )
    assert labels["b"]["y_mm"] == pytest.approx(
        legend["y_mm"] + legend["height_mm"] - label_band_mm / 2.0,
        abs=1e-6,
    )
    assert labels["b"]["x_mm"] == pytest.approx(
        right_panel["slot_box_mm"]["x_mm"], abs=1e-6
    )
    assert right_panel["chrome_mm"]["top"] >= label_band_mm

    plt = _plotting()
    built = build_figure_from_blueprint(blueprint, profile=_profile())
    fig = built["fig"]
    fig.canvas.draw()
    renderer = fig.canvas.get_renderer()
    rendered_labels = {
        artist.get_text(): artist
        for artist in fig.texts
        if getattr(artist, "_panel_label", False)
    }
    assert rendered_labels["row"].get_window_extent(renderer).y1 <= fig.bbox.y1
    assert rendered_labels["b"].get_window_extent(renderer).y1 <= fig.bbox.y1
    plt.close(fig)


def test_numeric_tick_strings_are_width_hints_not_forced_positions():
    plt = _plotting()
    blueprint = plan_figure_blueprint(
        PanelSpec("numeric", aspect=1.2, y_ticks=["0", "50", "100", "150"])
    )
    built = build_figure_from_blueprint(blueprint, profile=_profile())
    ax = built["axes"]["numeric"]
    ax.plot([0, 1], [0, 150])
    built["fig"].canvas.draw()

    ticks = ax.get_yticks()
    assert len(ticks) > 0
    assert list(ticks) != pytest.approx([0, 1, 2, 3])
    assert ax.get_ylim()[1] >= 150
    plt.close(built["fig"])


def test_sync_blueprint_colorbars_follows_aspect_shrunk_image_axes():
    plt = _plotting()
    blueprint = plan_figure_blueprint(
        PanelSpec(
            "image",
            aspect=2.0,
            min_core_mm=(36.0, 18.0),
            colorbar={"position": "right", "ticks": ["0", "1"]},
        )
    )
    built = build_figure_from_blueprint(blueprint, profile=_profile())
    ax = built["axes"]["image"]
    ax.imshow([[0, 1], [2, 3], [4, 5], [6, 7]], aspect="equal")
    built["fig"].canvas.draw()
    sync_blueprint_colorbars(built)

    ax_box = ax.get_position()
    cax = next(iter(built["caxes"].values()))
    cbar_box = cax.get_position()
    assert cbar_box.y0 == pytest.approx(ax_box.y0, abs=1e-6)
    assert cbar_box.y1 == pytest.approx(ax_box.y1, abs=1e-6)
    figure_width_mm = built["fig"].get_size_inches()[0] * 25.4
    assert cbar_box.width * figure_width_mm == pytest.approx(2.2, abs=1e-6)
    plt.close(built["fig"])


def test_compact_two_by_two_blueprint_shares_panel_letters_with_title_chrome():
    blueprint = plan_figure_blueprint(
        ColSpec(children=[
            RowSpec(children=[
                PanelSpec("a", aspect=1.2, title="Panel A"),
                PanelSpec("b", aspect=1.2, title="Panel B"),
            ]),
            RowSpec(children=[
                PanelSpec("c", aspect=1.2, title="Panel C"),
                PanelSpec("d", aspect=1.2, title="Panel D"),
            ]),
        ]),
        width_cm=17.6,
    )
    assert blueprint["fill_efficiency"] > 0.78
    labels = {item["key"]: item for item in blueprint["panel_labels"]}
    assert labels["a"]["y_mm"] == pytest.approx(labels["b"]["y_mm"], abs=1e-7)
    assert labels["c"]["y_mm"] == pytest.approx(labels["d"]["y_mm"], abs=1e-7)

    legacy_height = blueprint["canvas_mm"]["height"] + 2 * (
        11.0 * 0.35278 + 1.2
    )
    legacy_efficiency = (
        blueprint["fill_efficiency"]
        * blueprint["canvas_mm"]["height"]
        / legacy_height
    )
    assert blueprint["fill_efficiency"] > legacy_efficiency * 1.05
    for key in ("a", "b", "c", "d"):
        panel = blueprint["panels"][key]
        slot = panel["slot_box_mm"]
        core = panel["core_box_mm"]
        slot_top = slot["y_mm"] + slot["height_mm"]
        core_top = core["y_mm"] + core["height_mm"]
        assert slot_top - core_top == pytest.approx(
            panel["chrome_mm"]["top"], abs=1e-6
        )


def test_panel_spec_new_categorical_fields_preserve_legacy_positional_order():
    spec = PanelSpec("legacy", 1.2, 1.0, (22.0, 18.0), 0, 0, "X axis label")
    assert spec.x_label == "X axis label"
    assert spec.categorical_x is False
    assert spec.categorical_y is False



def test_pass_two_reflows_short_tick_labels_from_solved_core_width():
    blueprint = plan_figure_blueprint(
        PanelSpec(
            "short-ticks",
            aspect=1.3,
            x_ticks=["First", "Second", "Third"],
        ),
        width_cm=17.6,
    )
    panel = blueprint["panels"]["short-ticks"]
    assert panel["core_box_mm"]["width_mm"] >= 50.0
    assert panel["x_tick_mode"] == "horizontal"


def test_nested_row_default_gap_and_locked_panel_aspect_stay_compact():
    blueprint = plan_figure_blueprint(
        RowSpec(children=[
            PanelSpec("outer", aspect=1.5),
            RowSpec(children=[
                PanelSpec("inner-a", aspect=1.2),
                PanelSpec("inner-b", aspect=1.2),
            ]),
        ]),
        width_cm=17.6,
    )
    first = blueprint["panels"]["inner-a"]
    second = blueprint["panels"]["inner-b"]
    gap = (
        second["slot_box_mm"]["x_mm"]
        - first["slot_box_mm"]["x_mm"]
        - first["slot_box_mm"]["width_mm"]
    )
    assert gap == pytest.approx(2.0, abs=1e-6)
    assert first["core_box_mm"]["width_mm"] == pytest.approx(
        first["core_box_mm"]["height_mm"] * first["aspect_ratio"],
        abs=1e-6,
    )


def test_sync_blueprint_layout_tracks_aspect_shrunk_axes_and_panel_letters():
    plt = _plotting()
    blueprint = plan_figure_blueprint(
        RowSpec(children=[
            PanelSpec(
                "image",
                aspect=1.8,
                min_core_mm=(36.0, 18.0),
                y_label="Vertical scale",
                colorbar={"position": "right", "ticks": ["0", "1"]},
            ),
            PanelSpec(
                "peer",
                aspect=1.8,
                y_label="Secondary scale",
            ),
        ]),
        width_cm=17.6,
    )
    built = build_figure_from_blueprint(blueprint, profile=_profile())
    image_axis = built["axes"]["image"]
    image_axis.imshow([[0, 1], [2, 3]], aspect="equal")
    built["axes"]["peer"].plot([0, 1], [0, 1])
    fig = built["fig"]
    fig.canvas.draw()
    planned_width = (
        blueprint["panels"]["image"]["core_box_mm"]["width_mm"]
        / blueprint["canvas_mm"]["width"]
    )
    assert image_axis.get_position().width < planned_width - 1e-3

    sync_blueprint_layout(built)
    fig.canvas.draw()
    renderer = fig.canvas.get_renderer()
    cax = next(iter(built["caxes"].values()))
    axis_box = image_axis.get_position()
    cbar_box = cax.get_position()
    figure_width_mm = fig.get_size_inches()[0] * 25.4
    assert (cbar_box.x0 - axis_box.x1) * figure_width_mm == pytest.approx(
        1.5, abs=1e-5
    )
    assert cbar_box.y0 == pytest.approx(axis_box.y0, abs=1e-6)
    assert cbar_box.y1 == pytest.approx(axis_box.y1, abs=1e-6)

    labels = {
        getattr(artist, "_panel_label_key", ""): artist
        for artist in fig.texts
        if getattr(artist, "_panel_label", False)
    }
    assert set(labels) == {"image", "peer"}
    first_box = labels["image"].get_window_extent(renderer)
    second_box = labels["peer"].get_window_extent(renderer)
    assert abs(first_box.y0 - second_box.y0) < 1.0

    visible_left = [fig.transFigure.transform(
        (image_axis.get_position().x0, image_axis.get_position().y0)
    )[0]]
    visible_left.extend(
        tick.get_window_extent(renderer).x0
        for tick in image_axis.yaxis.get_ticklabels()
        if tick.get_visible() and tick.get_text()
    )
    if image_axis.yaxis.label.get_visible() and image_axis.yaxis.label.get_text():
        visible_left.append(
            image_axis.yaxis.label.get_window_extent(renderer).x0
        )
    margin = blueprint.get("margin_mm", (0.0, 0.0, 0.0, 0.0))
    minimum_left_px = (
        fig.bbox.x0
        + margin[0] / figure_width_mm * fig.bbox.width
    )
    expected_anchor_px = max(
        min(visible_left) - 1.5 / figure_width_mm * fig.bbox.width,
        minimum_left_px,
    )
    assert first_box.x0 == pytest.approx(expected_anchor_px, abs=2.0)
    plt.close(fig)


def test_neutral_entities_use_grey_without_consuming_categorical_colors():
    blueprint = plan_figure_blueprint(
        PanelSpec("entities", aspect=1.2),
        entities=[
            {"entity_id": "A"},
            {"entity_id": "NA"},
            {"entity_id": "B"},
        ],
        neutral_entities=("NA",),
    )
    colors = blueprint["visual_plan"]["entities"]
    assert colors["NA"] == {
        "fill": "#E8ECEF",
        "edge": "#9AA5B1",
        "line": "#9AA5B1",
    }
    assert colors["A"]["edge"] != colors["B"]["edge"]
    assert colors["NA"]["edge"] not in {
        colors["A"]["edge"], colors["B"]["edge"]
    }


def test_contrast_text_color_selects_wcag_higher_contrast_text():
    assert contrast_text_color("#1B4F72") == "#FFFFFF"
    assert contrast_text_color("#F2F6FA") == "#1A1A1A"
    assert contrast_text_color((0.1, 0.2, 0.3, 0.5)) == "#FFFFFF"


def test_format_blueprint_colorbar_applies_label_ticks_and_spacing():
    plt = _plotting()
    fig, ax = plt.subplots()
    image = ax.imshow([[0.0, 0.5], [0.5, 1.0]])
    cbar = fig.colorbar(image, ax=ax)
    profile = {
        "typography": {"tick_pt": 9.0, "body_pt": 8.0},
        "colorbar": {"tick_pad_pt": 3.0},
    }
    result = format_blueprint_colorbar(
        cbar,
        label="Intensity",
        ticks=[0.0, 0.5, 1.0],
        profile=profile,
        labelpad=6.0,
    )
    assert result is cbar
    assert cbar.ax.yaxis.label.get_text() == "Intensity"
    assert cbar.ax.yaxis.labelpad == pytest.approx(6.0)
    assert cbar.get_ticks() == pytest.approx([0.0, 0.5, 1.0])
    assert cbar.ax.yaxis.get_ticklabels()[0].get_fontsize() == pytest.approx(9.0)
    plt.close(fig)
