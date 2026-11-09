from __future__ import annotations

import json
from pathlib import Path

from data_analysis.core.workflow_cli import run_workflow_spec


def _write_report(path: Path, operation: str, **fields) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({
        "analysis_run_id": f"{operation}-run",
        "operation_id": operation,
        "source_sha256": "a" * 64,
        **fields,
    }), encoding="utf-8")


def test_cross_modal_link_runs_as_a_workflow_operation(tmp_path: Path):
    project = tmp_path / "project"
    reports = project / "reports"
    _write_report(
        reports / "xrd.json", "xrd.profile",
        point_count=50, peak_count=1, configuration={},
        peaks=[{"x_position": 20.0, "intensity": 100.0}],
        warnings=[], limitations=[],
    )
    _write_report(
        reports / "xanes.json", "xas.xanes_normalization",
        edge_energy_eV=7112.0, edge_step=1.2,
        pre_edge_range_eV=[7080, 7100], post_edge_range_eV=[7140, 7160],
        point_count=100, warnings=[], limitations=[],
    )
    manifest = project / "study_manifest.json"
    manifest.write_text(json.dumps({
        "schema_version": "1.0.0",
        "study_id": "workflow-study",
        "records": [
            {"record_id": "xrd-1", "modality": "xrd", "report_path": "reports/xrd.json",
             "sample_id": "S1", "condition_id": "cycled", "replicate_id": "R1"},
            {"record_id": "xanes-1", "modality": "xanes", "report_path": "reports/xanes.json",
             "sample_id": "S1", "condition_id": "cycled", "replicate_id": "R1"},
        ],
    }), encoding="utf-8")
    workflow = project / "cross_modal_workflow.json"
    workflow.write_text(json.dumps({
        "schema_version": "1.0.0",
        "workflow_id": "cross-modal-evidence",
        "tasks": [{
            "task_id": "link-modalities",
            "handler_id": "analysis.run",
            "config": {
                "operation_id": "evidence.cross_modal_link",
                "source": "study_manifest.json",
            },
        }],
    }), encoding="utf-8")

    result = run_workflow_spec(project, workflow, "cross-modal-001")

    assert result["summary"]["status"] == "succeeded"
    report_path = project / "data" / "derived" / "workflows" / "cross-modal-001" / "link-modalities" / "cross_modal_evidence.json"
    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert report["matched_group_count"] == 1
    assert report["groups"][0]["modalities_present"] == ["xanes", "xrd"]
    assert report["groups"][0]["replicate_alignment_asserted"] is True
    assert report["operation_id"] == "evidence.cross_modal_link"
    original_report_hash = report["groups"][0]["records"][0]["report_sha256"]

    # A report change must invalidate the cross-modal task even when the manifest is unchanged.
    xrd_path = reports / "xrd.json"
    changed_xrd = json.loads(xrd_path.read_text(encoding="utf-8"))
    changed_xrd["peaks"][0]["intensity"] = 125.0
    xrd_path.write_text(json.dumps(changed_xrd), encoding="utf-8")
    resumed = run_workflow_spec(project, workflow, "cross-modal-001", resume=True)
    assert resumed["summary"]["status"] == "succeeded"
    refreshed = json.loads(report_path.read_text(encoding="utf-8"))
    refreshed_hash = next(
        item["report_sha256"]
        for item in refreshed["groups"][0]["records"]
        if item["record_id"] == "xrd-1"
    )
    assert refreshed_hash != original_report_hash
