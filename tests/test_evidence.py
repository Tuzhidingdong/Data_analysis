from __future__ import annotations

import json
from pathlib import Path

import pytest
import jsonschema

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
        "analysis_run_id": "BA-ABC", "source_artifact_ids": ["ART-BAT"], "dataset_id": "DS-BAT",
        "configuration": {"capacity_unit": "mAh"},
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
        "analysis_run_id": "ST-ABC", "source_artifact_ids": ["ART-STAT"], "dataset_id": "DS-STAT",
        "configuration": {"replicate_kind": "independent"},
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

def _xrd_report(path: Path):
    path.write_text(json.dumps({
        "analysis_run_id": "XRD-ABC", "operation_id": "xrd.profile",
        "source_sha256": "f" * 64, "point_count": 1000, "peak_count": 3,
        "source_artifact_ids": ["ART-XRD"], "dataset_id": "DS-XRD",
        "configuration": {"x_axis_kind": "two_theta", "wavelength_angstrom": 1.5406},
        "peaks": [
            {"x_position": 10.0, "x_axis_kind": "two_theta", "intensity": 5.0, "d_spacing_angstrom": 8.8},
            {"x_position": 20.0, "x_axis_kind": "two_theta", "intensity": 50.0, "d_spacing_angstrom": 4.4},
            {"x_position": 30.0, "x_axis_kind": "two_theta", "intensity": 10.0, "d_spacing_angstrom": 2.9}
        ],
        "warnings": ["screening only"], "limitations": ["no phase identification"]
    }), encoding="utf-8")

def _xanes_report(path: Path):
    path.write_text(json.dumps({
        "analysis_run_id": "XAS-ABC", "operation_id": "xas.xanes_normalization",
        "source_sha256": "9" * 64, "point_count": 1000,
        "source_artifact_ids": ["ART-XANES"], "dataset_id": "DS-XANES",
        "edge_energy_eV": 9659.5, "edge_energy_method": "maximum_central_first_derivative_in_user_window",
        "edge_search_range_eV": [9640, 9670], "edge_step": 2.5,
        "pre_edge_range_eV": [9600, 9630], "post_edge_range_eV": [9700, 9740],
        "input_energy_unit": "eV", "warnings": ["window choice matters"],
        "limitations": ["not EXAFS analysis"]
    }), encoding="utf-8")

def test_evidence_package_includes_bounded_xrd_peaks_and_xanes_edge_summary(tmp_path: Path):
    xrd = tmp_path / "xrd_peak_report.json"
    xanes = tmp_path / "xanes_normalization.json"
    _xrd_report(xrd)
    _xanes_report(xanes)
    package = build_evidence_package(xrd_reports=[xrd], xanes_reports=[xanes], question="Compare structures")
    assert package["xrd_report_count"] == 1
    assert package["xanes_report_count"] == 1
    assert package["xrd_reports"][0]["selected_peaks"][0]["intensity"] == 50.0
    assert package["xanes_reports"][0]["edge_energy_eV"] == 9659.5

def test_xrd_evidence_peak_sampling_is_bounded(tmp_path: Path):
    xrd = tmp_path / "xrd_peak_report.json"
    _xrd_report(xrd)
    report = json.loads(xrd.read_text(encoding="utf-8"))
    report["peaks"] = [{"x_position":i,"intensity":float(i)} for i in range(1000)]
    report["peak_count"] = 1000
    xrd.write_text(json.dumps(report), encoding="utf-8")
    package = build_evidence_package(xrd_reports=[xrd], max_peaks_per_xrd_report=12)
    assert len(package["xrd_reports"][0]["selected_peaks"]) == 12
    assert package["xrd_reports"][0]["omitted_peak_count"] == 988

def _eis_report(path: Path):
    path.write_text(json.dumps({
        "analysis_run_id": "EIS-ABC", "operation_id": "eis.screening_metrics",
        "source_sha256": "a" * 64, "source_artifact_ids": ["ART-EIS"], "dataset_id": "DS-EIS",
        "configuration": {"fixture_parameter": 20}, "point_count": 20,
        "frequency_min_hz": 0.1, "frequency_max_hz": 100000,
        "high_frequency_point": {"frequency_hz": 100000, "z_real_ohm": 4.0, "z_imag_ohm": -0.1},
        "low_frequency_point": {"frequency_hz": 0.1, "z_real_ohm": 20.0, "z_imag_ohm": -1.0},
        "most_negative_imaginary_point": {"frequency_hz": 100, "characteristic_time_constant_s": 0.00159},
        "phase_degree_range": {"minimum": -50, "maximum": 0},
        "modulus_ohm_range": {"minimum": 4, "maximum": 21},
        "warnings": ["screening only"]
    }), encoding="utf-8")

