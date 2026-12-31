"""Deterministic figure preflight checks, including fixed physical size and curve collisions."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import struct
from pathlib import Path
from typing import Any, Sequence


def _png_dimensions(path: Path) -> tuple[int, int]:
    with path.open("rb") as stream:
        header = stream.read(24)
    if len(header) != 24 or header[:8] != b"\x89PNG\r\n\x1a\n" or header[12:16] != b"IHDR":
        raise ValueError(f"not a valid PNG file: {path}")
    return struct.unpack(">II", header[16:24])


def _raster_resolution_check(
    pixel_width: int,
    pixel_height: int,
    width_in: float,
    height_in: float,
    embedded_dpi: Sequence[float] | None,
    target_dpi: float,
    minimum_ppi: float,
) -> dict[str, Any]:
    """Validate the intended raster grid without failing on sub-pixel canvas rounding.

    Matplotlib truncates the requested physical canvas dimensions to integer
    pixel counts. The raw pixel_count / requested_inches ratio can therefore be
    fractionally below target_dpi even when the intended grid and DPI metadata are correct.
    """
    # Matplotlib's raster canvas dimensions use integer truncation of inches * dpi.
    # Match that exact pixel grid instead of rounding to the nearest pixel.
    expected_width = int(math.floor(width_in * target_dpi + 1e-9))
    expected_height = int(math.floor(height_in * target_dpi + 1e-9))
    actual_ppi = min(pixel_width / width_in, pixel_height / height_in)
    dpi_values = tuple(float(value) for value in embedded_dpi) if embedded_dpi else ()
    dpi_ok = len(dpi_values) >= 2 and all(abs(value - target_dpi) <= 0.1 for value in dpi_values[:2])
    grid_ok = pixel_width == expected_width and pixel_height == expected_height
    target_ok = target_dpi >= minimum_ppi
    passed = dpi_ok and grid_ok and target_ok
    return {
        "status": "PASS" if passed else "FAIL",
        "effective_ppi": actual_ppi,
        "minimum_ppi": minimum_ppi,
        "target_dpi": target_dpi,
        "embedded_dpi": list(dpi_values),
        "expected_pixel_width": expected_width,
        "expected_pixel_height": expected_height,
        "pixel_width": pixel_width,
        "pixel_height": pixel_height,
        "dpi_metadata_valid": dpi_ok,
        "pixel_grid_valid": grid_ok,
        "target_meets_minimum": target_ok,
        "message": (
            f"Raster matches Matplotlib's integer {target_dpi:g}-DPI pixel grid; sub-pixel canvas quantization is accepted."
            if passed else
            f"Raster fails the {minimum_ppi:g}-PPI minimum: expected {expected_width}x{expected_height} pixels "
            f"with {target_dpi:g}-DPI metadata, received {pixel_width}x{pixel_height} pixels "
            f"and metadata {list(dpi_values)}."
        ),
    }


def _clip_segment_length(
    x0: float, y0: float, x1: float, y1: float,
    xmin: float, ymin: float, xmax: float, ymax: float,
) -> float:
    """Return the length of a line segment inside an axis-aligned rectangle."""
    dx, dy = x1 - x0, y1 - y0
    p = (-dx, dx, -dy, dy)
    q = (x0 - xmin, xmax - x0, y0 - ymin, ymax - y0)
    t0, t1 = 0.0, 1.0
    for pi, qi in zip(p, q):
        if abs(pi) < 1e-15:
            if qi < 0:
                return 0.0
            continue
        ratio = qi / pi
        if pi < 0:
            t0 = max(t0, ratio)
        else:
            t1 = min(t1, ratio)
        if t0 > t1:
            return 0.0
    return math.hypot(dx, dy) * max(0.0, t1 - t0)


def _path_overlap_fraction(line: Any, bbox: Any) -> float:
    path = line.get_path().transformed(line.get_transform())
    vertices = path.vertices
    total = 0.0
    inside = 0.0
    for first, second in zip(vertices, vertices[1:]):
        x0, y0 = map(float, first)
        x1, y1 = map(float, second)
        if not all(math.isfinite(value) for value in (x0, y0, x1, y1)):
            continue
        length = math.hypot(x1 - x0, y1 - y0)
        total += length
        inside += _clip_segment_length(x0, y0, x1, y1,
                                       bbox.x0, bbox.y0, bbox.x1, bbox.y1)
    return inside / total if total > 0 else 0.0


def _collision_checks(axes: Sequence[Any], renderer: Any, threshold: float) -> list[dict[str, Any]]:
    checks: list[dict[str, Any]] = []
    for axis_index, ax in enumerate(axes):
        legends = [("legend", ax.get_legend())] if ax.get_legend() is not None else []
        annotations = [("annotation", item) for item in ax.texts if item.get_text().strip()]
        for kind, artist in [*legends, *annotations]:
            bbox = artist.get_window_extent(renderer=renderer)
            for line_index, line in enumerate(ax.lines):
                fraction = _path_overlap_fraction(line, bbox)
                if fraction > threshold:
                    label = line.get_label()
                    checks.append({
                        "id": f"{kind}_curve_overlap_axis_{axis_index}_{line_index}",
                        "status": "WARN",
                        "message": f"{kind} overlaps data series '{label}' by {fraction:.1%} of its rendered path.",
                        "overlap_fraction": fraction,
                    })
    return checks


def preflight_figure(
    fig: Any,
    axes: Sequence[Any],
    outputs: dict[str, dict[str, Any]],
    profile: dict[str, Any],
    *,
    axis_metadata: Sequence[dict[str, Any]] | None = None,
    font_info: dict[str, str] | None = None,
    export_mode: str = "draft",
    required_formats: Sequence[str] = ("tiff", "svg"),
    figure_kind: str = "data",
    text_integrity_options: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Inspect the rendered figure and saved files. Returns a compact check report."""
    if figure_kind not in {"data", "schematic", "toc"}:
        raise ValueError("figure_kind must be data, schematic, or toc")
    checks: list[dict[str, Any]] = []

    def add(check_id: str, status: str, message: str, **details: Any) -> None:
        checks.append({"id": check_id, "status": status, "message": message, **details})

    # Check math syntax before a renderer attempts to parse it.
    from .figure_publication_gates import figure_text_integrity_gate
    text_integrity = figure_text_integrity_gate(fig, **(text_integrity_options or {}))
    malformed = [item for item in text_integrity["failures"]
                 if item.get("kind") == "malformed_mathtext"]
    if malformed:
        add(
            "publication_text_integrity", "FAIL",
            f"{len(text_integrity['failures'])} figure text-integrity issue(s) detected.",
            checked_text_count=text_integrity["checked_text_count"],
            failures=text_integrity["failures"][:20],
        )
        add("figure_render", "FAIL",
            "Rendering was stopped because figure text contains malformed mathtext.",
            malformed_mathtext=malformed[:20])
        return {
            "schema_version": "1.0.0", "figure_id": None, "status": "FAIL",
            "checks": checks, "issues": checks,
            "summary": {"pass_count": 0, "warning_count": 0, "failure_count": len(checks)},
        }
    fig.canvas.draw()

    width_in, height_in = fig.get_size_inches()
    if width_in > 0 and height_in > 0:
        add("fixed_canvas", "PASS", "Figure canvas has a finite, positive physical size.",
            width_in=float(width_in), height_in=float(height_in))
    else:
        add("fixed_canvas", "FAIL", "Figure canvas has an invalid physical size.")

    layout_engine = fig.get_layout_engine()
    layout_name = type(layout_engine).__name__ if layout_engine is not None else "None"
    constrained_ok = layout_name == "ConstrainedLayoutEngine"
    add("layout_engine", "PASS" if constrained_ok else "FAIL",
        "Constrained layout is active on the fixed canvas." if constrained_ok
        else f"Layout engine is {layout_name}; ConstrainedLayoutEngine is required.")
    renderer = fig.canvas.get_renderer()
    try:
        tight_bbox = fig.get_tightbbox(renderer)
        if tight_bbox is not None:
            # get_tightbbox returns inches; compare against the immutable canvas in inches.
            tolerance_in = 0.5 / max(float(fig.dpi), 1.0)
            overflow = (
                max(0.0, -tight_bbox.x0) + max(0.0, tight_bbox.x1 - width_in) +
                max(0.0, -tight_bbox.y0) + max(0.0, tight_bbox.y1 - height_in)
            )
            add("layout_within_canvas", "PASS" if overflow <= tolerance_in else "FAIL",
                "Text and axis decorations fit inside the fixed canvas." if overflow <= tolerance_in
                else "Text or axis decorations extend beyond the fixed canvas.",
                overflow_inches=float(overflow))
    except Exception as exc:
        add("layout_within_canvas", "WARN", f"Could not inspect layout bounds: {exc}")

    canvas = profile["canvas"]
    # The configured minima describe a single-panel figure. Scale them by the
    # occupied panel grid so valid multi-column/multi-row figures are assessed
    # against their physical panel cells rather than the whole canvas.
    unique_positions: list[tuple[float, float, float, float]] = []
    position_tolerance = 1e-6
    for ax in axes:
        bbox = ax.get_position()
        position = (
            float(bbox.x0), float(bbox.y0), float(bbox.x1), float(bbox.y1),
        )
        if not any(
            all(abs(position[index] - existing[index]) <= position_tolerance
                for index in range(4))
            for existing in unique_positions
        ):
            unique_positions.append(position)

    row_groups: list[list[tuple[float, float, float, float]]] = []
    for position in sorted(unique_positions, key=lambda item: (-item[1], item[0])):
        matching_row = next(
            (
                group for group in row_groups
                if abs(position[1] - group[0][1]) <= position_tolerance
                and abs(position[3] - group[0][3]) <= position_tolerance
            ),
            None,
        )
        if matching_row is None:
            row_groups.append([position])
        else:
            matching_row.append(position)
    panel_grid_rows = max(1, len(row_groups))
    maximum_panel_columns = max(
        (len(group) for group in row_groups), default=1,
    )
    minimum_axes_width = float(canvas.get("minimum_axes_width_fraction", 0.0))
    minimum_axes_height = float(canvas.get("minimum_axes_height_fraction", 0.0))
    minimum_panel_height = minimum_axes_height / panel_grid_rows

    for index, ax in enumerate(axes):
        bbox = ax.get_position()
        width_fraction = bbox.width
        height_fraction = bbox.height
        matching_row = next(
            (
                group for group in row_groups
                if abs(float(bbox.y0) - group[0][1]) <= position_tolerance
                and abs(float(bbox.y1) - group[0][3]) <= position_tolerance
            ),
            [],
        )
        panel_columns = max(1, len(matching_row))
        minimum_panel_width = minimum_axes_width / panel_columns
        too_small = (
            width_fraction < minimum_panel_width
            or height_fraction < minimum_panel_height
        )
        add(f"axes_area_{index}", "WARN" if too_small else "PASS",
            "Plotting area is usable." if not too_small
            else "Plotting area is unusually small relative to its panel grid.",
            width_fraction=float(width_fraction), height_fraction=float(height_fraction),
            panel_grid_rows=panel_grid_rows, panel_grid_columns=panel_columns,
            panel_grid_max_columns=maximum_panel_columns,
            minimum_panel_width_fraction=minimum_panel_width,
            minimum_panel_height_fraction=minimum_panel_height)

    if axis_metadata is None or len(axis_metadata) != len(axes):
        add("axis_units", "FAIL", "Axis metadata is missing or does not cover every plotting axis.")
    else:
        missing = []
        for index, item in enumerate(axis_metadata):
            for dimension in ("x", "y"):
                axis = item.get(dimension, {})
                if not axis.get("label") or not axis.get("unit"):
                    missing.append(f"axis[{index}].{dimension}")
        add("axis_units", "FAIL" if missing else "PASS",
            "All axes declare quantity labels and units." if not missing
            else f"Missing quantity labels or units: {', '.join(missing)}.",
            missing=missing)

    dimensionless_label_issues = []
    if axis_metadata is not None and len(axis_metadata) == len(axes):
        from .figure_labels import format_axis_label, is_dimensionless_unit
        for index, (ax, metadata) in enumerate(zip(axes, axis_metadata)):
            for dimension, visible_label in (
                ("x", ax.get_xlabel()),
                ("y", ax.get_ylabel()),
            ):
                axis_info = metadata.get(dimension, {})
                if visible_label and is_dimensionless_unit(axis_info.get("unit")):
                    normalized_label = format_axis_label(visible_label, axis_info.get("unit"))
                    if normalized_label != visible_label.strip():
                        dimensionless_label_issues.append(
                            f"axis[{index}].{dimension} displays a dimensionless unit placeholder"
                        )
    add(
        "dimensionless_axis_label",
        "FAIL" if dimensionless_label_issues else "PASS",
        "Dimensionless axes do not display fake unit suffixes."
        if not dimensionless_label_issues
        else "; ".join(dimensionless_label_issues),
        issues=dimensionless_label_issues,
    )

    if font_info:
        font_status = font_info.get("font_status", "NOT_CHECKED")
        warn_equivalent = bool(profile["preflight"].get("warn_on_authorized_font_equivalent", False))
        font_check_status = "WARN" if font_status == "AUTHORIZED_EQUIVALENT" and warn_equivalent else "PASS"
        add("font_resolution", font_check_status,
            f"Resolved figure font: {font_info.get('resolved_font', 'unknown')}.",
            requested_font=font_info.get("requested_font"),
            resolved_font=font_info.get("resolved_font"),
            font_path=font_info.get("font_path"))
    else:
        add("font_resolution", "FAIL", "Resolved font information was not recorded.")

    threshold = float(profile["legend"]["overlap_warn_fraction"])
    for check in _collision_checks(list(axes), renderer, threshold):
        checks.append(check)

    from .figure_publication_gates import (
        axes_bounds_gate,
        canvas_clip_gate,
        panel_label_consistency_gate,
        schematic_clarity_gate,
        text_contrast_gate,
        zero_overlap_gate,
    )
    overlap = zero_overlap_gate(fig)
    add("publication_zero_overlap", "PASS" if overlap["ok"] else "FAIL",
        "No label/label or label/data collisions in the rendered figure."
        if overlap["ok"] else
        f"{len(overlap['collisions'])} label collision(s) detected.",
        n_labels=overlap["n_labels"], n_data_elements=overlap["n_data_elements"],
        collisions=overlap["collisions"][:20])
    axes_bounds = axes_bounds_gate(fig)
    add("publication_axes_bounds", "PASS" if axes_bounds["ok"] else "FAIL",
        "Non-axis text and annotations remain inside their owning axes."
        if axes_bounds["ok"] else
        f"{len(axes_bounds['failures'])} text/annotation bound(s) exceed their axes.",
        checked_artists=axes_bounds["checked_artists"],
        failures=axes_bounds["failures"][:20])
    add("publication_text_integrity", "PASS" if text_integrity["ok"] else "FAIL",
        "Visible figure text uses valid chemistry, units and semantic legend labels."
        if text_integrity["ok"] else
        f"{len(text_integrity['failures'])} figure text-integrity issue(s) detected.",
        checked_text_count=text_integrity["checked_text_count"],
        failures=text_integrity["failures"][:20])
    clipping = canvas_clip_gate(fig)
    add("publication_canvas_clip", "PASS" if clipping["ok"] else "FAIL",
        "Every label-like artist is inside the canvas."
        if clipping["ok"] else
        f"{len(clipping['failures'])} label-like artist(s) overflow the canvas.",
        pad_px=clipping["pad_px"], min_margin_px=clipping["min_margin_px"],
        closest_artist=clipping["tightest_artist"], failures=clipping["failures"][:20])
    panel_labels = panel_label_consistency_gate(fig, axes=list(axes))
    add("publication_panel_label_consistency", "PASS" if panel_labels["ok"] else "FAIL",
        "Panel letters are absent or consistently placed outside the top-left corner."
        if panel_labels["ok"] else
        f"{len(panel_labels['failures'])} panel-label consistency failure(s) detected.",
        panel_count=panel_labels["panel_count"], labels=panel_labels["labels"][:20],
        failures=panel_labels["failures"][:20])
    contrast = text_contrast_gate(fig)
    add("publication_text_contrast", "PASS" if contrast["ok"] else "FAIL",
        "In-axes text meets the WCAG contrast and hatch-backing requirements."
        if contrast["ok"] else
        f"{len(contrast['failures'])} text contrast/hatch-backing failure(s) detected.",
        checked_text_count=contrast["checked_text_count"],
        min_contrast=contrast["min_contrast"],
        min_contrast_required=contrast["min_contrast_required"],
        failures=contrast["failures"][:20])

    if figure_kind in {"schematic", "toc"}:
        roles_present: set[str] = set()
        for current_axes in fig.axes:
            for artist in current_axes.get_children():
                role = getattr(artist, "_schematic_role", None)
                if role in {"primary", "secondary", "background"}:
                    roles_present.add(role)
                gid = getattr(artist, "get_gid", lambda: None)()
                if isinstance(gid, str) and gid.startswith("schematic-role-"):
                    roles_present.add(gid.removeprefix("schematic-role-"))
        schematic_clarity = schematic_clarity_gate(
            fig, require_hierarchy=True, roles_present=roles_present,
        )
        add(
            "publication_schematic_clarity",
            "PASS" if schematic_clarity["ok"] else "FAIL",
            "Schematic labels, whitespace and visual hierarchy meet the clarity gate."
            if schematic_clarity["ok"] else
            f"{len(schematic_clarity['failures'])} schematic clarity issue(s) detected.",
            figure_kind=figure_kind,
            whitespace_ratio=schematic_clarity["whitespace_ratio"],
            label_counts=schematic_clarity["label_counts"],
            roles_present=schematic_clarity["roles_present"],
            failures=schematic_clarity["failures"][:20],
        )

    tolerance_cm = float(canvas["physical_size_tolerance_cm"])
    minimum_ppi = int(profile["preflight"]["publication_effective_ppi"]
                      if export_mode == "publication"
                      else profile["preflight"]["minimum_effective_ppi"])
    expected_formats = set(required_formats)
    if expected_formats not in ({"tiff", "svg"}, {"png", "svg"}):
        raise ValueError("figure preflight supports TIFF+SVG or PNG+SVG output pairs")
    actual_formats = set(outputs)
    format_ok = actual_formats == expected_formats
    add("output_formats", "PASS" if format_ok else "FAIL",
        f"Figure exports contain {', '.join(sorted(expected_formats)).upper()}."
        if format_ok else f"Expected exactly {sorted(expected_formats)} outputs; found {sorted(actual_formats)}.",
        expected_formats=sorted(expected_formats), actual_formats=sorted(actual_formats))

    for extension, record in outputs.items():
        path = Path(record["path"])
        if not path.is_file():
            add(f"asset_exists_{extension}", "FAIL", f"Exported asset is missing: {path}")
            continue
        add(f"asset_exists_{extension}", "PASS", f"Exported {extension.upper()} asset exists.")
        if extension in {"png", "tiff"}:
            try:
                from PIL import Image
                with Image.open(path) as image:
                    pixel_width, pixel_height = image.size
                    embedded_dpi = image.info.get("dpi")
                    has_srgb_profile = bool(image.info.get("icc_profile"))
                    raster_mode = image.mode
                    compression_tag = image.tag_v2.get(259) if extension == "tiff" else None
                if extension == "tiff":
                    add("tiff_lzw_tiff", "PASS" if compression_tag == 5 else "FAIL",
                        "TIFF uses LZW compression." if compression_tag == 5
                        else f"TIFF compression tag is {compression_tag}, expected LZW (5).")
                    add("icc_profile_tiff", "PASS" if has_srgb_profile else "FAIL",
                        "TIFF embeds an ICC colour profile." if has_srgb_profile
                        else "TIFF is missing its embedded ICC colour profile.")
                    add("raster_rgb_tiff", "PASS" if raster_mode == "RGB" else "FAIL",
                        "TIFF output is RGB." if raster_mode == "RGB"
                        else f"TIFF colour mode is {raster_mode}, expected RGB.")
                else:
                    add("icc_profile_png", "PASS" if has_srgb_profile else "FAIL",
                        "PNG embeds an ICC colour profile." if has_srgb_profile
                        else "PNG is missing its embedded ICC colour profile.")
                dpi = float(record.get("dpi") or 0)
                dpi_ok = bool(embedded_dpi) and len(embedded_dpi) >= 2 and all(
                    abs(float(value) - dpi) <= 0.1 for value in embedded_dpi[:2]
                )
                add(f"raster_dpi_{extension}", "PASS" if dpi_ok else "FAIL",
                    "Raster DPI metadata matches the export profile." if dpi_ok
                    else f"Raster DPI metadata {embedded_dpi} does not match expected {dpi:g}.")
                actual_width_cm = pixel_width / dpi * 2.54 if dpi > 0 else 0.0
                actual_height_cm = pixel_height / dpi * 2.54 if dpi > 0 else 0.0
                width_error = abs(actual_width_cm - width_in * 2.54)
                height_error = abs(actual_height_cm - height_in * 2.54)
                size_ok = dpi > 0 and width_error <= tolerance_cm and height_error <= tolerance_cm
                add(f"physical_size_{extension}", "PASS" if size_ok else "FAIL",
                    "Raster dimensions match the fixed physical canvas."
                    if size_ok else "Raster dimensions do not match the fixed physical canvas.",
                    pixel_width=pixel_width, pixel_height=pixel_height, dpi=dpi,
                    actual_width_cm=actual_width_cm, actual_height_cm=actual_height_cm,
                    width_error_cm=width_error, height_error_cm=height_error)
                resolution = _raster_resolution_check(
                    pixel_width, pixel_height, float(width_in), float(height_in),
                    embedded_dpi, dpi, minimum_ppi,
                )
                add(f"effective_ppi_{extension}", resolution["status"], resolution["message"],
                    **{key: value for key, value in resolution.items() if key not in {"status", "message"}})
            except Exception as exc:
                add(f"raster_metadata_{extension}", "FAIL",
                    f"Could not validate raster dimensions/metadata: {exc}")
        elif extension == "svg":
            try:
                svg_text = path.read_text(encoding="utf-8")
                has_svg_root = "<svg" in svg_text.lower()
                has_editable_text = "<text" in svg_text.lower()
                has_vector_paths = "<path" in svg_text.lower() or "<use" in svg_text.lower()
                add("svg_document", "PASS" if has_svg_root else "FAIL",
                    "SVG document root is present." if has_svg_root else "SVG document root is missing.")
                add("svg_editable_text", "PASS" if has_editable_text else "FAIL",
                    "SVG retains editable text elements." if has_editable_text
                    else "SVG has no editable text elements; verify svg.fonttype='none'.")
                add("svg_vector_content", "PASS" if has_vector_paths else "FAIL",
                    "SVG contains vector path elements." if has_vector_paths
                    else "SVG contains no vector path elements.")
            except Exception as exc:
                add("svg_validation", "FAIL", f"Could not inspect SVG content: {exc}")

    if not any(item["id"].startswith("legend_curve_overlap") or
               item["id"].startswith("annotation_curve_overlap") for item in checks):
        add("curve_collision", "PASS", "No legend/annotation overlap above the configured threshold.")

    statuses = {item["status"] for item in checks}
    overall = "FAIL" if "FAIL" in statuses else "WARN" if "WARN" in statuses else "PASS"
    issues = [item for item in checks if item["status"] in {"FAIL", "WARN", "NEEDS_AUTHOR_INPUT"}]
    return {
        "schema_version": "1.0.0",
        "status": overall,
        "checks": checks,
        "issues": issues,
        "summary": {"pass_count": sum(item["status"] == "PASS" for item in checks),
                    "warning_count": sum(item["status"] == "WARN" for item in checks),
                    "failure_count": sum(item["status"] == "FAIL" for item in checks)},
    }




