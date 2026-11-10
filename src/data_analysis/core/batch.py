"""Run one shared workflow independently for a declared batch of samples.

Batch orchestration is intentionally sequential in v1: each sample gets its own
workflow run/state, so one failed sample does not prevent the others from running.
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from data_analysis.core.workflow import WorkflowEngine
from data_analysis.core.workflow_cli import load_workflow_spec, run_workflow_document

_SCHEMA_VERSION = "1.0.0"
_BATCH_RUNNER_VERSION = "1.1.0"
_TOKEN = re.compile(r"\$\{(sample_id|sample\.([A-Za-z_][A-Za-z0-9_]*))\}")
_SAFE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,99}$")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _write_json(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(
        json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n",
        encoding="utf-8",
    )
    temporary.replace(path)


def _sample_run_id(batch_run_id: str, sample_id: str) -> str:
    batch_slug = re.sub(r"[^A-Za-z0-9_.-]+", "-", batch_run_id).strip("-.") or "batch"
    sample_slug = re.sub(r"[^A-Za-z0-9_.-]+", "-", sample_id).strip("-.") or "sample"
    suffix = hashlib.sha256(f"{batch_run_id}\\0{sample_id}".encode("utf-8")).hexdigest()[:16]
    return f"{batch_slug[:28]}-{sample_slug[:25]}-{suffix}"


def _inside_project(root: Path, relative: str | Path) -> Path:
    candidate = (root / relative).resolve()
    try:
        candidate.relative_to(root)
    except ValueError as exc:
        raise ValueError(f"batch path escapes project root: {relative}") from exc
    return candidate


def _render(value: Any, sample_id: str, variables: dict[str, Any]) -> Any:
    if isinstance(value, dict):
        return {key: _render(item, sample_id, variables) for key, item in value.items()}
    if isinstance(value, list):
        return [_render(item, sample_id, variables) for item in value]
    if not isinstance(value, str):
        return value

    # Preserve the scalar type when a template string consists of exactly one token,
    # e.g. a numeric fit threshold or boolean parser option.
    full_match = _TOKEN.fullmatch(value)
    if full_match:
        token, variable_name = full_match.group(1), full_match.group(2)
        if token == "sample_id":
            return sample_id
        if variable_name not in variables:
            raise ValueError(f"sample {sample_id!r} has no batch variable {variable_name!r}")
        return variables[variable_name]

    def replace(match: re.Match[str]) -> str:
        token, variable_name = match.group(1), match.group(2)
        if token == "sample_id":
            return sample_id
        if variable_name not in variables:
            raise ValueError(f"sample {sample_id!r} has no batch variable {variable_name!r}")
        return str(variables[variable_name])

    rendered = _TOKEN.sub(replace, value)
    if "${sample." in rendered or "${sample_id}" in rendered:
        raise ValueError(f"sample {sample_id!r}: malformed or unresolved batch template token in {value!r}")
    return rendered


def _prepare_batch(document: dict[str, Any]) -> tuple[str, dict[str, Any], list[dict[str, Any]]]:
    if not isinstance(document, dict):
        raise ValueError("batch spec root must be a JSON object")
    if document.get("schema_version") != _SCHEMA_VERSION:
        raise ValueError(f"batch spec schema_version must be {_SCHEMA_VERSION}")
    batch_id = document.get("batch_id")
    if not isinstance(batch_id, str) or not batch_id.strip():
        raise ValueError("batch spec requires a non-empty batch_id")
    template = document.get("workflow")
    if not isinstance(template, dict):
        raise ValueError("batch spec requires a workflow object")
    samples = document.get("samples")
    if not isinstance(samples, list) or not samples:
        raise ValueError("batch spec samples must be a non-empty array")

    prepared: list[dict[str, Any]] = []
    seen: set[str] = set()
    for index, item in enumerate(samples):
        if not isinstance(item, dict):
            raise ValueError(f"samples[{index}] must be an object")
        sample_id = item.get("sample_id")
        if not isinstance(sample_id, str) or not sample_id.strip():
            raise ValueError(f"samples[{index}] requires a non-empty sample_id")
        sample_id = sample_id.strip()
        if sample_id in seen:
            raise ValueError(f"duplicate sample_id: {sample_id}")
        seen.add(sample_id)
        variables = item.get("variables", {})
        if not isinstance(variables, dict):
            raise ValueError(f"samples[{index}].variables must be an object")
        for key, value in variables.items():
            if not isinstance(key, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
                raise ValueError(f"samples[{index}] has invalid variable name: {key!r}")
            if value is None or isinstance(value, (dict, list)):
                raise ValueError(f"samples[{index}].variables values must be non-null scalar values")
            if not isinstance(value, (str, int, float, bool)):
                raise ValueError(f"samples[{index}].variables[{key!r}] is not a supported scalar")
        workflow_document = _render(template, sample_id, variables)
        if not isinstance(workflow_document, dict):
            raise ValueError("rendered workflow must be a JSON object")
        # Validate task configuration and DAG topology before starting any sample.
        _, workflow_tasks = load_workflow_spec(workflow_document)
        WorkflowEngine._topological_order(workflow_tasks)
        prepared.append({
            "sample_id": sample_id,
            "variables": variables,
            "workflow_document": workflow_document,
        })
    return batch_id, template, prepared


def _summary_record(sample: dict[str, Any]) -> dict[str, Any]:
    return {
        "sample_id": sample["sample_id"],
        "sample_run_id": sample["sample_run_id"],
        "status": sample["status"],
        "attempt_count": len(sample.get("attempts", [])),
        "workflow_id": sample.get("workflow_id"),
        "task_summary": sample.get("task_summary"),
        "workflow_state_path": sample.get("workflow_state_path"),
        "qc": sample.get("qc"),
        "failure": sample.get("failure"),
    }


def run_batch_document(
    project_root: str | Path,
    batch_document: dict[str, Any],
    batch_run_id: str,
    *,
    resume: bool = False,
) -> dict[str, Any]:
    root = Path(project_root).expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)
    if not isinstance(batch_run_id, str) or not _SAFE_ID.fullmatch(batch_run_id):
        raise ValueError("batch_run_id must use 1-100 safe filename characters")

    batch_id, _, prepared = _prepare_batch(batch_document)
    # The batch spec fingerprint includes the complete workflow template and sample map.
    spec_hash = hashlib.sha256(_canonical({
        "batch_runner_version": _BATCH_RUNNER_VERSION,
        "batch_document": batch_document,
    }).encode("utf-8")).hexdigest()
    state_dir = _inside_project(root, "registry/batch_runs")
    state_path = _inside_project(root, Path("registry/batch_runs") / f"{batch_run_id}.json")
    summary_path = _inside_project(
        root, Path("data/derived/batches") / batch_run_id / "batch_summary.json"
    )

    if resume:
        if not state_path.is_file():
            raise FileNotFoundError(f"no prior batch state to resume: {state_path}")
        record = json.loads(state_path.read_text(encoding="utf-8"))
        if record.get("schema_version") != _SCHEMA_VERSION:
            raise ValueError("unsupported batch state schema version")
        if record.get("batch_id") != batch_id or record.get("batch_spec_sha256") != spec_hash:
            raise ValueError("batch spec changed; use a new batch_run_id instead of resuming")
    else:
        if state_path.exists():
            raise FileExistsError(f"batch state already exists; use resume=True or a new run ID: {state_path}")
        record = {
            "schema_version": _SCHEMA_VERSION,
            "batch_id": batch_id,
            "batch_run_id": batch_run_id,
            "batch_runner_version": _BATCH_RUNNER_VERSION,
            "batch_spec_sha256": spec_hash,
            "created_at": _now(),
            "samples": {},
        }
        _write_json(state_path, record)

    sample_records: dict[str, dict[str, Any]] = record.setdefault("samples", {})
    state_dir.mkdir(parents=True, exist_ok=True)

    for item in prepared:
        sample_id = item["sample_id"]
        child_run_id = _sample_run_id(batch_run_id, sample_id)
        child_state = _inside_project(
            root, Path("registry/workflow_runs") / f"{child_run_id}.json"
        )
        previous = sample_records.get(sample_id, {})
        started = _now()
        failure = None
        workflow_result = None
        try:
            workflow_result = run_workflow_document(
                root,
                item["workflow_document"],
                child_run_id,
                resume=child_state.is_file(),
            )
            workflow_summary = workflow_result.get("summary", {})
            status = workflow_summary.get("status", "failed")
            if status not in {"succeeded", "partial", "failed"}:
                status = "failed"
            task_states = list(workflow_summary.get("states", {}).values())
            task_summary = {
                "status": workflow_summary.get("status"),
                "task_count": workflow_summary.get("task_count"),
                "succeeded": task_states.count("succeeded"),
                "partial": task_states.count("partial"),
                "failed": task_states.count("failed"),
                "skipped": task_states.count("skipped"),
                "reused_task_count": workflow_summary.get("reused_task_count", 0),
            }
            task_state_details = []
            warning_items = []
            task_failures = []
            findings = []
            metrics = {
                "partial_parse_count": 0,
                "irregular_table_row_count": 0,
                "xrd_malformed_xy_row_count": 0,
                "eis_duplicate_frequency_count": 0,
                "statistics_missing_value_count": 0,
                "statistics_invalid_value_count": 0,
                "battery_incomplete_cycle_count": 0,
                "battery_unknown_mode_row_count": 0,
            }
            for task_id, task_record in workflow_result.get("tasks", {}).items():
                task_result = task_record.get("result")
                task_result = task_result if isinstance(task_result, dict) else {}
                warnings = task_result.get("warnings", [])
                if not isinstance(warnings, list):
                    warnings = [str(warnings)]
                task_state = task_record.get("state")
                task_state_details.append({
                    "task_id": task_id,
                    "state": task_state,
                    "reused": bool(task_record.get("reused")),
                })
                warning_items.extend({
                    "task_id": task_id,
                    "message": str(message),
                } for message in warnings)

                metadata = task_result.get("metadata", {})
                if isinstance(metadata, dict):
                    parse_status = task_result.get("status")
                    if parse_status == "partial":
                        metrics["partial_parse_count"] += 1
                    irregular = metadata.get("irregular_row_count", 0)
                    if isinstance(irregular, int) and irregular > 0:
                        metrics["irregular_table_row_count"] += irregular
                        findings.append({
                            "task_id": task_id,
                            "code": "IRREGULAR_TABLE_ROWS",
                            "count": irregular,
                            "message": "The tabular parser reported rows with irregular field counts.",
                        })
                    malformed_rows = metadata.get("malformed_rows", [])
                    malformed_count = len(malformed_rows) if isinstance(malformed_rows, list) else 0
                    if malformed_count:
                        metrics["xrd_malformed_xy_row_count"] += malformed_count
                        findings.append({
                            "task_id": task_id,
                            "code": "MALFORMED_XRD_ROWS",
                            "count": malformed_count,
                            "message": "The XRD parser skipped malformed XY rows; inspect its parse report.",
                        })
                    duplicate_frequencies = metadata.get("duplicate_frequency_count", 0)
                    if isinstance(duplicate_frequencies, int) and duplicate_frequencies > 0:
                        metrics["eis_duplicate_frequency_count"] += duplicate_frequencies

                operation_id = task_result.get("operation_id")
                if operation_id == "statistics.descriptive":
                    missing_count = 0
                    invalid_count = 0
                    for group in task_result.get("groups", []):
                        for variable in group.get("variables", []):
                            observed = variable.get("observation_level", {})
                            missing_count += int(observed.get("missing_count", 0) or 0)
                            invalid_count += int(observed.get("invalid_count", 0) or 0)
                    metrics["statistics_missing_value_count"] += missing_count
                    metrics["statistics_invalid_value_count"] += invalid_count
                    if missing_count:
                        findings.append({
                            "task_id": task_id,
                            "code": "MISSING_NUMERIC_VALUES",
                            "count": missing_count,
                            "message": "Selected statistical columns contain missing numeric observations.",
                        })
                    if invalid_count:
                        findings.append({
                            "task_id": task_id,
                            "code": "INVALID_NUMERIC_VALUES",
                            "count": invalid_count,
                            "message": "Selected statistical columns contain non-numeric or invalid observations.",
                        })

                if operation_id == "battery.cycle_metrics":
                    incomplete = task_result.get("incomplete_cycle_count", 0)
                    if isinstance(incomplete, int) and incomplete > 0:
                        metrics["battery_incomplete_cycle_count"] += incomplete
                        findings.append({
                            "task_id": task_id,
                            "code": "INCOMPLETE_BATTERY_CYCLES",
                            "count": incomplete,
                            "message": "One or more battery cycles lack valid charge/discharge endpoints.",
                        })
                    unknown_modes = task_result.get("unknown_mode_counts", {})
                    if isinstance(unknown_modes, dict):
                        unknown_count = sum(
                            value for value in unknown_modes.values()
                            if isinstance(value, int) and value > 0
                        )
                        metrics["battery_unknown_mode_row_count"] += unknown_count
                        if unknown_count:
                            findings.append({
                                "task_id": task_id,
                                "code": "UNMAPPED_BATTERY_MODES",
                                "count": unknown_count,
                                "message": "Battery rows contain mode labels not mapped to charge/discharge.",
                            })

                task_result_record = task_record.get("task_result", {})
                task_failure = (
                    task_result_record.get("failure")
                    if isinstance(task_result_record, dict) else None
                )
                if task_state in {"failed", "skipped"}:
                    task_failures.append({
                        "task_id": task_id,
                        "state": task_state,
                        "failure": task_failure,
                    })
            issue_keys = (
                "partial_parse_count",
                "irregular_table_row_count",
                "xrd_malformed_xy_row_count",
                "statistics_missing_value_count",
                "statistics_invalid_value_count",
                "battery_incomplete_cycle_count",
                "battery_unknown_mode_row_count",
            )
            issue_count = sum(metrics[key] for key in issue_keys)
            qc = {
                "warning_count": len(warning_items),
                "warnings": warning_items,
                "issue_count": issue_count,
                "metrics": metrics,
                "findings": findings,
                "task_failure_count": len(task_failures),
                "task_failures": task_failures,
                "attention_required": bool(findings) or bool(task_failures) or status != "succeeded",
                "task_states": task_state_details,
            }
            workflow_id = workflow_result.get("workflow_id")
        except Exception as exc:
            status = "failed"
            task_summary = None
            qc = {
                "warning_count": 0,
                "warnings": [],
                "issue_count": 0,
                "metrics": {},
                "findings": [],
                "task_failure_count": 0,
                "task_failures": [],
                "attention_required": True,
                "task_states": [],
            }
            workflow_id = item["workflow_document"].get("workflow_id")
            failure = {"exception_type": type(exc).__name__, "message": str(exc)}

        attempt = {
            "started_at": started,
            "finished_at": _now(),
            "status": status,
            "failure": failure,
        }
        attempts = list(previous.get("attempts", []))
        attempts.append(attempt)
        sample_records[sample_id] = {
            "sample_id": sample_id,
            "sample_run_id": child_run_id,
            "status": status,
            "workflow_id": workflow_id,
            "task_summary": task_summary,
            "qc": qc,
            "workflow_state_path": (
                child_state.relative_to(root).as_posix() if child_state.exists() else None
            ),
            "failure": failure,
            "attempts": attempts,
        }
        record["updated_at"] = _now()
        _write_json(state_path, record)
        report = _build_summary(record, [entry["sample_id"] for entry in prepared])
        _write_json(summary_path, report)

    return _build_summary(record, [entry["sample_id"] for entry in prepared])


def _build_summary(record: dict[str, Any], ordered_sample_ids: list[str]) -> dict[str, Any]:
    samples = [
        _summary_record(record.get("samples", {}).get(sample_id, {
            "sample_id": sample_id, "sample_run_id": None, "status": "pending"
        }))
        for sample_id in ordered_sample_ids
    ]
    counts = {state: sum(item["status"] == state for item in samples)
              for state in ("succeeded", "partial", "failed", "pending")}
    total_warning_count = sum((item.get("qc") or {}).get("warning_count", 0) for item in samples)
    total_issue_count = sum((item.get("qc") or {}).get("issue_count", 0) for item in samples)
    if counts["failed"] == len(samples):
        status = "failed"
    elif counts["failed"] or counts["partial"] or counts["pending"]:
        status = "partial"
    else:
        status = "succeeded"
    return {
        "schema_version": _SCHEMA_VERSION,
        "batch_id": record["batch_id"],
        "batch_run_id": record["batch_run_id"],
        "batch_spec_sha256": record["batch_spec_sha256"],
        "status": status,
        "sample_count": len(samples),
        "counts": counts,
        "total_warning_count": total_warning_count,
        "total_issue_count": total_issue_count,
        "attention_sample_ids": [
            item["sample_id"] for item in samples
            if item["status"] != "succeeded" or (item.get("qc") or {}).get("issue_count", 0) > 0
        ],
        "samples": samples,
        "batch_state_path": f"registry/batch_runs/{record['batch_run_id']}.json",
    }
