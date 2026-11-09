from __future__ import annotations

from pathlib import Path

import pytest

from data_analysis.core.workflow import TaskContext, WorkflowEngine, WorkflowTask


def _write_value(context: TaskContext, config):
    target = context.output_dir / "value.txt"
    target.write_text(str(config["value"]), encoding="utf-8")
    return {"value": config["value"]}


def _combine(context: TaskContext, config):
    upstream = context.dependencies[config["dependency"]]
    value = upstream["value"] + config.get("increment", 0)
    (context.output_dir / "combined.txt").write_text(str(value), encoding="utf-8")
    return {"value": value}


def test_workflow_executes_dag_and_records_output_hashes(tmp_path: Path):
    engine = WorkflowEngine(tmp_path, {"write": _write_value, "combine": _combine})
    tasks = [
        WorkflowTask(task_id="second", handler_id="combine", depends_on=("first",),
                     config={"dependency": "first", "increment": 2}),
        WorkflowTask(task_id="first", handler_id="write", config={"value": 5}),
    ]
    record = engine.execute("unit-workflow", "run-001", tasks)
    assert record["summary"]["status"] == "succeeded"
    assert record["tasks"]["first"]["result"]["value"] == 5
    assert record["tasks"]["second"]["result"]["value"] == 7
    assert len(record["tasks"]["first"]["outputs"]) == 1
    assert Path(tmp_path, record["tasks"]["first"]["outputs"][0]["path"]).is_file()


def test_workflow_resume_reuses_unchanged_tasks(tmp_path: Path):
    calls = {"count": 0}

    def handler(context: TaskContext, config):
        calls["count"] += 1
        (context.output_dir / "out.txt").write_text("stable", encoding="utf-8")
        return {"value": config["value"]}

    engine = WorkflowEngine(tmp_path, {"handler": handler})
    task = WorkflowTask(task_id="only", handler_id="handler", config={"value": 1})
    first = engine.execute("resume-workflow", "run-002", [task])
    second = engine.execute("resume-workflow", "run-002", [task], resume=True)
    assert calls["count"] == 1
    assert first["tasks"]["only"]["state"] == "succeeded"
    assert second["tasks"]["only"]["reused"] is True
    assert second["summary"]["reused_task_count"] == 1


def test_workflow_input_change_invalidates_task_and_dependents(tmp_path: Path):
    calls = {"source": 0, "dependent": 0}
    source_file = tmp_path / "incoming.txt"
    source_file.write_text("one", encoding="utf-8")

    def source_handler(context: TaskContext, config):
        calls["source"] += 1
        value = source_file.read_text(encoding="utf-8")
        (context.output_dir / "source.txt").write_text(value, encoding="utf-8")
        return {"value": value}

    def dependent_handler(context: TaskContext, config):
        calls["dependent"] += 1
        value = context.dependencies["source"]["value"]
        (context.output_dir / "dependent.txt").write_text(value, encoding="utf-8")
        return {"value": value}

    engine = WorkflowEngine(tmp_path, {"source": source_handler, "dependent": dependent_handler})
    tasks = [
        WorkflowTask(task_id="source", handler_id="source", input_files=("incoming.txt",)),
        WorkflowTask(task_id="dependent", handler_id="dependent", depends_on=("source",)),
    ]
    engine.execute("invalidate-workflow", "run-003", tasks)
    source_file.write_text("two", encoding="utf-8")
    updated = engine.execute("invalidate-workflow", "run-003", tasks, resume=True)
    assert calls == {"source": 2, "dependent": 2}
    assert updated["tasks"]["dependent"]["result"]["value"] == "two"


def test_workflow_failure_skips_dependents_but_runs_independent_tasks(tmp_path: Path):
    def fail(context: TaskContext, config):
        raise RuntimeError("controlled failure")

    engine = WorkflowEngine(tmp_path, {"fail": fail, "write": _write_value})
    tasks = [
        WorkflowTask(task_id="broken", handler_id="fail"),
        WorkflowTask(task_id="blocked", handler_id="write", depends_on=("broken",),
                     config={"value": 1}),
        WorkflowTask(task_id="independent", handler_id="write", config={"value": 9}),
    ]
    result = engine.execute("failure-workflow", "run-004", tasks)
    assert result["tasks"]["broken"]["state"] == "failed"
    assert result["tasks"]["blocked"]["state"] == "skipped"
    assert result["tasks"]["independent"]["state"] == "succeeded"
    assert result["summary"]["status"] == "failed"


def test_workflow_rejects_cycles_and_project_escape(tmp_path: Path):
    engine = WorkflowEngine(tmp_path, {"write": _write_value})
    cyclic = [
        WorkflowTask(task_id="a", handler_id="write", depends_on=("b",), config={"value": 1}),
        WorkflowTask(task_id="b", handler_id="write", depends_on=("a",), config={"value": 2}),
    ]
    with pytest.raises(ValueError, match="cycle"):
        engine.execute("cycle", "run-005", cyclic)
    outside = tmp_path.parent / "outside.txt"
    outside.write_text("x", encoding="utf-8")
    task = WorkflowTask(task_id="escape", handler_id="write", input_files=(str(outside),),
                        config={"value": 1})
    with pytest.raises(ValueError, match="inside project root"):
        engine.execute("escape", "run-006", [task])


def test_workflow_requires_explicit_acceptance_of_partial_dependency(tmp_path: Path):
    def partial(context: TaskContext, config):
        (context.output_dir / "partial.txt").write_text("partial", encoding="utf-8")
        return {"status": "partial"}

    engine = WorkflowEngine(tmp_path, {"partial": partial, "write": _write_value})
    tasks = [
        WorkflowTask(task_id="partial", handler_id="partial"),
        WorkflowTask(task_id="next", handler_id="write", depends_on=("partial",),
                     config={"value": 1}),
    ]
    result = engine.execute("partial-workflow", "run-007", tasks)
    assert result["tasks"]["partial"]["state"] == "partial"
    assert result["tasks"]["next"]["state"] == "skipped"


def test_workflow_retry_preserves_attempt_history(tmp_path: Path):
    calls = {"count": 0}

    def flaky(context: TaskContext, config):
        calls["count"] += 1
        if calls["count"] == 1:
            raise RuntimeError("first attempt fails")
        (context.output_dir / "ok.txt").write_text("ok", encoding="utf-8")
        return {"value": "ok"}

    engine = WorkflowEngine(tmp_path, {"flaky": flaky})
    task = WorkflowTask(task_id="retry-task", handler_id="flaky")
    first = engine.execute("retry-workflow", "run-008", [task])
    second = engine.execute("retry-workflow", "run-008", [task], resume=True)
    assert first["tasks"]["retry-task"]["state"] == "failed"
    assert second["tasks"]["retry-task"]["state"] == "succeeded"
    assert [item["attempt"] for item in second["tasks"]["retry-task"]["attempts"]] == [1, 2]


def test_workflow_rejects_path_like_task_ids(tmp_path: Path):
    with pytest.raises(ValueError, match="safe filename"):
        WorkflowTask(task_id="../escape", handler_id="write")