class VisualQAGateError(RuntimeError):
    """Raised when a strict publication visual-QA gate detects hard failures."""

    def __init__(self, report: dict[str, Any]) -> None:
        self.report = report
        self.failed_items = [
            item for item in report.get("checks", [])
            if item.get("status") == "FAIL"
        ]
        self.failure_ids = [item["id"] for item in self.failed_items]
        self.collisions = [
            collision
            for item in report.get("checks", [])
            if item.get("id") in {
                "legend_text_overlap", "text_text_overlap", "text_axis_overlap",
                "tick_tick_overlap", "text_data_overlap", "text_line_overlap", "bar_bar_overlap",
            }
            for collision in item.get("items", [])
        ]
        self.clipping = next(
            (
                item.get("items", [])
                for item in report.get("checks", [])
                if item.get("id") == "canvas_clipping"
            ),
            [],
        )
        self.overflow_pixels = [
            {
                "element_id": item.get("element_id"),
                "overflow_px": item.get("overflow_px", {}),
            }
            for item in self.clipping
        ]
        diagnostics = []
        for check in self.failed_items:
            examples = check.get("items", [])[:3]
            if check.get("id") == "canvas_clipping":
                details = [
                    {
                        "element_id": item.get("element_id"),
                        "kind": item.get("kind"),
                        "text": item.get("text"),
                        "overflow_px": item.get("overflow_px"),
                        "bbox_px": item.get("bbox_px"),
                        "canvas_bbox_px": item.get("canvas_bbox_px"),
                    }
                    for item in examples
                ]
            else:
                details = [
                    {
                        "elements": item.get("elements"),
                        "intersection_area_px2": item.get("intersection_area_px2"),
                        "iou": item.get("iou"),
                    }
                    for item in examples
                ]
            if details:
                diagnostics.append({"check": check.get("id"), "examples": details})
        message = "Visual QA gate failed: " + ", ".join(self.failure_ids)
        if diagnostics:
            message += "; diagnostics=" + json.dumps(
                diagnostics, ensure_ascii=False, separators=(",", ":")
            )
        super().__init__(message)


