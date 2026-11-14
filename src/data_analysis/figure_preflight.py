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
    for extension, record in outputs.items():
        path = Path(record["path"])
        if not path.is_file():
            add(f"asset_exists_{extension}", "FAIL", f"Exported asset is missing: {path}")
            continue
        add(f"asset_exists_{extension}", "PASS", f"Exported {extension.upper()} asset exists.")
        dpi = record.get("dpi")
        if extension in {"png", "tiff"} and dpi:
            try:
                if extension == "png":
                    pixel_width, pixel_height = _png_dimensions(path)
                    from PIL import Image
                    with Image.open(path) as image:
                        has_srgb_profile = bool(image.info.get("icc_profile"))
                    add("icc_profile_png", "PASS" if has_srgb_profile else "FAIL",
                        "PNG embeds an ICC colour profile." if has_srgb_profile
                        else "PNG is missing its embedded ICC colour profile.")
                else:
                    from PIL import Image
                    with Image.open(path) as image:
                        pixel_width, pixel_height = image.size
                        compression_tag = image.tag_v2.get(259)
                        has_srgb_profile = bool(image.info.get("icc_profile"))
                        raster_mode = image.mode
                        embedded_dpi = image.info.get("dpi")
                    expected_compression = 5  # TIFF Compression=LZW
                    add(f"tiff_lzw_{extension}", "PASS" if compression_tag == expected_compression else "FAIL",
                        "TIFF uses LZW compression." if compression_tag == expected_compression
                        else f"TIFF compression tag is {compression_tag}, expected LZW (5).")
                    add(f"icc_profile_{extension}", "PASS" if has_srgb_profile else "FAIL",
                        "Raster output embeds an ICC colour profile." if has_srgb_profile
                        else "Raster output is missing its embedded ICC colour profile.")
                    add(f"raster_rgb_{extension}", "PASS" if raster_mode == "RGB" else "FAIL",
                        "Raster output is RGB." if raster_mode == "RGB"
                        else f"Raster colour mode is {raster_mode}, expected RGB.")
                    dpi_ok = bool(embedded_dpi) and all(abs(float(value) - float(dpi)) <= 1.0 for value in embedded_dpi)
                    add(f"raster_dpi_{extension}", "PASS" if dpi_ok else "FAIL",
                        "Raster DPI metadata matches the export profile." if dpi_ok
                        else f"Raster DPI metadata {embedded_dpi} does not match expected {dpi}.")
                actual_width_cm = pixel_width / float(dpi) * 2.54
                actual_height_cm = pixel_height / float(dpi) * 2.54
                width_error = abs(actual_width_cm - width_in * 2.54)
                height_error = abs(actual_height_cm - height_in * 2.54)
                size_ok = width_error <= tolerance_cm and height_error <= tolerance_cm
                add(f"physical_size_{extension}", "PASS" if size_ok else "FAIL",
                    "Raster dimensions match the fixed physical canvas."
                    if size_ok else "Raster dimensions do not match the fixed physical canvas.",
                    pixel_width=pixel_width, pixel_height=pixel_height, dpi=dpi,
                    actual_width_cm=actual_width_cm, actual_height_cm=actual_height_cm,
                    width_error_cm=width_error, height_error_cm=height_error)
                effective_ppi = min(pixel_width / width_in, pixel_height / height_in)
                add(f"effective_ppi_{extension}",
                    "PASS" if effective_ppi >= minimum_ppi else "FAIL",
                    f"Effective raster resolution is {effective_ppi:.1f} PPI (minimum {minimum_ppi}).",
                    effective_ppi=effective_ppi, minimum_ppi=minimum_ppi)
            except Exception as exc:
                add(f"raster_metadata_{extension}", "FAIL",
                    f"Could not validate raster dimensions/metadata: {exc}")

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
    if canvas.get("bbox_inches") is not None:
        add("fixed_canvas_export", "FAIL", "Manifest records a cropped or variable export bounding box.")
    else:
        add("fixed_canvas_export", "PASS", "Manifest confirms an uncropped fixed canvas.")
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
        dpi = record.get("dpi")
        if extension == "png" and dpi:
            try:
                width_px, height_px = _png_dimensions(asset)
                from PIL import Image
                with Image.open(asset) as image:
                    rgb_ok = image.mode == "RGB"
                    icc_ok = bool(image.info.get("icc_profile"))
                    embedded_dpi = image.info.get("dpi")
                add("raster_rgb_png", "PASS" if rgb_ok else "FAIL",
                    "PNG is RGB." if rgb_ok else "PNG colour mode is not RGB.")
                add("icc_profile_png", "PASS" if icc_ok else "FAIL",
                    "PNG embeds an ICC colour profile." if icc_ok else "PNG is missing its ICC colour profile.")
                dpi_ok = bool(embedded_dpi) and all(abs(float(value) - float(dpi)) <= 1.0 for value in embedded_dpi)
                add("raster_dpi_png", "PASS" if dpi_ok else "FAIL",
                    "PNG DPI metadata matches the Manifest." if dpi_ok
                    else f"PNG DPI metadata {embedded_dpi} does not match expected {dpi}.")
                width_cm = width_px / float(dpi) * 2.54
                height_cm = height_px / float(dpi) * 2.54
                valid = (abs(width_cm - expected_width) <= tolerance_cm and
                         abs(height_cm - expected_height) <= tolerance_cm)
                add("physical_size_png", "PASS" if valid else "FAIL",
                    "PNG physical dimensions match the Manifest." if valid
                    else "PNG physical dimensions differ from the Manifest.",
                    pixel_width=width_px, pixel_height=height_px,
                    actual_width_cm=width_cm, actual_height_cm=height_cm)
                if expected_width > 0 and expected_height > 0 and style_profile_data:
                    effective_ppi = min(
                        width_px / (expected_width / 2.54),
                        height_px / (expected_height / 2.54),
                    )
                    minimum_ppi = int(
                        style_profile_data["preflight"]["publication_effective_ppi"]
                        if manifest.get("export_mode") == "publication"
                        else style_profile_data["preflight"]["minimum_effective_ppi"]
                    )
                    add("effective_ppi_png", "PASS" if effective_ppi >= minimum_ppi else "FAIL",
                        f"Effective PNG resolution is {effective_ppi:.1f} PPI (minimum {minimum_ppi}).",
                        effective_ppi=effective_ppi, minimum_ppi=minimum_ppi)
            except Exception as exc:
                add("physical_size_png", "FAIL", f"Could not inspect PNG dimensions: {exc}")
        elif extension == "tiff":
            try:
                from PIL import Image
                with Image.open(asset) as image:
                    width_px, height_px = image.size
                    compression = image.tag_v2.get(259)
                    has_icc_profile = bool(image.info.get("icc_profile"))
                    raster_mode = image.mode
                    embedded_dpi = image.info.get("dpi")
                add("icc_profile_tiff", "PASS" if has_icc_profile else "FAIL",
                    "TIFF embeds an ICC colour profile." if has_icc_profile
                    else "TIFF is missing its embedded ICC colour profile.")
                add("raster_rgb_tiff", "PASS" if raster_mode == "RGB" else "FAIL",
                    "TIFF is RGB." if raster_mode == "RGB" else f"TIFF colour mode is {raster_mode}, expected RGB.")
                dpi_ok = bool(embedded_dpi) and all(abs(float(value) - float(dpi)) <= 1.0 for value in embedded_dpi)
                add("raster_dpi_tiff", "PASS" if dpi_ok else "FAIL",
                    "TIFF DPI metadata matches the export profile." if dpi_ok
                    else f"TIFF DPI metadata {embedded_dpi} does not match expected {dpi}.")
                valid_size = (
                    abs(width_px / float(dpi) * 2.54 - expected_width) <= tolerance_cm and
                    abs(height_px / float(dpi) * 2.54 - expected_height) <= tolerance_cm
                )
                add("physical_size_tiff", "PASS" if valid_size else "FAIL",
                    "TIFF physical dimensions match the Manifest." if valid_size
                    else "TIFF physical dimensions differ from the Manifest.")
                if expected_width > 0 and expected_height > 0 and style_profile_data:
                    effective_ppi = min(
                        width_px / (expected_width / 2.54),
                        height_px / (expected_height / 2.54),
                    )
                    minimum_ppi = int(
                        style_profile_data["preflight"]["publication_effective_ppi"]
                        if manifest.get("export_mode") == "publication"
                        else style_profile_data["preflight"]["minimum_effective_ppi"]
                    )
                    add("effective_ppi_tiff", "PASS" if effective_ppi >= minimum_ppi else "FAIL",
                        f"Effective TIFF resolution is {effective_ppi:.1f} PPI (minimum {minimum_ppi}).",
                        effective_ppi=effective_ppi, minimum_ppi=minimum_ppi)
                add("tiff_lzw", "PASS" if compression == 5 else "FAIL",
                    "TIFF uses LZW compression." if compression == 5
                    else f"TIFF compression tag is {compression}; expected 5 (LZW).")
            except Exception as exc:
                add("tiff_metadata", "FAIL", f"Could not inspect TIFF metadata: {exc}")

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
