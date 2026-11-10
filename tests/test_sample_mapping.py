from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from data_analysis.core.sample_mapping import (
    build_mapping_suggestions,
    generate_mapping_files,
)


def _copy_demo(tmp_path: Path) -> Path:
    source = Path(__file__).resolve().parents[1] / "examples" / "synthetic_demo_project"
    target = tmp_path / "demo"
    shutil.copytree(source, target)
    return target


def test_mapping_suggestions_are_review_only_and_do_not_change_manifest(tmp_path: Path):
    project = _copy_demo(tmp_path)
    manifest = project / "metadata/sample_manifest.csv"
    manifest.write_text(
        "sample_id,sample_name,condition_id,replicate_id,source_file\n"
        "DEMO-01,Synthetic sample 01,pristine,R1,\n"
        "DEMO-02,Synthetic sample 02,cycled,R2,data/original_received/DEMO-02.csv\n",
        encoding="utf-8",
    )
    before = manifest.read_bytes()

    inventory, report = build_mapping_suggestions(project)

    assert manifest.read_bytes() == before
    assert len(inventory) == 3
    first, second = report["samples"]
    assert first["status"] == "review_required"
    assert first["review_required"] is True
    assert first["candidates"][0]["relative_path"] == (
        "data/original_received/DEMO-01.csv"
    )
    assert first["candidates"][0]["match_score"] == 1.0
    assert "sample_id_exact_filename_stem" in first["candidates"][0]["match_reasons"]
    assert second["status"] == "already_mapped"
    assert second["candidates"] == []
    assert report["summary"]["review_required_count"] == 1
    assert report["sample_identity_policy"] == "explicit_manifest_identity_only"


def test_mapping_suggestions_rank_candidates_without_applying_them(tmp_path: Path):
    project = _copy_demo(tmp_path)
    extra = project / "data/original_received/old" / "DEMO-01-export.csv"
    extra.parent.mkdir(parents=True)
    extra.write_text("condition,value\npristine,1\n", encoding="utf-8")
    manifest = project / "metadata/sample_manifest.csv"
    manifest.write_text(
        "sample_id,sample_name,condition_id,replicate_id,source_file\n"
        "DEMO-01,,pristine,R1,\n",
        encoding="utf-8",
    )

    _, report = build_mapping_suggestions(project)
    candidates = report["samples"][0]["candidates"]
    assert len(candidates) == 2
    assert candidates[0]["relative_path"] == "data/original_received/DEMO-01.csv"
    assert candidates[0]["match_score"] > candidates[1]["match_score"]
    assert report["samples"][0]["status"] == "review_required"
    assert manifest.read_text(encoding="utf-8").endswith("DEMO-01,,pristine,R1,\n")


def test_mapping_suggestions_respect_format_filter_and_target_column(tmp_path: Path):
    project = _copy_demo(tmp_path)
    xrd = project / "data/original_received/DEMO-01.xrdml"
    xrd.write_text("<xrdMeasurements/>", encoding="utf-8")
    manifest = project / "metadata/sample_manifest.csv"
    manifest.write_text(
        "sample_id,xrd_file\n"
        "DEMO-01,\n",
        encoding="utf-8",
    )
    _, report = build_mapping_suggestions(
        project,
        target_column="xrd_file",
        format_ids=("panalytical_xrdml",),
    )
    candidates = report["samples"][0]["candidates"]
    assert len(candidates) == 1
    assert candidates[0]["relative_path"] == "data/original_received/DEMO-01.xrdml"
    assert candidates[0]["format_id"] == "panalytical_xrdml"


def test_mapping_suggestions_report_no_candidates_without_guessing(tmp_path: Path):
    project = _copy_demo(tmp_path)
    manifest = project / "metadata/sample_manifest.csv"
    manifest.write_text(
        "sample_id,sample_name,source_file\n"
        "unrelated-sample,No match,\n",
        encoding="utf-8",
    )
    _, report = build_mapping_suggestions(project)
    assert report["samples"][0]["status"] == "no_candidates"
    assert report["samples"][0]["candidates"] == []
    assert report["summary"]["no_candidates_count"] == 1


def test_mapping_suggestion_outputs_are_safe_and_non_overwriting(tmp_path: Path):
    project = _copy_demo(tmp_path)
    manifest = project / "metadata/sample_manifest.csv"
    manifest.write_text(
        "sample_id,source_file\n"
        "DEMO-01,\n",
        encoding="utf-8",
    )
    original = manifest.read_bytes()
    result = generate_mapping_files(project)
    assert result["manifest_unchanged"] is True
    inventory_path = project / result["inventory_output"]
    report_path = project / result["suggestions_output"]
    assert len(inventory_path.read_text(encoding="utf-8").splitlines()) == 3
    assert json.loads(report_path.read_text(encoding="utf-8"))["summary"]["review_required_count"] == 1
    assert manifest.read_bytes() == original

    with pytest.raises(FileExistsError, match="refusing to overwrite"):
        generate_mapping_files(project)
    with pytest.raises(ValueError, match="must not be written inside"):
        generate_mapping_files(
            project,
            inventory_output="data/original_received/inventory.jsonl",
            suggestions_output="metadata/other_suggestions.json",
            overwrite=True,
        )


def test_mapping_suggestions_reject_search_root_outside_project(tmp_path: Path):
    project = _copy_demo(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    with pytest.raises(ValueError, match="search_root must remain inside"):
        build_mapping_suggestions(project, search_root=outside)
