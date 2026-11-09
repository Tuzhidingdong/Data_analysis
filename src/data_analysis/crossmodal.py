"""Build explicit sample/condition-linked evidence across scientific modalities."""
from __future__ import annotations

import argparse
import hashlib
import json
from collections import OrderedDict
from pathlib import Path
from typing import Any

from .evidence import (
    _load_battery_evidence,
    _load_statistics_evidence,
    _load_xanes_evidence,
    _load_xrd_evidence,
    _sha256_file,
)

def _canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))

def _load_eis_summary(path: Path) -> dict[str, Any]:
    report = json.loads(path.read_text(encoding="utf-8"))
    operation = report.get("operation_id") if isinstance(report, dict) else None
    if operation == "eis.screening_metrics":
        required = {"analysis_run_id", "source_sha256", "point_count", "frequency_min_hz", "frequency_max_hz"}
        if not required.issubset(report):
            raise ValueError(f"incomplete EIS metrics report: {path}")
        return {
            "analysis_run_id": report["analysis_run_id"], "operation_id": operation,
            "source_sha256": report["source_sha256"], "summary_sha256": _sha256_file(path),
            "point_count": report["point_count"], "frequency_min_hz": report["frequency_min_hz"],
            "frequency_max_hz": report["frequency_max_hz"],
            "high_frequency_point": report.get("high_frequency_point"),
            "low_frequency_point": report.get("low_frequency_point"),
            "most_negative_imaginary_point": report.get("most_negative_imaginary_point"),
            "phase_degree_range": report.get("phase_degree_range"),
            "warnings": report.get("warnings", []),
        }
    if operation == "eis.equivalent_circuit_fit":
        required = {"analysis_run_id", "source_sha256", "circuit", "fitted_parameters", "rmse_complex_ohm"}
        if not required.issubset(report):
            raise ValueError(f"incomplete EIS fit report: {path}")
        return {
            "analysis_run_id": report["analysis_run_id"], "operation_id": operation,
            "source_sha256": report["source_sha256"], "summary_sha256": _sha256_file(path),
            "circuit": report["circuit"], "fitted_parameters": report["fitted_parameters"],
            "success": report.get("success"), "rmse_complex_ohm": report["rmse_complex_ohm"],
            "warnings": report.get("warnings", []),
        }
    raise ValueError(f"EIS modality requires a metrics or equivalent-circuit report, got {operation!r}")

def _summary_for(modality: str, path: Path) -> dict[str, Any]:
    if modality == "xrd":
        return _load_xrd_evidence(path, max_peaks=30)
    if modality == "xanes":
        return _load_xanes_evidence(path)
    if modality == "eis":
        return _load_eis_summary(path)
    if modality == "statistics":
        return _load_statistics_evidence(path, max_groups=30)
    if modality == "battery":
        return _load_battery_evidence(path, max_cycles=30)
    raise ValueError(f"unsupported modality: {modality}")

