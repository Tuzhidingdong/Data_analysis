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