def test_evidence_package_includes_compact_eis_metrics(tmp_path: Path):
    report = tmp_path / "eis_metrics.json"
    _eis_report(report)
    package = build_evidence_package(eis_reports=[report], question="Compare impedance response")
    assert package["eis_report_count"] == 1
    item = package["eis_reports"][0]
    assert item["operation_id"] == "eis.screening_metrics"
    assert item["most_negative_imaginary_point"]["frequency_hz"] == 100

def _cross_modal_report(path: Path):
    path.write_text(json.dumps({
        "cross_modal_evidence_id":"XMOD-ABC","operation_id":"evidence.cross_modal_link",
        "study_id":"study-1","manifest_sha256":"b"*64,
        "source_report_sha256s":["c"*64,"d"*64],"record_count":4,"group_count":3,
        "matched_group_count":2,"unmatched_group_count":1,
        "modality_counts":{"xrd":1,"xanes":1,"eis":2},
        "groups":[
            {"sample_id":"S1","condition_id":"cycled","replicate_id":"R1","cross_modal_match":True,
             "modalities_present":["xanes","xrd"],"records":[]},
            {"sample_id":"S1","condition_id":"cycled","replicate_id":"R2","cross_modal_match":False,
             "modalities_present":["eis"],"records":[]},
            {"sample_id":"S2","condition_id":"pristine","replicate_id":None,"cross_modal_match":True,
             "modalities_present":["eis","xrd"],"records":[]}
        ],
        "link_policy":["link only by explicit IDs"],
        "interpretation_prompt_guidance":["do not infer causality"]
    }), encoding="utf-8")

def test_evidence_package_includes_cross_modal_links_and_bounded_groups(tmp_path: Path):
    report = tmp_path / "cross_modal_evidence.json"
    _cross_modal_report(report)
    package = build_evidence_package(cross_modal_reports=[report])
    assert package["cross_modal_report_count"] == 1
    item = package["cross_modal_reports"][0]
    assert item["matched_group_count"] == 2
    assert item["omitted_group_count"] == 0
    assert "a" * 64 not in item["source_hashes"]

def test_cross_modal_evidence_group_sampling_is_bounded(tmp_path: Path):
    report = tmp_path / "cross_modal_evidence.json"
    _cross_modal_report(report)
    payload = json.loads(report.read_text(encoding="utf-8"))
    payload["groups"] = [{"sample_id":str(i),"condition_id":"A","cross_modal_match":i%2==0} for i in range(200)]
    payload["group_count"] = 200
    payload["matched_group_count"] = 100
    report.write_text(json.dumps(payload), encoding="utf-8")
    package = build_evidence_package(cross_modal_reports=[report])
    compact = package["cross_modal_reports"][0]
    assert len(compact["groups"]) == 60
    assert compact["omitted_group_count"] == 140
    assert all(item["cross_modal_match"] for item in compact["groups"])


def test_evidence_exchange_contract_and_uniform_report_provenance(tmp_path: Path):
    dataset = tmp_path / "dataset.json"
    _summary(dataset, "DS-ALL", "1" * 64)
    battery = tmp_path / "battery.json"
    _battery_report(battery)
    statistics = tmp_path / "statistics.json"
    _statistics_report(statistics)
    xrd = tmp_path / "xrd.json"
    _xrd_report(xrd)
    xanes = tmp_path / "xanes.json"
    _xanes_report(xanes)
    eis = tmp_path / "eis.json"
    _eis_report(eis)
    cross = tmp_path / "cross.json"
    _cross_modal_report(cross)
    package = build_evidence_package(
        [dataset], battery_reports=[battery], statistics_reports=[statistics],
        xrd_reports=[xrd], xanes_reports=[xanes], eis_reports=[eis],
        cross_modal_reports=[cross], question="Synthetic provenance contract check",
    )
    assert package["contract_id"] == "scientific-evidence-export"
    assert package["contract_version"] == "1.1.0"
    assert package["source_system"] == "Data_analysis"
    for section in ("datasets", "battery_reports", "statistics_reports", "xrd_reports",
                    "xanes_reports", "eis_reports", "cross_modal_reports"):
        item = package[section][0]
        for field in ("source_artifact_ids", "dataset_id", "analysis_run_id", "operation_id",
                      "source_sha256", "source_hashes", "summary_sha256",
                      "analysis_parameters", "warnings", "limitations"):
            assert field in item
        assert item["summary_sha256"]
    assert package["xrd_reports"][0]["source_artifact_ids"] == ["ART-XRD"]
    assert package["xrd_reports"][0]["analysis_parameters"]["wavelength_angstrom"] == 1.5406
    assert package["cross_modal_reports"][0]["analysis_run_id"] is None
    schema = json.loads((Path(__file__).parents[1] / "schemas" / "evidence_package.schema.json").read_text(encoding="utf-8"))
    jsonschema.Draft202012Validator(schema).validate(package)


