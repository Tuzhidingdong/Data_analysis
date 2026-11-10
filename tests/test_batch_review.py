from __future__ import annotations

import csv
import json
import shutil
from pathlib import Path

import pytest

from data_analysis.core.batch import run_batch_document
from data_analysis.core.batch_review import build_batch_review


def _copy_demo(tmp_path: Path) -> Path:
    source = Path(__file__).resolve().parents[1] / "examples" / "synthetic_demo_project"
    target = tmp_path / "demo"
    shutil.copytree(source, target)
    return target


def test_batch_review_reports_attention_samples_and_findings(tmp_path: Path):
    project = _copy_demo(tmp_path)
    batch = json.loads(
        (project / "workflows/demo_batch.json").read_text(encoding="utf-8")
    )
    summary = run_batch_document(project, batch, "review-demo")

    result = build_batch_review(project, "review-demo")
    assert result["sample_count"] == 3
    assert result["attention_sample_ids"] == ["DEMO-02"]
    assert result["total_output_integrity_issue_count"] == 0

    markdown = (project / result["markdown_report"]).read_text(encoding="utf-8")
    assert "DEMO-02" in markdown
    assert "MISSING_NUMERIC_VALUES" in markdown
    assert "Generated outputs" in markdown
    assert "evidence-package" in markdown
    assert "not a scientific validation" in markdown

    with (project / result["csv_report"]).open(
        "r", encoding="utf-8", newline=""
    ) as stream:
        rows = list(csv.DictReader(stream))
    attention = [row["sample_id"] for row in rows if row["attention_required"] == "True"]
    assert attention == ["DEMO-02"]
    assert summary["status"] == "succeeded"


def test_batch_review_can_write_only_csv_and_refuses_overwrite(tmp_path: Path):
    project = _copy_demo(tmp_path)
    batch = json.loads(
        (project / "workflows/demo_batch.json").read_text(encoding="utf-8")
    )
    run_batch_document(project, batch, "review-csv")
    result = build_batch_review(
        project, "review-csv", output_dir="results/reports/csv-only", output_format="csv"
    )
    assert result["markdown_report"] is None
    assert result["csv_report"].endswith("batch_review_review-csv.csv")
    with pytest.raises(FileExistsError, match="review output already exists"):
        build_batch_review(
            project, "review-csv", output_dir="results/reports/csv-only", output_format="csv"
        )


def test_batch_review_rejects_unsafe_paths_and_run_id_mismatch(tmp_path: Path):
    project = _copy_demo(tmp_path)
    with pytest.raises(ValueError, match="review output directory must remain inside"):
        build_batch_review(project, "review-unsafe", output_dir="../outside")

    summary = project / "metadata/other_summary.json"
    summary.write_text(
        json.dumps({
            "schema_version": "1.0.0",
            "batch_run_id": "not-the-requested-id",
            "samples": [{"sample_id": "S1", "status": "succeeded", "qc": {}}],
        }),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="does not match requested"):
        build_batch_review(
            project,
            "review-safe",
            summary_json="metadata/other_summary.json",
        )


def test_batch_review_exposes_verified_task_output_paths(tmp_path: Path):
    project = _copy_demo(tmp_path)
    batch = json.loads(
        (project / "workflows/demo_batch.json").read_text(encoding="utf-8")
    )
    run_batch_document(project, batch, "review-outputs")

    result = build_batch_review(project, "review-outputs")
    assert result["output_hash_verification_enabled"] is False
    markdown = (project / result["markdown_report"]).read_text(encoding="utf-8")
    assert "Generated task outputs" in markdown
    assert "evidence-package" in markdown
    with (project / result["csv_report"]).open(
        "r", encoding="utf-8", newline=""
    ) as stream:
        rows = list(csv.DictReader(stream))
    for row in rows:
        outputs = json.loads(row["task_outputs_json"])
        evidence = [item for item in outputs if item["task_id"] == "evidence-package"]
        assert evidence
        assert all(item["exists"] for item in evidence)
        assert all(item["hash_matches"] is None for item in evidence)
        assert all(item["hash_verified"] is False for item in evidence)

    verified = build_batch_review(
        project,
        "review-outputs",
        output_dir="results/reports/verified",
        verify_output_hashes=True,
    )
    assert verified["output_hash_verification_enabled"] is True
    with (project / verified["csv_report"]).open(
        "r", encoding="utf-8", newline=""
    ) as stream:
        verified_rows = list(csv.DictReader(stream))
    for row in verified_rows:
        outputs = json.loads(row["task_outputs_json"])
        evidence = [item for item in outputs if item["task_id"] == "evidence-package"]
        assert evidence
        assert all(item["hash_matches"] is True for item in evidence)


