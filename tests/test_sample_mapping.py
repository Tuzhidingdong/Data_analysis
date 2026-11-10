from __future__ import annotations

import csv
import hashlib
import json
import shutil
from pathlib import Path

import pytest

from data_analysis.core.batch import run_batch_document
from data_analysis.core.batch_manifest import build_batch_document
from data_analysis.core.sample_mapping import (
    apply_confirmed_mappings,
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



def test_human_confirmation_applies_to_new_manifest_and_batch(tmp_path: Path):
    project = _copy_demo(tmp_path)
    source_manifest = project / "metadata/sample_manifest.csv"
    source_manifest.write_text(
        "sample_id,sample_name,condition_id,replicate_id,source_file\n"
        "DEMO-01,Synthetic sample 01,synthetic-series,R1,\n"
        "DEMO-02,Synthetic sample 02,synthetic-series,R2,\n"
        "DEMO-03,Synthetic sample 03,synthetic-series,R3,\n",
        encoding="utf-8",
    )
    original_bytes = source_manifest.read_bytes()
    generate_mapping_files(project)

    report_path = project / "metadata/mapping_suggestions.json"
    report = json.loads(report_path.read_text(encoding="utf-8"))
    for sample in report["samples"]:
        assert sample["status"] == "review_required"
        sample["selected_relative_path"] = sample["candidates"][0]["relative_path"]
        sample["confirmed"] = True
    report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")

    applied = apply_confirmed_mappings(
        project,
        report_path,
        output_manifest="metadata/confirmed_sample_manifest.csv",
    )
    assert applied["applied_count"] == 3
    assert applied["source_manifest_unchanged"] is True
    assert source_manifest.read_bytes() == original_bytes
    audit_path = project / applied["audit_record"]
    audit = json.loads(audit_path.read_text(encoding="utf-8"))
    assert audit["applied_count"] == 3
    assert audit["source_manifest_sha256"] == hashlib.sha256(original_bytes).hexdigest()
    assert audit["output_manifest_sha256"] == hashlib.sha256(
        (project / applied["output_manifest"]).read_bytes()
    ).hexdigest()

    confirmed = project / "metadata/confirmed_sample_manifest.csv"
    with confirmed.open("r", encoding="utf-8", newline="") as stream:
        rows = list(csv.DictReader(stream))
    assert [row["source_file"] for row in rows] == [
        "data/original_received/DEMO-01.csv",
        "data/original_received/DEMO-02.csv",
        "data/original_received/DEMO-03.csv",
    ]

    batch = build_batch_document(
        project,
        "workflows/demo_batch.json",
        batch_id="human-confirmed-demo",
        manifest_csv="metadata/confirmed_sample_manifest.csv",
    )
    result = run_batch_document(project, batch, "human-confirmed-demo")
    assert result["status"] == "succeeded"
    assert result["counts"]["succeeded"] == 3
    assert result["attention_sample_ids"] == ["DEMO-02"]


def test_mapping_apply_requires_explicit_confirmation_and_listed_candidate(tmp_path: Path):
    project = _copy_demo(tmp_path)
    manifest = project / "metadata/sample_manifest.csv"
    manifest.write_text(
        "sample_id,source_file\n"
        "DEMO-01,\n",
        encoding="utf-8",
    )
    generate_mapping_files(project)
    report_path = project / "metadata/mapping_suggestions.json"
    report = json.loads(report_path.read_text(encoding="utf-8"))

    with pytest.raises(ValueError, match="no human-confirmed mappings"):
        apply_confirmed_mappings(project, report_path)

    item = report["samples"][0]
    item["confirmed"] = True
    item["selected_relative_path"] = "data/original_received/not-a-candidate.csv"
    report_path.write_text(json.dumps(report), encoding="utf-8")
    with pytest.raises(ValueError, match="select one of its listed candidates"):
        apply_confirmed_mappings(project, report_path)
    assert not (project / "metadata/sample_manifest_confirmed.csv").exists()


def test_mapping_inventory_can_skip_hashing_for_large_files(tmp_path: Path):
    project = _copy_demo(tmp_path)
    manifest = project / "metadata/sample_manifest.csv"
    manifest.write_text(
        "sample_id,source_file\n"
        "DEMO-01,\n",
        encoding="utf-8",
    )
    inventory, report = build_mapping_suggestions(project, hash_files=False)
    assert inventory
    assert all(item["sha256"] is None for item in inventory)
    assert report["hashing_enabled"] is False
    assert report["samples"][0]["status"] == "review_required"


def test_mapping_apply_rejects_file_changed_after_inventory(tmp_path: Path):
    project = _copy_demo(tmp_path)
    manifest = project / "metadata/sample_manifest.csv"
    manifest.write_text(
        "sample_id,source_file\n"
        "DEMO-01,\n",
        encoding="utf-8",
    )
    generate_mapping_files(project)
    report_path = project / "metadata/mapping_suggestions.json"
    report = json.loads(report_path.read_text(encoding="utf-8"))
    item = report["samples"][0]
    item["selected_relative_path"] = item["candidates"][0]["relative_path"]
    item["confirmed"] = True
    report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")

    selected = project / item["selected_relative_path"]
    selected.write_text(selected.read_text(encoding="utf-8") + "changed\n", encoding="utf-8")
    with pytest.raises(ValueError, match="changed after inventory"):
        apply_confirmed_mappings(project, report_path)
    assert not (project / "metadata/sample_manifest_confirmed.csv").exists()


def test_mapping_apply_rejects_manifest_changed_after_suggestions(tmp_path: Path):
    project = _copy_demo(tmp_path)
    manifest = project / "metadata/sample_manifest.csv"
    manifest.write_text(
        "sample_id,source_file\n"
        "DEMO-01,\n",
        encoding="utf-8",
    )
    generate_mapping_files(project)
    report_path = project / "metadata/mapping_suggestions.json"
    report = json.loads(report_path.read_text(encoding="utf-8"))
    item = report["samples"][0]
    item["selected_relative_path"] = item["candidates"][0]["relative_path"]
    item["confirmed"] = True
    report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")

    manifest.write_text(
        manifest.read_text(encoding="utf-8") + "DEMO-02,\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="sample manifest changed after mapping suggestions"):
        apply_confirmed_mappings(project, report_path)
    assert not (project / "metadata/sample_manifest_confirmed.csv").exists()


def test_mapping_audit_sidecar_cannot_overwrite_source_manifest(tmp_path: Path):
    project = _copy_demo(tmp_path)
    source_manifest = project / "metadata/confirmed.csv.mapping_audit.json"
    source_manifest.write_text(
        "sample_id,source_file\n"
        "DEMO-01,\n",
        encoding="utf-8",
    )
    generate_mapping_files(
        project,
        manifest_csv="metadata/confirmed.csv.mapping_audit.json",
        suggestions_output="metadata/collision_suggestions.json",
    )
    report_path = project / "metadata/collision_suggestions.json"
    report = json.loads(report_path.read_text(encoding="utf-8"))
    item = report["samples"][0]
    item["selected_relative_path"] = item["candidates"][0]["relative_path"]
    item["confirmed"] = True
    report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    before = source_manifest.read_bytes()

    with pytest.raises(ValueError, match="audit sidecar must not overwrite"):
        apply_confirmed_mappings(
            project,
            report_path,
            output_manifest="metadata/confirmed.csv",
        )
    assert source_manifest.read_bytes() == before
    assert not (project / "metadata/confirmed.csv").exists()


def test_recursive_mapping_inventory_excludes_its_own_outputs(tmp_path: Path):
    project = _copy_demo(tmp_path)
    manifest = project / "metadata/sample_manifest.csv"
    manifest.write_text(
        "sample_id,source_file\n"
        "DEMO-01,\n",
        encoding="utf-8",
    )
    result = generate_mapping_files(project, search_root=".")
    inventory_path = project / result["inventory_output"]
    records = [
        json.loads(line)
        for line in inventory_path.read_text(encoding="utf-8").splitlines()
    ]
    paths = {record["relative_path"] for record in records}
    assert "metadata/sample_manifest.csv" not in paths
    assert "metadata/inventory.jsonl" not in paths
    assert "metadata/mapping_suggestions.json" not in paths