def test_legacy_evidence_package_without_exchange_fields_remains_valid(tmp_path: Path):
    summary = tmp_path / "dataset.json"
    _summary(summary, "DS-LEGACY", "2" * 64)
    package = build_evidence_package([summary])
    package.pop("contract_id")
    package.pop("contract_version")
    package.pop("source_system")
    schema = json.loads((Path(__file__).parents[1] / "schemas" / "evidence_package.schema.json").read_text(encoding="utf-8"))
    jsonschema.Draft202012Validator(schema).validate(package)



EVIDENCE_SECTIONS = (
    ("dataset_count", "datasets"),
    ("battery_report_count", "battery_reports"),
    ("statistics_report_count", "statistics_reports"),
    ("xrd_report_count", "xrd_reports"),
    ("xanes_report_count", "xanes_reports"),
    ("eis_report_count", "eis_reports"),
    ("cross_modal_report_count", "cross_modal_reports"),
)


def _production_evidence_schema():
    return json.loads(
        (Path(__file__).parents[1] / "schemas" / "evidence_package.schema.json")
        .read_text(encoding="utf-8")
    )


def _assert_generated_package_matches_contract(package):
    """Validate the actual builder output against the production schema and count invariants."""
    jsonschema.Draft202012Validator(_production_evidence_schema()).validate(package)
    for count_key, array_key in EVIDENCE_SECTIONS:
        assert package[count_key] == len(package[array_key]), (
            f"{count_key} must equal len({array_key})"
        )
    assert any(package[count_key] > 0 for count_key, _ in EVIDENCE_SECTIONS)
    return package


def _all_report_fixture_paths(tmp_path: Path):
    dataset = tmp_path / "dataset.json"
    battery = tmp_path / "battery.json"
    statistics = tmp_path / "statistics.json"
    xrd = tmp_path / "xrd.json"
    xanes = tmp_path / "xanes.json"
    eis = tmp_path / "eis.json"
    cross = tmp_path / "cross.json"
    _summary(dataset, "DS-CONTRACT", "1" * 64)
    _battery_report(battery)
    _statistics_report(statistics)
    _xrd_report(xrd)
    _xanes_report(xanes)
    _eis_report(eis)
    _cross_modal_report(cross)
    return {
        "dataset": dataset,
        "battery": battery,
        "statistics": statistics,
        "xrd": xrd,
        "xanes": xanes,
        "eis": eis,
        "cross_modal": cross,
    }


def test_production_schema_accepts_dataset_only_package(tmp_path: Path):
    fixtures = _all_report_fixture_paths(tmp_path)
    package = _assert_generated_package_matches_contract(
        build_evidence_package([fixtures["dataset"]])
    )
    assert package["datasets"] and package["dataset_count"] == 1
    assert all(package[count] == 0 for count, section in EVIDENCE_SECTIONS if section != "datasets")


def test_production_schema_accepts_battery_only_package_with_empty_datasets(tmp_path: Path):
    fixtures = _all_report_fixture_paths(tmp_path)
    package = _assert_generated_package_matches_contract(
        build_evidence_package(battery_reports=[fixtures["battery"]])
    )
    assert package["datasets"] == []
    assert package["dataset_count"] == 0
    assert package["battery_report_count"] == 1
    assert len(package["battery_reports"]) == 1
    for count, section in EVIDENCE_SECTIONS:
        if section not in {"datasets", "battery_reports"}:
            assert package[count] == 0
            assert package[section] == []


