"""Synthetic tests for domain-neutral mechanism schematic templates."""
from __future__ import annotations

import pytest


def _plt():
    matplotlib = pytest.importorskip("matplotlib")
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    return plt


def test_all_schematic_templates_render_with_roles_and_export(tmp_path):
    plt = _plt()
    from data_analysis.mechanism_schematic import (
        ROLE_STYLES,
        build_contrast_panel,
        build_cycle_diagram,
        build_interface_cross_section,
        build_pathway_flow,
        export_schematic,
    )

    fig, ax = plt.subplots(figsize=(7, 3), facecolor="white")
    result = build_contrast_panel(
        ax, control_spec={"label": "Muted route"},
        proposed_spec={"nodes": ["Input", "Active state", "Output"]},
    )
    assert result["figure_table_contract"]["preflight_passed"] is True
    assert {"primary", "background"}.issubset(result["roles_present"])
    exported = export_schematic(fig, tmp_path / "contrast", dpi=600)
    assert (tmp_path / "contrast.png").is_file()
    assert (tmp_path / "contrast.svg").is_file()
    assert exported["dpi"] == 600
    from PIL import Image
    with Image.open(tmp_path / "contrast.png") as image:
        assert image.info["dpi"][0] == pytest.approx(600, abs=1.0)
    assert "<text" in (tmp_path / "contrast.svg").read_text(encoding="utf-8")
    plt.close(fig)

    builders = (
        ("pathway", lambda axis: build_pathway_flow(
            axis, ["Input", "Intermediate", "Transition", "Output"])),
        ("interface", lambda axis: build_interface_cross_section(
            axis, ["Upper phase", "Boundary layer", "Lower phase"],
            callout="Local detail")),
        ("cycle", lambda axis: build_cycle_diagram(
            axis, ["State A", "State B", "State C"],
            center_label="Core", side_branches=["Side path"])),
    )
    for name, builder in builders:
        fig, ax = plt.subplots(figsize=(5, 4), facecolor="white")
        metadata = builder(ax)
        assert metadata["figure_table_contract"]["figure_id"].startswith("schematic-")
        assert {"primary", "background"}.issubset(metadata["roles_present"])
        paths = export_schematic(fig, tmp_path / name)
        assert (tmp_path / f"{name}.png").stat().st_size > 0
        svg = (tmp_path / f"{name}.svg").read_text(encoding="utf-8")
        assert "<svg" in svg.lower() and "<text" in svg.lower()
        assert paths["figure_table_contract"]["preflight_passed"] is True
        plt.close(fig)

    assert set(ROLE_STYLES) == {"primary", "secondary", "background"}


def test_pathway_flow_rejects_unsupported_step_counts_and_direction():
    plt = _plt()
    from data_analysis.mechanism_schematic import build_pathway_flow

    fig, ax = plt.subplots()
    with pytest.raises(ValueError):
        build_pathway_flow(ax, ["one", "two"])
    with pytest.raises(ValueError):
        build_pathway_flow(ax, ["a", "b", "c"], direction="diagonal")
    plt.close(fig)


def test_templates_accept_figure_for_contrast_panel():
    plt = _plt()
    from data_analysis.mechanism_schematic import build_contrast_panel

    fig = plt.figure(figsize=(5, 3))
    result = build_contrast_panel(
        fig, control_spec="Control", proposed_spec="New pathway",
        title_left="Control", title_right="New",
    )
    assert result["figure_table_contract"]["coordinate_system"] == "schematic"
    plt.close(fig)



def test_five_step_pathway_and_contrast_panels_respect_layout_bounds():
    plt = _plt()
    from data_analysis.mechanism_schematic import (
        build_contrast_panel,
        build_pathway_flow,
    )

    fig, ax = plt.subplots(figsize=(7, 3), facecolor="white")
    contrast = build_contrast_panel(
        ax,
        control_spec={"nodes": ["Control state", "Control output"]},
        proposed_spec={"nodes": ["Input", "Active state", "Final output"]},
    )
    fig.canvas.draw()
    axes_bbox = ax.bbox
    renderer = fig.canvas.get_renderer()
    for artist in ax.patches:
        if getattr(artist, "_schematic_role", None):
            bbox = artist.get_window_extent(renderer=renderer)
            assert bbox.x0 >= axes_bbox.x0 - 1
            assert bbox.y0 >= axes_bbox.y0 - 1
            assert bbox.x1 <= axes_bbox.x1 + 1
            assert bbox.y1 <= axes_bbox.y1 + 1
    assert contrast["clarity_gate"]["ok"], contrast["clarity_gate"]["failures"]
    plt.close(fig)

    fig, ax = plt.subplots(figsize=(8, 3), facecolor="white")
    pathway = build_pathway_flow(
        ax, ["Input", "Adsorption", "Rearrangement", "Transition", "Output"],
    )
    assert pathway["clarity_gate"]["ok"], pathway["clarity_gate"]["failures"]
    assert pathway["clarity_gate"]["label_counts"]["0"] == 5
    plt.close(fig)


