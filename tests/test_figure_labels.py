"""Offline tests for scientific axis-label normalization."""
from __future__ import annotations

import pytest

from data_analysis.figure_labels import format_axis_label


@pytest.mark.parametrize("label", ["2Theta (degree)", "2theta (deg)"])
def test_two_theta_degree_labels_use_the_standard_symbol(label):
    formatted = format_axis_label(label)
    assert "$2\\theta$" in formatted
    assert "(°)" in formatted


@pytest.mark.parametrize("label,unit", [("2Theta", "degree"), ("2theta", "deg")])
def test_two_theta_degree_labels_accept_separate_unit_metadata(label, unit):
    formatted = format_axis_label(label, unit)
    assert formatted == r"$2\\theta$ (°)"


def test_custom_axis_labels_are_not_rewritten_as_two_theta():
    custom = "custom 2Theta (degree) scan"
    assert format_axis_label(custom, capitalize_first=False) == custom
    assert format_axis_label("2Theta (eV)") == "2Theta (eV)"
