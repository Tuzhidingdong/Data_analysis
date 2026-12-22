"""Offline tests for the domain-neutral molecular structure renderer."""
from __future__ import annotations

import pytest


def _deps():
    pytest.importorskip("numpy")
    mpl = pytest.importorskip("matplotlib")
    mpl.use("Agg")
    import matplotlib.pyplot as plt
    return plt


def test_covariant_tables_cover_common_elements():
    from data_analysis.molecular_render import COVALENT_RADII, CPK_COLORS

    required = {
        "H", "B", "C", "N", "O", "F", "Na", "Mg", "Al", "Si", "P", "S",
        "Cl", "K", "Ca", "Ti", "V", "Cr", "Mn", "Fe", "Co", "Ni", "Cu",
        "Zn", "Br", "Pd", "Ag", "I", "Pt", "Au",
    }
    assert required.issubset(COVALENT_RADII)
    assert required.issubset(CPK_COLORS)
    assert all(value > 0 for value in COVALENT_RADII.values())


def test_infer_bonds_includes_phosphorus_oxygen_bond():
    from data_analysis.molecular_render import infer_bonds

    bonds = infer_bonds(["P", "O", "C"], [
        [0.0, 0.0, 0.0], [1.5, 0.0, 0.0], [5.0, 0.0, 0.0],
    ])
    assert (0, 1) in bonds
    assert (0, 2) not in bonds


def test_infer_bonds_uses_mic_and_respects_maximum_distance():
    from data_analysis.molecular_render import infer_bonds

    bonds = infer_bonds(
        ["C", "C", "C"],
        [[0.1, 0.0, 0.0], [4.9, 0.0, 0.0], [2.5, 0.0, 0.0]],
        cell=[[5.0, 0.0, 0.0], [0.0, 5.0, 0.0], [0.0, 0.0, 5.0]],
    )
    assert bonds == [(0, 1)]
    assert infer_bonds(
        ["C", "C"], [[0.1, 0.0, 0.0], [4.9, 0.0, 0.0]],
        cell=[[5.0, 0.0, 0.0], [0.0, 5.0, 0.0], [0.0, 0.0, 5.0]],
        max_bond_length=0.15,
    ) == []


def test_render_structure_enforces_zorder_outline_legend_and_color_key():
    plt = _deps()
    from data_analysis.molecular_render import render_atomic_structure

    fig, ax = plt.subplots()
    metadata = render_atomic_structure(
        ax,
        ["P", "O", "C", "H"],
        [[0.0, 0.0, 0.0], [1.5, 0.0, 0.0],
         [3.0, 0.0, 0.0], [3.8, 0.0, 0.0]],
        view="xz", show_legend=True, label_atoms=True,
    )
    assert metadata["bond_zorder"] < metadata["atom_zorder"] < metadata["label_zorder"]
    assert all(line.get_zorder() == metadata["bond_zorder"]
               for line in metadata["bond_artists"])
    assert all(item.get_zorder() == metadata["atom_zorder"]
               for item in metadata["atom_artists"])
    assert all(item.get_zorder() == metadata["label_zorder"]
               for item in metadata["label_artists"])
    hydrogen = metadata["atom_artists"][1]  # sorted element order: C, H, O, P
    assert hydrogen.get_facecolors()[0][:3] == pytest.approx([1.0, 1.0, 1.0])
    assert hydrogen.get_edgecolors()[0][:3] == pytest.approx([0.2, 0.2, 0.2])
    assert [item.get_text() for item in metadata["legend"].get_texts()] == ["C", "H", "O", "P"]
    assert metadata["elements"] == ["C", "H", "O", "P"]
    assert metadata["atom_color_key"] == (
        "Atom colors: C (grey), H (white), O (red), P (orange)"
    )
    plt.close(fig)


def test_render_structure_uses_only_present_elements_in_legend():
    plt = _deps()
    from data_analysis.molecular_render import render_atomic_structure

    fig, ax = plt.subplots()
    metadata = render_atomic_structure(
        ax, ["P", "O", "P"], [[0, 0, 0], [1.5, 0, 0], [2.8, 0, 0]],
    )
    assert metadata["elements"] == ["O", "P"]
    assert [item.get_text() for item in metadata["legend"].get_texts()] == ["O", "P"]
    plt.close(fig)


def test_compute_projection_width_ratios_follow_projected_bbox():
    from data_analysis.molecular_render import compute_projection_width_ratios

    wide = (["C"], [[0.0, 0.0, 0.0], [4.0, 0.0, 1.0]])
    tall = (["C"], [[0.0, 0.0, 0.0], [1.0, 0.0, 4.0]])
    ratios = compute_projection_width_ratios([wide, tall], view="xz", min_ratio=0.35)
    assert ratios[0] > ratios[1]
    assert ratios[1] == pytest.approx(0.35)


