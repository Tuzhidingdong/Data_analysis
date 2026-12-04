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
) -> dict[str, Any]:
    """Inspect the rendered figure and saved files. Returns a compact check report."""
    fig.canvas.draw()
    checks: list[dict[str, Any]] = []

    def add(check_id: str, status: str, message: str, **details: Any) -> None:
        checks.append({"id": check_id, "status": status, "message": message, **details})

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
    for index, ax in enumerate(axes):
        bbox = ax.get_position()
        width_fraction = bbox.width
        height_fraction = bbox.height
        too_small = (
            width_fraction < float(canvas.get("minimum_axes_width_fraction", 0.0)) or
            height_fraction < float(canvas.get("minimum_axes_height_fraction", 0.0))
        )
        add(f"axes_area_{index}", "WARN" if too_small else "PASS",
            "Plotting area is usable." if not too_small
            else "Plotting area is unusually small after constrained layout.",
            width_fraction=float(width_fraction), height_fraction=float(height_fraction))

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
