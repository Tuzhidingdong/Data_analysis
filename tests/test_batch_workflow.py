from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from data_analysis.core.batch import run_batch_document


def _batch_spec() -> dict:
    return {
        "schema_version": "1.0.0",
        "batch_id": "tabular-intake",
        "workflow": {
            "schema_version": "1.0.0",
            "workflow_id": "parse-${sample_id}",
            "tasks": [{
                "task_id": "parse-table",
                "handler_id": "adapter.parse",
                "config": {
                    "adapter_id": "stdlib.delimited-table",
                    "source": "${sample.source_path}",
                    "source_artifact_id": "${sample_id}",
                },
            }],
        },
        "samples": [
            {"sample_id": "S-01", "variables": {"source_path": "data/original_received/S-01.csv"}},
            {"sample_id": "S-02", "variables": {"source_path": "data/original_received/S-02.csv"}},
            {"sample_id": "S-03", "variables": {"source_path": "data/original_received/S-03.csv"}},
        ],
    }


def _write_table(path: Path, offset: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"cycle,value\n1,{offset + 1}\n2,{offset + 2}\n", encoding="utf-8")


def test_batch_isolates_sample_failure_and_resumes_independently(tmp_path: Path):
    project = tmp_path / "project"
    _write_table(project / "data/original_received/S-01.csv", 0)
    _write_table(project / "data/original_received/S-03.csv", 20)

    first = run_batch_document(project, _batch_spec(), "batch-001")
    assert first["status"] == "partial"
    assert first["counts"] == {"succeeded": 2, "partial": 0, "failed": 1, "pending": 0}
    assert [item["status"] for item in first["samples"]] == ["succeeded", "failed", "succeeded"]
    assert first["samples"][0]["qc"]["attention_required"] is False
    assert first["samples"][1]["qc"]["attention_required"] is True
    assert first["attention_sample_ids"] == ["S-02"]

    # The batch continues after the failed sample; successful raw inputs remain unchanged.
    assert (project / "data/original_received/S-01.csv").read_text().startswith("cycle,value")
    _write_table(project / "data/original_received/S-02.csv", 10)

    resumed = run_batch_document(project, _batch_spec(), "batch-001", resume=True)
    assert resumed["status"] == "succeeded"
    assert resumed["counts"] == {"succeeded": 3, "partial": 0, "failed": 0, "pending": 0}

    first_state = project / "registry/workflow_runs" / resumed["samples"][0]["sample_run_id"]
    state = json.loads(first_state.with_suffix(".json").read_text(encoding="utf-8"))
    assert state["tasks"]["parse-table"]["reused"] is True

    summary_path = project / "data/derived/batches/batch-001/batch_summary.json"
    assert json.loads(summary_path.read_text(encoding="utf-8"))["status"] == "succeeded"


def test_batch_rejects_duplicate_sample_ids_before_execution(tmp_path: Path):
    spec = _batch_spec()
    spec["samples"].append(dict(spec["samples"][0]))
    with pytest.raises(ValueError, match="duplicate sample_id"):
        run_batch_document(tmp_path / "project", spec, "batch-duplicate")
    assert not (tmp_path / "project/registry/batch_runs/batch-duplicate.json").exists()


def test_batch_rejects_unknown_template_variable_before_execution(tmp_path: Path):
    spec = _batch_spec()
    spec["workflow"]["tasks"][0]["config"]["source"] = "${sample.unknown_path}"
    with pytest.raises(ValueError, match="no batch variable"):
        run_batch_document(tmp_path / "project", spec, "batch-template")
    assert not (tmp_path / "project/registry/batch_runs/batch-template.json").exists()


def test_batch_resume_rejects_changed_batch_definition(tmp_path: Path):
    project = tmp_path / "project"
    _write_table(project / "data/original_received/S-01.csv", 0)
    _write_table(project / "data/original_received/S-02.csv", 10)
    _write_table(project / "data/original_received/S-03.csv", 20)
    spec = _batch_spec()
    run_batch_document(project, spec, "batch-locked")
    changed = _batch_spec()
    changed["samples"][0]["variables"]["source_path"] = "data/original_received/S-02.csv"
    with pytest.raises(ValueError, match="batch spec changed"):
        run_batch_document(project, changed, "batch-locked", resume=True)


def test_batch_rejects_invalid_dag_before_starting_any_sample(tmp_path: Path):
    spec = _batch_spec()
    first = spec["workflow"]["tasks"][0]
    first["depends_on"] = ["second"]
    spec["workflow"]["tasks"].append({
        "task_id": "second",
        "handler_id": "adapter.parse",
        "depends_on": ["parse-table"],
        "config": {
            "adapter_id": "stdlib.delimited-table",
            "source": "${sample.source_path}",
        },
    })
    with pytest.raises(ValueError, match="dependency cycle"):
        run_batch_document(tmp_path / "project", spec, "batch-cycle")
    assert not (tmp_path / "project/registry/batch_runs/batch-cycle.json").exists()


def test_batch_summary_includes_task_level_failure_reason(tmp_path: Path):
    project = tmp_path / "project"
    spec = _batch_spec()
    spec["workflow"]["tasks"][0]["config"]["parameters"] = {
        "encoding": "${sample.encoding}"
    }
    for item in spec["samples"]:
        item["variables"]["encoding"] = "utf-8"
        _write_table(project / item["variables"]["source_path"], 0)
    spec["samples"][1]["variables"]["encoding"] = "no-such-codec"

    result = run_batch_document(project, spec, "batch-task-failure")

    assert result["status"] == "partial"
    failed = result["samples"][1]
    assert failed["status"] == "failed"
    assert failed["qc"]["task_failure_count"] == 1
    failure = failed["qc"]["task_failures"][0]["failure"]
    assert failure["exception_type"] == "LookupError"