def test_all_schematic_templates_pass_publication_preflight_gates():
    plt = _plt()
    from data_analysis.figure_plotting import create_fixed_figure, style_axes
    from data_analysis.figure_preflight import preflight_figure
    from data_analysis.figure_style import load_style_profile
    from data_analysis.mechanism_schematic import (
        ROLE_STYLES,
        build_contrast_panel,
        build_cycle_diagram,
        build_interface_cross_section,
        build_pathway_flow,
    )

    profile = load_style_profile()
    builders = (
        ("contrast", lambda ax: build_contrast_panel(
            ax,
            control_spec={"nodes": ["Control input", "Control state"]},
            proposed_spec={"nodes": ["Input", "Active state", "Final output"]},
        )),
        ("pathway", lambda ax: build_pathway_flow(
            ax, ["Input", "Intermediate", "Transition", "Output"],
        )),
        ("interface", lambda ax: build_interface_cross_section(
            ax, ["Upper region", "Interface layer", "Lower region"],
            callout="Local detail",
        )),
        ("cycle", lambda ax: build_cycle_diagram(
            ax, ["State A", "State B", "State C"],
            center_label="Core", side_branches=[{"label": "Side route", "source_index": 0}],
        )),
    )
    required = (
        "publication_text_contrast",
        "publication_zero_overlap",
        "publication_axes_bounds",
        "publication_canvas_clip",
        "publication_schematic_clarity",
    )

    def luminance(hex_color):
        channels = [int(hex_color[index:index + 2], 16) / 255.0
                    for index in (1, 3, 5)]
        linear = [
            value / 12.92 if value <= 0.04045
            else ((value + 0.055) / 1.055) ** 2.4
            for value in channels
        ]
        return sum(value * weight for value, weight in zip(
            linear, (0.2126, 0.7152, 0.0722),
        ))

    def contrast_ratio(first, second):
        high, low = sorted((luminance(first), luminance(second)), reverse=True)
        return (high + 0.05) / (low + 0.05)

    assert ROLE_STYLES["background"]["textcolor"] == "#52606D"
    assert contrast_ratio("#52606D", "#F7F9FB") > 6.0
    assert contrast_ratio("#52606D", "#FFFFFF") > 6.0

    for name, builder in builders:
        fig, ax = create_fixed_figure(16.0, 10.0, profile)
        style_axes([ax], profile)
        builder(ax)

        background_boxes = [
            patch for patch in ax.patches
            if getattr(patch, "_schematic_role", None) == "background"
        ]
        background_texts = [
            item for item in ax.texts
            if getattr(item, "_schematic_role", None) == "background"
        ]
        secondary_texts = [
            item for item in ax.texts
            if getattr(item, "_schematic_role", None) == "secondary"
        ]
        assert all(patch.get_alpha() == pytest.approx(0.48)
                   for patch in background_boxes), name
        assert all(item.get_alpha() == pytest.approx(1.0)
                   for item in background_texts + secondary_texts), name

        if name == "pathway":
            assert any("\n" in item.get_text() for item in ax.texts)
            assert not any("\\n" in item.get_text() for item in ax.texts)

        report = preflight_figure(
            fig, [ax], {}, profile,
            axis_metadata=[{
                "x": {"label": "position", "unit": "a.u."},
                "y": {"label": "response", "unit": "a.u."},
            }],
            figure_kind="schematic",
        )
        by_id = {item["id"]: item for item in report["checks"]}
        for gate in required:
            detail = by_id[gate]
            assert detail["status"] == "PASS", (
                f"{name} {gate} failures={detail.get('failures', [])!r}"
            )
        plt.close(fig)
