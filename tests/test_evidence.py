from __future__ import annotations

import json
from pathlib import Path

import pytest

from data_analysis.evidence import build_evidence_package

def _summary(path: Path, dataset_id: str, source_hash: str):
    path.write_text(json.dumps({
        "dataset_id": dataset_id,
        "source_path": "/private/project/input.csv",
        "source_sha256": source_hash,
        "row_count": 4,
        "delimiter": ",",
        "has_header": True,
        "columns": [
            {"name": "potential_V", "non_empty": 4, "missing_count": 0, "numeric_fraction": 1.0,
             "numeric_candidate": True, "minimum": 0.1, "maximum": 0.4, "mean": 0.25, "sample_std": 0.1}
        ],
        "warnings": []
    }), encoding="utf-8")

def test_evidence_package_omits_raw_rows_and_keeps_source_hash(tmp_path: Path):
    summary = tmp_path / "dataset.json"
    _summary(summary, "DS-1", "a" * 64)
    package = build_evidence_package([summary], question="Compare the trend")
    assert package["dataset_count"] == 1
    dataset = package["datasets"][0]
    assert dataset["source_sha256"] == "a" * 64
    assert dataset["columns"][0]["mean"] == 0.25
    assert "rows" not in dataset
    assert "table.csv" not in json.dumps(package)

def test_evidence_package_limits_columns_and_is_stably_identified(tmp_path: Path):
    summary = tmp_path / "dataset.json"
    _summary(summary, "DS-2", "b" * 64)
    payload = json.loads(summary.read_text(encoding="utf-8"))
    payload["columns"] = payload["columns"] * 5
    summary.write_text(json.dumps(payload), encoding="utf-8")
    first = build_evidence_package([summary], question="Q", max_columns_per_dataset=2)
    second = build_evidence_package([summary], question="Q", max_columns_per_dataset=2)
    assert first["evidence_package_id"] == second["evidence_package_id"]
    assert first["datasets"][0]["column_count"] == 5
    assert first["datasets"][0]["omitted_column_count"] == 3
    assert len(first["datasets"][0]["columns"]) == 2

def test_evidence_package_rejects_missing_or_invalid_summary(tmp_path: Path):
    with pytest.raises(ValueError):
        build_evidence_package([])
    invalid = tmp_path / "invalid.json"
    invalid.write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError):
        build_evidence_package([invalid])

def test_evidence_package_id_changes_when_summary_content_changes(tmp_path: Path):
    summary = tmp_path / "dataset.json"
    _summary(summary, "DS-3", "c" * 64)
    first = build_evidence_package([summary], question="Q")
    payload = json.loads(summary.read_text(encoding="utf-8"))
    payload["columns"][0]["mean"] = 999
    summary.write_text(json.dumps(payload), encoding="utf-8")
    second = build_evidence_package([summary], question="Q")
    assert first["evidence_package_id"] != second["evidence_package_id"]

def _battery_report(path: Path):
    path.write_text(json.dumps({
        "analysis_run_id": "BA-ABC",
        "operation_id": "battery.cycle_metrics",
        "source_sha256": "d" * 64,
        "cycle_count": 3,
        "complete_cycle_count": 3,
        "incomplete_cycle_count": 0,
        "cycle_metrics": [
            {"cycle_id":"1","status":"complete","discharge_capacity_mAh":100,"coulombic_efficiency_percent":99.0,"quality_flags":[]},
            {"cycle_id":"2","status":"complete","discharge_capacity_mAh":95,"coulombic_efficiency_percent":98.0,"quality_flags":[]},
            {"cycle_id":"3","status":"complete","discharge_capacity_mAh":90,"coulombic_efficiency_percent":97.0,"quality_flags":[]}
        ],
        "warnings": [],
        "limitations": ["sample test"]
    }), encoding="utf-8")

