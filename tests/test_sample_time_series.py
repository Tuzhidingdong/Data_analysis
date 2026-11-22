from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator, FormatChecker

from data_analysis.sample_time_series import _normalize_time_values
from data_analysis.scientific_analysis import run_scientific_analysis


ROOT = Path(__file__).parents[1]


def _confirmation():
    return {
        "status": "confirmed",
        "confirmed_by": "synthetic-test-researcher",
        "confirmed_at": "2026-11-22T12:00:00Z",
        "confirmation_method": "explicit_user_review",
    }


def _role(name: str, role: str, data_type: str, unit: str | None = None):
    item = {
        "name": name, "role": role, "data_type": data_type,
        "status": "confirmed", "evidence": "explicit synthetic test design",
    }
    if unit is not None:
        item["unit"] = unit
    return item


def _write_csv(path: Path, rows: list[dict[str, str]]) -> str:
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_explicit_time_units_are_converted_to_seconds_and_zero_is_origin():
    rows = [
        {"elapsed": "20 min"}, {"elapsed": "390 s"},
        {"elapsed": "2.5 h"}, {"elapsed": "0"},
    ]
    normalized, meta = _normalize_time_values(rows, "elapsed", None)

    assert meta["status"] == "COMPLETED"
    assert meta["canonical_unit"] == "s"
    assert [item["time_seconds"] for item in normalized] == [1200.0, 390.0, 9000.0, 0.0]
    assert [item["time_order_value"] for item in normalized] == [1200.0, 390.0, 9000.0, 0.0]
    assert normalized[-1]["time_parse_status"] == "ZERO_ORIGIN"


def test_common_chinese_time_units_are_normalized():
    rows = [{"elapsed": "20分钟"}, {"elapsed": "390秒"}, {"elapsed": "2.5小时"}]
    normalized, meta = _normalize_time_values(rows, "elapsed", None)

    assert meta["status"] == "COMPLETED"
    assert [item["time_seconds"] for item in normalized] == [1200.0, 390.0, 9000.0]


def test_unitless_numeric_axis_keeps_order_but_does_not_report_physical_rates():
    rows = [{"elapsed": "0"}, {"elapsed": "5"}, {"elapsed": "20"}]
    normalized, meta = _normalize_time_values(rows, "elapsed", None)

    assert meta["status"] == "UNIT_UNDECLARED_ORDER_ONLY"
    assert [item["time_order_value"] for item in normalized] == [0.0, 5.0, 20.0]
    assert all(item["time_seconds"] is None for item in normalized)


def test_unitless_nonzero_values_are_not_guessed_in_mixed_time_column():
    rows = [{"elapsed": "0"}, {"elapsed": "5"}, {"elapsed": "20 min"}]
    normalized, meta = _normalize_time_values(rows, "elapsed", None)

    assert meta["status"] == "PARTIAL"
    assert normalized[0]["time_seconds"] == 0
    assert normalized[1]["time_order_value"] is None
    assert normalized[1]["time_parse_status"] == "TIME_UNIT_REQUIRED"
    assert normalized[2]["time_seconds"] == 1200


def test_confirmed_default_time_unit_applies_only_to_unitless_values():
    rows = [{"elapsed": "2"}, {"elapsed": "20 min"}]
    normalized, meta = _normalize_time_values(rows, "elapsed", "h")

    assert meta["status"] == "COMPLETED"
    assert normalized[0]["time_seconds"] == 7200
    assert normalized[1]["time_seconds"] == 1200


