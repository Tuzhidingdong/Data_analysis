from __future__ import annotations
import json
from pathlib import Path
import pytest
from data_analysis.crossmodal import build_cross_modal_evidence

def _report(path: Path, operation: str, **fields):
    data = {"analysis_run_id": operation.upper() + "-01", "operation_id": operation,
            "source_sha256": "a" * 64, **fields}
    path.write_text(json.dumps(data), encoding="utf-8")

def test_cross_modal_links_only_explicit_sample_condition_and_replicate(tmp_path: Path):
    reports = tmp_path / "reports"
    reports.mkdir()
    _report(reports / "xrd.json", "xrd.profile",
            point_count=50, peak_count=1, configuration={},
            peaks=[{"x_position":20.0,"intensity":100.0}], warnings=[], limitations=[])
    _report(reports / "xanes.json", "xas.xanes_normalization",
            edge_energy_eV=7112.0, edge_step=1.2,
            pre_edge_range_eV=[7080,7100], post_edge_range_eV=[7140,7160],
            point_count=100, warnings=[], limitations=[])
    _report(reports / "eis.json", "eis.screening_metrics",
            point_count=20, frequency_min_hz=0.1, frequency_max_hz=100000,
            high_frequency_point={"z_real_ohm":3.0}, low_frequency_point={"z_real_ohm":10.0},
            most_negative_imaginary_point={"frequency_hz":100}, warnings=[])
    manifest = tmp_path / "study.json"
    manifest.write_text(json.dumps({
        "schema_version":"1.0.0","study_id":"Zn-cell-study",
        "records":[
            {"record_id":"r1","modality":"xrd","report_path":"reports/xrd.json","sample_id":"S1","condition_id":"cycled","replicate_id":"R1"},
            {"record_id":"r2","modality":"xanes","report_path":"reports/xanes.json","sample_id":"S1","condition_id":"cycled","replicate_id":"R1"},
            {"record_id":"r3","modality":"eis","report_path":"reports/eis.json","sample_id":"S1","condition_id":"cycled","replicate_id":"R2"},
            {"record_id":"r4","modality":"xrd","report_path":"reports/xrd.json","sample_id":"S1","condition_id":"pristine","replicate_id":"R1"}
        ]
    }), encoding="utf-8")
    result = build_cross_modal_evidence(manifest)
    assert result["record_count"] == 4
    assert result["group_count"] == 3
    assert result["matched_group_count"] == 1
    matched = next(item for item in result["groups"] if item["cross_modal_match"])
    assert matched["sample_id"] == "S1"
    assert matched["condition_id"] == "cycled"
    assert matched["replicate_id"] == "R1"
    assert matched["modalities_present"] == ["xanes", "xrd"]

def test_missing_replicate_id_is_never_labelled_as_aligned(tmp_path: Path):
    report_dir = tmp_path / "reports"
    report_dir.mkdir()
    _report(report_dir / "xrd.json", "xrd.profile",
            point_count=3, peak_count=0, configuration={}, peaks=[], warnings=[], limitations=[])
    _report(report_dir / "xanes.json", "xas.xanes_normalization",
            edge_energy_eV=10.0, edge_step=1.0, pre_edge_range_eV=[1,2],
            post_edge_range_eV=[4,5], point_count=6, warnings=[], limitations=[])
    manifest = tmp_path / "study.json"
    manifest.write_text(json.dumps({"study_id":"study","records":[
        {"record_id":"x1","modality":"xrd","report_path":"reports/xrd.json","sample_id":"S1","condition_id":"A"},
        {"record_id":"x2","modality":"xanes","report_path":"reports/xanes.json","sample_id":"S1","condition_id":"A"}
    ]}), encoding="utf-8")
    result = build_cross_modal_evidence(manifest)
    group = result["groups"][0]
    assert group["cross_modal_match"] is True
    assert group["replicate_alignment_asserted"] is False
    assert "not supplied" in group["replicate_note"]

def test_cross_modal_rejects_path_escape_and_duplicate_record_ids(tmp_path: Path):
    reports = tmp_path / "reports"
    reports.mkdir()
    _report(reports / "xrd.json", "xrd.profile",
            point_count=3, peak_count=0, configuration={}, peaks=[], warnings=[], limitations=[])
    outside = tmp_path.parent / "outside.json"
    _report(outside, "xrd.profile", point_count=3, peak_count=0, configuration={}, peaks=[], warnings=[], limitations=[])
    manifest = tmp_path / "study.json"
    manifest.write_text(json.dumps({"study_id":"study","records":[
        {"record_id":"x1","modality":"xrd","report_path":"../outside.json","sample_id":"S1","condition_id":"A"}
    ]}), encoding="utf-8")
    with pytest.raises(ValueError, match="escape"):
        build_cross_modal_evidence(manifest)
    manifest.write_text(json.dumps({"study_id":"study","records":[
        {"record_id":"x1","modality":"xrd","report_path":"reports/xrd.json","sample_id":"S1","condition_id":"A"},
        {"record_id":"x1","modality":"xrd","report_path":"reports/xrd.json","sample_id":"S1","condition_id":"A"}
    ]}), encoding="utf-8")
    with pytest.raises(ValueError, match="unique"):
        build_cross_modal_evidence(manifest)
