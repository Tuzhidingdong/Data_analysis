"""Script-first scientific data ingestion and analysis foundation."""

from . import figure_publication_gates
from .figure_publication_gates import (
    axes_bounds_gate,
    canvas_clip_gate,
    capacity_gate,
    capacity_upper_bound,
    close_profile_to_boundary,
    data_sanity_gate,
    figure_text_integrity_gate,
    fit_percolation_law,
    fixed_exponent_control,
    m_matrix_sign_report,
    palette_semantic_lock_gate,
    panel_label_consistency_gate,
    signed_cumulative_flux,
    text_contrast_gate,
    zero_overlap_gate,
)

from .molecular_render import (
    ACADEMIC_CPK_COLORS,
    COVALENT_RADII,
    CPK_COLORS,
    compose_structure_with_backdrop,
    draw_curved_transfer_arrow,
    draw_focus_halo,
    draw_interaction_bond,
    compute_projection_width_ratios,
    infer_bonds,
    render_atomic_structure,
)

from .atomic_render_3d import (
    compose_atomic_series_figure,
    find_blender_executable,
    is_blender_available,
    is_ovito_available,
    render_atomic_series_3d,
    render_atomic_structure_3d,
)

from .figure_style import (
    build_sequential_colormap,
    get_palette_fill_pair,
    style_profile_path,
)
from .figure_manifest import (
    build_figure_contract_entry,
    export_figure_table_contract,
    format_shared_metric,
)
from .figure_presets import create_toc_figure, validate_toc_image
from .mechanism_schematic import (
    ROLE_STYLES,
    build_contrast_panel,
    build_cycle_diagram,
    build_interface_cross_section,
    build_pathway_flow,
    export_schematic,
)
from .figure_publication_gates import schematic_clarity_gate
from .figure_labels import format_unit_mathtext, normalize_sentence_case
from .figure_gallery_selector import select_gallery_reference
from .figure_plotting import (
    create_panel_grid,
    ensure_headroom,
    normalize_figure_legends,
    normalize_figure_typography,
    place_panel_legends,
    recommend_panel_layout,
)


from .microscopy_montage import (
    add_microscopy_subgrid,
    add_roi_zoom,
    add_scale_bar,
    attach_flush_colorbar,
    create_microscopy_montage,
    create_mixed_row_figure,
    crop_microscopy_image,
    detect_instrument_footer,
    compute_row_height_ratios,
)

from .spatial_layout import (
    compute_compact_grid_heights,
    audit_figure_spatial_layout,
    auto_fix_figure_layout,
    find_empty_regions,
    inspect_figure_voids,
    place_annotation_in_void,
    place_inset_in_void,
    place_legend_in_void,
    create_aligned_column_grid,
    place_group_legend,
    merge_dual_axis_legend,
)

__version__ = "0.1.0"

__all__ = [
    "figure_publication_gates",
    "style_profile_path",
    "get_palette_fill_pair",
    "build_sequential_colormap",
    "select_gallery_reference",
    "create_panel_grid",
    "ensure_headroom",
    "normalize_figure_legends",
    "recommend_panel_layout",
    "place_panel_legends",
    "compute_compact_grid_heights",
    "audit_figure_spatial_layout",
    "auto_fix_figure_layout",
    "find_empty_regions",
    "inspect_figure_voids",
    "place_annotation_in_void",
    "place_inset_in_void",
    "place_legend_in_void",
    "create_aligned_column_grid",
    "place_group_legend",
    "merge_dual_axis_legend",
    "normalize_figure_typography",
    "axes_bounds_gate",
    "canvas_clip_gate",
    "capacity_gate",
    "capacity_upper_bound",
    "close_profile_to_boundary",
    "data_sanity_gate",
    "figure_text_integrity_gate",
    "format_unit_mathtext",
    "normalize_sentence_case",
    "fit_percolation_law",
    "fixed_exponent_control",
    "m_matrix_sign_report",
    "palette_semantic_lock_gate",
    "panel_label_consistency_gate",
    "signed_cumulative_flux",
    "text_contrast_gate",
    "zero_overlap_gate",
    "ACADEMIC_CPK_COLORS",
    "COVALENT_RADII",
    "CPK_COLORS",
    "compose_structure_with_backdrop",
    "draw_curved_transfer_arrow",
    "draw_focus_halo",
    "draw_interaction_bond",
    "compute_projection_width_ratios",
    "infer_bonds",
    "render_atomic_structure",
    "find_blender_executable",
    "is_blender_available",
    "is_ovito_available",
    "compose_atomic_series_figure",
    "render_atomic_structure_3d",
    "render_atomic_series_3d",
    "build_figure_contract_entry",
    "export_figure_table_contract",
    "format_shared_metric",
    "create_toc_figure",
    "validate_toc_image",
    "ROLE_STYLES",
    "build_contrast_panel",
    "build_pathway_flow",
    "build_interface_cross_section",
    "build_cycle_diagram",
    "export_schematic",
    "schematic_clarity_gate",
    "crop_microscopy_image",
    "detect_instrument_footer",
    "compute_row_height_ratios",
    "create_microscopy_montage",
    "create_mixed_row_figure",
    "add_scale_bar",
    "attach_flush_colorbar",
    "add_roi_zoom",
    "add_microscopy_subgrid",
]