def _visual_qa_bbox(artist: Any, renderer: Any) -> Any | None:
    """Get an artist's rendered bbox, including an Annotation's visible frame."""
    try:
        bbox = artist.get_window_extent(renderer=renderer)
        if bbox is None:
            return None
        patch_getter = getattr(artist, "get_bbox_patch", None)
        patch = patch_getter() if callable(patch_getter) else None
        if patch is not None and patch.get_visible():
            patch_bbox = patch.get_window_extent(renderer=renderer)
            from matplotlib.transforms import Bbox
            bbox = Bbox.union([bbox, patch_bbox])
        values = (bbox.x0, bbox.y0, bbox.x1, bbox.y1)
        if not all(math.isfinite(float(value)) for value in values):
            return None
        if bbox.width <= 0 or bbox.height <= 0:
            return None
        return bbox
    except Exception:
        return None


def _visual_qa_geometry_bbox(artist: Any, renderer: Any) -> Any | None:
    """Expand zero-width/height line extents to a sub-pixel collision rectangle."""
    try:
        from matplotlib.transforms import Bbox

        bbox = artist.get_window_extent(renderer=renderer)
        if bbox is None:
            return None
        x0, y0, x1, y1 = (
            float(bbox.x0), float(bbox.y0), float(bbox.x1), float(bbox.y1)
        )
        if not all(math.isfinite(value) for value in (x0, y0, x1, y1)):
            return None
        half_stroke_px = 0.75
        if x1 - x0 < 1.0:
            center = (x0 + x1) / 2.0
            x0, x1 = center - half_stroke_px, center + half_stroke_px
        if y1 - y0 < 1.0:
            center = (y0 + y1) / 2.0
            y0, y1 = center - half_stroke_px, center + half_stroke_px
        return Bbox.from_extents(x0, y0, x1, y1)
    except (AttributeError, TypeError, ValueError):
        return None


def _visual_qa_overlap(first: Any, second: Any) -> tuple[float, float]:
    """Return intersection area in px² and intersection-over-union."""
    width = max(0.0, min(float(first.x1), float(second.x1)) -
                max(float(first.x0), float(second.x0)))
    height = max(0.0, min(float(first.y1), float(second.y1)) -
                 max(float(first.y0), float(second.y0)))
    intersection = width * height
    first_area = max(0.0, float(first.width)) * max(0.0, float(first.height))
    second_area = max(0.0, float(second.width)) * max(0.0, float(second.height))
    union = first_area + second_area - intersection
    return intersection, intersection / union if union > 0 else 0.0


def _visual_qa_bbox_record(bbox: Any) -> dict[str, float]:
    return {
        "x0": round(float(bbox.x0), 3),
        "y0": round(float(bbox.y0), 3),
        "x1": round(float(bbox.x1), 3),
        "y1": round(float(bbox.y1), 3),
    }


