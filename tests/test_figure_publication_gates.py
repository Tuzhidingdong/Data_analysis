"""Tests for the publication figure gates and pre-plot numerical self-checks."""
from __future__ import annotations

import pytest

from data_analysis.figure_publication_gates import (
    capacity_gate,
    capacity_upper_bound,
    close_profile_to_boundary,
    fixed_exponent_control,
    fit_percolation_law,
    m_matrix_sign_report,
    signed_cumulative_flux,
)


def test_signed_cumulative_flux_keeps_the_sign():
    # inward flux is negative; the uptake is -sum(dt * J)
    assert signed_cumulative_flux([1.0, 1.0], [-2.0, 3.0]) == pytest.approx(-1.0)
    # an absolute-value integral would give 5.0 and invent 6 units of uptake
    assert signed_cumulative_flux([1.0, 1.0], [2.0, -3.0]) == pytest.approx(1.0)


def test_signed_cumulative_flux_rejects_length_mismatch():
    with pytest.raises(ValueError):
        signed_cumulative_flux([1.0], [1.0, 2.0])


def test_capacity_bound_and_gate():
    kwargs = dict(delta_end=5e-7, phi_0=0.32, phi_min=0.15,
                  molar_volume=3.693e-5, liquid_content=1e-3)
    bound = capacity_upper_bound(**kwargs)
    assert bound == pytest.approx(5e-7 * 0.17 / 3.693e-5 + 1e-3)
    assert capacity_gate(0.8 * bound, **kwargs)["ok"]
    assert not capacity_gate(1.2 * bound, **kwargs)["ok"]


def test_m_matrix_signs():
    good = [[2.0, -1.0, 0.0], [-1.0, 2.0, -1.0], [0.0, -1.0, 2.0]]
    report = m_matrix_sign_report(good)
    assert report["ok"]
    assert report["diagonal_min"] == pytest.approx(2.0)
    assert report["off_diagonal_max"] == pytest.approx(-1.0)
    anti_diffusive = [[2.0, 1.0], [1.0, 2.0]]
    assert not m_matrix_sign_report(anti_diffusive)["ok"]
    negative_diagonal = [[-2.0, -1.0], [-1.0, 2.0]]
    assert not m_matrix_sign_report(negative_diagonal)["ok"]


def test_percolation_fit_recovers_known_parameters():
    phi = [0.35, 0.40, 0.45, 0.50, 0.55, 0.60]
    deff = [2.0 * max(0.0, value - 0.20) ** 1.8 for value in phi]
    fit = fit_percolation_law(phi, deff)
    assert fit["rmse"] < 5e-3
    # holding the true exponent recovers the generating threshold closely
    anchored = fit_percolation_law(phi, deff, fixed_t=1.8)
    assert anchored["phi_c"] == pytest.approx(0.20, abs=2e-3)
    assert anchored["C"] == pytest.approx(2.0, rel=0.02)
    # a wrong exponent pushes the threshold away: the two are collinear
    fixed = fit_percolation_law(phi, deff, fixed_t=1.0)
    assert fixed["t"] == 1.0
    assert fixed["phi_c"] > fit["phi_c"]


def test_fixed_exponent_control_flags_collinearity():
    phi = [0.35, 0.40, 0.45, 0.50, 0.55, 0.60, 0.65]
    deff = [1.5 * max(0.0, value - 0.18) ** 3.0 for value in phi]
    control = fixed_exponent_control(phi, deff, t_fixed=1.0)
    assert control["collinear"]
    assert control["phi_c_shift"] > 0


def test_close_profile_to_boundary_appends_the_face_value():
    closed = close_profile_to_boundary([0.25, 0.75], [1.0, 2.0])
    assert closed["xi"] == [0.25, 0.75, 1.0]
    assert closed["values"] == [1.0, 2.0, 2.0]
    unchanged = close_profile_to_boundary([0.5, 1.0], [3.0, 4.0])
    assert unchanged["xi"] == [0.5, 1.0]
    assert unchanged["values"] == [3.0, 4.0]