def test_batch_runs_parse_statistics_and_evidence_for_each_sample(tmp_path: Path):
    project = tmp_path / "project"
    spec = _batch_spec()
    spec["workflow"]["tasks"].extend([
        {
            "task_id": "statistics",
            "handler_id": "analysis.run",
            "depends_on": ["parse-table"],
            "config": {
                "operation_id": "statistics.descriptive",
                "source_from": {"task_id": "parse-table", "relative_path": "table.csv"},
                "parameters": {
                    "value_columns": ["${sample.value_column}"],
                    "group_columns": ["${sample.group_column}"],
                },
            },
        },
        {
            "task_id": "evidence",
            "handler_id": "analysis.run",
            "depends_on": ["statistics"],
            "config": {
                "operation_id": "evidence.package",
                "question": "Summarize the sample's measured values.",
                "reports": {
                    "statistics_reports": [
                        {"task_id": "statistics", "relative_path": "statistics_summary.json"}
                    ]
                },
            },
        },
    ])
    for sample, base in zip(spec["samples"], (0, 10, 20)):
        sample["variables"]["value_column"] = "capacity_mAh"
        sample["variables"]["group_column"] = "condition"
        source = project / sample["variables"]["source_path"]
        source.parent.mkdir(parents=True, exist_ok=True)
        if sample["sample_id"] == "S-02":
            source.write_text(
                f"condition,capacity_mAh\\npristine,{base + 1}\\ncycled,\\n",
                encoding="utf-8",
            )
        else:
            source.write_text(
                f"condition,capacity_mAh\\npristine,{base + 1}\\ncycled,{base + 2}\\n",
                encoding="utf-8",
            )

    result = run_batch_document(project, spec, "batch-analysis-001")

    assert result["status"] == "succeeded"
    assert result["counts"]["succeeded"] == 3
    assert result["total_issue_count"] == 1
    assert result["attention_sample_ids"] == ["S-02"]
    for sample in result["samples"]:
        state_path = project / sample["workflow_state_path"]
        workflow_state = json.loads(state_path.read_text(encoding="utf-8"))
        assert workflow_state["summary"]["status"] == "succeeded"
        assert set(workflow_state["tasks"]) == {"parse-table", "statistics", "evidence"}
        evidence_outputs = workflow_state["tasks"]["evidence"]["outputs"]
        evidence_path = project / evidence_outputs[0]["path"]
        evidence = json.loads(evidence_path.read_text(encoding="utf-8"))
        assert evidence["statistics_reports"]
        if sample["sample_id"] == "S-02":
            assert sample["qc"]["metrics"]["statistics_missing_value_count"] == 1
            assert sample["qc"]["attention_required"] is True


def test_batch_template_preserves_numeric_and_boolean_variable_types():
    from data_analysis.core.batch import _render

    rendered = _render({
        "threshold": "${sample.threshold}",
        "strict": "${sample.strict}",
        "label": "sample-${sample_id}-threshold-${sample.threshold}",
    }, "S-01", {"threshold": 0.25, "strict": True})
    assert rendered["threshold"] == 0.25
    assert isinstance(rendered["threshold"], float)
    assert rendered["strict"] is True
    assert rendered["label"] == "sample-S-01-threshold-0.25"


def test_multimodal_batch_example_renders_with_supported_task_graph():
    from data_analysis.core.batch import _prepare_batch
    from data_analysis.core.workflow import WorkflowEngine

    example = Path(__file__).resolve().parents[1] / "examples" / "batches" / "multimodal_sample_batch.json"
    document = json.loads(example.read_text(encoding="utf-8"))
    _, _, prepared = _prepare_batch(document)
    _, tasks = load_workflow_spec(prepared[0]["workflow_document"])
    ordered = WorkflowEngine._topological_order(tasks)
    assert len(ordered) == 10
    assert ordered[-1].task_id == "evidence-package"
    xrd_task = next(item for item in tasks if item.task_id == "xrd-peaks")
    assert xrd_task.config["parameters"]["min_prominence"] == 10.0
    eis_task = next(item for item in tasks if item.task_id == "parse-eis")
    assert eis_task.config["parameters"]["imaginary_convention"] == "imaginary"



def test_synthetic_demo_project_runs_end_to_end(tmp_path: Path):
    fixture_root = Path(__file__).resolve().parents[1] / "examples" / "synthetic_demo_project"
    project = tmp_path / "synthetic_demo_project"
    shutil.copytree(fixture_root, project)
    document = json.loads(
        (project / "workflows/demo_batch.json").read_text(encoding="utf-8")
    )

    result = run_batch_document(project, document, "synthetic-demo-ci")

    assert result["status"] == "succeeded"
    assert result["counts"] == {
        "succeeded": 3, "partial": 0, "failed": 0, "pending": 0
    }
    assert result["total_issue_count"] == 1
    assert result["attention_sample_ids"] == ["DEMO-02"]

    for sample in result["samples"]:
        assert sample["qc"]["attention_required"] is (sample["sample_id"] == "DEMO-02")
        state_path = project / sample["workflow_state_path"]
        workflow_state = json.loads(state_path.read_text(encoding="utf-8"))
        evidence_task = workflow_state["tasks"]["evidence-package"]
        evidence_path = project / evidence_task["outputs"][0]["path"]
        evidence = json.loads(evidence_path.read_text(encoding="utf-8"))
        assert evidence["statistics_reports"]
