from __future__ import annotations

import csv
from pathlib import Path

import pytest

from data_analysis.statistics import summarize_table

def _write(path: Path, rows: list[dict]):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)

def test_grouped_observation_statistics_and_unit_metadata(tmp_path: Path):
    source = tmp_path / "results.csv"
    _write(source, [
        {"condition":"A","value":"1.0"},
        {"condition":"A","value":"2.0"},
        {"condition":"B","value":"4.0"},
        {"condition":"B","value":"6.0"},
    ])
    report = summarize_table(source, tmp_path / "out",
                             value_columns=["value"], group_columns=["condition"],
                             units={"value":"mAh g-1"})
    assert report["group_count"] == 2
    group_a = report["groups"][0]["variables"][0]["observation_level"]
    assert group_a["n_numeric"] == 2
    assert group_a["mean"] == 1.5
    assert group_a["sample_std"] == pytest.approx(0.70710678)
    assert report["groups"][0]["variables"][0]["independence_assessed"] is False

def test_independent_replicate_means_are_separate_from_row_statistics(tmp_path: Path):
    source = tmp_path / "replicates.csv"
    _write(source, [
        {"condition":"A","replicate":"r1","value":"1"},
        {"condition":"A","replicate":"r1","value":"2"},
        {"condition":"A","replicate":"r2","value":"3"},
        {"condition":"A","replicate":"r2","value":"4"},
    ])
    report = summarize_table(source, tmp_path / "out",
                             value_columns=["value"], group_columns=["condition"],
                             replicate_column="replicate", replicate_kind="independent")
    item = report["groups"][0]["variables"][0]
    assert item["observation_level"]["n_numeric"] == 4
    assert item["independent_replicate_summary"]["n_numeric"] == 2
    assert item["independent_replicate_summary"]["mean"] == 2.5
    assert item["independent_replicate_summary"]["sample_std"] == pytest.approx(1.41421356)
    assert item["statistical_unit"] == "independent_replicate_mean"

def test_technical_replicates_are_never_labelled_independent(tmp_path: Path):
    source = tmp_path / "technical.csv"
    _write(source, [
        {"replicate":"scan1","value":"2"},
        {"replicate":"scan2","value":"4"},
    ])
    report = summarize_table(source, tmp_path / "out",
                             value_columns=["value"], replicate_column="replicate",
                             replicate_kind="technical")
    item = report["groups"][0]["variables"][0]
    assert item["replicate_id_count"] == 2
    assert item["independent_replicate_summary"] is None
    assert item["independence_assessed"] is False

def test_missing_and_invalid_values_are_counted(tmp_path: Path):
    source = tmp_path / "missing.csv"
    _write(source, [
        {"value":"1"},
        {"value":""},
        {"value":"not-a-number"},
        {"value":"3"},
    ])
    report = summarize_table(source, tmp_path / "out", value_columns=["value"])
    stats = report["groups"][0]["variables"][0]["observation_level"]
    assert stats["n_numeric"] == 2
    assert stats["missing_count"] == 1
    assert stats["invalid_count"] == 1
    assert stats["mean"] == 2

def test_independent_kind_requires_replicate_column(tmp_path: Path):
    source = tmp_path / "data.csv"
    _write(source, [{"value":"1"}])
    with pytest.raises(ValueError):
        summarize_table(source, tmp_path / "out", value_columns=["value"], replicate_kind="independent")

def test_refuses_extra_fields_and_raw_output_path(tmp_path: Path):
    source = tmp_path / "data.csv"
    source.write_text("value\n1,unexpected\n", encoding="utf-8")
    with pytest.raises(ValueError, match="extra fields"):
        summarize_table(source, tmp_path / "extra", value_columns=["value"])
    _write(source, [{"value":"1"}])
    with pytest.raises(ValueError):
        summarize_table(source, tmp_path / "original_received" / "out", value_columns=["value"])

def test_missing_replicate_rows_are_counted_and_reserved_group_names_rejected(tmp_path: Path):
    source = tmp_path / "replicates.csv"
    _write(source, [
        {"replicate":"","value":"1"},
        {"replicate":"","value":"2"},
        {"replicate":"r1","value":"3"},
    ])
    report = summarize_table(source, tmp_path / "out",
                             value_columns=["value"], replicate_column="replicate",
                             replicate_kind="independent")
    item = report["groups"][0]["variables"][0]
    assert item["missing_replicate_row_count"] == 2
    with pytest.raises(ValueError, match="reserved output fields"):
        summarize_table(source, tmp_path / "reserved",
                        value_columns=["value"], group_columns=["row_count"])

def test_grouped_statistics_rejects_unit_mapping_for_unknown_value_columns(tmp_path: Path):
    source = tmp_path / "unit.csv"
    _write(source, [{"value":"1"}])
    with pytest.raises(ValueError, match="units must map"):
        summarize_table(source, tmp_path / "out", value_columns=["value"], units={"other":"mAh"})
