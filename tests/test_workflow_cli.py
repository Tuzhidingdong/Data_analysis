from __future__ import annotations

import json
from pathlib import Path

import pytest

from data_analysis.core.workflow_cli import load_workflow_spec, run_workflow_spec


def _project(tmp_path: Path) -> tuple[Path, Path]:
    project = tmp_path / "project"
    incoming = project / "data" / "original_received"
    incoming.mkdir(parents=True)
    (incoming / "sample.csv").write_text(
        "Freq/Hz,Re(Z)/Ohm,Im(Z)/Ohm\n1000,10,-1\n100,12,-4\n10,15,-2\n",
        encoding="utf-8",
    )
    return project, incoming / "sample.csv"


def _write_spec(path: Path, source: str = "data/original_received/sample.csv") -> None:
    path.write_text(
        json.dumps(
            {
                "schema_version": "1.0.0",
                "workflow_id": "eis-parse-batch",
                "tasks": [
                    {
                        "task_id": "parse-eis",
                        "handler_id": "adapter.parse",
                        "config": {
                            "adapter_id": "stdlib.eis-table",
                            "source": source,
                            "source_artifact_id": "ART-EIS-1",
                        },
                    }
                ],
            }
        ),
        encoding="utf-8",
    )


def test_workflow_cli_runs_explicit_adapter_and_writes_state(tmp_path: Path):
    project, _ = _project(tmp_path)
    spec = tmp_path / "workflow.json"
    _write_spec(spec)
    result = run_workflow_spec(project, spec, "eis-run-01")
    task = result["tasks"]["parse-eis"]
    assert result["summary"]["status"] == "succeeded"
    assert task["result"]["adapter_id"] == "stdlib.eis-table"
    assert task["result"]["status"] == "parsed"
    assert any(item["path"].endswith("eis_spectrum.csv") for item in task["outputs"])
    state_path = project / "registry" / "workflow_runs" / "eis-run-01.json"
    assert state_path.is_file()


def test_workflow_cli_resume_uses_verified_outputs(tmp_path: Path):
    project, _ = _project(tmp_path)
    spec = tmp_path / "workflow.json"
    _write_spec(spec)
    first = run_workflow_spec(project, spec, "eis-run-02")
    second = run_workflow_spec(project, spec, "eis-run-02", resume=True)
    assert first["tasks"]["parse-eis"]["reused"] is False
    assert second["tasks"]["parse-eis"]["reused"] is True
    assert second["summary"]["reused_task_count"] == 1


def test_workflow_cli_hashes_input_and_reprocesses_changes(tmp_path: Path):
    project, source = _project(tmp_path)
    spec = tmp_path / "workflow.json"
    _write_spec(spec)
    run_workflow_spec(project, spec, "eis-run-03")
    source.write_text(
        "Freq/Hz,Re(Z)/Ohm,Im(Z)/Ohm\n1000,20,-1\n100,22,-4\n10,25,-2\n",
        encoding="utf-8",
    )
    result = run_workflow_spec(project, spec, "eis-run-03", resume=True)
    assert result["tasks"]["parse-eis"]["reused"] is False
    assert result["tasks"]["parse-eis"]["attempts"][-1]["attempt"] == 2


def test_workflow_cli_rejects_source_outside_project(tmp_path: Path):
    project, _ = _project(tmp_path)
    spec = tmp_path / "workflow.json"
    _write_spec(spec, "../outside.csv")
    with pytest.raises(ValueError, match="inside project root"):
        run_workflow_spec(project, spec, "eis-run-04")


def test_workflow_spec_requires_known_handler(tmp_path: Path):
    spec = tmp_path / "workflow.json"
    spec.write_text(
        json.dumps(
            {
                "schema_version": "1.0.0",
                "workflow_id": "bad",
                "tasks": [
                    {"task_id": "x", "handler_id": "python.import", "config": {}}
                ],
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="handler_id"):
        load_workflow_spec(spec)


def test_workflow_spec_fingerprint_version_includes_adapter_and_operation_versions(tmp_path: Path):
    from data_analysis.core.workflow_cli import load_workflow_spec

    spec = tmp_path / "workflow.json"
    spec.write_text(
        json.dumps(
            {
                "schema_version": "1.0.0",
                "workflow_id": "version-test",
                "tasks": [
                    {
                        "task_id": "stats",
                        "handler_id": "analysis.run",
                        "config": {
                            "operation_id": "statistics.descriptive",
                            "source": "data/original_received/results.csv",
                            "parameters": {"value_columns": ["value"]},
                        },
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    _, tasks = load_workflow_spec(spec)
    assert "workflow-cli@1.3.0" in tasks[0].handler_version
    assert "statistics.descriptive@0.1.0" in tasks[0].handler_version


def test_workflow_analysis_allowlist_matches_operations_registry():
    from data_analysis.core.workflow_cli import ANALYSIS_OPERATION_VERSIONS

    root = Path(__file__).resolve().parents[1]
    registry = json.loads((root / "registries" / "operations.json").read_text(encoding="utf-8"))
    executable = {
        item["operation_id"]: item["workflow_operation_version"]
        for item in registry["operations"]
        if item.get("workflow_handler_id") == "analysis.run"
    }
    assert executable == ANALYSIS_OPERATION_VERSIONS