def _visual_qa_text_records(fig: Any, renderer: Any) -> list[dict[str, Any]]:
    """Collect every visible, non-empty Matplotlib Text artist in draw order."""
    from matplotlib.text import Annotation, Text

    axes = list(fig.axes)
    axis_indices = {id(ax): index for index, ax in enumerate(axes)}
    records: list[dict[str, Any]] = []
    seen: set[int] = set()
    try:
        artists = fig.findobj(match=lambda artist: isinstance(artist, Text))
    except Exception:
        artists = []

    for artist in artists:
        if id(artist) in seen:
            continue
        seen.add(id(artist))
        try:
            if not artist.get_visible() or not str(artist.get_text()).strip():
                continue
            alpha = artist.get_alpha()
            if alpha is not None and float(alpha) <= 0:
                continue
            bbox = _visual_qa_bbox(artist, renderer)
            if bbox is None:
                continue
            axis = getattr(artist, "axes", None)
            axis_index = axis_indices.get(id(axis)) if axis is not None else None
            artist_type = "annotation" if isinstance(artist, Annotation) else "text"
            text_value = str(artist.get_text())
            records.append({
                "artist": artist,
                "artist_type": artist_type,
                "element_id": f"text_{len(records) + 1:04d}",
                "text": text_value,
                "font_size_pt": float(artist.get_fontsize()),
                "axes_index": axis_index,
                "bbox": bbox,
                "bbox_key": _visual_qa_text_bbox_key(text_value, bbox),
                "bbox_px": _visual_qa_bbox_record(bbox),
            })
        except (AttributeError, TypeError, ValueError):
            continue
    return records


def _visual_qa_legend_records(fig: Any, renderer: Any) -> list[dict[str, Any]]:
    legends: list[Any] = []
    for legend in list(getattr(fig, "legends", [])) + [
        ax.get_legend() for ax in fig.axes if ax.get_legend() is not None
    ]:
        if legend is not None and all(id(legend) != id(item) for item in legends):
            legends.append(legend)
    records = []
    for index, legend in enumerate(legends, start=1):
        if not legend.get_visible():
            continue
        bbox = _visual_qa_bbox(legend, renderer)
        if bbox is None:
            continue
        owned_text_ids = {id(item) for item in legend.get_texts()}
        title = legend.get_title()
        if title is not None:
            owned_text_ids.add(id(title))
        records.append({
            "artist": legend,
            "element_id": f"legend_{index:04d}",
            "bbox": bbox,
            "bbox_px": _visual_qa_bbox_record(bbox),
            "owned_text_ids": owned_text_ids,
        })
    return records


def _visual_qa_text_bbox_key(text: str, bbox: Any) -> tuple[str, float, float, float, float]:
    """Stable rendered-text identity for Matplotlib artists whose axes/id may be unset."""
    return (
        text,
        round(float(bbox.x0), 1),
        round(float(bbox.y0), 1),
        round(float(bbox.x1), 1),
        round(float(bbox.y1), 1),
    )


def _visual_qa_axis_decorations(
    fig: Any, renderer: Any
) -> tuple[set[int], set[tuple[str, float, float, float, float]],
           set[tuple[str, float, float, float, float]], list[dict[str, Any]]]:
    """Collect tick/axis-label text and the rendered spine/tick-line geometry."""
    decorated_text_ids: set[int] = set()
    decorated_text_keys: set[tuple[str, float, float, float, float]] = set()
    tick_label_keys: set[tuple[str, float, float, float, float]] = set()
    geometry: list[dict[str, Any]] = []
    for axis_index, ax in enumerate(fig.axes):
        for axis in (ax.xaxis, ax.yaxis):
            axis_label = axis.label
            decorated_text_ids.add(id(axis_label))
            axis_label_bbox = _visual_qa_bbox(axis_label, renderer)
            if axis_label_bbox is not None:
                decorated_text_keys.add(
                    _visual_qa_text_bbox_key(str(axis_label.get_text()), axis_label_bbox)
                )
            for text_artist in axis.get_ticklabels(which="both"):
                decorated_text_ids.add(id(text_artist))
                label_bbox = _visual_qa_bbox(text_artist, renderer)
                if label_bbox is not None:
                    key = _visual_qa_text_bbox_key(str(text_artist.get_text()), label_bbox)
                    decorated_text_keys.add(key)
                    tick_label_keys.add(key)
        for spine_name, spine in ax.spines.items():
            if not spine.get_visible():
                continue
            bbox = _visual_qa_geometry_bbox(spine, renderer)
            if bbox is not None:
                geometry.append({
                    "element_id": f"axis_{axis_index}_spine_{spine_name}",
                    "kind": "spine",
                    "axes_index": axis_index,
                    "bbox": bbox,
                    "bbox_px": _visual_qa_bbox_record(bbox),
                })
        for dimension, axis in (("x", ax.xaxis), ("y", ax.yaxis)):
            try:
                ticks = [*axis.get_major_ticks(), *axis.get_minor_ticks()]
            except Exception:
                ticks = []
            for tick_index, tick in enumerate(ticks):
                for line_name in ("tick1line", "tick2line"):
                    line = getattr(tick, line_name, None)
                    if line is None or not line.get_visible():
                        continue
                    bbox = _visual_qa_geometry_bbox(line, renderer)
                    if bbox is not None:
                        geometry.append({
                            "element_id": (
                                f"axis_{axis_index}_{dimension}_tick_{tick_index}_{line_name}"
                            ),
                            "kind": "tick_line",
                            "axes_index": axis_index,
                            "bbox": bbox,
                            "bbox_px": _visual_qa_bbox_record(bbox),
                        })
    return decorated_text_ids, decorated_text_keys, tick_label_keys, geometry


def _visual_qa_collision_item(
    first: dict[str, Any], second: dict[str, Any], intersection: float, iou: float
) -> dict[str, Any]:
    def descriptor(record: dict[str, Any]) -> dict[str, Any]:
        return {
            "element_id": record["element_id"],
            "artist_type": record.get("artist_type", record.get("kind", "artist")),
            "text": record.get("text"),
            "axes_index": record.get("axes_index"),
            "bbox_px": record["bbox_px"],
        }

    return {
        "elements": [descriptor(first), descriptor(second)],
        "intersection_area_px2": round(intersection, 3),
        "iou": round(iou, 6),
    }


def _visual_qa_png_dpi(path: Path) -> tuple[float, float] | None:
    """Read PNG pHYs metadata without depending on Pillow."""
    with path.open("rb") as stream:
        stream.seek(8)
        while True:
            header = stream.read(8)
            if len(header) != 8:
                return None
            length = struct.unpack(">I", header[:4])[0]
            chunk_type = header[4:]
            if length > 64 * 1024 * 1024:
                return None
            payload = stream.read(length)
            crc = stream.read(4)
            if len(payload) != length or len(crc) != 4:
                return None
            if chunk_type == b"pHYs" and length == 9:
                x_ppm, y_ppm, unit = struct.unpack(">IIB", payload)
                if unit != 1:
                    return None
                return x_ppm * 0.0254, y_ppm * 0.0254
            if chunk_type == b"IEND":
                return None


def _visual_qa_check(
    check_id: str, items: list[dict[str, Any]], message: str
) -> dict[str, Any]:
    failed = bool(items)
    return {
        "id": check_id,
        "status": "FAIL" if failed else "PASS",
        "message": message if failed else f"No {check_id.replace('_', ' ')} detected.",
        "count": len(items),
        "items": items,
    }


def _visual_qa_visible(artist: Any) -> bool:
    try:
        if not artist.get_visible():
            return False
        alpha = artist.get_alpha()
        return alpha is None or float(alpha) > 0
    except (AttributeError, TypeError, ValueError):
        return False


def _visual_qa_reference_line(ax: Any, line: Any) -> bool:
    """Identify axhline/axvline by their blended axis transforms, not labels."""
    transform = line.get_transform()
    return (
        transform is ax.get_yaxis_transform()
        or transform is ax.get_xaxis_transform()
    )


def _visual_qa_data_element_records(
    axes: Sequence[Any], renderer: Any
) -> list[dict[str, Any]]:
    """Return per-marker, per-rectangle and explicit reference-line display bboxes."""
    from matplotlib.collections import PathCollection
    from matplotlib.patches import Rectangle
    from matplotlib.transforms import Affine2D

    records: list[dict[str, Any]] = []
    for axis_index, ax in enumerate(axes):
        scatter_index = 0
        for collection in ax.collections:
            if not isinstance(collection, PathCollection) or not _visual_qa_visible(collection):
                continue
            paths = collection.get_paths()
            offsets = collection.get_offsets()
            if not paths or len(offsets) == 0:
                continue
            try:
                import numpy as np

                masked_offsets = np.ma.asarray(offsets)
                offset_values = np.asarray(
                    np.ma.filled(masked_offsets, np.nan), dtype=float
                )
                offset_mask = np.ma.getmaskarray(masked_offsets)
                display_offsets = collection.get_offset_transform().transform(offset_values)
                matrices = collection.get_transforms()
                base_transform = collection.get_transform()
            except (TypeError, ValueError, AttributeError):
                continue

            label = str(collection.get_label())
            for point_index, center in enumerate(display_offsets):
                if point_index < len(offset_mask) and bool(np.any(offset_mask[point_index])):
                    continue
                if not all(math.isfinite(float(value)) for value in center):
                    continue
                marker_path = paths[point_index % len(paths)]
                marker_transform = (
                    Affine2D(matrices[point_index % len(matrices)])
                    if len(matrices) else Affine2D()
                )
                transformed_path = marker_path.transformed(marker_transform + base_transform)
                marker_bbox = transformed_path.get_extents().translated(
                    float(center[0]), float(center[1])
                )
                if marker_bbox.width <= 0 or marker_bbox.height <= 0:
                    continue
                records.append({
                    "element_id": f"scatter_{axis_index}_{scatter_index}_{point_index}",
                    "kind": "scatter_marker",
                    "artist_type": "scatter_marker",
                    "axes_index": axis_index,
                    "series_label": label,
                    "point_index": point_index,
                    "bbox": marker_bbox,
                    "bbox_px": _visual_qa_bbox_record(marker_bbox),
                })
            scatter_index += 1

        rectangle_index = 0
        for patch in ax.patches:
            if not isinstance(patch, Rectangle) or patch is ax.patch:
                continue
            if not _visual_qa_visible(patch):
                continue
            bbox = _visual_qa_bbox(patch, renderer)
            if bbox is None:
                continue
            face_alpha = patch.get_facecolor()[-1]
            filled = bool(patch.get_fill() and face_alpha > 0)
            records.append({
                "element_id": f"rectangle_{axis_index}_{rectangle_index}",
                "kind": "rectangle",
                "artist_type": "bar_or_rectangle",
                "axes_index": axis_index,
                "series_label": None,
                "filled": filled,
                "bbox": bbox,
                "bbox_px": _visual_qa_bbox_record(bbox),
            })
            rectangle_index += 1

        reference_index = 0
        for line in ax.lines:
            if not _visual_qa_visible(line) or not _visual_qa_reference_line(ax, line):
                continue
            bbox = _visual_qa_geometry_bbox(line, renderer)
            if bbox is None:
                continue
            records.append({
                "element_id": f"reference_line_{axis_index}_{reference_index}",
                "kind": "reference_line",
                "artist_type": "reference_line",
                "axes_index": axis_index,
                "series_label": str(line.get_label()),
                "bbox": bbox,
                "bbox_px": _visual_qa_bbox_record(bbox),
            })
            reference_index += 1
    return records