def test_production_schema_accepts_xrd_only_package_with_empty_datasets(tmp_path: Path):
    fixtures = _all_report_fixture_paths(tmp_path)
    package = _assert_generated_package_matches_contract(
        build_evidence_package(xrd_reports=[fixtures["xrd"]])
    )
    assert package["datasets"] == []
    assert package["dataset_count"] == 0
    assert package["xrd_report_count"] == 1
    assert len(package["xrd_reports"]) == 1


def test_production_schema_accepts_statistics_and_xanes_combination(tmp_path: Path):
    fixtures = _all_report_fixture_paths(tmp_path)
    package = _assert_generated_package_matches_contract(
        build_evidence_package(
            statistics_reports=[fixtures["statistics"]],
            xanes_reports=[fixtures["xanes"]],
        )
    )
    assert package["datasets"] == []
    assert package["statistics_report_count"] == 1
    assert package["xanes_report_count"] == 1
    assert package["battery_report_count"] == 0
    assert package["xrd_report_count"] == 0
    assert package["eis_report_count"] == 0
    assert package["cross_modal_report_count"] == 0


def test_production_schema_accepts_all_seven_evidence_categories(tmp_path: Path):
    fixtures = _all_report_fixture_paths(tmp_path)
    package = _assert_generated_package_matches_contract(
        build_evidence_package(
            [fixtures["dataset"]],
            battery_reports=[fixtures["battery"]],
            statistics_reports=[fixtures["statistics"]],
            xrd_reports=[fixtures["xrd"]],
            xanes_reports=[fixtures["xanes"]],
            eis_reports=[fixtures["eis"]],
            cross_modal_reports=[fixtures["cross_modal"]],
        )
    )
    assert all(package[count] == 1 for count, _ in EVIDENCE_SECTIONS)
    assert all(len(package[section]) == 1 for _, section in EVIDENCE_SECTIONS)


def test_all_seven_count_fields_equal_actual_array_lengths(tmp_path: Path):
    fixtures = _all_report_fixture_paths(tmp_path)
    package = _assert_generated_package_matches_contract(
        build_evidence_package(
            [fixtures["dataset"], fixtures["dataset"]],
            battery_reports=[fixtures["battery"], fixtures["battery"]],
            statistics_reports=[fixtures["statistics"], fixtures["statistics"]],
            xrd_reports=[fixtures["xrd"], fixtures["xrd"]],
            xanes_reports=[fixtures["xanes"], fixtures["xanes"]],
            eis_reports=[fixtures["eis"], fixtures["eis"]],
            cross_modal_reports=[fixtures["cross_modal"], fixtures["cross_modal"]],
        )
    )
    assert all(package[count] == 2 for count, _ in EVIDENCE_SECTIONS)
    assert all(len(package[section]) == 2 for _, section in EVIDENCE_SECTIONS)


def test_empty_evidence_package_is_rejected_by_builder_and_schema(tmp_path: Path):
    with pytest.raises(ValueError, match="provide at least one"):
        build_evidence_package()
    schema = _production_evidence_schema()
    empty_package = {
        "schema_version": "1.1.0",
        "contract_id": "scientific-evidence-export",
        "contract_version": "1.1.0",
        "source_system": "Data_analysis",
        "evidence_package_id": "EV-EMPTY",
        "dataset_count": 0,
        "datasets": [],
        "battery_report_count": 0,
        "battery_reports": [],
        "statistics_report_count": 0,
        "statistics_reports": [],
        "xrd_report_count": 0,
        "xrd_reports": [],
        "xanes_report_count": 0,
        "xanes_reports": [],
        "eis_report_count": 0,
        "eis_reports": [],
        "cross_modal_report_count": 0,
        "cross_modal_reports": [],
        "dft_report_count": 0,
        "dft_reports": [],
        "md_analysis_run_count": 0,
        "md_analysis_runs": [],
        "interpretation_rules": [],
        "omission_policy": "synthetic empty-package rejection fixture",
    }
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.Draft202012Validator(schema).validate(empty_package)