def test_batch_review_flags_output_changed_after_batch_completion(tmp_path: Path):
    project = _copy_demo(tmp_path)
    batch = json.loads(
        (project / "workflows/demo_batch.json").read_text(encoding="utf-8")
    )
    summary = run_batch_document(project, batch, "review-stale-output")
    sample = summary["samples"][0]
    state_path = project / sample["workflow_state_path"]
    workflow_state = json.loads(state_path.read_text(encoding="utf-8"))
    evidence_outputs = workflow_state["tasks"]["evidence-package"]["outputs"]
    assert evidence_outputs
    output_path = project / evidence_outputs[0]["path"]
    output_path.write_text(output_path.read_text(encoding="utf-8") + "changed\n", encoding="utf-8")

    result = build_batch_review(
        project, "review-stale-output", verify_output_hashes=True
    )
    assert summary["samples"][0]["sample_id"] in result["attention_sample_ids"]
    assert result["total_output_integrity_issue_count"] >= 1
    with (project / result["csv_report"]).open(
        "r", encoding="utf-8", newline=""
    ) as stream:
        rows = list(csv.DictReader(stream))
    first_outputs = json.loads(rows[0]["task_outputs_json"])
    stale = [item for item in first_outputs if item["path"] == evidence_outputs[0]["path"]]
    assert stale
    assert stale[0]["exists"] is True
    assert stale[0]["hash_matches"] is False
    assert rows[0]["attention_required"] == "True"
    assert int(rows[0]["output_integrity_issue_count"]) >= 1


def test_batch_review_flags_missing_task_outputs_without_rehashing(tmp_path: Path):
    project = _copy_demo(tmp_path)
    batch = json.loads(
        (project / "workflows/demo_batch.json").read_text(encoding="utf-8")
    )
    summary = run_batch_document(project, batch, "review-missing-output")
    sample = summary["samples"][0]
    state_path = project / sample["workflow_state_path"]
    workflow_state = json.loads(state_path.read_text(encoding="utf-8"))
    outputs = workflow_state["tasks"]["evidence-package"]["outputs"]
    assert outputs
    missing_path = project / outputs[0]["path"]
    missing_path.unlink()

    result = build_batch_review(project, "review-missing-output")
    assert sample["sample_id"] in result["attention_sample_ids"]
    with (project / result["csv_report"]).open(
        "r", encoding="utf-8", newline=""
    ) as stream:
        rows = list(csv.DictReader(stream))
    sample_row = next(row for row in rows if row["sample_id"] == sample["sample_id"])
    assert sample_row["attention_required"] == "True"
    assert int(sample_row["output_integrity_issue_count"]) >= 1
    assert sample_row["task_outputs_json"]


def test_batch_review_temp_path_cannot_overwrite_summary(tmp_path: Path):
    project = _copy_demo(tmp_path)
    summary_path = project / "results/reports/batch_review_temp-review.md.tmp"
    summary_path.parent.mkdir(parents=True, exist_ok=True)
    summary_path.write_text(
        json.dumps({
            "schema_version": "1.0.0",
            "batch_run_id": "temp-review",
            "samples": [{"sample_id": "S1", "status": "succeeded", "qc": {}}],
        }),
        encoding="utf-8",
    )
    before = summary_path.read_bytes()
    with pytest.raises(ValueError, match="temporary file must not overwrite"):
        build_batch_review(
            project,
            "temp-review",
            summary_json=summary_path,
            output_dir="results/reports",
        )
    assert summary_path.read_bytes() == before


def test_batch_review_never_overwrites_task_output_even_with_overwrite(tmp_path: Path):
    project = _copy_demo(tmp_path)
    state_path = project / "registry/workflow_runs/manual-state.json"
    state_path.parent.mkdir(parents=True, exist_ok=True)
    protected_output = project / "results/reports/batch_review_clash.md"
    protected_output.parent.mkdir(parents=True, exist_ok=True)
    protected_output.write_text("original evidence\n", encoding="utf-8")
    state_path.write_text(
        json.dumps({
            "tasks": {
                "evidence-package": {
                    "state": "succeeded",
                    "outputs": [{
                        "path": "results/reports/batch_review_clash.md",
                        "sha256": "not-recomputed",
                    }],
                }
            }
        }),
        encoding="utf-8",
    )
    summary_path = project / "metadata/clash-summary.json"
    summary_path.write_text(
        json.dumps({
            "schema_version": "1.0.0",
            "batch_id": "clash",
            "batch_run_id": "clash",
            "status": "succeeded",
            "counts": {"succeeded": 1, "partial": 0, "failed": 0, "pending": 0},
            "samples": [{
                "sample_id": "S1",
                "status": "succeeded",
                "workflow_state_path": "registry/workflow_runs/manual-state.json",
                "qc": {},
            }],
        }),
        encoding="utf-8",
    )
    before = protected_output.read_bytes()
    with pytest.raises(ValueError, match="must not overwrite a batch summary, workflow state or task output"):
        build_batch_review(
            project,
            "clash",
            summary_json=summary_path,
            output_dir="results/reports",
            overwrite=True,
        )
    assert protected_output.read_bytes() == before
