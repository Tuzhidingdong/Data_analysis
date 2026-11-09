"""Minimal local DAG workflow execution with resumable, hash-verified tasks.

Execution is sequential and handlers are supplied explicitly by the caller.
This module does not infer scientific operations or dynamically import plugins.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from data_analysis.core.contracts import TaskResult, to_dict

_HANDLER = Callable[["TaskContext", Mapping[str, Any]], Any]
_RUN_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,99}$")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _json_value(value: Any) -> Any:
    if hasattr(value, "__dataclass_fields__"):
        value = to_dict(value)
    return json.loads(json.dumps(value, ensure_ascii=False, allow_nan=False))


@dataclass(frozen=True)
class WorkflowTask:
    task_id: str
    handler_id: str
    handler_version: str = "1.0.0"
    depends_on: tuple[str, ...] = ()
    input_files: tuple[str, ...] = ()
    config: Mapping[str, Any] = field(default_factory=dict)
    allow_partial_dependencies: bool = False

    def __post_init__(self) -> None:
        for name in ("task_id", "handler_id", "handler_version"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{name} must be a non-empty string")
        if not _RUN_ID.fullmatch(self.task_id):
            raise ValueError("task_id must use safe filename characters (letters, digits, dot, underscore, hyphen)")
        if not all(isinstance(item, str) and item.strip() for item in self.depends_on):
            raise ValueError("depends_on entries must be non-empty strings")
        if not all(isinstance(item, str) and item.strip() for item in self.input_files):
            raise ValueError("input_files entries must be non-empty strings")
        if self.task_id in self.depends_on:
            raise ValueError(f"task {self.task_id!r} cannot depend on itself")
        if len(set(self.depends_on)) != len(self.depends_on):
            raise ValueError(f"task {self.task_id!r} has duplicate dependencies")
        if not isinstance(self.allow_partial_dependencies, bool):
            raise ValueError("allow_partial_dependencies must be boolean")
        if not isinstance(self.config, Mapping):
            raise ValueError("config must be a mapping")
        _canonical(dict(self.config))


@dataclass(frozen=True)
class TaskContext:
    project_root: Path
    run_id: str
    task_id: str
    output_dir: Path
    dependencies: Mapping[str, Any]
    dependency_outputs: Mapping[str, tuple[Mapping[str, str], ...]] = field(default_factory=dict)


class WorkflowEngine:
    """A sequential local DAG runner with append-preserving attempts and resume."""

    def __init__(
        self,
        project_root: str | Path,
        handlers: Mapping[str, _HANDLER],
        *,
        state_dir: str | Path | None = None,
        derived_dir: str | Path | None = None,
    ):
        self.project_root = Path(project_root).expanduser().resolve()
        self.project_root.mkdir(parents=True, exist_ok=True)
        self.state_dir = self._inside_root(
            Path(state_dir) if state_dir is not None else self.project_root / "registry" / "workflow_runs"
        )
        self.derived_dir = self._inside_root(
            Path(derived_dir) if derived_dir is not None else self.project_root / "data" / "derived" / "workflows"
        )
        self.handlers = dict(handlers)
        for handler_id, handler in self.handlers.items():
            if not isinstance(handler_id, str) or not handler_id.strip() or not callable(handler):
                raise ValueError("handlers must map non-empty IDs to callables")
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.derived_dir.mkdir(parents=True, exist_ok=True)

    def _inside_root(self, path: Path) -> Path:
        absolute = (path if path.is_absolute() else self.project_root / path).resolve()
        try:
            absolute.relative_to(self.project_root)
        except ValueError as exc:
            raise ValueError(f"workflow path must remain inside project root: {path}") from exc
        return absolute

    def _input_record(self, relative: str) -> dict[str, str]:
        if not isinstance(relative, str) or not relative.strip():
            raise ValueError("input_files entries must be non-empty project-relative paths")
        path = self._inside_root(Path(relative))
        if not path.is_file():
            raise FileNotFoundError(path)
        return {"path": path.relative_to(self.project_root).as_posix(), "sha256": _sha256(path)}

    @staticmethod
    def _topological_order(tasks: Sequence[WorkflowTask]) -> list[WorkflowTask]:
        by_id: dict[str, WorkflowTask] = {}
        for task in tasks:
            if not isinstance(task, WorkflowTask):
                raise TypeError("tasks must contain WorkflowTask instances")
            if task.task_id in by_id:
                raise ValueError(f"duplicate task ID: {task.task_id}")
            by_id[task.task_id] = task
        for task in tasks:
            missing = sorted(set(task.depends_on) - set(by_id))
            if missing:
                raise ValueError(f"task {task.task_id!r} has unknown dependencies: {missing}")

        state: dict[str, int] = {}
        ordered: list[WorkflowTask] = []

        def visit(task_id: str) -> None:
            mark = state.get(task_id, 0)
            if mark == 1:
                raise ValueError(f"workflow contains a dependency cycle at task {task_id!r}")
            if mark == 2:
                return
            state[task_id] = 1
            for dependency in by_id[task_id].depends_on:
                visit(dependency)
            state[task_id] = 2
            ordered.append(by_id[task_id])

        for task in tasks:
            visit(task.task_id)
        return ordered

    def _state_path(self, run_id: str) -> Path:
        if not isinstance(run_id, str) or not _RUN_ID.fullmatch(run_id):
            raise ValueError("run_id must be 1-100 safe filename characters")
        return self.state_dir / f"{run_id}.json"

    def _write_state(self, path: Path, record: dict[str, Any]) -> None:
        record["updated_at"] = _now()
        temporary = path.with_name(path.name + ".tmp")
        temporary.write_text(
            json.dumps(record, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n",
            encoding="utf-8",
        )
        temporary.replace(path)

    def _collect_outputs(self, output_dir: Path) -> list[dict[str, str]]:
        outputs: list[dict[str, str]] = []
        for path in sorted(output_dir.rglob("*")):
            if path.is_symlink():
                raise ValueError(f"workflow task output must not contain symlinks: {path}")
            if not path.is_file():
                continue
            absolute = self._inside_root(path)
            outputs.append({
                "path": absolute.relative_to(self.project_root).as_posix(),
                "sha256": _sha256(absolute),
            })
        return outputs

    def _outputs_valid(self, outputs: Any) -> bool:
        if not isinstance(outputs, list):
            return False
        try:
            for item in outputs:
                path = self._inside_root(Path(item["path"]))
                if not path.is_file() or _sha256(path) != item.get("sha256"):
                    return False
            return True
        except (KeyError, TypeError, ValueError, OSError):
            return False

    def execute(
        self,
        workflow_id: str,
        run_id: str,
        tasks: Sequence[WorkflowTask],
        *,
        resume: bool = False,
    ) -> dict[str, Any]:
        if not isinstance(workflow_id, str) or not workflow_id.strip():
            raise ValueError("workflow_id must be a non-empty string")
        ordered = self._topological_order(tasks)
        if not ordered:
            raise ValueError("workflow must contain at least one task")
        for task in ordered:
            if task.handler_id not in self.handlers:
                raise KeyError(f"no handler registered for {task.handler_id!r}")

        state_path = self._state_path(run_id)
        if resume:
            if not state_path.is_file():
                raise FileNotFoundError(f"no prior workflow state to resume: {state_path}")
            record = json.loads(state_path.read_text(encoding="utf-8"))
            if record.get("workflow_id") != workflow_id or record.get("run_id") != run_id:
                raise ValueError("existing workflow state does not match workflow_id/run_id")
            if record.get("schema_version") != "1.0.0":
                raise ValueError("unsupported workflow state schema version")
        else:
            if state_path.exists():
                raise FileExistsError(f"workflow state already exists; use resume=True or a new run_id: {state_path}")
            record = {
                "schema_version": "1.0.0",
                "workflow_id": workflow_id,
                "run_id": run_id,
                "created_at": _now(),
                "updated_at": _now(),
                "tasks": {},
            }
            self._write_state(state_path, record)

        task_records: dict[str, dict[str, Any]] = record.setdefault("tasks", {})
        result_values: dict[str, Any] = {}
        fingerprint_by_id: dict[str, str] = {}

        for task in ordered:
            input_records = [self._input_record(path) for path in task.input_files]
            dependencies = {
                dependency: {
                    "fingerprint": fingerprint_by_id[dependency],
                    "outputs": task_records[dependency].get("outputs", []),
                }
                for dependency in task.depends_on
            }
            fingerprint_payload = {
                "task_id": task.task_id,
                "handler_id": task.handler_id,
                "handler_version": task.handler_version,
                "config": dict(task.config),
                "inputs": input_records,
                "dependencies": dependencies,
            }
            fingerprint = hashlib.sha256(_canonical(fingerprint_payload).encode("utf-8")).hexdigest()
            fingerprint_by_id[task.task_id] = fingerprint
            previous = task_records.get(task.task_id, {})
            task_spec_record = {
                "task_id": task.task_id,
                "handler_id": task.handler_id,
                "handler_version": task.handler_version,
                "depends_on": list(task.depends_on),
                "input_files": list(task.input_files),
                "config": dict(task.config),
            }
            dependency_states = [task_records[item]["state"] for item in task.depends_on]
            blocked = any(state in {"failed", "skipped", "cancelled", "stale"} for state in dependency_states)
            partial_blocked = (
                not task.allow_partial_dependencies and any(state == "partial" for state in dependency_states)
            )

            if blocked or partial_blocked:
                task_result = TaskResult(
                    task_id=task.task_id,
                    state="skipped",
                    failure={"reason": "dependency did not produce an accepted result",
                             "dependency_states": dict(zip(task.depends_on, dependency_states))},
                )
                task_records[task.task_id] = {
                    "task": task_spec_record,
                    "fingerprint": fingerprint,
                    "state": "skipped",
                    "attempts": previous.get("attempts", []),
                    "result": None,
                    "outputs": [],
                    "task_result": to_dict(task_result),
                    "reused": False,
                }
                self._write_state(state_path, record)
                continue

            if (
                resume
                and previous.get("fingerprint") == fingerprint
                and previous.get("state") in {"succeeded", "partial"}
                and self._outputs_valid(previous.get("outputs", []))
            ):
                reused = dict(previous)
                reused["task"] = task_spec_record
                reused["reused"] = True
                task_records[task.task_id] = reused
                result_values[task.task_id] = previous.get("result")
                self._write_state(state_path, record)
                continue

            attempts = list(previous.get("attempts", []))
            attempt_number = len(attempts) + 1
            output_parent = self.derived_dir / run_id / task.task_id / fingerprint[:12]
            output_dir = output_parent / f"attempt-{attempt_number:03d}"
            while output_dir.exists():
                attempt_number += 1
                output_dir = output_parent / f"attempt-{attempt_number:03d}"
            output_dir.mkdir(parents=True, exist_ok=False)
            started = _now()
            try:
                dependency_output_records: dict[str, tuple[Mapping[str, str], ...]] = {}
                for dependency in task.depends_on:
                    dependency_record = task_records[dependency]
                    output_dir_value = (
                        dependency_record.get("attempts", [])[-1].get("output_dir")
                        if dependency_record.get("attempts") else None
                    )
                    relative_root = Path(output_dir_value) if output_dir_value else None
                    items = []
                    for output in dependency_record.get("outputs", []):
                        output_path = Path(output["path"])
                        relative_output = (
                            output_path.relative_to(relative_root).as_posix()
                            if relative_root is not None else output_path.name
                        )
                        items.append({
                            "path": output_path.as_posix(),
                            "relative_path": relative_output,
                            "sha256": output["sha256"],
                        })
                    dependency_output_records[dependency] = tuple(items)
                context = TaskContext(
                    project_root=self.project_root,
                    run_id=run_id,
                    task_id=task.task_id,
                    output_dir=output_dir,
                    dependencies={key: result_values.get(key) for key in task.depends_on},
                    dependency_outputs=dependency_output_records,
                )
                returned = self.handlers[task.handler_id](context, task.config)
                result_payload = _json_value(returned)
                outputs = self._collect_outputs(output_dir)
                returned_status = (
                    getattr(returned, "status", None)
                    if not isinstance(returned, dict)
                    else returned.get("status")
                )
                state = (
                    "partial" if returned_status == "partial"
                    else "failed" if returned_status in {"failed", "unsupported", "ambiguous"}
                    else "succeeded"
                )
                finished = _now()
                task_result = TaskResult(
                    task_id=task.task_id,
                    state=state,
                    started_at=started,
                    finished_at=finished,
                    exit_code=1 if state == "failed" else 0,
                    result_refs=tuple(item["path"] for item in outputs),
                    failure=(
                        {"handler_returned_status": returned_status}
                        if state == "failed" else None
                    ),
                )
                attempt = {
                    "attempt": attempt_number,
                    "started_at": started,
                    "finished_at": finished,
                    "state": state,
                    "output_dir": output_dir.relative_to(self.project_root).as_posix(),
                }
                attempts.append(attempt)
                task_records[task.task_id] = {
                    "task": task_spec_record,
                    "fingerprint": fingerprint,
                    "state": state,
                    "attempts": attempts,
                    "result": result_payload,
                    "outputs": outputs,
                    "task_result": to_dict(task_result),
                    "reused": False,
                }
                result_values[task.task_id] = result_payload
            except Exception as exc:
                finished = _now()
                attempt = {
                    "attempt": attempt_number,
                    "started_at": started,
                    "finished_at": finished,
                    "state": "failed",
                    "output_dir": output_dir.relative_to(self.project_root).as_posix(),
                }
                attempts.append(attempt)
                try:
                    failed_outputs = self._collect_outputs(output_dir)
                    output_diagnostic = None
                except Exception as output_exc:
                    failed_outputs = []
                    output_diagnostic = f"{type(output_exc).__name__}: {output_exc}"
                failure = {"exception_type": type(exc).__name__, "message": str(exc)}
                if output_diagnostic:
                    failure["output_collection_error"] = output_diagnostic
                task_result = TaskResult(
                    task_id=task.task_id,
                    state="failed",
                    started_at=started,
                    finished_at=finished,
                    exit_code=1,
                    failure=failure,
                )
                task_records[task.task_id] = {
                    "task": task_spec_record,
                    "fingerprint": fingerprint,
                    "state": "failed",
                    "attempts": attempts,
                    "result": None,
                    "outputs": failed_outputs,
                    "task_result": to_dict(task_result),
                    "reused": False,
                }
            self._write_state(state_path, record)

        states = [task_records[task.task_id]["state"] for task in ordered]
        overall = "failed" if "failed" in states else "partial" if any(
            item in {"partial", "skipped"} for item in states
        ) else "succeeded"
        record["summary"] = {
            "status": overall,
            "task_count": len(ordered),
            "states": {task.task_id: task_records[task.task_id]["state"] for task in ordered},
            "reused_task_count": sum(1 for task in ordered if task_records[task.task_id].get("reused")),
        }
        self._write_state(state_path, record)
        return record