def _matplotlib():
    return pytest.importorskip("matplotlib")


def _figure():
    mpl = _matplotlib()
    mpl.use("Agg")
    import matplotlib.pyplot as plt
    fig, ax = plt.subplots(figsize=(4.0, 3.0))
    fig.subplots_adjust(left=0.15, bottom=0.20)
    ax.plot([0.0, 1.0], [0.0, 1.0], label="line")
    ax.set_xticks([0.5, 1.0])
    ax.set_yticks([0.5, 1.0])
    ax.set_xlabel("x")
    ax.set_ylabel("y")
    return plt, fig, ax


def test_zero_overlap_gate_clean_and_colliding():
    _plt, fig, ax = _figure()
    from data_analysis.figure_publication_gates import zero_overlap_gate
    ax.text(0.6, 0.15, "free label")
    ax.legend(loc="upper left")
    assert zero_overlap_gate(fig)["ok"]
    ax.text(0.6, 0.15, "duplicate")
    report = zero_overlap_gate(fig)
    assert not report["ok"]
    assert report["collisions"]


def test_canvas_clip_gate_detects_one_pixel_overflow():
    _plt, fig, _ax = _figure()
    from data_analysis.figure_publication_gates import canvas_clip_gate
    assert canvas_clip_gate(fig)["ok"]
    fig.text(0.999, 0.5, "edge")
    report = canvas_clip_gate(fig)
    assert not report["ok"]
    assert report["failures"]
    assert report["min_margin_px"] < 2.0


def test_package_exports_the_default_gate_set():
    import data_analysis
    from data_analysis import figure_publication_gates

    gate_names = (
        "zero_overlap_gate", "axes_bounds_gate", "data_sanity_gate",
        "figure_text_integrity_gate", "palette_semantic_lock_gate",
        "canvas_clip_gate", "panel_label_consistency_gate", "text_contrast_gate",
        "signed_cumulative_flux", "capacity_upper_bound", "capacity_gate",
        "m_matrix_sign_report", "fit_percolation_law", "fixed_exponent_control",
        "close_profile_to_boundary",
    )
    for name in gate_names:
        assert getattr(data_analysis, name) is getattr(figure_publication_gates, name)
        assert name in data_analysis.__all__

    molecular_names = (
        "COVALENT_RADII", "CPK_COLORS", "compute_projection_width_ratios",
        "infer_bonds", "render_atomic_structure",
    )
    for name in molecular_names:
        assert hasattr(data_analysis, name)
        assert name in data_analysis.__all__
    assert "figure_publication_gates" in data_analysis.__all__

def test_preflight_runs_publication_visual_gates():
    _matplotlib()
    from data_analysis.figure_preflight import preflight_figure
    from data_analysis.figure_style import load_style_profile
    from data_analysis.figure_plotting import create_fixed_figure, style_axes

    profile = load_style_profile()
    fig, ax = create_fixed_figure(8.5, 7.0, profile)
    ax.plot([0, 1, 2], [0, 1, 0])
    ax.set_xlabel("Potential (V)")
    ax.set_ylabel("Current (mA)")
    style_axes([ax], profile)
    report = preflight_figure(
        fig, [ax], {}, profile,
        axis_metadata=[{
            "x": {"label": "Potential (V)", "unit": "V"},
            "y": {"label": "Current (mA)", "unit": "mA"},
        }],
    )
    by_id = {item["id"]: item for item in report["checks"]}
    assert by_id["publication_zero_overlap"]["status"] == "PASS"
    assert by_id["publication_axes_bounds"]["status"] == "PASS"
    assert by_id["publication_text_integrity"]["status"] == "PASS"
    assert by_id["publication_canvas_clip"]["status"] == "PASS"
    import matplotlib.pyplot as plt
    plt.close(fig)


