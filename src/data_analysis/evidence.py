"""Build compact, source-linked evidence packages without loading raw arrays."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Sequence

SUMMARY_FIELDS = (
    "name", "source_label", "non_empty", "missing_count", "numeric_fraction",
    "numeric_candidate", "minimum", "maximum", "mean", "sample_std",
)

def _canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))

def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


# Pure preview / detection artifacts are never part of the formal scientific
# provenance exported in an Evidence Package. They may exist in inspection
# templates or draft mappings, but must be stripped from Dataset summaries and
# again at Evidence export time (defence in depth).
PREVIEW_KEYS = frozenset({
    "data_preview",
    "header_candidates",
    "header_hierarchy_candidates",
    "numeric_limits",
    "region_review_required",
})

# Formal parameter keys that are allowed to reach an Evidence Package.
ALLOWED_PARAMETER_KEYS = frozenset({
    "region_id", "dataset_id", "sheet", "sheet_name", "source_range",
    "header_rows", "data_start_row", "column_mappings", "unit_original",
    "units", "sample_column", "condition_columns", "grouping_columns",
    "value_columns", "x_column", "y_columns", "replicate_column",
    "replicate_kind", "replicate_definition", "time_column", "cycle_column",
    "channel_column", "observation_type", "formula_policy",
    "formula_value_policy", "missing_value_policy", "merged_cell_policy",
    "forward_fill_columns", "source_worksheet_state", "reader_id",
    "reader_version", "operation_id", "analysis_run_id", "energy_column",
    "mu_column", "input_energy_unit", "analysis_energy_unit", "edge_energy_eV",
    "edge_energy_method", "edge_search_range_eV", "pre_edge_range_eV",
    "post_edge_range_eV", "initial_guess", "circuit", "weighting",
    "region_mapping", "source_artifact_ids", "source_sha256",
    "capacity_unit", "segment_column", "segments_additive", "energy_unit",
    "delimiter", "x_axis_kind", "wavelength_angstrom", "smoothing",
    "x_column", "y_column", "min_prominence", "scan_mode", "statistics",
    "mode_column", "capacity_column", "charge_labels", "discharge_labels",
    "response_variables", "group_tests", "factors", "covariates", "block_variables", "time_variables",
    "models", "comparisons", "causal_question", "experimental_unit", "assignment_unit",
})


def strip_preview_fields(value: Any) -> Any:
    """Recursively remove preview/detection-only fields from a mapping payload."""
    if isinstance(value, dict):
        return {
            key: strip_preview_fields(item)
            for key, item in value.items()
            if key not in PREVIEW_KEYS
        }
    if isinstance(value, list):
        return [strip_preview_fields(item) for item in value]
    return value


def _analysis_parameters(report: dict[str, Any]) -> dict[str, Any] | None:
    requested: dict[str, Any] | None = None
    for key in ("analysis_parameters", "parameters", "configuration"):
        value = report.get(key)
        if isinstance(value, dict):
            requested = value
            break
    if requested is not None:
        cleaned = {
            key: strip_preview_fields(item)
            for key, item in requested.items()
            if key in ALLOWED_PARAMETER_KEYS
        }
        return cleaned or None
    parameter_keys = (
        "energy_column", "mu_column", "input_energy_unit", "analysis_energy_unit",
        "edge_energy_eV", "edge_energy_method", "edge_search_range_eV",
        "pre_edge_range_eV", "post_edge_range_eV", "initial_guess", "circuit",
        "weighting",
    )
    selected = {key: report[key] for key in parameter_keys if key in report}
    return strip_preview_fields(selected) or None


def _standard_provenance(
    report: dict[str, Any],
    path: Path,
    *,
    source_hashes: list[str] | None = None,
) -> dict[str, Any]:
    source_sha256 = report.get("source_sha256")
    if source_sha256 is not None and (
        not isinstance(source_sha256, str)
        or not re.fullmatch(r"[a-fA-F0-9]{64}", source_sha256)
    ):
        raise ValueError(f"invalid source_sha256 in report: {path}")

    supplied_hashes = report.get("source_hashes")
    if source_hashes is None:
        if supplied_hashes is not None and not isinstance(supplied_hashes, list):
            raise ValueError(f"source_hashes must be an array or null: {path}")
        if isinstance(supplied_hashes, list):
            source_hashes = supplied_hashes
        elif isinstance(source_sha256, str):
            source_hashes = [source_sha256]
        else:
            source_hashes = []
    if any(
        not isinstance(value, str) or not re.fullmatch(r"[a-fA-F0-9]{64}", value)
        for value in source_hashes
    ):
        raise ValueError(f"source_hashes must contain only SHA-256 values: {path}")

    source_artifact_ids = report.get("source_artifact_ids")
    if source_artifact_ids is not None and (
        not isinstance(source_artifact_ids, list)
        or any(not isinstance(value, str) or not value for value in source_artifact_ids)
    ):
        raise ValueError(f"source_artifact_ids must be an array of non-empty strings or null: {path}")

    for field in ("dataset_id", "analysis_run_id", "operation_id"):
        value = report.get(field)
        if value is not None and (not isinstance(value, str) or not value.strip()):
            raise ValueError(f"{field} must be a non-empty string or null: {path}")

    warnings = report.get("warnings")
    limitations = report.get("limitations")
    for field, value in (("warnings", warnings), ("limitations", limitations)):
        if value is not None and (
            not isinstance(value, list)
            or any(not isinstance(item, str) for item in value)
        ):
            raise ValueError(f"{field} must be an array of strings or null: {path}")

    return {
        # Missing identifiers stay null; an explicitly supplied empty array stays empty.
        "source_artifact_ids": source_artifact_ids,
        "dataset_id": report.get("dataset_id"),
        "analysis_run_id": report.get("analysis_run_id"),
        "operation_id": report.get("operation_id"),
        "source_sha256": source_sha256,
        "source_hashes": sorted(set(source_hashes)),
        "summary_sha256": _sha256_file(path),
        "analysis_parameters": _analysis_parameters(report),
        "warnings": warnings,
        "limitations": limitations,
    }


def _load_summary(path: Path) -> dict[str, Any]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict) or not isinstance(payload.get("columns"), list):
        raise ValueError(f"not a supported dataset summary: {path}")
    dataset_id = payload.get("dataset_id")
    source_sha256 = payload.get("source_sha256")
    if not isinstance(dataset_id, str) or not dataset_id.strip():
        raise ValueError(f"dataset summary lacks a non-empty string dataset_id: {path}")
    if not isinstance(source_sha256, str) or not re.fullmatch(r"[a-fA-F0-9]{64}", source_sha256):
        raise ValueError(f"dataset summary lacks a valid source_sha256: {path}")
    return payload

def _load_battery_evidence(path: Path, max_cycles: int = 40) -> dict[str, Any]:
    report = json.loads(path.read_text(encoding="utf-8"))
    required = {"analysis_run_id", "operation_id", "source_sha256", "cycle_metrics"}
    if not isinstance(report, dict) or not required.issubset(report):
        raise ValueError(f"not a supported battery metrics report: {path}")
    if report.get("operation_id") != "battery.cycle_metrics":
        raise ValueError(f"unsupported battery operation report: {path}")
    metrics = report["cycle_metrics"]
    complete = [x for x in metrics if x.get("status") == "complete"]
    discharge = [x for x in complete if isinstance(x.get("discharge_capacity_mAh"), (int, float))]
    efficiency = [x for x in complete if isinstance(x.get("coulombic_efficiency_percent"), (int, float))]
    discharge_values = [float(x["discharge_capacity_mAh"]) for x in discharge]
    ce_values = [float(x["coulombic_efficiency_percent"]) for x in efficiency]
    first_capacity = discharge_values[0] if discharge_values else None
    last_capacity = discharge_values[-1] if discharge_values else None
    retention = (last_capacity / first_capacity * 100.0) if first_capacity not in (None, 0) and last_capacity is not None else None
    selected_indices = list(range(len(complete)))
    if len(selected_indices) > max_cycles:
        selected_indices = sorted({round(i * (len(complete) - 1) / (max_cycles - 1)) for i in range(max_cycles)}) if max_cycles > 1 else [0]
    selected = []
    for index in selected_indices:
        item = complete[index]
        cap = item.get("discharge_capacity_mAh")
        selected.append({
            "cycle_id": item.get("cycle_id"),
            "discharge_capacity_mAh": cap,
            "capacity_retention_percent": (float(cap) / first_capacity * 100.0) if isinstance(cap, (int, float)) and first_capacity not in (None, 0) else None,
            "coulombic_efficiency_percent": item.get("coulombic_efficiency_percent"),
            "energy_efficiency_percent": item.get("energy_efficiency_percent"),
            "quality_flags": item.get("quality_flags", []),
        })
    sorted_ce = sorted(ce_values)
    median_ce = None
    if sorted_ce:
        middle = len(sorted_ce) // 2
        median_ce = sorted_ce[middle] if len(sorted_ce) % 2 else (sorted_ce[middle - 1] + sorted_ce[middle]) / 2
    return {
        "analysis_run_id": report["analysis_run_id"],
        "operation_id": report["operation_id"],
        "source_artifact_ids": report.get("source_artifact_ids", []),
        "source_sha256": report["source_sha256"],
        "summary_sha256": _sha256_file(path),
        "cycle_count": report.get("cycle_count", len(metrics)),
        "complete_cycle_count": report.get("complete_cycle_count", len(complete)),
        "incomplete_cycle_count": report.get("incomplete_cycle_count", 0),
        "capacity_unit": "mAh",
        "energy_unit": "mWh",
        "first_complete_discharge_capacity_mAh": first_capacity,
        "last_complete_discharge_capacity_mAh": last_capacity,
        "capacity_retention_percent_last_vs_first": retention,
        "coulombic_efficiency_summary_percent": {
            "count": len(ce_values),
            "mean": sum(ce_values) / len(ce_values) if ce_values else None,
            "median": median_ce,
            "minimum": min(ce_values) if ce_values else None,
            "maximum": max(ce_values) if ce_values else None,
        },
        "selected_cycles": selected,
        "warnings": report.get("warnings", []),
        "limitations": report.get("limitations", []),
        "notes": [
            "Cycle sampling is deterministic and only supports compact trend inspection.",
            "Capacity retention uses the first complete cycle as denominator; verify that this is the intended baseline for the study.",
            "This summary does not establish cell-to-cell reproducibility or independent replicate count.",
        ],
        **_standard_provenance(report, path),
    }

def _load_statistics_evidence(path: Path, max_groups: int = 100) -> dict[str, Any]:
    report = json.loads(path.read_text(encoding="utf-8"))
    required = {"analysis_run_id", "operation_id", "source_sha256", "groups"}
    if not isinstance(report, dict) or not required.issubset(report):
        raise ValueError(f"not a supported statistics report: {path}")
    operation_id = report.get("operation_id")
    if operation_id not in {"statistics.descriptive", "statistics.inference"}:
        raise ValueError(f"unsupported statistics operation report: {path}")
    groups = report["groups"]
    if not isinstance(groups, list):
        raise ValueError(f"statistics groups must be an array: {path}")
    selected_indices = list(range(len(groups)))
    if len(selected_indices) > max_groups:
        selected_indices = sorted({round(i * (len(groups) - 1) / (max_groups - 1)) for i in range(max_groups)}) if max_groups > 1 else [0]
    compact_groups = []
    for index in selected_indices:
        group = groups[index]
        if not isinstance(group, dict):
            raise ValueError(f"statistics group entries must be objects: {path}")
        labels = {key: value for key, value in group.items() if key != "variables"}
        variables = []
        for item in group.get("variables", []):
            variables.append({
                "variable": item.get("variable"),
                "unit": item.get("unit"),
                "observation_level": item.get("observation_level"),
                "replicate_column": item.get("replicate_column"),
                "replicate_kind": item.get("replicate_kind"),
                "replicate_id_count": item.get("replicate_id_count"),
                "independence_assessed": item.get("independence_assessed", False),
                "statistical_unit": item.get("statistical_unit"),
                "independent_replicate_summary": item.get("independent_replicate_summary"),
            })
        compact_groups.append({**labels, "variables": variables})
    result = {
        "analysis_run_id": report["analysis_run_id"],
        "operation_id": operation_id,
        "source_artifact_ids": report.get("source_artifact_ids", []),
        "source_sha256": report["source_sha256"],
        "summary_sha256": _sha256_file(path),
        "input_row_count": report.get("input_row_count"),
        "group_count": report.get("group_count", len(groups)),
        "omitted_group_count": max(0, len(groups) - len(compact_groups)),
        "groups": compact_groups,
        "warnings": report.get("warnings", []),
        "notes": [
            "Observation-level statistics describe rows and are not automatically independent replicates.",
            "Independent replicate summaries appear only when the analysis report records an explicit independent-replicate declaration.",
            "Raw observations are not included in this evidence package.",
        ],
        **_standard_provenance(report, path),
    }
    # The v1.0.0 Statistics Report entity permits additive fields. Preserve
    # the inferential evidence verbatim rather than reducing it to group means.
    if operation_id == "statistics.inference":
        for key in ("comparisons", "group_tests", "models", "effect_estimates", "causal_report",
                    "model_diagnostics", "independent_unit", "status"):
            if key in report:
                result[key] = report[key]
    return result

def _load_xrd_evidence(path: Path, max_peaks: int = 80) -> dict[str, Any]:
    report = json.loads(path.read_text(encoding="utf-8"))
    required = {"analysis_run_id", "operation_id", "source_sha256", "peaks", "configuration"}
    if not isinstance(report, dict) or not required.issubset(report):
        raise ValueError(f"not a supported XRD peak report: {path}")
    if report.get("operation_id") != "xrd.profile":
        raise ValueError(f"unsupported XRD operation report: {path}")
    peaks = report["peaks"]
    selected = sorted(peaks, key=lambda item: item.get("intensity", 0), reverse=True)[:max_peaks]
    return {
        "analysis_run_id": report["analysis_run_id"],
        "operation_id": report["operation_id"],
        "source_sha256": report["source_sha256"],
        "summary_sha256": _sha256_file(path),
        "point_count": report.get("point_count"),
        "peak_count": report.get("peak_count", len(peaks)),
        "selected_peaks": selected,
        "omitted_peak_count": max(0, len(peaks) - len(selected)),
        "configuration": report["configuration"],
        "warnings": report.get("warnings", []),
        "limitations": report.get("limitations", []),
        "notes": [
            "Peak positions and metrics come from deterministic pointwise local-maximum screening.",
            "No phase identification or Rietveld refinement is implied.",
            "d-spacing is included only when the analysis explicitly declared a 2theta axis and wavelength.",
        ],
        **_standard_provenance(report, path),
    }

def _load_xanes_evidence(path: Path) -> dict[str, Any]:
    report = json.loads(path.read_text(encoding="utf-8"))
    required = {"analysis_run_id", "operation_id", "source_sha256", "edge_energy_eV", "edge_step",
                "pre_edge_range_eV", "post_edge_range_eV"}
    if not isinstance(report, dict) or not required.issubset(report):
        raise ValueError(f"not a supported XANES normalization report: {path}")
    if report.get("operation_id") != "xas.xanes_normalization":
        raise ValueError(f"unsupported XAS operation report: {path}")
    return {
        "analysis_run_id": report["analysis_run_id"],
        "operation_id": report["operation_id"],
        "source_sha256": report["source_sha256"],
        "summary_sha256": _sha256_file(path),
        "point_count": report.get("point_count"),
        "edge_energy_eV": report["edge_energy_eV"],
        "edge_energy_method": report.get("edge_energy_method"),
        "edge_search_range_eV": report.get("edge_search_range_eV"),
        "edge_step": report["edge_step"],
        "pre_edge_range_eV": report["pre_edge_range_eV"],
        "post_edge_range_eV": report["post_edge_range_eV"],
        "pre_edge_fit_linear": report.get("pre_edge_fit_linear"),
        "post_edge_fit_linear": report.get("post_edge_fit_linear"),
        "input_energy_unit": report.get("input_energy_unit", "eV"),
        "warnings": report.get("warnings", []),
        "limitations": report.get("limitations", []),
        "notes": [
            "Edge-jump normalization depends on the chosen fitting windows and linear fit model.",
            "Derivative-maximum edge estimates can be noise-sensitive because no smoothing is applied.",
            "Compare spectra only after checking energy calibration and consistent analysis windows.",
        ],
        **_standard_provenance(report, path),
    }

def _load_eis_evidence(path: Path) -> dict[str, Any]:
    report = json.loads(path.read_text(encoding="utf-8"))
    operation = report.get("operation_id") if isinstance(report, dict) else None
    if operation == "eis.screening_metrics":
        required = {"analysis_run_id", "source_sha256", "point_count", "frequency_min_hz", "frequency_max_hz"}
        if not required.issubset(report):
            raise ValueError(f"incomplete EIS screening metrics report: {path}")
        return {
            "analysis_run_id": report["analysis_run_id"], "operation_id": operation,
            "source_sha256": report["source_sha256"], "summary_sha256": _sha256_file(path),
            "point_count": report["point_count"], "frequency_min_hz": report["frequency_min_hz"],
            "frequency_max_hz": report["frequency_max_hz"],
            "high_frequency_point": report.get("high_frequency_point"),
            "low_frequency_point": report.get("low_frequency_point"),
            "most_negative_imaginary_point": report.get("most_negative_imaginary_point"),
            "phase_degree_range": report.get("phase_degree_range"),
            "modulus_ohm_range": report.get("modulus_ohm_range"),
            "warnings": report.get("warnings", []),
            **_standard_provenance(report, path),
        }
    if operation == "eis.equivalent_circuit_fit":
        required = {"analysis_run_id", "source_sha256", "circuit", "fitted_parameters", "rmse_complex_ohm"}
        if not required.issubset(report):
            raise ValueError(f"incomplete EIS fit report: {path}")
        return {
            "analysis_run_id": report["analysis_run_id"], "operation_id": operation,
            "source_sha256": report["source_sha256"], "summary_sha256": _sha256_file(path),
            "circuit": report["circuit"], "circuit_equation": report.get("circuit_equation"),
            "fitted_parameters": report["fitted_parameters"],
            "parameter_standard_errors_approximate": report.get("parameter_standard_errors_approximate"),
            "weighting": report.get("weighting"), "success": report.get("success"),
            "rmse_complex_ohm": report["rmse_complex_ohm"], "warnings": report.get("warnings", []),
            **_standard_provenance(report, path),
        }
    raise ValueError(f"unsupported EIS report operation: {operation!r}")

def _load_cross_modal_evidence(path: Path, max_groups: int = 60) -> dict[str, Any]:
    report = json.loads(path.read_text(encoding="utf-8"))
    required = {"cross_modal_evidence_id", "operation_id", "study_id", "manifest_sha256",
                "record_count", "group_count", "matched_group_count", "groups"}
    if not isinstance(report, dict) or not required.issubset(report):
        raise ValueError(f"not a supported cross-modal evidence report: {path}")
    if report.get("operation_id") != "evidence.cross_modal_link":
        raise ValueError(f"unsupported cross-modal operation report: {path}")
    groups = report["groups"]
    matched = [item for item in groups if item.get("cross_modal_match")]
    unmatched = [item for item in groups if not item.get("cross_modal_match")]
    selected = (matched + unmatched)[:max_groups]
    source_hashes = [report["manifest_sha256"]] + list(report.get("source_report_sha256s", []))
    return {
        "cross_modal_evidence_id": report["cross_modal_evidence_id"],
        "operation_id": report["operation_id"],
        "study_id": report["study_id"],
        "manifest_sha256": report["manifest_sha256"],
        "summary_sha256": _sha256_file(path),
        "source_hashes": sorted(set(source_hashes)),
        "record_count": report["record_count"],
        "group_count": report["group_count"],
        "matched_group_count": report["matched_group_count"],
        "unmatched_group_count": report.get("unmatched_group_count", 0),
        "omitted_group_count": max(0, len(groups) - len(selected)),
        "modality_counts": report.get("modality_counts", {}),
        "groups": selected,
        "link_policy": report.get("link_policy", []),
        "interpretation_prompt_guidance": report.get("interpretation_prompt_guidance", []),
        **_standard_provenance(report, path, source_hashes=source_hashes),
    }

def _load_dft_evidence(path: Path) -> dict[str, Any]:
    """Build a compact provenance-only view of a persisted DFT Analysis Run."""
    report = json.loads(path.read_text(encoding="utf-8"))
    required = {
        "analysis_run_id", "operation_id", "operation_version", "input_artifact_ids",
        "input_hashes", "output_artifact_ids", "output_hashes", "parameters",
        "software", "status", "warnings", "assumptions", "dft_provenance",
    }
    if not isinstance(report, dict) or not required.issubset(report):
        raise ValueError(f"not a supported DFT Analysis Run record: {path}")
    provenance = report["dft_provenance"]
    if not isinstance(provenance, dict):
        raise ValueError(f"DFT Analysis Run has no dft_provenance object: {path}")
    for artifact_id, digest in report["input_hashes"].items():
        if not isinstance(digest, str) or len(digest) != 64 or any(ch not in "0123456789abcdefABCDEF" for ch in digest):
            raise ValueError(f"invalid input hash for Artifact {artifact_id!r}: {path}")
    for artifact_id, digest in report["output_hashes"].items():
        if not isinstance(digest, str) or len(digest) != 64 or any(ch not in "0123456789abcdefABCDEF" for ch in digest):
            raise ValueError(f"invalid output hash for Artifact {artifact_id!r}: {path}")
    return {
        "analysis_run_id": report["analysis_run_id"],
        "operation_id": report["operation_id"],
        "operation_version": report["operation_version"],
        "status": report["status"],
        "input_artifact_ids": list(report["input_artifact_ids"]),
        "input_hashes": dict(report["input_hashes"]),
        "output_artifact_ids": list(report["output_artifact_ids"]),
        "output_hashes": dict(report["output_hashes"]),
        "software": dict(report["software"]),
        "parameters": dict(report["parameters"]),
        "parser_id": provenance.get("parser_id"),
        "parser_version": provenance.get("parser_version"),
        "structure_artifact_id": provenance.get("structure_artifact_id"),
        "structure_sha256": provenance.get("structure_sha256"),
        "approved_model_sha256": provenance.get("approved_model_sha256"),
        "upstream_job_reference": provenance.get("upstream_job_reference"),
        "source_locators": list(provenance.get("source_locators", [])),
        "units": dict(provenance.get("units", {})),
        "qc_status": provenance.get("qc_status", "not_assessed"),
        "job_scoped_provenance": report.get("job_scoped_provenance") or (report.get("environment") or {}).get("pipeline_job_analysis"),
        "warnings": list(report.get("warnings", [])),
        "assumptions": list(report.get("assumptions", [])),
        "summary_sha256": _sha256_file(path),
        "notes": [
            "This is a compact Analysis Run provenance record, not a scientific re-evaluation.",
            "Input Artifact hashes are preserved; raw files and numerical arrays are not embedded.",
        ],
    }

def _load_md_analysis_evidence(path: Path) -> dict[str, Any]:
    """Build a compact provenance-only view of a persisted MD Analysis Run."""
    report = json.loads(path.read_text(encoding="utf-8"))
    required = {
        "analysis_run_id", "operation_id", "operation_version", "input_artifact_ids",
        "input_hashes", "output_artifact_ids", "output_hashes", "parameters",
        "software", "status", "warnings", "md_provenance",
    }
    if not isinstance(report, dict) or not required.issubset(report):
        raise ValueError(f"not a supported MD Analysis Run record: {path}")
    provenance = report["md_provenance"]
    if not isinstance(provenance, dict):
        raise ValueError(f"MD Analysis Run has no md_provenance object: {path}")
    if report.get("qc_status", provenance.get("qc_status")) != "not_assessed":
        raise ValueError("MD evidence requires qc_status='not_assessed'; processing is not scientific QC")
    input_ids = list(report["input_artifact_ids"])
    output_ids = list(report["output_artifact_ids"])
    input_hashes = dict(report["input_hashes"])
    output_hashes = dict(report["output_hashes"])
    if set(input_ids) != set(input_hashes) or set(output_ids) != set(output_hashes):
        raise ValueError("MD Analysis Run Artifact IDs and SHA-256 maps are inconsistent")
    for label, hashes in (("input", input_hashes), ("output", output_hashes)):
        for artifact_id, digest in hashes.items():
            if not isinstance(digest, str) or len(digest) != 64 or any(ch not in "0123456789abcdefABCDEF" for ch in digest):
                raise ValueError(f"invalid {label} SHA-256 for Artifact {artifact_id!r}: {path}")
    source_metadata = report.get("metadata", provenance.get("source_metadata", {}))
    if not isinstance(source_metadata, dict):
        raise ValueError("MD Analysis Run source_metadata must be an object")
    selection = provenance.get("selections_and_atom_mapping")
    if isinstance(selection, dict):
        selection = {
            key: value for key, value in selection.items()
            if "indices_zero_based" not in key and "atom_indices" not in key
        }
    source_artifacts = provenance.get("source_artifacts", [])
    compact_sources = [
        {
            key: item.get(key)
            for key in ("artifact_id", "sha256", "format_id", "role")
            if key in item
        }
        for item in source_artifacts if isinstance(item, dict)
    ]
    compact_provenance = {
        key: provenance.get(key)
        for key in (
            "trajectory_artifact_id", "topology_mode", "topology_artifact_id",
            "parser", "analysis_library", "diffusion_fit_library", "operation_id",
            "operation_version", "units", "time_step_ps", "source_frame_time_step_ps",
            "frame_stride", "cell_dimensions_angstrom", "cell_mode", "pbc",
            "warnings", "limitations", "pipeline_task_id", "idempotency_key",
            "upstream_job_reference", "request_fingerprint", "qc_status",
        )
        if key in provenance
    }
    compact_provenance["source_artifacts"] = compact_sources
    compact_provenance["job_scoped_provenance"] = report.get("job_scoped_provenance") or source_metadata.get("pipeline_job_analysis")
    if selection is not None:
        compact_provenance["selections_and_atom_mapping"] = selection
    return {
        "analysis_run_id": report["analysis_run_id"],
        "operation_id": report["operation_id"],
        "operation_version": report["operation_version"],
        "status": report["status"],
        "input_artifact_ids": input_ids,
        "input_hashes": input_hashes,
        "output_artifact_ids": output_ids,
        "output_hashes": output_hashes,
        "parameters": dict(report["parameters"]),
        "source_metadata": dict(source_metadata),
        "software": dict(report["software"]),
        "md_provenance": compact_provenance,
        "pipeline_task_id": report.get("pipeline_task_id", provenance.get("pipeline_task_id")),
        "idempotency_key": report.get("idempotency_key", provenance.get("idempotency_key")),
        "upstream_job_reference": report.get("upstream_job_reference", provenance.get("upstream_job_reference")),
        "units": dict(provenance.get("units", {})),
        "time_step_ps": provenance.get("time_step_ps"),
        "frame_stride": provenance.get("frame_stride"),
        "cell_dimensions_angstrom": provenance.get("cell_dimensions_angstrom"),
        "cell_mode": provenance.get("cell_mode"),
        "pbc": provenance.get("pbc"),
        "topology_mode": provenance.get("topology_mode"),
        "topology_artifact_id": provenance.get("topology_artifact_id"),
        "selections_and_atom_mapping": selection,
        "qc_status": "not_assessed",
        "warnings": list(report.get("warnings", [])),
        "limitations": list(provenance.get("limitations", [])),
        "summary_sha256": _sha256_file(path),
        "notes": [
            "This is a compact provenance summary; numerical arrays, trajectories and raw source bytes are not embedded.",
            "Successful parsing/analysis does not constitute scientific quality control or interpretation.",
        ],
    }




def build_evidence_package(
    dataset_summaries: Sequence[str | Path] = (),
    *,
    battery_reports: Sequence[str | Path] = (),
    statistics_reports: Sequence[str | Path] = (),
    xrd_reports: Sequence[str | Path] = (),
    xanes_reports: Sequence[str | Path] = (),
    eis_reports: Sequence[str | Path] = (),
    cross_modal_reports: Sequence[str | Path] = (),
    dft_analysis_runs: Sequence[str | Path] = (),
    md_analysis_runs: Sequence[str | Path] = (),
    question: str | None = None,
    max_columns_per_dataset: int = 100,
    max_cycles_per_battery_report: int = 40,
    max_groups_per_statistics_report: int = 100,
    max_peaks_per_xrd_report: int = 80,
) -> dict[str, Any]:
    """Create compact source-linked evidence; large raw arrays and rows are excluded."""
    if not dataset_summaries and not battery_reports and not statistics_reports and not xrd_reports and not xanes_reports and not eis_reports and not cross_modal_reports and not dft_analysis_runs and not md_analysis_runs:
        raise ValueError("provide at least one dataset, battery, statistics, XRD, XANES, EIS, cross-modal, DFT or MD report")
    if max_cycles_per_battery_report < 1 or max_groups_per_statistics_report < 1 or max_peaks_per_xrd_report < 1:
        raise ValueError("evidence sampling limits must be positive")
    if max_columns_per_dataset < 1:
        raise ValueError("max_columns_per_dataset must be positive")

    datasets: list[dict[str, Any]] = []
    compact_battery_reports: list[dict[str, Any]] = []
    compact_statistics_reports: list[dict[str, Any]] = []
    compact_xrd_reports: list[dict[str, Any]] = []
    compact_xanes_reports: list[dict[str, Any]] = []
    compact_eis_reports: list[dict[str, Any]] = []
    compact_cross_modal_reports: list[dict[str, Any]] = []
    compact_dft_reports: list[dict[str, Any]] = []
    compact_md_reports: list[dict[str, Any]] = []
    source_hashes: list[str] = []
    for supplied in dataset_summaries:
        path = Path(supplied).expanduser().resolve()
        summary = _load_summary(path)
        source_hashes.append(str(summary["source_sha256"]))
        columns = summary["columns"]
        compact_columns = [
            {key: column.get(key) for key in SUMMARY_FIELDS if key in column}
            for column in columns[:max_columns_per_dataset]
            if isinstance(column, dict)
        ]
        datasets.append({
            "dataset_id": summary["dataset_id"],
            "source_artifact_ids": summary.get("source_artifact_ids", []),
            "source_sha256": summary["source_sha256"],
            "summary_sha256": _sha256_file(path),
            "source_name": Path(summary.get("source_path", "")).name or None,
            "row_count": summary.get("row_count"),
            "delimiter": summary.get("delimiter"),
            "encoding": summary.get("encoding"),
            "has_header": summary.get("has_header"),
            "decimal_comma_candidate": summary.get("decimal_comma_candidate"),
            "decimal_comma_applied": summary.get("decimal_comma_applied", False),
            "columns": compact_columns,
            "column_count": len(columns),
            "omitted_column_count": max(0, len(columns) - len(compact_columns)),
            "irregular_row_count": summary.get("irregular_row_count", 0),
            "irregular_rows_sample": summary.get("irregular_rows_sample", [])[:50],
            "warnings": summary.get("warnings", []),
            "notes": [
                "Column summaries are parser screening statistics, not scientific QC or hypothesis tests.",
                "Raw rows and large numerical arrays are intentionally omitted from this evidence package.",
            ],
            **_standard_provenance(summary, path),
        })

    for supplied in battery_reports:
        path = Path(supplied).expanduser().resolve()
        compact_battery_reports.append(_load_battery_evidence(path, max_cycles_per_battery_report))
    for supplied in statistics_reports:
        path = Path(supplied).expanduser().resolve()
        compact_statistics_reports.append(_load_statistics_evidence(path, max_groups_per_statistics_report))
    for supplied in xrd_reports:
        path = Path(supplied).expanduser().resolve()
        compact_xrd_reports.append(_load_xrd_evidence(path, max_peaks_per_xrd_report))
    for supplied in xanes_reports:
        path = Path(supplied).expanduser().resolve()
        compact_xanes_reports.append(_load_xanes_evidence(path))
    for supplied in eis_reports:
        path = Path(supplied).expanduser().resolve()
        compact_eis_reports.append(_load_eis_evidence(path))
    for supplied in cross_modal_reports:
        path = Path(supplied).expanduser().resolve()
        compact_cross_modal_reports.append(_load_cross_modal_evidence(path))
    for supplied in dft_analysis_runs:
        path = Path(supplied).expanduser().resolve()
        compact_dft_reports.append(_load_dft_evidence(path))
    for supplied in md_analysis_runs:
        path = Path(supplied).expanduser().resolve()
        compact_md_reports.append(_load_md_analysis_evidence(path))

    identity = {
        "schema_version": "1.1.0",
        "contract_id": "scientific-evidence-export",
        "contract_version": "1.1.0",
        "source_system": "Data_analysis",
        "question": question,
        "source_hashes": sorted(source_hashes + [item["source_sha256"] for item in compact_battery_reports] + [item["source_sha256"] for item in compact_statistics_reports] + [item["source_sha256"] for item in compact_xrd_reports] + [item["source_sha256"] for item in compact_xanes_reports] + [item["source_sha256"] for item in compact_eis_reports] + [source_hash for item in compact_cross_modal_reports for source_hash in item["source_hashes"]]),
        "summary_hashes": sorted([item["summary_sha256"] for item in datasets] + [item["summary_sha256"] for item in compact_battery_reports] + [item["summary_sha256"] for item in compact_statistics_reports] + [item["summary_sha256"] for item in compact_xrd_reports] + [item["summary_sha256"] for item in compact_xanes_reports] + [item["summary_sha256"] for item in compact_eis_reports] + [item["summary_sha256"] for item in compact_cross_modal_reports]),
        "dataset_ids": sorted(item["dataset_id"] for item in datasets),
        "battery_analysis_ids": sorted(item["analysis_run_id"] for item in compact_battery_reports),
        "statistics_analysis_ids": sorted(item["analysis_run_id"] for item in compact_statistics_reports),
        "xrd_analysis_ids": sorted(item["analysis_run_id"] for item in compact_xrd_reports),
        "xanes_analysis_ids": sorted(item["analysis_run_id"] for item in compact_xanes_reports),
        "eis_analysis_ids": sorted(item["analysis_run_id"] for item in compact_eis_reports),
        "cross_modal_evidence_ids": sorted(item["cross_modal_evidence_id"] for item in compact_cross_modal_reports),
        "max_columns_per_dataset": max_columns_per_dataset,
        "max_cycles_per_battery_report": max_cycles_per_battery_report,
        "max_groups_per_statistics_report": max_groups_per_statistics_report,
        "max_peaks_per_xrd_report": max_peaks_per_xrd_report,
        "dft_analysis_ids": sorted(item["analysis_run_id"] for item in compact_dft_reports),
        "md_analysis_ids": sorted(item["analysis_run_id"] for item in compact_md_reports),
    }
    identity["source_hashes"] = sorted(identity["source_hashes"] + [digest for item in compact_dft_reports for digest in list(item["input_hashes"].values()) + list(item["output_hashes"].values())] + [digest for item in compact_md_reports for digest in list(item["input_hashes"].values()) + list(item["output_hashes"].values())])
    identity["summary_hashes"] = sorted(identity["summary_hashes"] + [item["summary_sha256"] for item in compact_dft_reports + compact_md_reports])
    package_id = "EV-" + hashlib.sha256(_canonical(identity).encode("utf-8")).hexdigest()[:16]
    return {
        "schema_version": "1.1.0",
        "contract_id": "scientific-evidence-export",
        "contract_version": "1.1.0",
        "source_system": "Data_analysis",
        "evidence_package_id": package_id,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "question": question,
        "dataset_count": len(datasets),
        "datasets": datasets,
        "battery_report_count": len(compact_battery_reports),
        "battery_reports": compact_battery_reports,
        "statistics_report_count": len(compact_statistics_reports),
        "statistics_reports": compact_statistics_reports,
        "xrd_report_count": len(compact_xrd_reports),
        "xrd_reports": compact_xrd_reports,
        "xanes_report_count": len(compact_xanes_reports),
        "xanes_reports": compact_xanes_reports,
        "eis_report_count": len(compact_eis_reports),
        "eis_reports": compact_eis_reports,
        "cross_modal_report_count": len(compact_cross_modal_reports),
        "cross_modal_reports": compact_cross_modal_reports,
        "dft_report_count": len(compact_dft_reports),
        "dft_reports": compact_dft_reports,
        "md_analysis_run_count": len(compact_md_reports),
        "md_analysis_runs": compact_md_reports,
        "interpretation_rules": [
            "Separate source observations from script-derived statistics and scientific interpretation.",
            "Do not infer units, sample identity, independent replicates or experimental conditions from filenames.",
            "Do not interpret parse success as data-quality acceptance.",
            "State uncertainty and unresolved metadata before proposing explanations.",
        ],
        "omission_policy": "No raw rows, complete spectra, image pixels, trajectories, model checkpoints or large arrays are embedded.",
    }

def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset-json", action="append", default=[], type=Path,
                        help="parser-generated dataset.json; may be repeated")
    parser.add_argument("--battery-json", action="append", default=[], type=Path,
                        help="da-battery-metrics battery_metrics.json; may be repeated")
    parser.add_argument("--statistics-json", action="append", default=[], type=Path,
                        help="da-describe statistics_summary.json; may be repeated")
    parser.add_argument("--xrd-json", action="append", default=[], type=Path,
                        help="da-xrd peaks xrd_peak_report.json; may be repeated")
    parser.add_argument("--xanes-json", action="append", default=[], type=Path,
                        help="da-xas normalize xanes_normalization.json; may be repeated")
    parser.add_argument("--eis-json", action="append", default=[], type=Path,
                        help="da-eis metrics or fit report JSON; may be repeated")
    parser.add_argument("--cross-modal-json", action="append", default=[], type=Path,
                        help="da-crossmodal cross_modal_evidence.json; may be repeated")
    parser.add_argument("--dft-run-json", action="append", default=[], type=Path,
                        help="persisted DFT Analysis Run JSON; may be repeated")
    parser.add_argument("--md-run-json", action="append", default=[], type=Path,
                        help="persisted MD Analysis Run JSON; may be repeated")
    parser.add_argument("--question")
    parser.add_argument("--max-columns-per-dataset", type=int, default=100)
    parser.add_argument("--max-cycles-per-battery-report", type=int, default=40)
    parser.add_argument("--max-groups-per-statistics-report", type=int, default=100)
    parser.add_argument("--max-peaks-per-xrd-report", type=int, default=80)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    if not any([args.dataset_json, args.battery_json, args.statistics_json, args.xrd_json, args.xanes_json, args.eis_json, args.cross_modal_json, args.dft_run_json, args.md_run_json]):
        parser.error("provide at least one data, battery, statistics, XRD, XANES, EIS, cross-modal, DFT or MD report")
    package = build_evidence_package(
        args.dataset_json,
        battery_reports=args.battery_json,
        statistics_reports=args.statistics_json,
        xrd_reports=args.xrd_json,
        xanes_reports=args.xanes_json,
        eis_reports=args.eis_json,
        cross_modal_reports=args.cross_modal_json,
        dft_analysis_runs=args.dft_run_json,
        md_analysis_runs=args.md_run_json,
        question=args.question,
        max_columns_per_dataset=args.max_columns_per_dataset,
        max_cycles_per_battery_report=args.max_cycles_per_battery_report,
        max_groups_per_statistics_report=args.max_groups_per_statistics_report,
        max_peaks_per_xrd_report=args.max_peaks_per_xrd_report,
    )
    output = args.output.expanduser().resolve()
    if output.exists():
        parser.error("refusing to overwrite an existing evidence package")
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_name(output.name + ".tmp")
    temporary.write_text(json.dumps(package, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(output)
    print(json.dumps({
        "evidence_package_id": package["evidence_package_id"],
        "dataset_count": package["dataset_count"],
        "output": str(output),
    }, ensure_ascii=False, indent=2))
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
