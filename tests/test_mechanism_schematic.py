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