def test_report_provenance_schema_models_actual_nullable_fields(tmp_path: Path):
    fixtures = _all_report_fixture_paths(tmp_path)
    # Several report producers legitimately omit optional provenance or warning fields.
    for report_path in (
        fixtures["battery"], fixtures["statistics"], fixtures["xrd"],
        fixtures["xanes"], fixtures["eis"], fixtures["cross_modal"],
    ):
        report = json.loads(report_path.read_text(encoding="utf-8"))
        report.pop("source_artifact_ids", None)
        report.pop("dataset_id", None)
        report.pop("warnings", None)
        report.pop("limitations", None)
        report_path.write_text(json.dumps(report), encoding="utf-8")
    package = _assert_generated_package_matches_contract(
        build_evidence_package(
            [fixtures["dataset"]],
            battery_reports=[fixtures["battery"]],
            statistics_reports=[fixtures["statistics"]],
            xrd_reports=[fixtures["xrd"]],
            xanes_reports=[fixtures["xanes"]],
            eis_reports=[fixtures["eis"]],
            cross_modal_reports=[fixtures["cross_modal"]],
        )
    )
    for section in (
        "battery_reports", "statistics_reports", "xrd_reports",
        "xanes_reports", "eis_reports", "cross_modal_reports",
    ):
        item = package[section][0]
        assert item["dataset_id"] is None
        assert item["analysis_parameters"] is None or isinstance(item["analysis_parameters"], dict)
        assert item["warnings"] is None
        assert item["limitations"] is None
        assert item["source_artifact_ids"] is None


def test_generated_dataset_id_is_nonempty_and_not_synthesized(tmp_path: Path):
    fixtures = _all_report_fixture_paths(tmp_path)
    package = _assert_generated_package_matches_contract(
        build_evidence_package([fixtures["dataset"]])
    )
    assert package["datasets"][0]["dataset_id"] == "DS-CONTRACT"
    assert isinstance(package["datasets"][0]["dataset_id"], str)
    assert package["datasets"][0]["analysis_run_id"] is None
    assert package["datasets"][0]["operation_id"] is None


def test_battery_only_example_has_a_real_schema_validated_generated_shape(tmp_path: Path):
    fixtures = _all_report_fixture_paths(tmp_path)
    package = _assert_generated_package_matches_contract(
        build_evidence_package(battery_reports=[fixtures["battery"]])
    )
    assert package["contract_id"] == "scientific-evidence-export"
    assert package["contract_version"] == "1.1.0"
    assert package["source_system"] == "Data_analysis"
    assert package["datasets"] == []
    assert package["battery_report_count"] == 1
    assert package["statistics_report_count"] == 0
    assert package["xrd_report_count"] == 0
    assert package["xanes_report_count"] == 0
    assert package["eis_report_count"] == 0
    assert package["cross_modal_report_count"] == 0


def test_checked_in_battery_only_example_matches_real_builder_output(tmp_path: Path):
    fixtures = _all_report_fixture_paths(tmp_path)
    generated = _assert_generated_package_matches_contract(
        build_evidence_package(battery_reports=[fixtures["battery"]])
    )
    example_path = (
        Path(__file__).parents[1]
        / "docs" / "examples" / "battery_only_evidence_package.json"
    )
    example = json.loads(example_path.read_text(encoding="utf-8"))
    _assert_generated_package_matches_contract(example)
    generated_without_timestamp = dict(generated)
    example_without_timestamp = dict(example)
    generated_without_timestamp.pop("created_at")
    example_without_timestamp.pop("created_at")
    assert example_without_timestamp == generated_without_timestamp
    assert example["datasets"] == []
    assert example["battery_report_count"] == 1


def test_checked_in_dataset_only_example_matches_real_builder_output(tmp_path: Path):
    fixtures = _all_report_fixture_paths(tmp_path)
    summary = json.loads(fixtures["dataset"].read_text(encoding="utf-8"))
    summary["dataset_id"] = "DS-EXAMPLE"
    summary["source_sha256"] = "a" * 64
    fixtures["dataset"].write_text(json.dumps(summary), encoding="utf-8")
    generated = _assert_generated_package_matches_contract(
        build_evidence_package([fixtures["dataset"]])
    )
    example_path = (
        Path(__file__).parents[1]
        / "docs" / "examples" / "dataset_only_evidence_package.json"
    )
    example = json.loads(example_path.read_text(encoding="utf-8"))
    _assert_generated_package_matches_contract(example)
    generated_without_timestamp = dict(generated)
    example_without_timestamp = dict(example)
    generated_without_timestamp.pop("created_at")
    example_without_timestamp.pop("created_at")
    assert example_without_timestamp == generated_without_timestamp
    assert example["dataset_count"] == 1
    assert example["battery_reports"] == []
