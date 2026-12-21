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