def _visual_qa_data_collisions(
    data_text: Sequence[dict[str, Any]],
    data_elements: Sequence[dict[str, Any]],
) -> list[dict[str, Any]]:
    collisions: list[dict[str, Any]] = []
    for text_record in data_text:
        for data_record in data_elements:
            intersection, iou = _visual_qa_overlap(
                text_record["bbox"], data_record["bbox"]
            )
            if intersection <= 2.0 and iou <= 0:
                continue
            collisions.append(
                _visual_qa_collision_item(
                    text_record, data_record, intersection, iou
                )
            )
    return collisions



def _visual_qa_line_segment_records(
    axes: Sequence[Any], renderer: Any
) -> list[dict[str, Any]]:
    """Return visible Line2D path segments in renderer display coordinates."""
    from matplotlib.path import Path as MplPath
    from matplotlib.transforms import Bbox

    records: list[dict[str, Any]] = []
    for axis_index, ax in enumerate(axes):
        for line_index, line in enumerate(ax.lines):
            if not _visual_qa_visible(line) or float(line.get_linewidth() or 0.0) <= 0.0:
                continue
            if str(line.get_linestyle()).strip().casefold() in {"", "none"}:
                continue
            try:
                path = line.get_path()
                vertices = line.get_transform().transform(path.vertices)
                codes = path.codes
                tolerance_px = max(
                    1.0, float(line.get_linewidth()) * float(renderer.dpi) / 144.0 + 0.5
                )
            except (AttributeError, TypeError, ValueError, OverflowError):
                continue
            previous = None
            segment_index = 0
            for point_index, point in enumerate(vertices):
                code = codes[point_index] if codes is not None else None
                if code in {MplPath.MOVETO, MplPath.CLOSEPOLY}:
                    previous = None
                    continue
                x, y = float(point[0]), float(point[1])
                if not (math.isfinite(x) and math.isfinite(y)):
                    previous = None
                    continue
                current = (x, y)
                if previous is not None and current != previous:
                    bbox = Bbox.from_extents(
                        min(previous[0], current[0]) - tolerance_px,
                        min(previous[1], current[1]) - tolerance_px,
                        max(previous[0], current[0]) + tolerance_px,
                        max(previous[1], current[1]) + tolerance_px,
                    )
                    records.append({
                        "element_id": f"line2d_{axis_index}_{line_index}_{segment_index}",
                        "artist_type": "line2d",
                        "axes_index": axis_index,
                        "line_label": str(line.get_label()),
                        "segment_start_px": [round(previous[0], 3), round(previous[1], 3)],
                        "segment_end_px": [round(current[0], 3), round(current[1], 3)],
                        "tolerance_px": round(tolerance_px, 3),
                        "bbox": bbox,
                        "bbox_px": _visual_qa_bbox_record(bbox),
                    })
                    segment_index += 1
                previous = current
    return records


def _visual_qa_segment_intersects_bbox(
    start: Sequence[float], end: Sequence[float], bbox: Any, tolerance_px: float
) -> bool:
    """Liang-Barsky segment/rectangle intersection, expanded by a pixel tolerance."""
    xmin, xmax = float(bbox.x0) - tolerance_px, float(bbox.x1) + tolerance_px
    ymin, ymax = float(bbox.y0) - tolerance_px, float(bbox.y1) + tolerance_px
    x0, y0 = float(start[0]), float(start[1])
    dx, dy = float(end[0]) - x0, float(end[1]) - y0
    lower, upper = 0.0, 1.0
    for p, q in ((-dx, x0-xmin), (dx, xmax-x0), (-dy, y0-ymin), (dy, ymax-y0)):
        if abs(p) <= 1.0e-12:
            if q < 0.0:
                return False
            continue
        ratio = q / p
        if p < 0.0:
            lower = max(lower, ratio)
        else:
            upper = min(upper, ratio)
        if lower > upper:
            return False
    return True


def _visual_qa_text_line_collisions(
    text_records: Sequence[dict[str, Any]],
    line_records: Sequence[dict[str, Any]],
) -> list[dict[str, Any]]:
    collisions: list[dict[str, Any]] = []
    for text_record in text_records:
        for line_record in line_records:
            if not _visual_qa_segment_intersects_bbox(
                line_record["segment_start_px"], line_record["segment_end_px"],
                text_record["bbox"], line_record["tolerance_px"],
            ):
                continue
            collisions.append({
                "elements": [
                    {
                        "element_id": text_record["element_id"],
                        "artist_type": text_record["artist_type"],
                        "text": text_record["text"],
                        "axes_index": text_record["axes_index"],
                        "bbox_px": text_record["bbox_px"],
                    },
                    {
                        "element_id": line_record["element_id"],
                        "artist_type": "line2d",
                        "line_label": line_record["line_label"],
                        "axes_index": line_record["axes_index"],
                        "segment_start_px": line_record["segment_start_px"],
                        "segment_end_px": line_record["segment_end_px"],
                        "bbox_px": line_record["bbox_px"],
                    },
                ],
                "segment_intersects_text_bbox": True,
                "tolerance_px": line_record["tolerance_px"],
            })
    return collisions


def _visual_qa_bar_records(
    axes: Sequence[Any], renderer: Any
) -> list[dict[str, Any]]:
    """Collect filled BarContainer patches, excluding decorative rectangles."""
    from matplotlib.container import BarContainer
    from matplotlib.patches import Rectangle

    records: list[dict[str, Any]] = []
    for axis_index, ax in enumerate(axes):
        for container_index, container in enumerate(ax.containers):
            if not isinstance(container, BarContainer):
                continue
            for bar_index, patch in enumerate(container.patches):
                if not isinstance(patch, Rectangle) or not _visual_qa_visible(patch):
                    continue
                try:
                    if not patch.get_fill() or float(patch.get_facecolor()[-1]) <= 0.0:
                        continue
                    bbox = _visual_qa_bbox(patch, renderer)
                except (AttributeError, TypeError, ValueError, IndexError):
                    continue
                if bbox is None or bbox.width <= 0.0 or bbox.height <= 0.0:
                    continue
                records.append({
                    "element_id": f"bar_{axis_index}_{container_index}_{bar_index}",
                    "artist_type": "bar",
                    "axes_index": axis_index,
                    "series_label": str(container.get_label()),
                    "bbox": bbox,
                    "bbox_px": _visual_qa_bbox_record(bbox),
                })
    return records


def _visual_qa_bar_collisions(
    bar_records: Sequence[dict[str, Any]],
) -> list[dict[str, Any]]:
    collisions: list[dict[str, Any]] = []
    for index, first in enumerate(bar_records):
        for second in bar_records[index + 1:]:
            if first["axes_index"] != second["axes_index"]:
                continue
            intersection, iou = _visual_qa_overlap(first["bbox"], second["bbox"])
            if intersection <= 2.0:
                continue
            collisions.append({
                "elements": [
                    {
                        "element_id": first["element_id"], "artist_type": "bar",
                        "series_label": first["series_label"],
                        "axes_index": first["axes_index"], "bbox_px": first["bbox_px"],
                    },
                    {
                        "element_id": second["element_id"], "artist_type": "bar",
                        "series_label": second["series_label"],
                        "axes_index": second["axes_index"], "bbox_px": second["bbox_px"],
                    },
                ],
                "intersection_area_px2": round(intersection, 3),
                "iou": round(iou, 6),
            })
    return collisions

def _visual_qa_series_inventory(ax: Any) -> list[dict[str, Any]]:
    """Count distinct visible plotted series, excluding axhline/axvline guides."""
    from matplotlib.collections import PathCollection
    from matplotlib.container import BarContainer, ErrorbarContainer

    series: list[dict[str, Any]] = []
    errorbar_line_ids: set[int] = set()
    for container in ax.containers:
        if not isinstance(container, ErrorbarContainer):
            continue
        data_line, cap_lines, _ = container.lines
        if data_line is not None:
            errorbar_line_ids.add(id(data_line))
        errorbar_line_ids.update(id(cap_line) for cap_line in cap_lines or ())
    for line_index, line in enumerate(ax.lines):
        if (
            not _visual_qa_visible(line)
            or _visual_qa_reference_line(ax, line)
            or id(line) in errorbar_line_ids
        ):
            continue
        try:
            x_values = line.get_xdata()
            y_values = line.get_ydata()
            if len(x_values) == 0 or len(y_values) == 0:
                continue
        except (TypeError, ValueError):
            continue
        series.append({
            "kind": "line",
            "element_id": f"line_{line_index}",
            "label": str(line.get_label()),
        })

    for collection_index, collection in enumerate(ax.collections):
        if not isinstance(collection, PathCollection) or not _visual_qa_visible(collection):
            continue
        try:
            if len(collection.get_offsets()) == 0 or not collection.get_paths():
                continue
        except (TypeError, ValueError):
            continue
        series.append({
            "kind": "scatter",
            "element_id": f"scatter_{collection_index}",
            "label": str(collection.get_label()),
        })

    bar_index = 0
    for container in ax.containers:
        if isinstance(container, ErrorbarContainer):
            if container.lines[0] is None or _visual_qa_visible(container.lines[0]):
                series.append({
                    "kind": "errorbar",
                    "element_id": f"errorbar_container_{bar_index}",
                    "label": str(container.get_label()),
                })
                bar_index += 1
            continue
        if not isinstance(container, BarContainer):
            continue
        visible_patches = [
            patch for patch in container.patches if _visual_qa_visible(patch)
        ]
        if not visible_patches:
            continue
        series.append({
            "kind": "bar",
            "element_id": f"bar_container_{bar_index}",
            "label": str(container.get_label()),
            "element_count": len(visible_patches),
        })
        bar_index += 1
    return series