def test_render_structure_passes_preflight_publication_gates():
    _deps()
    from data_analysis.figure_plotting import create_fixed_figure, style_axes
    from data_analysis.figure_preflight import preflight_figure
    from data_analysis.figure_style import load_style_profile
    from data_analysis.molecular_render import render_atomic_structure

    profile = load_style_profile()
    fig, ax = create_fixed_figure(8.5, 7.0, profile)
    render_atomic_structure(
        ax,
        ["P", "O", "H"],
        [[0.0, 0.0, 0.0], [1.6, 0.0, 0.0], [0.0, 0.9, 0.0]],
        view="xz",
    )
    style_axes([ax], profile)
    report = preflight_figure(
        fig, [ax], {}, profile,
        axis_metadata=[{
            "x": {"label": "x", "unit": "nm"},
            "y": {"label": "z", "unit": "nm"},
        }],
    )
    by_id = {item["id"]: item for item in report["checks"]}
    for gate in ("publication_zero_overlap", "publication_axes_bounds",
                 "publication_text_integrity", "publication_canvas_clip"):
        assert by_id[gate]["status"] == "PASS", by_id[gate]
    assert not [
        failure for failure in by_id["publication_text_integrity"]["failures"]
        if failure["kind"] == "ghost_legend_item"
    ]
    import matplotlib.pyplot as plt
    plt.close(fig)


def test_academic_palette_and_focus_context_hierarchy():
    plt = _deps()
    from data_analysis.molecular_render import ACADEMIC_CPK_COLORS, render_atomic_structure

    fig, ax = plt.subplots()
    metadata = render_atomic_structure(
        ax, ["C", "C", "O", "H"],
        [[0.0, 0.0, 0.0], [1.4, 0.0, 0.0],
         [2.8, 0.0, 0.0], [4.0, 0.0, 0.0]],
        palette="academic", focus_indices=[0],
        context_alpha=0.28, context_scale=0.72, context_desaturate=0.55,
        depth_sort=False,
    )
    assert metadata["entity_colors"]["C"] == ACADEMIC_CPK_COLORS["C"]
    assert metadata["entity_colors"]["O"] == ACADEMIC_CPK_COLORS["O"]
    assert metadata["entity_colors"]["H"] == "#FFFFFF"
    assert metadata["focus_count"] == 1
    assert metadata["context_count"] == 3
    assert metadata["has_visual_hierarchy"] is True
    assert metadata["atom_draw_order"][-1] == 0
    focus = metadata["atom_artist_by_index"][0]
    context = metadata["atom_artist_by_index"][1]
    assert focus.get_alpha() == pytest.approx(1.0)
    assert context.get_alpha() == pytest.approx(0.28)
    assert context.get_sizes()[0] / focus.get_sizes()[0] == pytest.approx(0.72 ** 2)
    assert tuple(context.get_edgecolors()[0][:3]) != tuple(focus.get_edgecolors()[0][:3])
    hydrogen = metadata["atom_artist_by_index"][3]
    assert hydrogen.get_facecolors()[0][:3] == pytest.approx([1.0, 1.0, 1.0])
    assert hydrogen.get_edgecolors()[0][:3] == pytest.approx([0.2, 0.2, 0.2])
    plt.close(fig)


def test_render_structure_painter_order_uses_projection_normal():
    plt = _deps()
    from data_analysis.molecular_render import render_atomic_structure

    fig, ax = plt.subplots()
    metadata = render_atomic_structure(
        ax, ["C", "O", "N"],
        [[0.0, 0.8, 0.0], [0.3, 0.4, 0.0], [0.6, 0.0, 0.0]],
        view="xz", depth_sort=True, depth_cueing=True, show_legend=False,
    )
    assert metadata["depth_axis"] == 1
    assert metadata["atom_draw_order"] == [2, 1, 0]
    assert metadata["bond_draw_order"] == [(1, 2), (0, 2), (0, 1)]
    assert metadata["atom_artist_by_index"][0].get_alpha() == pytest.approx(1.0)
    assert metadata["atom_artist_by_index"][2].get_alpha() == pytest.approx(0.65)
    plt.close(fig)


def test_render_structure_clean_frame_and_angstrom_scale_bar():
    plt = _deps()
    from data_analysis.molecular_render import render_atomic_structure

    fig, ax = plt.subplots()
    metadata = render_atomic_structure(
        ax, ["C", "O"], [[0.0, 0.0, 0.0], [1.3, 0.0, 0.0]],
        clean_frame=True, scale_bar_angstrom=2.0,
    )
    assert all(not spine.get_visible() for spine in ax.spines.values())
    assert len(ax.get_xticks()) == 0 and len(ax.get_yticks()) == 0
    assert metadata["scale_bar_artist"] is not None
    assert metadata["scale_bar_text"].get_text() == "2 Å"
    plt.close(fig)