def _panel_figure(nrows=1, ncols=2):
    mpl = _matplotlib()
    mpl.use("Agg")
    import matplotlib.pyplot as plt
    fig, axes = plt.subplots(nrows, ncols, figsize=(6.0, 3.0), squeeze=False)
    fig.set_layout_engine("constrained")
    return plt, fig, axes


def test_panel_labels_consistent_outside_top_left_pass():
    plt, fig, axes = _panel_figure(1, 2)
    for index, ax in enumerate(axes.flat):
        ax.text(-0.12, 1.06, chr(ord("a") + index), transform=ax.transAxes,
                ha="right", va="bottom", fontsize=10)
    from data_analysis.figure_publication_gates import panel_label_consistency_gate
    report = panel_label_consistency_gate(fig, axes=list(axes.flat))
    assert report["ok"], report["failures"]
    assert len(report["labels"]) == 2
    plt.close(fig)


def test_single_panel_with_letter_fails():
    plt, fig, axes = _panel_figure(1, 1)
    ax = axes.flat[0]
    ax.text(-0.12, 1.06, "a", transform=ax.transAxes, ha="right", va="bottom")
    from data_analysis.figure_publication_gates import panel_label_consistency_gate
    report = panel_label_consistency_gate(fig, axes=[ax])
    assert not report["ok"]
    assert report["failures"][0]["kind"] == "single_panel_has_letter"
    plt.close(fig)


def test_single_panel_without_letter_passes():
    plt, fig, axes = _panel_figure(1, 1)
    from data_analysis.figure_publication_gates import panel_label_consistency_gate
    report = panel_label_consistency_gate(fig, axes=[axes.flat[0]])
    assert report["ok"], report["failures"]
    plt.close(fig)


def test_panel_label_offset_spread_fails():
    plt, fig, axes = _panel_figure(1, 2)
    axes.flat[0].text(-0.12, 1.06, "a", transform=axes.flat[0].transAxes,
                     ha="right", va="bottom")
    axes.flat[1].text(-0.01, 1.01, "b", transform=axes.flat[1].transAxes,
                     ha="right", va="bottom")
    from data_analysis.figure_publication_gates import panel_label_consistency_gate
    report = panel_label_consistency_gate(fig, axes=list(axes.flat), tol_px=6.0)
    assert not report["ok"]
    assert any(item["kind"] == "offset_spread" for item in report["failures"])
    plt.close(fig)


def test_text_contrast_gate_flags_low_contrast_cell():
    plt, fig, ax = _figure()
    from matplotlib.patches import Rectangle
    ax.set_axis_off()
    ax.add_patch(Rectangle((0.1, 0.1), 0.8, 0.8, facecolor="#777777", edgecolor="none"))
    ax.text(0.5, 0.5, "cell value", ha="center", va="center",
            fontsize=16, color="#888888")
    from data_analysis.figure_publication_gates import text_contrast_gate
    report = text_contrast_gate(fig)
    assert not report["ok"]
    assert any(item["kind"] == "low_contrast" for item in report["failures"])
    plt.close(fig)


def test_text_contrast_gate_requires_hatch_backing():
    plt, fig, ax = _figure()
    from matplotlib.patches import Rectangle
    ax.set_axis_off()
    ax.add_patch(Rectangle((0.1, 0.1), 0.8, 0.8, facecolor="white",
                           edgecolor="black", hatch="////"))
    ax.text(0.5, 0.5, "hatched", ha="center", va="center",
            fontsize=16, color="black")
    from data_analysis.figure_publication_gates import text_contrast_gate
    report = text_contrast_gate(fig)
    assert not report["ok"]
    assert any(item["kind"] == "missing_hatch_backing" for item in report["failures"])
    plt.close(fig)