def _visual_qa_missing_legend_checks(
    fig: Any,
    axes: Sequence[Any],
    allow_unlegended_axes: Sequence[Any] | None = None,
) -> list[dict[str, Any]]:
    """Require a visible axes or figure legend whenever an axes has >1 series."""
    allowed_indices: set[int] = set()
    allowed_axes: set[int] = set()
    for allowed in allow_unlegended_axes if allow_unlegended_axes is not None else ():
        if isinstance(allowed, int):
            allowed_indices.add(allowed)
        else:
            allowed_axes.add(id(allowed))

    figure_legend_visible = any(
        legend is not None and legend.get_visible()
        for legend in getattr(fig, "legends", [])
    )
    failures: list[dict[str, Any]] = []
    for axis_index, ax in enumerate(axes):
        if not ax.get_visible():
            continue
        series = _visual_qa_series_inventory(ax)
        if len(series) <= 1:
            continue
        axes_legend = ax.get_legend()
        axes_legend_visible = axes_legend is not None and axes_legend.get_visible()
        if axes_legend_visible or figure_legend_visible:
            continue
        if axis_index in allowed_indices or id(ax) in allowed_axes:
            continue
        failures.append({
            "element_id": f"axes_{axis_index}",
            "axes_index": axis_index,
            "series_count": len(series),
            "series": series,
            "axes_legend_visible": False,
            "figure_legend_visible": False,
        })
    return failures


