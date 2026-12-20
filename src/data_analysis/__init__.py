"""Script-first scientific data ingestion and analysis foundation."""

from . import figure_publication_gates
from .figure_publication_gates import (
    canvas_clip_gate,
    capacity_gate,
    capacity_upper_bound,
    close_profile_to_boundary,
    fit_percolation_law,
    fixed_exponent_control,
    m_matrix_sign_report,
    panel_label_consistency_gate,
    signed_cumulative_flux,
    text_contrast_gate,
    zero_overlap_gate,
)

__version__ = "0.1.0"

__all__ = [
    "figure_publication_gates",
    "canvas_clip_gate",
    "capacity_gate",
    "capacity_upper_bound",
    "close_profile_to_boundary",
    "fit_percolation_law",
    "fixed_exponent_control",
    "m_matrix_sign_report",
    "panel_label_consistency_gate",
    "signed_cumulative_flux",
    "text_contrast_gate",
    "zero_overlap_gate",
]
