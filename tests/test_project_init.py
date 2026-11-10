from __future__ import annotations

import json
from pathlib import Path

import pytest

from data_analysis.core.project import initialize_project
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
