"""Execute JSON-defined local workflows using explicitly selected built-in adapters."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from data_analysis.core.adapters import get_adapter
from data_analysis.core.workflow import TaskContext, WorkflowEngine, WorkflowTask


def _adapter_parse(context: TaskContext, config: dict[str, Any]) -> dict[str, Any]:
    adapter_id = config.get("adapter_id")
    source_value = config.get("source")
    parameters = config.get("parameters", {})
    if not isinstance(adapter_id, str) or not adapter_id.strip():
        raise ValueError("adapter.parse config requires adapter_id")
    if not isinstance(source_value, str) or not source_value.strip():
        raise ValueError("adapter.parse config requires a project-relative source")
    source = Path(source_value)
    if source.is_absolute():
        raise ValueError("adapter.parse source must be project-relative")
    source_path = (context.project_root / source).resolve()
    try:
        source_path.relative_to(context.project_root)
    except ValueError as exc:
        raise ValueError("adapter.parse source escapes project root") from exc
    if not isinstance(parameters, dict):
        raise ValueError("adapter.parse parameters must be a JSON object")
    if "source_artifact_id" in parameters:
        raise ValueError("source_artifact_id must be supplied at the task config level")
    adapter = get_adapter(adapter_id)
    capability = adapter.check_capability()
    if not capability.available:
        raise RuntimeError(capability.reason or f"adapter {adapter_id!r} is unavailable")
    result = adapter.parse(
        source_path,
        context.output_dir,
        source_artifact_id=config.get("source_artifact_id"),
        **parameters,
    )
    from data_analysis.core.contracts import to_dict

    return to_dict(result)


def load_workflow_spec(path: str | Path) -> tuple[str, list[WorkflowTask]]:
    spec_path = Path(path).expanduser().resolve()
    document = json.loads(spec_path.read_text(encoding="utf-8"))
    if not isinstance(document, dict):
        raise ValueError("workflow spec root must be a JSON object")
    if document.get("schema_version") != "1.0.0":
        raise ValueError("workflow spec schema_version must be 1.0.0")
    workflow_id = document.get("workflow_id")
    if not isinstance(workflow_id, str) or not workflow_id.strip():
        raise ValueError("workflow spec requires a non-empty workflow_id")
    raw_tasks = document.get("tasks")
    if not isinstance(raw_tasks, list) or not raw_tasks:
        raise ValueError("workflow spec tasks must be a non-empty array")

    tasks: list[WorkflowTask] = []
    for index, item in enumerate(raw_tasks):
        if not isinstance(item, dict):
            raise ValueError(f"workflow tasks[{index}] must be an object")
        task_id = item.get("task_id")
        handler_id = item.get("handler_id")
        if handler_id != "adapter.parse":
            raise ValueError(
                f"workflow tasks[{index}] handler_id must be 'adapter.parse' in this runtime version"
            )
        config = item.get("config", {})
        if not isinstance(config, dict):
            raise ValueError(f"workflow tasks[{index}] config must be an object")
        source = config.get("source")
        if not isinstance(source, str) or not source.strip() or Path(source).is_absolute():
            raise ValueError(f"workflow tasks[{index}] config.source must be project-relative")
        input_files = item.get("input_files", [])
        if not isinstance(input_files, list) or not all(isinstance(x, str) for x in input_files):
            raise ValueError(f"workflow tasks[{index}] input_files must be an array of strings")
        if source not in input_files:
            input_files = [*input_files, source]
        depends_on = item.get("depends_on", [])
        if not isinstance(depends_on, list) or not all(isinstance(x, str) for x in depends_on):
            raise ValueError(f"workflow tasks[{index}] depends_on must be an array of strings")
        tasks.append(
            WorkflowTask(
                task_id=task_id,
                handler_id=handler_id,
                handler_version=item.get("handler_version", "1.0.0"),
                depends_on=tuple(depends_on),
                input_files=tuple(input_files),
                config=config,
                allow_partial_dependencies=item.get("allow_partial_dependencies", False),
            )
        )
    return workflow_id, tasks


def run_workflow_spec(
    project_root: str | Path,
    workflow_json: str | Path,
    run_id: str,
    *,
    resume: bool = False,
) -> dict[str, Any]:
    workflow_id, tasks = load_workflow_spec(workflow_json)
    engine = WorkflowEngine(
        project_root,
        handlers={"adapter.parse": _adapter_parse},
    )
    return engine.execute(workflow_id, run_id, tasks, resume=resume)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-root", required=True, type=Path)
    parser.add_argument("--workflow-json", required=True, type=Path)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args()
    result = run_workflow_spec(
        args.project_root,
        args.workflow_json,
        args.run_id,
        resume=args.resume,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["summary"]["status"] == "succeeded" else 1


if __name__ == "__main__":
    raise SystemExit(main())