def test_mechanism_primitives_return_layered_artists_with_backed_labels():
    plt = _deps()
    from data_analysis.molecular_render import (
        draw_curved_transfer_arrow, draw_focus_halo, draw_interaction_bond,
    )

    fig, ax = plt.subplots()
    interaction = draw_interaction_bond(
        ax, (0.0, 0.0), (1.0, 0.0), label="2.14 Å", kind="forming",
    )
    halo = draw_focus_halo(ax, (0.5, 0.5), 0.35)
    transfer = draw_curved_transfer_arrow(
        ax, (0.1, 0.8), (0.9, 0.8), label="e⁻", rad=0.3,
    )
    assert interaction["line"].get_linestyle() == "--"
    assert interaction["label"].get_bbox_patch().get_facecolor()[3] > 0.8
    assert halo.get_zorder() == pytest.approx(1.5)
    assert halo.get_facecolor()[3] == pytest.approx(0.08)
    assert transfer["arrow"].get_zorder() == pytest.approx(2.8)
    assert transfer["label"].get_bbox_patch().get_facecolor()[3] > 0.8
    plt.close(fig)


def test_compose_backdrop_builds_contract_metadata_and_runs_preflight(tmp_path):
    plt = _deps()
    from data_analysis.figure_manifest import build_figure_contract_entry
    from data_analysis.figure_plotting import create_fixed_figure, style_axes
    from data_analysis.figure_preflight import preflight_figure
    from data_analysis.figure_style import load_style_profile
    from data_analysis.molecular_render import compose_structure_with_backdrop

    backdrop_path = tmp_path / "synthetic_backdrop.png"
    plt.imsave(backdrop_path, [[[1.0, 1.0, 1.0], [0.9, 0.9, 0.9]],
                               [[0.8, 0.8, 0.8], [1.0, 1.0, 1.0]]])
    profile = load_style_profile()
    fig, ax = create_fixed_figure(8.5, 7.0, profile)
    style_axes([ax], profile)
    metadata = compose_structure_with_backdrop(
        ax, str(backdrop_path), elements=["C", "O", "H"],
        palette="academic", panel_id="panel-synthetic",
        scale_bar_label="2 Å",
    )
    assert metadata["backdrop_artist"] is not None
    assert metadata["backdrop_path"] == str(backdrop_path)
    assert metadata["atom_color_key"].startswith("Atom colors (academic)")
    report = preflight_figure(
        fig, [ax], {}, profile,
        axis_metadata=[{
            "x": {"label": "x", "unit": "Å"},
            "y": {"label": "y", "unit": "Å"},
        }],
    )
    entry = build_figure_contract_entry(
        "FIG-SYNTHETIC-BACKDROP", "figures/synthetic_backdrop.png",
        preflight_report=report, panels=["panel-synthetic"],
        entity_colors=metadata,
    )
    assert entry["atom_color_key"] == metadata["atom_color_key"]
    assert entry["entity_colors"] == metadata["entity_colors"]
    assert entry["atom_legend_panel"] == "panel-synthetic"
    plt.close(fig)


def test_labelled_mechanism_primitives_and_backdrop_pass_preflight_without_manual_fixes(
    tmp_path,
):
    plt = _deps()
    from data_analysis.figure_plotting import create_fixed_figure, style_axes
    from data_analysis.figure_preflight import preflight_figure
    from data_analysis.figure_style import load_style_profile
    from data_analysis.molecular_render import (
        compose_structure_with_backdrop,
        draw_curved_transfer_arrow,
        draw_interaction_bond,
    )

    backdrop_path = tmp_path / "mechanism_backdrop.png"
    plt.imsave(backdrop_path, [
        [[0.96, 0.97, 0.98], [0.90, 0.92, 0.94]],
        [[0.88, 0.90, 0.92], [0.98, 0.98, 0.99]],
    ])
    profile = load_style_profile()
    fig, ax = create_fixed_figure(16.0, 10.0, profile)
    style_axes([ax], profile)
    metadata = compose_structure_with_backdrop(
        ax, str(backdrop_path), elements=["C", "O", "H"],
        extent=(0.0, 1.0, 0.0, 1.0), palette="academic",
        panel_id="panel-synthetic",
    )
    bond = draw_interaction_bond(
        ax, (0.16, 0.28), (0.78, 0.28), label="interaction",
    )
    transfer = draw_curved_transfer_arrow(
        ax, (0.18, 0.58), (0.72, 0.58), label="transfer", rad=0.22,
    )

    assert metadata["legend"] is not None
    assert bond["label"] is not None and transfer["label"] is not None
    assert sum(value * value for value in bond["label"].get_position()) ** 0.5 == pytest.approx(6.0)
    assert sum(value * value for value in transfer["label"].get_position()) ** 0.5 == pytest.approx(6.0)

    report = preflight_figure(
        fig, [ax], {}, profile,
        axis_metadata=[{
            "x": {"label": "position", "unit": "a.u."},
            "y": {"label": "response", "unit": "a.u."},
        }],
    )
    by_id = {item["id"]: item for item in report["checks"]}
    for gate in (
        "publication_text_contrast",
        "publication_zero_overlap",
        "publication_axes_bounds",
        "publication_text_integrity",
        "publication_canvas_clip",
    ):
        assert by_id[gate]["status"] == "PASS", by_id[gate]
    assert not [
        failure for failure in by_id["publication_text_integrity"]["failures"]
        if failure["kind"] == "ghost_legend_item"
    ]
    plt.close(fig)
