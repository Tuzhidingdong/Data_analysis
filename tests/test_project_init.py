from __future__ import annotations

import json
from pathlib import Path

import pytest

from data_analysis.core.project import initialize_project
from data_analysis.core.batch import run_batch_document
from data_analysis.core.workflow_cli import load_workflow_spec


def test_initialize_project_creates_workspace_and_valid_starter_batch(tmp_path: Path):
    project = tmp_path / "new-study"
    result = initialize_project(project, "Zinc electrolyte study")

    assert result["project_name"] == "Zinc electrolyte study"
    for relative in (
        "data/original_received",
        "data/derived",
        "registry/artifacts",
        "registry/workflow_runs",
        "registry/batch_runs",
        "metadata",
        "workflows",
        "results/figures",
        "results/tables",
        "results/reports",
    ):
        assert (project / relative).is_dir()

    sample_manifest = project / "metadata/sample_manifest.csv"
    assert sample_manifest.read_text(encoding="utf-8").startswith(
        "sample_id,sample_name,condition_id,replicate_id,source_file,notes"
    )

    batch = json.loads((project / "workflows/batch_template.json").read_text(encoding="utf-8"))
    batch["samples"][0] = {
        "sample_id": "S1",
        "variables": {
            "source_file": "data/original_received/S1.csv",
            "value_column": "capacity",
            "group_column": "condition",
        },
    }
    workflow_id, tasks = load_workflow_spec(batch["workflow"])
    assert workflow_id == "tabular-parse-statistics-evidence"
    assert [task.handler_id for task in tasks] == [
        "adapter.parse", "analysis.run", "analysis.run"
    ]


def test_initialize_project_refuses_non_empty_target(tmp_path: Path):
    project = tmp_path / "existing"
    project.mkdir()
    marker = project / "keep.txt"
    marker.write_text("do not overwrite", encoding="utf-8")
    with pytest.raises(FileExistsError, match="refusing to overwrite"):
        initialize_project(project)
    assert marker.read_text(encoding="utf-8") == "do not overwrite"



def test_initialized_project_runs_starter_batch_end_to_end(tmp_path: Path):
    project = tmp_path / "ready-to-run-study"
    initialize_project(project, "Ready to run study")

    source = project / "data/original_received/S1.csv"
    source.write_text(
        "condition,capacity_mAh\\n"
        "pristine,100.0\\n"
        "pristine,101.0\\n"
        "cycled,92.0\\n"
        "cycled,91.0\\n",
        encoding="utf-8",
    )

    batch_path = project / "workflows/batch_template.json"
    batch = json.loads(batch_path.read_text(encoding="utf-8"))
    batch["batch_id"] = "initializer-integration"
    batch["samples"] = [{
        "sample_id": "S1",
        "variables": {
            "source_file": "data/original_received/S1.csv",
            "value_column": "capacity_mAh",
            "group_column": "condition",
        },
    }]
    batch_path.write_text(json.dumps(batch, indent=2) + "\\n", encoding="utf-8")

    result = run_batch_document(project, batch, "initializer-integration")

    assert result["status"] == "succeeded"
    assert result["counts"]["succeeded"] == 1
    assert result["total_issue_count"] == 0
    assert result["attention_sample_ids"] == []
    sample = result["samples"][0]
    assert sample["sample_id"] == "S1"
    assert sample["qc"]["attention_required"] is False

    state_path = project / sample["workflow_state_path"]
    workflow_state = json.loads(state_path.read_text(encoding="utf-8"))
    evidence_task = workflow_state["tasks"]["evidence-package"]
    evidence_path = project / evidence_task["outputs"][0]["path"]
    evidence = json.loads(evidence_path.read_text(encoding="utf-8"))
    assert evidence["statistics_reports"]