def test_text_contrast_gate_accepts_solid_backing_over_hatch():
    plt, fig, ax = _figure()
    from matplotlib.patches import Rectangle
    ax.set_axis_off()
    ax.add_patch(Rectangle((0.1, 0.1), 0.8, 0.8, facecolor="white",
                           edgecolor="black", hatch="////"))
    ax.text(0.5, 0.5, "hatched", ha="center", va="center", fontsize=16,
            color="black", bbox=dict(facecolor="white", edgecolor="none", alpha=0.9))
    from data_analysis.figure_publication_gates import text_contrast_gate
    report = text_contrast_gate(fig)
    assert report["ok"], report["failures"]
    plt.close(fig)


def test_preflight_runs_panel_label_and_text_contrast_gates():
    _matplotlib()
    from data_analysis.figure_preflight import preflight_figure
    from data_analysis.figure_style import load_style_profile
    from data_analysis.figure_plotting import create_fixed_figure, style_axes

    profile = load_style_profile()
    fig, axes = create_fixed_figure(8.5, 7.0, profile, nrows=1, ncols=2, squeeze=False)
    for index, ax in enumerate(axes.flat):
        ax.plot([0, 1], [0, 1])
        ax.set_xlabel("Time (s)")
        ax.set_ylabel("Signal (V)")
        ax.text(-0.12, 1.06, chr(ord("a") + index), transform=ax.transAxes,
                ha="right", va="bottom", fontsize=10)
        ax.set_axis_off()
    style_axes(list(axes.flat), profile)
    report = preflight_figure(
        fig, list(axes.flat), {}, profile,
        axis_metadata=[
            {"x": {"label": "Time (s)", "unit": "s"},
             "y": {"label": "Signal (V)", "unit": "V"}},
            {"x": {"label": "Time (s)", "unit": "s"},
             "y": {"label": "Signal (V)", "unit": "V"}},
        ],
    )
    by_id = {item["id"]: item for item in report["checks"]}
    assert by_id["publication_panel_label_consistency"]["status"] == "PASS"
    assert by_id["publication_text_contrast"]["status"] == "PASS"
    import matplotlib.pyplot as plt
    plt.close(fig)



def test_axes_bounds_gate_rejects_outside_annotation_bbox():
    _plt, fig, ax = _figure()
    from data_analysis.figure_publication_gates import axes_bounds_gate

    ax.annotate("value", xy=(1.08, 0.55), xycoords="axes fraction")
    report = axes_bounds_gate(fig)
    assert not report["ok"]
    assert report["failures"][0]["kind"] == "text_outside_axes"
    assert "bbox_px" in report["failures"][0]
    import matplotlib.pyplot as plt
    plt.close(fig)


def test_zero_overlap_gate_audits_errorbar_segments():
    _plt, fig, ax = _figure()
    from data_analysis.figure_publication_gates import zero_overlap_gate

    ax.errorbar([0.5], [0.5], yerr=[0.25], fmt="none", capsize=8)
    ax.text(0.5, 0.5, "overlap", ha="center", va="center")
    report = zero_overlap_gate(fig)
    assert not report["ok"]
    assert any(
        item.get("data_kind") in {"errorbar_bar", "errorbar_cap"}
        for item in report["collisions"]
    )
    import matplotlib.pyplot as plt
    plt.close(fig)


def test_zero_overlap_gate_detects_inset_frame_over_legend():
    _plt, fig, ax = _figure()
    from data_analysis.figure_publication_gates import zero_overlap_gate

    ax.plot([0, 1], [1, 0], label="Reference series")
    ax.legend(loc="upper right", frameon=True)
    inset = ax.inset_axes([0.70, 0.72, 0.27, 0.22])
    inset.plot([0, 1], [1, 0])
    report = zero_overlap_gate(fig)
    assert not report["ok"]
    assert any(item["kind"] == "inset_axes_collision" for item in report["collisions"])
    import matplotlib.pyplot as plt
    plt.close(fig)