def test_sample_names_time_series_and_condition_comparison_are_traceable(tmp_path: Path):
    pytest.importorskip("matplotlib")
    rows = [
        {"specimen_id": "S-A", "specimen_name": "Specimen Alpha", "condition": "A", "catalyst": "X", "elapsed": "0", "signal": "2.0"},
        {"specimen_id": "S-A", "specimen_name": "Specimen Alpha", "condition": "A", "catalyst": "X", "elapsed": "20 min", "signal": "3.0"},
        {"specimen_id": "S-A", "specimen_name": "Specimen Alpha", "condition": "A", "catalyst": "X", "elapsed": "390 s", "signal": "2.8"},
        {"specimen_id": "S-A", "specimen_name": "Specimen Alpha", "condition": "A", "catalyst": "X", "elapsed": "2.5 h", "signal": "5.0"},
        {"specimen_id": "S-B", "specimen_name": "Specimen Beta", "condition": "B", "catalyst": "Y", "elapsed": "0", "signal": "1.0"},
        {"specimen_id": "S-B", "specimen_name": "Specimen Beta", "condition": "B", "catalyst": "Y", "elapsed": "30 min", "signal": "1.5"},
        {"specimen_id": "S-B", "specimen_name": "Specimen Beta", "condition": "B", "catalyst": "Y", "elapsed": "1 h", "signal": "2.0"},
        {"specimen_id": "S-C", "specimen_name": "Specimen Gamma", "condition": "C", "catalyst": "X", "elapsed": "0", "signal": "3.0"},
        {"specimen_id": "S-C", "specimen_name": "Specimen Gamma", "condition": "C", "catalyst": "", "elapsed": "60 min", "signal": "3.5"},
        {"specimen_id": "S-D", "specimen_name": "Specimen Delta", "condition": "D", "catalyst": "Z", "elapsed": "15 min", "signal": "4.0"},
    ]
    source = tmp_path / "normalized.csv"
    digest = _write_csv(source, rows)
    design = {
        "schema_version": "1.0.0", "study_id": "SYNTHETIC-STUDY",
        "dataset_id": "SYNTHETIC-DATASET", "source_artifact_ids": ["ART-SYNTHETIC"],
        "source_sha256": digest, "design_type": "unknown",
        "variable_roles": [
            _role("specimen_id", "sample_id", "identifier"),
            _role("specimen_name", "sample_name", "categorical"),
            _role("condition", "factor", "categorical"),
            _role("catalyst", "factor", "categorical"),
            _role("elapsed", "time", "continuous"),
            _role("signal", "outcome", "continuous"),
        ],
        "sample_id": "specimen_id", "sample_name": "specimen_name",
        "time_variable": "elapsed", "confirmation": _confirmation(),
    }
    design_path = tmp_path / "study_design.json"
    design_path.write_text(json.dumps(design), encoding="utf-8")
    plan = {
        "schema_version": "1.0.0", "plan_id": "SYNTHETIC-PLAN",
        "status": "confirmed", "research_question": "Describe sample trajectories",
        "response_variables": ["signal"], "factors": ["condition", "catalyst"],
        "covariates": [], "block_variables": [], "time_variables": ["elapsed"],
        "comparisons": [], "models": [], "confirmation": _confirmation(),
    }
    plan_path = tmp_path / "analysis_plan.json"
    plan_path.write_text(json.dumps(plan), encoding="utf-8")

    schema = json.loads((ROOT / "schemas" / "study_design.schema.json").read_text(encoding="utf-8"))
    Draft202012Validator(schema, format_checker=FormatChecker()).validate(design)

    output = tmp_path / "analysis"
    result = run_scientific_analysis(source, design_path, plan_path, output)
    summary = json.loads((output / "exploratory_summary.json").read_text(encoding="utf-8"))
    sample_analysis = summary["sample_time_series"]["analyses"][0]

    assert result["input_rows"] == len(rows)
    assert sample_analysis["sample_count"] == 4
    assert sample_analysis["samples_with_multiple_timepoints"] == 3
    assert sample_analysis["time_normalization"]["canonical_unit"] == "s"
    assert sample_analysis["time_normalization"]["status"] == "COMPLETED"

    sample_summary = output / "sample_time_series" / "sample_summary_002.csv"
    with sample_summary.open("r", encoding="utf-8-sig", newline="") as stream:
        sample_rows = list(csv.DictReader(stream))
    assert {row["sample_id"] for row in sample_rows} == {"S-A", "S-B", "S-C", "S-D"}
    alpha = next(row for row in sample_rows if row["sample_id"] == "S-A")
    assert alpha["sample_name"] == "Specimen Alpha"
    assert float(alpha["elapsed_time_seconds"]) == 9000
    assert float(alpha["endpoint_change"]) == pytest.approx(3.0)
    assert float(alpha["average_change_per_minute"]) == pytest.approx(0.02)
    gamma = next(row for row in sample_rows if row["sample_id"] == "S-C")
    assert gamma["sample_name"] == "Specimen Gamma"
    assert gamma["condition__catalyst"] == "__VARIES_WITHIN_SAMPLE__"
    assert gamma["condition_bundle"] == ""
    delta_sample = next(row for row in sample_rows if row["sample_id"] == "S-D")
    assert delta_sample["endpoint_change"] == ""
    assert delta_sample["endpoint_change_direction"] == "INSUFFICIENT_TIMEPOINTS"
    assert delta_sample["average_change_per_minute"] == ""

    manifest = json.loads((output / "figures" / "plot_manifest.json").read_text(encoding="utf-8"))
    types = {item["figure_type"] for item in manifest["figures"] if item.get("status") == "GENERATED"}
    assert {"sample_trajectories", "condition_time_series"} <= types
    condition_bundle_figures = [
        item for item in manifest["figures"]
        if item.get("figure_type") == "condition_time_series"
        and item.get("grouping_factor") == "condition_bundle"
    ]
    assert condition_bundle_figures
    assert condition_bundle_figures[0]["plot_font_support"] is not None
    sample_figure = next(item for item in manifest["figures"] if item.get("figure_type") == "sample_trajectories")
    assert sample_figure["sample_count"] == 3
    assert sample_figure["samples_with_one_timepoint"] == 1
    summary_table = output / "sample_time_series" / "condition_sample_summary_003.csv"
    with summary_table.open("r", encoding="utf-8-sig", newline="") as stream:
        condition_groups = list(csv.DictReader(stream))
    bundle_rows = [row for row in condition_groups if row["grouping_factor"] == "condition_bundle"]
    assert bundle_rows
    assert all("S-C" not in row["sample_ids"] for row in bundle_rows)
    for figure in manifest["figures"]:
        if figure.get("figure_type") not in {"sample_trajectories", "condition_time_series"}:
            continue
        image = output / figure["image_path"]
        data = output / figure["plot_data_path"]
        assert image.is_file() and data.is_file()
        assert hashlib.sha256(image.read_bytes()).hexdigest() == figure["image_sha256"]
        assert hashlib.sha256(data.read_bytes()).hexdigest() == figure["plot_data_sha256"]
        assert figure["source_row_locators"]

    assert hashlib.sha256(source.read_bytes()).hexdigest() == digest


def test_sample_trajectory_requires_confirmed_sample_identity():
    from data_analysis.sample_time_series import build_sample_time_series

    result = build_sample_time_series(
        [{"elapsed": "0", "signal": "1"}],
        {"elapsed": {"data_type": "continuous", "unit": "min"}},
        {"sample_id": None, "experimental_unit": None},
        {"time_variables": ["elapsed"], "response_variables": ["signal"], "factors": []},
        Path("unused-output"), Path("unused-figures"), 1,
    )
    assert result["status"] == "SAMPLE_IDENTITY_MISSING"
    assert result["figures"] == []