def build_cross_modal_evidence(manifest_path: str | Path) -> dict[str, Any]:
    """Link report summaries only by manifest-supplied sample/condition/replicate IDs.

    Report paths are relative to the manifest directory and may not escape it.
    Missing replicate IDs remain explicitly unaligned; they are not treated as
    independent or matched replicate observations.
    """
    manifest_file = Path(manifest_path).expanduser().resolve()
    if not manifest_file.is_file():
        raise FileNotFoundError(manifest_file)
    manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
    if not isinstance(manifest, dict) or not isinstance(manifest.get("records"), list):
        raise ValueError("manifest must be a JSON object containing a records array")
    study_id = manifest.get("study_id")
    if not isinstance(study_id, str) or not study_id.strip():
        raise ValueError("manifest requires a non-empty study_id")
    records = manifest["records"]
    if not records:
        raise ValueError("manifest records must not be empty")

    seen_ids: set[str] = set()
    groups: OrderedDict[tuple[str, str, str | None], list[dict[str, Any]]] = OrderedDict()
    source_report_hashes: list[str] = []
    modality_counts: dict[str, int] = {}
    base = manifest_file.parent.resolve()

    for index, record in enumerate(records):
        if not isinstance(record, dict):
            raise ValueError(f"manifest record {index} must be an object")
        record_id = record.get("record_id")
        modality = record.get("modality")
        sample_id = record.get("sample_id")
        condition_id = record.get("condition_id")
        report_path_value = record.get("report_path")
        replicate_id = record.get("replicate_id")
        if not isinstance(record_id, str) or not record_id.strip() or record_id in seen_ids:
            raise ValueError(f"manifest record {index} needs a unique non-empty record_id")
        seen_ids.add(record_id)
        if modality not in {"xrd", "xanes", "eis", "statistics", "battery"}:
            raise ValueError(f"record {record_id}: unsupported modality {modality!r}")
        if not isinstance(sample_id, str) or not sample_id.strip():
            raise ValueError(f"record {record_id}: sample_id must be explicit and non-empty")
        if not isinstance(condition_id, str) or not condition_id.strip():
            raise ValueError(f"record {record_id}: condition_id must be explicit and non-empty")
        if replicate_id is not None and (not isinstance(replicate_id, str) or not replicate_id.strip()):
            raise ValueError(f"record {record_id}: replicate_id must be null or a non-empty string")
        if not isinstance(report_path_value, str) or not report_path_value.strip():
            raise ValueError(f"record {record_id}: report_path must be non-empty and relative to the manifest")
        report_path = (base / report_path_value).resolve()
        if not report_path.is_relative_to(base):
            raise ValueError(f"record {record_id}: report_path may not escape the manifest directory")
        if not report_path.is_file():
            raise FileNotFoundError(f"record {record_id}: report not found: {report_path}")

        report_hash = _sha256_file(report_path)
        summary = _summary_for(modality, report_path)
        source_hash = summary.get("source_sha256")
        if not isinstance(source_hash, str) or len(source_hash) != 64:
            raise ValueError(f"record {record_id}: report does not contain a source SHA-256")
        source_report_hashes.append(report_hash)
        modality_counts[modality] = modality_counts.get(modality, 0) + 1

        key = (sample_id.strip(), condition_id.strip(), replicate_id.strip() if replicate_id else None)
        groups.setdefault(key, []).append({
            "record_id": record_id,
            "modality": modality,
            "report_path": report_path_value,
            "analysis_run_id": summary.get("analysis_run_id"),
            "operation_id": summary.get("operation_id"),
            "source_sha256": source_hash,
            "report_sha256": report_hash,
            "summary": summary,
        })

    linked_groups = []
    for (sample_id, condition_id, replicate_id), grouped_records in groups.items():
        modalities = sorted({item["modality"] for item in grouped_records})
        linked_groups.append({
            "sample_id": sample_id,
            "condition_id": condition_id,
            "replicate_id": replicate_id,
            "replicate_alignment_asserted": replicate_id is not None,
            "replicate_note": (
                "Replicate identity was explicitly supplied and matched."
                if replicate_id is not None else
                "Replicate identity was not supplied; association is at sample/condition level only."
            ),
            "modality_count": len(modalities),
            "modalities_present": modalities,
            "cross_modal_match": len(modalities) >= 2,
            "records": grouped_records,
        })
    linked_groups.sort(key=lambda item: (
        item["sample_id"], item["condition_id"], item["replicate_id"] or ""
    ))
    matched_groups = [item for item in linked_groups if item["cross_modal_match"]]
    manifest_hash = _sha256_file(manifest_file)
    identity = {
        "schema_version": "1.0.0",
        "study_id": study_id,
        "manifest_sha256": manifest_hash,
        "report_sha256s": sorted(source_report_hashes),
        "group_keys": sorted(
            [[item["sample_id"], item["condition_id"], item["replicate_id"]] for item in linked_groups],
            key=lambda item: (item[0], item[1], item[2] or ""),
        ),
    }
    cross_modal_id = "XMOD-" + hashlib.sha256(_canonical(identity).encode("utf-8")).hexdigest()[:16]
    return {
        "schema_version": "1.0.0",
        "cross_modal_evidence_id": cross_modal_id,
        "operation_id": "evidence.cross_modal_link",
        "study_id": study_id,
        "manifest_path": str(manifest_file),
        "manifest_sha256": manifest_hash,
        "record_count": len(records),
        "group_count": len(linked_groups),
        "matched_group_count": len(matched_groups),
        "unmatched_group_count": len(linked_groups) - len(matched_groups),
        "modality_counts": modality_counts,
        "groups": linked_groups,
        "source_report_sha256s": sorted(source_report_hashes),
        "link_policy": [
            "Records are linked only by the explicit sample_id, condition_id and replicate_id fields in the manifest.",
            "No sample, condition or replicate identity is inferred from file paths, filenames or numerical similarity.",
            "A missing replicate_id means replicate alignment is not asserted.",
            "A cross-modal match is an evidence association, not proof of causality, physical coupling or independent replication.",
            "This operation performs no automatic cross-sample correlation or hypothesis testing.",
        ],
        "interpretation_prompt_guidance": [
            "Compare linked modalities within declared sample/condition groups first.",
            "Distinguish within-sample association from across-sample trends.",
            "Do not pool observations across unmatched replicate IDs.",
            "Discuss agreement, disagreement, uncertainty and alternative explanations; do not imply causation from co-occurrence.",
        ],
        "status": "completed",
    }

def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    result = build_cross_modal_evidence(args.manifest)
    output = args.output.expanduser().resolve()
    if output.exists():
        parser.error("refusing to overwrite existing cross-modal evidence")
    if any(part.casefold() in {"raw", "original_received"} for part in output.parts):
        parser.error("cross-modal evidence must be written outside raw/original_received")
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_name(output.name + ".tmp")
    temporary.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(output)
    print(json.dumps({
        "cross_modal_evidence_id": result["cross_modal_evidence_id"],
        "group_count": result["group_count"],
        "matched_group_count": result["matched_group_count"],
        "output": str(output),
    }, ensure_ascii=False, indent=2))
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