def test_data_sanity_gate_rejects_empty_and_subthreshold_oscillation():
    from data_analysis.figure_publication_gates import data_sanity_gate

    report = data_sanity_gate({
        "missing": [],
        "noise": [1e-9, -1e-9, 1e-9, -1e-9],
        "allowed_zero": [0.0, 0.0, 0.0],
    }, allow_zero_keys={"allowed_zero"})
    assert not report["ok"]
    assert {item["kind"] for item in report["failures"]} == {
        "empty_series", "floating_point_noise",
    }
    assert data_sanity_gate({"noise": [1e-9, -1e-9]}, allow_zero_keys={"noise"})["ok"]


def test_figure_text_integrity_gate_rejects_formula_unit_identifier_and_ghost_legend():
    _plt, fig, ax = _figure()
    from matplotlib.lines import Line2D
    from data_analysis.figure_publication_gates import figure_text_integrity_gate

    ax.text(0.1, 0.2, "CO2")
    ax.text(0.1, 0.25, "O2")
    ax.text(0.1, 0.3, "eV/A")
    ax.text(0.1, 0.4, "sample_value")
    ax.legend(handles=[Line2D([], [], label="ghost")])
    report = figure_text_integrity_gate(fig)
    kinds = {item["kind"] for item in report["failures"]}
    assert {
        "unsubscripted_formula", "ascii_angstrom",
        "code_identifier", "ghost_legend_item",
    }.issubset(kinds)
    _plt.close(fig)


def test_figure_text_integrity_gate_allows_math_formula_and_explicit_exceptions():
    _plt, fig, ax = _figure()
    from data_analysis.figure_publication_gates import figure_text_integrity_gate

    ax.text(0.1, 0.2, r"$CO_2$")
    ax.text(0.1, 0.3, "CO2")
    ax.text(0.1, 0.4, "sample_value")
    report = figure_text_integrity_gate(
        fig, allow_formulas={"CO2"}, allow_identifiers={"sample_value"},
    )
    assert report["ok"], report["failures"]
    _plt.close(fig)


def test_panel_label_consistency_gate_rejects_isolated_label_in_homogeneous_grid():
    plt, fig, axes = _panel_figure(1, 3)
    axes.flat[0].text(-0.12, 1.06, "a", transform=axes.flat[0].transAxes,
                      ha="right", va="bottom")
    from data_analysis.figure_publication_gates import panel_label_consistency_gate

    report = panel_label_consistency_gate(
        fig, axes=list(axes.flat), homogeneous_grid=True,
    )
    assert not report["ok"]
    assert any(item["kind"] == "isolated_panel_label" for item in report["failures"])
    plt.close(fig)


def test_palette_semantic_lock_gate_rejects_cross_panel_color_reversal():
    from data_analysis.figure_publication_gates import palette_semantic_lock_gate

    report = palette_semantic_lock_gate({
        "left": {"entity_A": "#ff0000", "entity_B": "#0000ff"},
        "right": {"entity_A": "#0000ff", "entity_B": "#ff0000"},
    })
    assert not report["ok"]
    assert report["conflicts"]



def test_schematic_clarity_gate_flags_verbose_and_overcrowded_labels():
    plt, fig, ax = _figure()
    ax.set_axis_off()
    ax.text(0.5, 0.5, "This explanatory sentence contains far too many words",
            ha="center", va="center")
    ax.text(0.5, 0.35, "another label")
    from data_analysis.figure_publication_gates import schematic_clarity_gate

    report = schematic_clarity_gate(fig, max_words_per_label=6, max_labels_per_axes=1)
    kinds = {item["kind"] for item in report["failures"]}
    assert {"verbose_label", "too_many_labels"}.issubset(kinds)
    plt.close(fig)