def test_evidence_package_includes_compact_battery_trends(tmp_path: Path):
    battery = tmp_path / "battery_metrics.json"
    _battery_report(battery)
    package = build_evidence_package(battery_reports=[battery], question="Compare cycle stability")
    assert package["dataset_count"] == 0
    assert package["battery_report_count"] == 1
    report = package["battery_reports"][0]
    assert report["capacity_retention_percent_last_vs_first"] == 90.0
    assert report["coulombic_efficiency_summary_percent"]["mean"] == pytest.approx(98.0)
    assert len(report["selected_cycles"]) == 3
    assert "cycle_metrics" not in report

def test_battery_evidence_sampling_is_bounded(tmp_path: Path):
    battery = tmp_path / "battery_metrics.json"
    _battery_report(battery)
    payload = json.loads(battery.read_text(encoding="utf-8"))
    payload["cycle_metrics"] = [
        {"cycle_id":str(i+1),"status":"complete","discharge_capacity_mAh":100-i*0.1,
         "coulombic_efficiency_percent":99.0,"quality_flags":[]} for i in range(1000)
    ]
    payload["cycle_count"] = 1000
    payload["complete_cycle_count"] = 1000
    battery.write_text(json.dumps(payload), encoding="utf-8")
    package = build_evidence_package(battery_reports=[battery], max_cycles_per_battery_report=12)
    report = package["battery_reports"][0]
    assert len(report["selected_cycles"]) == 12
    assert report["cycle_count"] == 1000
    assert report["selected_cycles"][0]["cycle_id"] == "1"
    assert report["selected_cycles"][-1]["cycle_id"] == "1000"

def _statistics_report(path: Path):
    path.write_text(json.dumps({
        "analysis_run_id": "ST-ABC",
        "operation_id": "statistics.descriptive",
        "source_sha256": "e" * 64,
        "input_row_count": 6,
        "group_count": 2,
        "groups": [
            {"condition":"A","variables":[
                {"variable":"capacity","unit":"mAh","observation_level":{"n_numeric":3,"mean":10,"sample_std":1,"standard_error":0.577,"missing_count":0,"invalid_count":0},
                 "replicate_column":"replicate","replicate_kind":"independent","replicate_id_count":3,
                 "independence_assessed":True,"statistical_unit":"independent_replicate_mean",
                 "independent_replicate_summary":{"n_numeric":3,"mean":10,"sample_std":1,"standard_error":0.577}}
            ]},
            {"condition":"B","variables":[
                {"variable":"capacity","unit":"mAh","observation_level":{"n_numeric":3,"mean":8,"sample_std":1,"standard_error":0.577,"missing_count":0,"invalid_count":0},
                 "replicate_column":None,"replicate_kind":None,"replicate_id_count":0,
                 "independence_assessed":False,"statistical_unit":"row_observation",
                 "independent_replicate_summary":None}
            ]}
        ],
        "warnings":["independence requires author input"]
    }), encoding="utf-8")

def test_evidence_package_includes_grouped_statistics_and_replicate_semantics(tmp_path: Path):
    report = tmp_path / "statistics_summary.json"
    _statistics_report(report)
    package = build_evidence_package(statistics_reports=[report], question="Compare conditions")
    assert package["statistics_report_count"] == 1
    summary = package["statistics_reports"][0]
    assert summary["group_count"] == 2
    assert summary["groups"][0]["variables"][0]["independence_assessed"] is True
    assert summary["groups"][1]["variables"][0]["independent_replicate_summary"] is None

def test_statistics_evidence_sampling_is_bounded(tmp_path: Path):
    report = tmp_path / "statistics_summary.json"
    _statistics_report(report)
    payload = json.loads(report.read_text(encoding="utf-8"))
    payload["groups"] = [
        {"group":str(i),"variables":[]} for i in range(1000)
    ]
    payload["group_count"] = 1000
    report.write_text(json.dumps(payload), encoding="utf-8")
    package = build_evidence_package(statistics_reports=[report], max_groups_per_statistics_report=10)
    compact = package["statistics_reports"][0]
    assert len(compact["groups"]) == 10
    assert compact["omitted_group_count"] == 990