def run_visual_qa_gate(
    fig: Any,
    png_path: str | Path,
    *,
    vector_path: str | Path | None = None,
    min_dpi: float = 300,
    min_font_size_pt: float = 7.0,
    strict: bool = True,
    report_path: str | Path | None = None,
    allow_unlegended_axes: Sequence[Any] | None = None,
) -> dict[str, Any]:
    """Run a fail-closed publication QA gate against rendered Matplotlib geometry.

    The report shape is versioned as visual_qa_report.v1.0.0. All collision
    and clipping coordinates are measured in renderer display pixels after a
    full canvas draw. strict controls exception delivery, not report content.
    allow_unlegended_axes accepts axes indices or Axes objects explicitly
    exempted from the multi-series legend requirement.
    """
    if min_dpi <= 0:
        raise ValueError("min_dpi must be positive")
    if min_font_size_pt < 0:
        raise ValueError("min_font_size_pt cannot be negative")

    fig.canvas.draw()
    renderer = fig.canvas.get_renderer()
    axes = list(fig.axes)
    text_records = _visual_qa_text_records(fig, renderer)
    legend_records = _visual_qa_legend_records(fig, renderer)
    (
        decorated_text_ids,
        decorated_text_keys,
        tick_label_keys,
        axis_geometry,
    ) = _visual_qa_axis_decorations(fig, renderer)

    legend_collisions: list[dict[str, Any]] = []
    for legend in legend_records:
        for text_record in text_records:
            if id(text_record["artist"]) in legend["owned_text_ids"]:
                continue
            intersection, iou = _visual_qa_overlap(legend["bbox"], text_record["bbox"])
            if iou > 0 or intersection > 2.0:
                legend_collisions.append(
                    _visual_qa_collision_item(legend, text_record, intersection, iou)
                )

    inner_text = [
        item for item in text_records
        if (
            id(item["artist"]) not in decorated_text_ids
            and item["bbox_key"] not in decorated_text_keys
        )
    ]
    text_collisions: list[dict[str, Any]] = []
    for first_index, first in enumerate(inner_text):
        for second in inner_text[first_index + 1:]:
            intersection, iou = _visual_qa_overlap(first["bbox"], second["bbox"])
            if iou > 0 or intersection > 2.0:
                text_collisions.append(
                    _visual_qa_collision_item(first, second, intersection, iou)
                )
    legend_owned_text_ids = {
        text_id
        for legend in legend_records
        for text_id in legend["owned_text_ids"]
    }
    data_text_records = [
        item for item in inner_text if id(item["artist"]) not in legend_owned_text_ids
    ]
    data_element_records = _visual_qa_data_element_records(axes, renderer)
    data_collisions = _visual_qa_data_collisions(data_text_records, data_element_records)
    line_segment_records = _visual_qa_line_segment_records(axes, renderer)
    # Axis decorations have their own collision gate; exclude legend-owned text
    # because opaque legend frames intentionally occlude plot lines underneath.
    text_line_collisions = _visual_qa_text_line_collisions(data_text_records, line_segment_records)
    bar_records = _visual_qa_bar_records(axes, renderer)
    bar_collisions = _visual_qa_bar_collisions(bar_records)
    missing_legend_items = _visual_qa_missing_legend_checks(
        fig, axes, allow_unlegended_axes
    )
    axis_collisions: list[dict[str, Any]] = []
    for text_record in inner_text:
        for decoration in text_records:
            if (
                id(decoration["artist"]) not in decorated_text_ids
                and decoration["bbox_key"] not in decorated_text_keys
            ):
                continue
            intersection, iou = _visual_qa_overlap(
                text_record["bbox"], decoration["bbox"]
            )
            if iou > 0 or intersection > 2.0:
                axis_collisions.append(
                    _visual_qa_collision_item(text_record, decoration, intersection, iou)
                )
        for geometry in axis_geometry:
            # Axes-owned annotations outside their panel (for example a
            # bar-top label just above the top spine) should not be treated as
            # colliding with the panel border. Figure-level text has no owning
            # Axes, so any geometric intersection with a spine/tick is relevant.
            if text_record["axes_index"] is not None:
                axes_bbox = axes[text_record["axes_index"]].bbox
                center_x = (text_record["bbox"].x0 + text_record["bbox"].x1) / 2.0
                center_y = (text_record["bbox"].y0 + text_record["bbox"].y1) / 2.0
                axis_edge_tolerance_px = 2.0
                if not (
                    axes_bbox.x0 - axis_edge_tolerance_px <= center_x <= axes_bbox.x1 + axis_edge_tolerance_px
                    and axes_bbox.y0 - axis_edge_tolerance_px <= center_y <= axes_bbox.y1 + axis_edge_tolerance_px
                ):
                    continue
            intersection, iou = _visual_qa_overlap(
                text_record["bbox"], geometry["bbox"]
            )
            if iou > 0 or intersection > 2.0:
                axis_collisions.append(
                    _visual_qa_collision_item(text_record, geometry, intersection, iou)
                )

    tick_collisions: list[dict[str, Any]] = []
    for axis_index, ax in enumerate(axes):
        for axis_name, labels in (
            ("x", ax.get_xticklabels()),
            ("y", ax.get_yticklabels()),
        ):
            visible_tick_records: list[dict[str, Any]] = []
            for label_index, label in enumerate(labels):
                if not _visual_qa_visible(label) or not str(label.get_text()).strip():
                    continue
                bbox = _visual_qa_bbox(label, renderer)
                if bbox is None:
                    continue
                visible_tick_records.append({
                    "element_id": f"tick_{axis_index}_{axis_name}_{label_index + 1:04d}",
                    "artist_type": f"{axis_name}_tick_label",
                    "text": str(label.get_text()),
                    "axes_index": axis_index,
                    "bbox": bbox,
                    "bbox_px": _visual_qa_bbox_record(bbox),
                })
            for first_index, first in enumerate(visible_tick_records):
                for second in visible_tick_records[first_index + 1:]:
                    intersection, iou = _visual_qa_overlap(first["bbox"], second["bbox"])
                    if intersection > 2.0:
                        tick_collisions.append(
                            _visual_qa_collision_item(first, second, intersection, iou)
                        )

    canvas_bbox = fig.bbox
    clipping_items: list[dict[str, Any]] = []

    def record_clipping(element_id: str, kind: str, bbox: Any, text: str | None = None) -> None:
        tolerance_px = 1.0
        overflow = {
            "left": max(0.0, float(canvas_bbox.x0 - bbox.x0)),
            "bottom": max(0.0, float(canvas_bbox.y0 - bbox.y0)),
            "right": max(0.0, float(bbox.x1 - canvas_bbox.x1)),
            "top": max(0.0, float(bbox.y1 - canvas_bbox.y1)),
        }
        exceeded = {side: round(value, 3) for side, value in overflow.items()
                    if value > tolerance_px}
        if exceeded:
            clipping_items.append({
                "element_id": element_id,
                "kind": kind,
                "text": text,
                "bbox_px": _visual_qa_bbox_record(bbox),
                "canvas_bbox_px": _visual_qa_bbox_record(canvas_bbox),
                "overflow_px": exceeded,
                "tolerance_px": tolerance_px,
            })

    for item in text_records:
        # Tick labels outside the active view limits are not drawn as visible
        # plot content; Matplotlib may still expose their stale Text extents.
        if item["bbox_key"] in tick_label_keys:
            continue
        record_clipping(item["element_id"], item["artist_type"], item["bbox"], item["text"])
    for item in legend_records:
        record_clipping(item["element_id"], "legend", item["bbox"])
    for index, colorbar in enumerate(getattr(fig, "colorbars", []), start=1):
        colorbar_ax = getattr(colorbar, "ax", None)
        if colorbar_ax is not None and colorbar_ax.get_visible():
            bbox = colorbar_ax.get_window_extent(renderer=renderer)
            record_clipping(f"colorbar_{index:04d}", "colorbar", bbox)

    checks: list[dict[str, Any]] = [
        _visual_qa_check(
            "legend_text_overlap", legend_collisions,
            "Legend bounding boxes overlap unrelated visible text or annotations.",
        ),
        _visual_qa_check(
            "text_text_overlap", text_collisions,
            "Visible text, labels, and annotation bounding boxes overlap.",
        ),
        _visual_qa_check(
            "text_axis_overlap", axis_collisions,
            "Interior text overlaps axis tick labels, axis titles, spines, or tick lines.",
        ),
        _visual_qa_check(
            "tick_tick_overlap", tick_collisions,
            "Visible x-axis or y-axis tick-label bounding boxes overlap by more than 2 px².",
        ),
        _visual_qa_check(
            "text_data_overlap", data_collisions,
            "Visible labels or annotation boxes overlap scatter markers, bars, or reference lines.",
        ),
        _visual_qa_check(
            "text_line_overlap", text_line_collisions,
            "Visible Text/Annotation bounding boxes intersect visible Line2D data or connection segments.",
        ),
        _visual_qa_check(
            "bar_bar_overlap", bar_collisions,
            "Filled bars in the same axes overlap by more than 2 px².",
        ),
        _visual_qa_check(
            "missing_legend_multi_series", missing_legend_items,
            "Axes with multiple data series must render an axes-level or figure-level legend.",
        ),
        _visual_qa_check(
            "canvas_clipping", clipping_items,
            "Visible text, legends, titles, axis labels, or colorbars exceed the canvas.",
        ),
    ]

    font_failures = [
        {
            "element_id": item["element_id"],
            "text": item["text"],
            "font_size_pt": item["font_size_pt"],
            "minimum_font_size_pt": float(min_font_size_pt),
            "axes_index": item["axes_index"],
        }
        for item in text_records
        if item["font_size_pt"] + 1e-9 < float(min_font_size_pt)
    ]
    checks.append({
        "id": "min_font_size",
        "status": "FAIL" if font_failures else "PASS",
        "message": (
            f"{len(font_failures)} visible text element(s) are below "
            f"{min_font_size_pt:g} pt."
            if font_failures else
            f"All {len(text_records)} visible text elements meet {min_font_size_pt:g} pt."
        ),
        "minimum_font_size_pt": float(min_font_size_pt),
        "checked_text_count": len(text_records),
        "count": len(font_failures),
        "items": font_failures,
    })

    png_file = Path(png_path)
    dpi_details: dict[str, Any] = {
        "path": str(png_file),
        "minimum_dpi": float(min_dpi),
        "pixel_width": None,
        "pixel_height": None,
        "embedded_dpi": None,
        "effective_ppi": None,
        "expected_minimum_pixel_width": None,
        "expected_minimum_pixel_height": None,
    }
    dpi_failure: str | None = None
    try:
        if not png_file.is_file() or png_file.stat().st_size <= 0:
            raise OSError("PNG file is missing or empty")
        pixel_width, pixel_height = _png_dimensions(png_file)
        embedded_dpi = _visual_qa_png_dpi(png_file)
        width_in, height_in = (float(value) for value in fig.get_size_inches())
        expected_width = int(math.floor(width_in * float(min_dpi) + 1e-9))
        expected_height = int(math.floor(height_in * float(min_dpi) + 1e-9))
        effective_ppi = min(pixel_width / width_in, pixel_height / height_in)
        dpi_details.update({
            "pixel_width": pixel_width,
            "pixel_height": pixel_height,
            "embedded_dpi": list(embedded_dpi) if embedded_dpi else None,
            "effective_ppi": round(effective_ppi, 4),
            "expected_minimum_pixel_width": expected_width,
            "expected_minimum_pixel_height": expected_height,
            "figure_width_in": width_in,
            "figure_height_in": height_in,
            "file_size_bytes": png_file.stat().st_size,
        })
        metadata_ok = (
            embedded_dpi is not None
            and min(embedded_dpi) >= float(min_dpi) - 0.1
        )
        pixel_grid_ok = pixel_width >= expected_width and pixel_height >= expected_height
        if not metadata_ok or not pixel_grid_ok:
            dpi_failure = (
                f"PNG does not meet {min_dpi:g} DPI: embedded DPI={embedded_dpi}, "
                f"pixels={pixel_width}x{pixel_height}, required at least "
                f"{expected_width}x{expected_height}."
            )
    except (OSError, ValueError, struct.error) as exc:
        dpi_failure = f"Could not validate PNG resolution: {exc}"
    checks.append({
        "id": "min_dpi",
        "status": "FAIL" if dpi_failure else "PASS",
        "message": dpi_failure or f"PNG meets the minimum {min_dpi:g} DPI and pixel dimensions.",
        **dpi_details,
    })

    if vector_path is not None:
        vector_file = Path(vector_path)
        valid_extension = vector_file.suffix.lower() in {".pdf", ".svg"}
        vector_exists = vector_file.is_file()
        vector_nonempty = vector_exists and vector_file.stat().st_size > 0
        vector_ok = valid_extension and vector_nonempty
        checks.append({
            "id": "vector_companion",
            "status": "PASS" if vector_ok else "FAIL",
            "message": (
                "A non-empty PDF/SVG vector companion exists."
                if vector_ok else
                "Vector companion must be an existing, non-empty .pdf or .svg file."
            ),
            "path": str(vector_file),
            "extension_valid": valid_extension,
            "exists": vector_exists,
            "non_empty": vector_nonempty,
            "size_bytes": vector_file.stat().st_size if vector_exists else 0,
        })

    # Retain the established renderer-space curve-overlap diagnostic as a warning.
    for check in _collision_checks(axes, renderer, threshold=0.05):
        checks.append(check)

    collision_count = (
        len(legend_collisions) + len(text_collisions)
        + len(axis_collisions) + len(tick_collisions) + len(data_collisions)
        + len(text_line_collisions) + len(bar_collisions)
    )
    clipping_count = len(clipping_items)
    failure_ids = [item["id"] for item in checks if item["status"] == "FAIL"]
    passed = not failure_ids
    report = {
        "schema": "visual_qa_report.v1.0.0",
        "schema_version": "1.0.0",
        "passed": passed,
        "status": "PASS" if passed else "FAIL",
        "strict": bool(strict),
        "thresholds": {
            "minimum_dpi": float(min_dpi),
            "minimum_font_size_pt": float(min_font_size_pt),
            "canvas_tolerance_px": 1.0,
            "text_overlap_iou": 0.0,
            "text_overlap_area_px2": 2.0,
            "tick_tick_overlap_area_px2": 2.0,
            "text_line_tolerance_px": 1.0,
            "bar_overlap_area_px2": 2.0,
        },
        "summary": {
            "check_count": len(checks),
            "pass_count": sum(item["status"] == "PASS" for item in checks),
            "warning_count": sum(item["status"] == "WARN" for item in checks),
            "failure_count": sum(item["status"] == "FAIL" for item in checks),
            "collision_count": collision_count,
            "clipping_count": clipping_count,
            "failure_ids": failure_ids,
        },
        "checks": checks,
    }
    if report_path is not None:
        target = Path(report_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            json.dumps(report, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
            encoding="utf-8",
        )
    if strict and not passed:
        raise VisualQAGateError(report)
    return report


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def preflight_manifest(manifest_path: str | Path, *, strict: bool = False) -> dict[str, Any]:
    """Recheck durable source/style/output identities after the original render process."""
    manifest_file = Path(manifest_path).expanduser().resolve()
    manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
    checks: list[dict[str, Any]] = []

    def add(check_id: str, status: str, message: str, **details: Any) -> None:
        checks.append({"id": check_id, "status": status, "message": message, **details})

    for index, source in enumerate(manifest.get("source_artifacts", [])):
        source_path = Path(source["path"])
        if not source_path.is_file():
            add(f"source_exists_{index}", "FAIL", f"Source artifact is missing: {source_path}")
        elif _sha256(source_path) != source["sha256"]:
            add(f"source_hash_{index}", "FAIL", f"Source artifact hash changed: {source_path}")
        else:
            add(f"source_hash_{index}", "PASS", "Source artifact exists and its hash is unchanged.")

    style = manifest.get("style_profile", {})
    style_path = Path(style.get("path", ""))
    style_profile_data = None
    if not style_path.is_file():
        add("style_profile_exists", "FAIL", f"Style profile is missing: {style_path}")
    elif _sha256(style_path) != style.get("sha256"):
        add("style_profile_hash", "FAIL", "Style profile hash differs from the Manifest.")
    else:
        add("style_profile_hash", "PASS", "Style profile exists and its hash is unchanged.")
        style_profile_data = json.loads(style_path.read_text(encoding="utf-8"))

    canvas = manifest.get("physical_canvas", {})
    layout_name = canvas.get("layout_engine")
    add("layout_engine", "PASS" if layout_name == "constrained" else "FAIL",
        "Manifest confirms constrained layout." if layout_name == "constrained"
        else f"Manifest layout engine is {layout_name}; constrained is required.")
    dimensionless_label_issues = []
    from .figure_labels import format_axis_label, is_dimensionless_unit
    for axis_index, axis_record in enumerate(manifest.get("axes", [])):
        for dimension in ("x", "y"):
            axis_info = axis_record.get(dimension, {})
            label = axis_info.get("label", "")
            if is_dimensionless_unit(axis_info.get("unit")) and label:
                if format_axis_label(label, axis_info.get("unit")) != label.strip():
                    dimensionless_label_issues.append(
                        f"manifest axes[{axis_index}].{dimension} includes a dimensionless unit placeholder"
                    )
    add(
        "dimensionless_axis_label",
        "FAIL" if dimensionless_label_issues else "PASS",
        "Manifest axis labels omit dimensionless unit placeholders."
        if not dimensionless_label_issues
        else "; ".join(dimensionless_label_issues),
        issues=dimensionless_label_issues,
    )

    report_name = manifest.get("preflight", {}).get("report_file")
    report_path = manifest_file.with_name(report_name) if report_name else None
    if report_path and report_path.is_file():
        try:
            saved_report = json.loads(report_path.read_text(encoding="utf-8"))
            report_ok = saved_report.get("status") == manifest.get("preflight", {}).get("status")
        except (OSError, json.JSONDecodeError):
            report_ok = False
        add("preflight_report_persisted", "PASS" if report_ok else "FAIL",
            "The full Preflight report is persisted and matches the Manifest status."
            if report_ok else "The saved Preflight report is missing, invalid, or has a different status.")
    else:
        add("preflight_report_persisted", "FAIL", "The full Preflight report referenced by the Manifest is missing.")
    expected_width = float(canvas.get("width_cm", 0.0))
    expected_height = float(canvas.get("height_cm", 0.0))
    tolerance_cm = 0.05
    plot_plan = manifest.get("plot_plan", {})
    width_class = plot_plan.get("width_class")
    width_reason = plot_plan.get("width_selection_reason")
    known_widths = (style_profile_data or {}).get("canvas", {}).get("width_cm", {})
    if not width_class or not width_reason:
        add(
            "width_selection_provenance", "FAIL",
            "Manifest must record the resolved width_class and its selection reason.",
            width_class=width_class,
            width_selection_reason=width_reason,
        )
    elif width_class not in known_widths:
        add(
            "width_selection_provenance", "FAIL",
            f"Manifest width_class '{width_class}' is not defined in the Style Profile.",
        )
    else:
        expected_class_width = float(known_widths[width_class])
        width_matches = abs(expected_width - expected_class_width) <= tolerance_cm
        add(
            "width_selection_provenance",
            "PASS" if width_matches else "FAIL",
            "Manifest physical width matches its recorded width class."
            if width_matches else
            f"Manifest canvas is {expected_width:g} cm but records {width_class} ({expected_class_width:g} cm).",
            width_class=width_class,
            expected_width_cm=expected_class_width,
            actual_width_cm=expected_width,
            selection_reason=width_reason,
        )
    if canvas.get("bbox_inches") is not None:
        add("fixed_canvas_export", "FAIL", "Manifest records a cropped or variable export bounding box.")
    else:
        add("fixed_canvas_export", "PASS", "Manifest confirms an uncropped fixed canvas.")
    expected_formats = set(manifest.get("required_output_formats", ["tiff", "svg"]))
    if expected_formats not in ({"tiff", "svg"}, {"png", "svg"}):
        add("output_formats", "FAIL", f"Manifest declares an unsupported output pair: {sorted(expected_formats)}.")
        expected_formats = {"tiff", "svg"}
    actual_formats = set(manifest.get("outputs", {}))
    formats_ok = actual_formats == expected_formats
    add("output_formats", "PASS" if formats_ok else "FAIL",
        f"Manifest records {', '.join(sorted(expected_formats)).upper()}."
        if formats_ok else f"Manifest must record {sorted(expected_formats)}; found {sorted(actual_formats)}.",
        expected_formats=sorted(expected_formats), actual_formats=sorted(actual_formats))

    for extension, record in manifest.get("outputs", {}).items():
        asset = Path(record["path"])
        if not asset.is_file():
            add(f"asset_exists_{extension}", "FAIL", f"Figure asset is missing: {asset}")
            continue
        actual_hash = _sha256(asset)
        if actual_hash != record.get("sha256"):
            add(f"asset_hash_{extension}", "FAIL", f"Figure asset hash differs from Manifest: {asset}")
            continue
        add(f"asset_hash_{extension}", "PASS", f"{extension.upper()} asset hash is valid.")
        if extension in {"tiff", "png"}:
            try:
                from PIL import Image
                with Image.open(asset) as image:
                    width_px, height_px = image.size
                    embedded_dpi = image.info.get("dpi")
                    rgb_ok = image.mode == "RGB"
                    icc_ok = bool(image.info.get("icc_profile"))
                    compression = image.tag_v2.get(259) if extension == "tiff" else None
                if extension == "tiff":
                    add("raster_rgb_tiff", "PASS" if rgb_ok else "FAIL",
                        "TIFF is RGB." if rgb_ok else "TIFF colour mode is not RGB.")
                    add("icc_profile_tiff", "PASS" if icc_ok else "FAIL",
                        "TIFF embeds an ICC colour profile." if icc_ok else "TIFF is missing its ICC colour profile.")
                    add("tiff_lzw", "PASS" if compression == 5 else "FAIL",
                        "TIFF uses LZW compression." if compression == 5
                        else f"TIFF compression tag is {compression}; expected 5 (LZW).")
                dpi = float(record.get("dpi") or 0)
                dpi_ok = bool(embedded_dpi) and len(embedded_dpi) >= 2 and all(
                    abs(float(value) - dpi) <= 0.1 for value in embedded_dpi[:2]
                )
                add(f"raster_dpi_{extension}", "PASS" if dpi_ok else "FAIL",
                    "Raster DPI metadata matches the Manifest." if dpi_ok
                    else f"Raster DPI metadata {embedded_dpi} does not match expected {dpi:g}.")
                actual_width_cm = width_px / dpi * 2.54 if dpi > 0 else 0.0
                actual_height_cm = height_px / dpi * 2.54 if dpi > 0 else 0.0
                valid_size = (
                    dpi > 0 and abs(actual_width_cm - expected_width) <= tolerance_cm
                    and abs(actual_height_cm - expected_height) <= tolerance_cm
                )
                add(f"physical_size_{extension}", "PASS" if valid_size else "FAIL",
                    "Raster physical dimensions match the Manifest." if valid_size
                    else "Raster physical dimensions differ from the Manifest.",
                    pixel_width=width_px, pixel_height=height_px,
                    actual_width_cm=actual_width_cm, actual_height_cm=actual_height_cm)
                if expected_width > 0 and expected_height > 0 and style_profile_data:
                    minimum_ppi = int(
                        style_profile_data["preflight"]["publication_effective_ppi"]
                        if manifest.get("export_mode") == "publication"
                        else style_profile_data["preflight"]["minimum_effective_ppi"]
                    )
                    resolution = _raster_resolution_check(
                        width_px, height_px, expected_width / 2.54, expected_height / 2.54,
                        embedded_dpi, dpi, minimum_ppi,
                    )
                    add(f"effective_ppi_{extension}", resolution["status"], resolution["message"],
                        **{key: value for key, value in resolution.items() if key not in {"status", "message"}})
            except Exception as exc:
                add(f"raster_metadata_{extension}", "FAIL",
                    f"Could not inspect {extension.upper()} dimensions/metadata: {exc}")
        elif extension == "svg":
            try:
                svg_text = asset.read_text(encoding="utf-8")
                has_svg_root = "<svg" in svg_text.lower()
                has_editable_text = "<text" in svg_text.lower()
                has_vector_paths = "<path" in svg_text.lower() or "<use" in svg_text.lower()
                add("svg_document", "PASS" if has_svg_root else "FAIL",
                    "SVG document root is present." if has_svg_root else "SVG document root is missing.")
                add("svg_editable_text", "PASS" if has_editable_text else "FAIL",
                    "SVG retains editable text elements." if has_editable_text
                    else "SVG has no editable text elements; verify svg.fonttype='none'.")
                add("svg_vector_content", "PASS" if has_vector_paths else "FAIL",
                    "SVG contains vector path elements." if has_vector_paths
                    else "SVG contains no vector path elements.")
            except Exception as exc:
                add("svg_validation", "FAIL", f"Could not inspect SVG content: {exc}")

    statuses = {item["status"] for item in checks}
    overall = "FAIL" if "FAIL" in statuses else "WARN" if "WARN" in statuses else "PASS"
    if strict and overall == "WARN":
        overall = "FAIL"
    return {
        "schema_version": "1.0.0",
        "figure_id": manifest.get("figure_id"),
        "status": overall,
        "checks": checks,
        "issues": [item for item in checks if item["status"] in {"FAIL", "WARN", "NEEDS_AUTHOR_INPUT"}],
        "summary": {
            "pass_count": sum(item["status"] == "PASS" for item in checks),
            "warning_count": sum(item["status"] == "WARN" for item in checks),
            "failure_count": sum(item["status"] == "FAIL" for item in checks),
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Data_analysis figure validation utilities")
    sub = parser.add_subparsers(dest="command", required=True)
    preflight = sub.add_parser("preflight", help="recheck a saved figure Manifest and assets")
    preflight.add_argument("--manifest", required=True, type=Path)
    preflight.add_argument("--strict", action="store_true")
    args = parser.parse_args()
    report = preflight_manifest(args.manifest, strict=args.strict)
    report_path = args.manifest.with_name(f"{report.get('figure_id', 'figure')}_static_preflight.json")
    write_preflight_report(report_path, report)
    response = {
        "figure_id": report.get("figure_id"),
        "status": report["status"],
        "report_path": str(report_path),
        "issues": [
            {"id": item["id"], "status": item["status"], "message": item["message"]}
            for item in report["issues"]
        ],
    }
    print(json.dumps(response, ensure_ascii=False))
    return 2 if report["status"] == "FAIL" else 0

def write_preflight_report(path: str | Path, report: dict[str, Any]) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return target


if __name__ == "__main__":
    raise SystemExit(main())