def test_schematic_clarity_gate_flags_low_whitespace_and_missing_hierarchy():
    plt, fig, ax = _figure()
    ax.set_axis_off()
    ax.set_facecolor("#111111")
    fig.patch.set_facecolor("#111111")
    from data_analysis.figure_publication_gates import schematic_clarity_gate

    report = schematic_clarity_gate(
        fig, min_whitespace_ratio=0.95, require_hierarchy=True,
        roles_present={"secondary"},
    )
    kinds = {item["kind"] for item in report["failures"]}
    assert {"overcrowded_canvas", "missing_visual_hierarchy"}.issubset(kinds)
    plt.close(fig)


def test_schematic_clarity_gate_accepts_minimal_hierarchical_schematic():
    plt, fig, ax = _figure()
    ax.set_axis_off()
    ax.text(0.5, 0.5, "Core state")
    from data_analysis.figure_publication_gates import schematic_clarity_gate

    report = schematic_clarity_gate(
        fig, require_hierarchy=True, roles_present={"primary", "background"},
    )
    assert report["ok"], report["failures"]
    assert report["whitespace_ratio"] >= 0.30
    plt.close(fig)


def test_preflight_runs_schematic_clarity_only_for_schematic_kind():
    _matplotlib()
    from matplotlib.patches import Rectangle
    from data_analysis.figure_preflight import preflight_figure
    from data_analysis.figure_style import load_style_profile

    profile = load_style_profile()
    _plt_unused, fig, axes = _panel_figure(1, 1)
    ax = axes.flat[0]
    ax.set_xlabel("Position (m)")
    ax.set_ylabel("Signal (a.u.)")
    ax.set_axis_off()
    primary = Rectangle((0.2, 0.2), 0.2, 0.2, transform=ax.transAxes,
                        facecolor="#E6F4F7", edgecolor="#155E75")
    primary._schematic_role = "primary"
    background = Rectangle((0.6, 0.2), 0.2, 0.2, transform=ax.transAxes,
                           facecolor="#F7F9FB", edgecolor="#C4CDD6")
    background._schematic_role = "background"
    ax.add_patch(primary)
    ax.add_patch(background)
    metadata = [{
        "x": {"label": "Position", "unit": "m"},
        "y": {"label": "Signal", "unit": "a.u."},
    }]
    kwargs = dict(
        axes=[ax], outputs={}, profile=profile, axis_metadata=metadata,
        font_info={"font_status": "OK", "resolved_font": "DejaVu Sans"},
    )
    schematic = preflight_figure(fig, figure_kind="schematic", **kwargs)
    schematic_checks = {item["id"]: item for item in schematic["checks"]}
    assert "publication_schematic_clarity" in schematic_checks

    ordinary = preflight_figure(fig, **kwargs)
    ordinary_ids = {item["id"] for item in ordinary["checks"]}
    assert "publication_schematic_clarity" not in ordinary_ids
    import matplotlib.pyplot as plt
    plt.close(fig)

def test_figure_text_integrity_gate_enforces_sentence_case_and_scientific_exemptions():
    _plt, fig, ax = _figure()
    from data_analysis.figure_publication_gates import figure_text_integrity_gate

    ax.set_xlabel("time (s)")
    ax.set_ylabel("bare water")
    ax.set_title("Control")
    ax.plot([0, 1], [0, 1], label="control")
    ax.legend()
    report = figure_text_integrity_gate(fig)
    lowercase = [item for item in report["failures"]
                 if item["kind"] == "lowercase_leading_word"]
    assert {item["token"] for item in lowercase} >= {"time", "bare", "control"}

    for token in ("pH", "pKa", "d-spacing", "x", "2θ"):
        ax.set_xlabel(token)
        clean = figure_text_integrity_gate(fig)
        assert not any(
            item["kind"] == "lowercase_leading_word" and item["source"].endswith(".xlabel")
            for item in clean["failures"]
        ), token
    _plt.close(fig)


