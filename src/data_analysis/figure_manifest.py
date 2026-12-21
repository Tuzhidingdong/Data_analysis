"""Hash-backed figure provenance and compact Agent-facing summaries."""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import platform
from pathlib import Path
from typing import Any


def sha256_file(path: str | Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def write_json_atomic(path: str | Path, payload: dict[str, Any]) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_suffix(target.suffix + ".tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
                          encoding="utf-8")
    temporary.replace(target)
    return target


def build_figure_manifest(
    *,
    figure_id: str,
    operation_id: str,
    operation_version: str,
    source_path: str | Path,
    dataset_id: str,
    analysis_run_id: str,
    plot_plan: dict[str, Any],
    axis_metadata: list[dict[str, Any]],
    style_profile: dict[str, Any],
    style_profile_path: str | Path,
    figure_size_cm: tuple[float, float],
    export_mode: str,
    outputs: dict[str, dict[str, Any]],
    preflight_report: dict[str, Any],
    font_info: dict[str, str],
    warnings: list[str] | None = None,
    assumptions: list[str] | None = None,
) -> dict[str, Any]:
    source = Path(source_path)
    from .figure_labels import normalize_axis_metadata
    normalized_axes = normalize_axis_metadata(axis_metadata)
    output_records = {}
    for extension, record in outputs.items():
        output_path = Path(record["path"])
        output_records[extension] = {
            "path": str(output_path),
            "sha256": sha256_file(output_path),
            "dpi": record.get("dpi"),
            "bytes": output_path.stat().st_size,
        }
    profile_path = Path(style_profile_path)
    import matplotlib
    return {
        "schema_version": "1.0.0",
        "figure_id": figure_id,
        "operation_id": operation_id,
        "operation_version": operation_version,
        "dataset_id": dataset_id,
        "analysis_run_id": analysis_run_id,
        "source_artifacts": [{
            "artifact_id": dataset_id,
            "path": str(source),
            "sha256": sha256_file(source),
        }],
        "plot_plan": plot_plan,
        "axes": normalized_axes,
        "style_profile": {
            "profile_id": style_profile["profile_id"],
            "profile_version": style_profile["profile_version"],
            "path": str(profile_path),
            "sha256": sha256_file(profile_path),
        },
        "physical_canvas": {
            "width_cm": float(figure_size_cm[0]),
            "height_cm": float(figure_size_cm[1]),
            "bbox_inches": None,
            "layout_engine": style_profile["rendering"]["layout_engine"],
        },
        "typography": {
            "requested_font": font_info.get("requested_font"),
            "resolved_font": font_info.get("resolved_font"),
            "font_path": font_info.get("font_path"),
            "body_pt": style_profile["typography"]["body_pt"],
            "tick_pt": style_profile["typography"]["tick_pt"],
            "legend_pt": style_profile["typography"]["legend_pt"],
            "mathtext_fontset": "custom",
            "svg_fonttype": style_profile["rendering"]["svg_fonttype"],
        },
        "export_mode": export_mode,
        "outputs": output_records,
        "preflight": {
            "status": preflight_report["status"],
            "report_file": "preflight_report.json",
            "warning_count": preflight_report["summary"]["warning_count"],
            "failure_count": preflight_report["summary"]["failure_count"],
        },
        "software": {
            "python": platform.python_version(),
            "matplotlib": matplotlib.__version__,
        },
        "warnings": list(warnings or []),
        "assumptions": list(assumptions or []),
        "created_at": datetime.now(timezone.utc).isoformat(),
    }


def compact_figure_summary(
    figure_id: str,
    preview_path: str | Path,
    manifest_path: str | Path,
    preflight_path: str | Path,
    preflight_report: dict[str, Any],
) -> dict[str, Any]:
    """Return only Agent-useful deltas; full reports remain on disk."""
    issues = [
        {"id": item["id"], "status": item["status"], "message": item["message"]}
        for item in preflight_report.get("issues", [])
    ]
    return {
        "figure_id": figure_id,
        "status": preflight_report["status"],
        "preview_path": str(preview_path),
        "manifest_path": str(manifest_path),
        "preflight_report_path": str(preflight_path),
        "issues": issues,
    }


from .figure_table_contract import (
    build_figure_contract_entry,
    export_figure_table_contract,
    format_shared_metric,
)

__all__ = [
    "sha256_file",
    "write_json_atomic",
    "build_figure_manifest",
    "compact_figure_summary",
    "build_figure_contract_entry",
    "export_figure_table_contract",
    "format_shared_metric",
]