def test_figure_text_integrity_gate_detects_corruption_and_missing_glyphs():
    _plt, fig, ax = _figure()
    from data_analysis.figure_publication_gates import figure_text_integrity_gate

    ax.set_xlabel("?C")
    ax.set_ylabel("replacement \uFFFD")
    ax.set_title("unassigned \u0378")
    report = figure_text_integrity_gate(fig)
    kinds = {item["kind"] for item in report["failures"]}
    assert "garbled_text" in kinds
    assert "missing_font_glyph" in kinds
    glyph_failures = [item for item in report["failures"]
                      if item["kind"] == "missing_font_glyph"]
    assert any(item["token"] == "U+0378" for item in glyph_failures)
    _plt.close(fig)


def test_figure_text_integrity_gate_rejects_unformatted_units_charges_and_mathtext():
    _plt, fig, ax = _figure()
    from data_analysis.figure_publication_gates import figure_text_integrity_gate

    for value in ("mAh g-1", "Zn2+", "10^-3", "$cm^-2$", "$E_ads$", r"$\text{unit}$"):
        ax.text(0.1, 0.2, value)
    report = figure_text_integrity_gate(fig)
    kinds = {item["kind"] for item in report["failures"]}
    assert {
        "unformatted_unit_exponent", "unformatted_ion_charge",
        "raw_caret_outside_math", "malformed_mathtext",
    }.issubset(kinds)
    assert any(item["token"] == "^-2" or item["token"] == "_ads"
               for item in report["failures"] if item["kind"] == "malformed_mathtext")
    _plt.close(fig)


def test_figure_text_integrity_gate_accepts_braced_mathtext_and_scoped_exceptions():
    _plt, fig, ax = _figure()
    from data_analysis.figure_publication_gates import figure_text_integrity_gate

    for value in (r"$\mathrm{mA\ cm^{-2}}$", r"$\mathrm{Zn^{2+}}$",
                  r"$E_{\mathrm{ads}}$"):
        ax.text(0.1, 0.2, value)
    ax.set_xlabel("time (s)")
    report = figure_text_integrity_gate(fig, allow_lowercase={"time (s)"})
    assert report["ok"], report["failures"]
    _plt.close(fig)


def test_preflight_figure_passes_text_gate_exemptions_through_options():
    _matplotlib()
    from data_analysis.figure_preflight import preflight_figure
    from data_analysis.figure_style import load_style_profile
    from data_analysis.figure_plotting import create_fixed_figure, style_axes

    profile = load_style_profile()
    fig, ax = create_fixed_figure(8.5, 7.0, profile)
    ax.plot([0, 1], [0, 1], label="Sample")
    ax.set_xlabel("time (s)")
    ax.set_ylabel("Signal (V)")
    ax.legend()
    style_axes([ax], profile)
    report = preflight_figure(
        fig, [ax], {}, profile,
        axis_metadata=[
            {"x": {"label": "time (s)", "unit": "s"},
             "y": {"label": "Signal", "unit": "V"}},
        ],
        text_integrity_options={"allow_lowercase": {"time (s)"}},
    )
    by_id = {item["id"]: item for item in report["checks"]}
    assert by_id["publication_text_integrity"]["status"] == "PASS"
    import matplotlib.pyplot as plt
    plt.close(fig)

def test_preflight_stops_before_drawing_malformed_mathtext():
    _matplotlib()
    from data_analysis.figure_preflight import preflight_figure
    from data_analysis.figure_style import load_style_profile
    from data_analysis.figure_plotting import create_fixed_figure

    profile = load_style_profile()
    fig, ax = create_fixed_figure(8.5, 7.0, profile)
    ax.set_xlabel(r"$E_ads$")
    report = preflight_figure(
        fig, [ax], {}, profile,
        axis_metadata=[
            {"x": {"label": "Energy", "unit": "eV"},
             "y": {"label": "Signal", "unit": "a.u."}},
        ],
    )
    assert report["status"] == "FAIL"
    by_id = {item["id"]: item for item in report["checks"]}
    assert by_id["publication_text_integrity"]["status"] == "FAIL"
    assert by_id["figure_render"]["status"] == "FAIL"
    import matplotlib.pyplot as plt
    plt.close(fig)




def test_figure_text_integrity_gate_rejects_footer_color_pseudo_legend():
    plt, fig, _ax = _figure()
    from data_analysis.figure_publication_gates import figure_text_integrity_gate

    fig.text(0.5, 0.01, "Blue: fitted curve; red: measured data", ha="center")
    report = figure_text_integrity_gate(fig)
    assert any(
        item["kind"] == "figure_footer_text_dump"
        and "color_pseudo_legend" in item.get("token", "")
        for item in report["failures"]
    )
    plt.close(fig)


def test_figure_text_integrity_gate_rejects_long_footer_and_below_axes_text():
    plt, fig, ax = _figure()
    from data_analysis.figure_publication_gates import figure_text_integrity_gate

    fig.text(
        0.5, 0.01,
        "This long footer sentence contains more than fifteen words and is not a legend and should be replaced by a real legend.",
        ha="center",
    )
    ax.text(
        0.5, -0.35,
        "Another explanatory footer sentence contains more than fifteen words overall and should be removed from the figure canvas.",
        transform=ax.transAxes,
    )
    report = figure_text_integrity_gate(fig)
    footer_failures = [
        item for item in report["failures"]
        if item["kind"] == "figure_footer_text_dump"
    ]
    assert len(footer_failures) >= 2
    assert any(item["source"].startswith("figure.text") for item in footer_failures)
    assert any("footer_text" in item["source"] for item in footer_failures)
    plt.close(fig)


def test_figure_text_integrity_gate_rejects_pipeline_jargon_and_code_scientific_notation():
    plt, fig, ax = _figure()
    from data_analysis.figure_publication_gates import figure_text_integrity_gate

    ax.text(0.1, 0.2, "<NA>")
    ax.text(0.1, 0.3, "4.4e-16")
    ax.text(0.1, 0.4, "6.0e-4")
    ax.text(0.1, 0.5, "v1")
    ax.text(0.1, 0.6, "w5 prior")
    ax.text(0.1, 0.7, "PASS")
    ax.text(0.1, 0.8, "drop study")
    report = figure_text_integrity_gate(fig)
    kinds = {item["kind"] for item in report["failures"]}
    assert "code_scientific_notation" in kinds
    assert "figure_pipeline_jargon" in kinds
    assert any(
        item["kind"] == "figure_pipeline_jargon" and item["token"] == "<NA>"
        for item in report["failures"]
    )
    assert any(
        item["kind"] == "code_scientific_notation" and item["token"] == "4.4e-16"
        for item in report["failures"]
    )

    allowed = figure_text_integrity_gate(
        fig,
        allow_identifiers={"<NA>", "4.4e-16", "6.0e-4", "v1", "w5 prior", "PASS", "drop study"},
    )
    assert not any(
        item["kind"] in {"code_scientific_notation", "figure_pipeline_jargon"}
        for item in allowed["failures"]
    )
    plt.close(fig)


def test_figure_text_integrity_gate_checks_only_first_line_sentence_case():
    plt, fig, ax = _figure()
    from data_analysis.figure_publication_gates import figure_text_integrity_gate

    ax.set_xlabel("Fitted response\nslope remains lower-case on the continuation line")
    report = figure_text_integrity_gate(fig)
    assert not any(
        item["kind"] == "lowercase_leading_word"
        for item in report["failures"]
    )
    plt.close(fig)



def test_figure_text_integrity_gate_scans_axis_legend_titles():
    plt, fig, ax = _figure()
    from data_analysis.figure_publication_gates import figure_text_integrity_gate

    ax.plot([0, 1], [0, 1], label="reference")
    ax.legend(title="<NA>")
    report = figure_text_integrity_gate(fig)
    assert any(
        item["kind"] == "figure_pipeline_jargon"
        and item["token"] == "<NA>"
        and item["source"].endswith(".legend")
        for item in report["failures"]
    )
    plt.close(fig)
