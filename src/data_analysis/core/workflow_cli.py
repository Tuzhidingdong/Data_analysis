"""Execute JSON-defined local workflows using explicitly selected built-in adapters."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from data_analysis.core.adapters import get_adapter
from data_analysis.core.workflow import TaskContext, WorkflowEngine, WorkflowTask


WORKFLOW_CLI_VERSION = "1.2.0"
ANALYSIS_OPERATION_VERSIONS = {
    "xrd.profile": "0.1.0",
    "xas.xanes_normalization": "0.1.0",
    "eis.screening_metrics": "0.1.0",
    "eis.plot": "0.1.0",
    "eis.equivalent_circuit_fit": "0.1.0",
    "battery.cycle_metrics": "0.1.0",
    "statistics.descriptive": "0.1.0",
    "evidence.package": "0.1.0",
    "evidence.cross_modal_link": "0.1.0",
}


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



def _resolve_dependency_output(
    context: TaskContext, dependency_id: str, relative_path: str
) -> Path:
    if dependency_id not in context.dependency_outputs:
        raise ValueError(f"task {dependency_id!r} is not a declared dependency")
    matches = [
        item for item in context.dependency_outputs[dependency_id]
        if item["relative_path"] == relative_path
    ]
    if len(matches) != 1:
        raise ValueError(
            f"expected one output {relative_path!r} from {dependency_id!r}; found {len(matches)}"
        )
    candidate = (context.project_root / matches[0]["path"]).resolve()
    try:
        candidate.relative_to(context.project_root)
    except ValueError as exc:
        raise ValueError("dependency output escapes project root") from exc
    if not candidate.is_file():
        raise FileNotFoundError(candidate)
    if _sha256_file(candidate) != matches[0]["sha256"]:
        raise RuntimeError("dependency output hash changed before downstream operation")
    return candidate


def _resolve_task_source(context: TaskContext, config: dict[str, Any]) -> Path:
    source = config.get("source")
    source_from = config.get("source_from")
    if bool(source) == bool(source_from):
        raise ValueError("task config requires exactly one of source or source_from")
    if source is not None:
        if not isinstance(source, str) or not source.strip() or Path(source).is_absolute():
            raise ValueError("source must be a non-empty project-relative path")
        candidate = (context.project_root / source).resolve()
    else:
        if not isinstance(source_from, dict) or set(source_from) != {"task_id", "relative_path"}:
            raise ValueError("source_from must contain exactly task_id and relative_path")
        dependency_id = source_from["task_id"]
        relative_path = source_from["relative_path"]
        if not isinstance(dependency_id, str) or not isinstance(relative_path, str):
            raise ValueError("source_from task_id and relative_path must be strings")
        return _resolve_dependency_output(context, dependency_id, relative_path)
    try:
        candidate.relative_to(context.project_root)
    except ValueError as exc:
        raise ValueError("task source escapes project root") from exc
    if not candidate.is_file():
        raise FileNotFoundError(candidate)
    return candidate


def _evidence_package(context: TaskContext, config: dict[str, Any]) -> dict[str, Any]:
    from data_analysis.evidence import build_evidence_package

    allowed_categories = {
        "dataset_summaries", "battery_reports", "statistics_reports", "xrd_reports",
        "xanes_reports", "eis_reports", "cross_modal_reports",
    }
    references = config.get("reports")
    if not isinstance(references, dict) or not references:
        raise ValueError("evidence.package requires a non-empty reports mapping")
    unknown = set(references) - allowed_categories
    if unknown:
        raise ValueError(f"unsupported evidence report categories: {sorted(unknown)}")
    resolved: dict[str, list[Path]] = {}
    source_report_refs = []
    for category, items in references.items():
        if not isinstance(items, list) or not items:
            raise ValueError(f"evidence report category {category!r} must be a non-empty array")
        resolved_items = []
        for item in items:
            if not isinstance(item, dict) or set(item) != {"task_id", "relative_path"}:
                raise ValueError(
                    f"evidence report references require task_id and relative_path in {category!r}"
                )
            dependency_id, relative_path = item["task_id"], item["relative_path"]
            if not isinstance(dependency_id, str) or not isinstance(relative_path, str):
                raise ValueError("evidence report reference fields must be strings")
            report_path = _resolve_dependency_output(context, dependency_id, relative_path)
            resolved_items.append(report_path)
            source_report_refs.append({
                "category": category,
                "task_id": dependency_id,
                "relative_path": relative_path,
                "sha256": _sha256_file(report_path),
            })
        resolved[category] = resolved_items
    parameters = config.get("parameters", {})
    if not isinstance(parameters, dict):
        raise ValueError("evidence.package parameters must be a JSON object")
    allowed_parameters = {
        "max_columns_per_dataset", "max_cycles_per_battery_report",
        "max_groups_per_statistics_report", "max_peaks_per_xrd_report",
    }
    unknown_parameters = set(parameters) - allowed_parameters
    if unknown_parameters:
        raise ValueError(f"unsupported evidence.package parameters: {sorted(unknown_parameters)}")
    question = config.get("question")
    if question is not None and not isinstance(question, str):
        raise ValueError("evidence.package question must be a string when supplied")
    package = build_evidence_package(question=question, **resolved, **parameters)
    package["operation_id"] = "evidence.package"
    package["operation_version"] = ANALYSIS_OPERATION_VERSIONS["evidence.package"]
    package["source_report_refs"] = source_report_refs
    target = context.output_dir / "evidence_package.json"
    target.write_text(
        json.dumps(package, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
        encoding="utf-8",
    )
    return package


def _sha256_file(path: Path) -> str:
    import hashlib

    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _analysis_run(context: TaskContext, config: dict[str, Any]) -> dict[str, Any]:
    operation_id = config.get("operation_id")
    if not isinstance(operation_id, str) or not operation_id.strip():
        raise ValueError("analysis.run config requires operation_id")
    parameters = config.get("parameters", {})
    if not isinstance(parameters, dict):
        raise ValueError("analysis.run parameters must be a JSON object")
    reserved = {"source", "output_dir", "source_artifact_id"}
    if reserved & set(parameters):
        raise ValueError(f"analysis parameters may not override reserved fields: {sorted(reserved & set(parameters))}")
    if operation_id == "evidence.package":
        if "source" in config or "source_from" in config:
            raise ValueError("evidence.package uses reports references, not source/source_from")
        return _evidence_package(context, config)
    if operation_id == "evidence.cross_modal_link":
        if "source_from" in config:
            raise ValueError("evidence.cross_modal_link currently requires a project-relative manifest path")
        manifest_path = config.get("source")
        if not isinstance(manifest_path, str) or not manifest_path.strip() or Path(manifest_path).is_absolute():
            raise ValueError("evidence.cross_modal_link requires a project-relative source manifest")
        resolved_manifest = (context.project_root / manifest_path).resolve()
        try:
            resolved_manifest.relative_to(context.project_root)
        except ValueError as exc:
            raise ValueError("cross-modal manifest escapes project root") from exc
        if not resolved_manifest.is_file():
            raise FileNotFoundError(resolved_manifest)
        from data_analysis.crossmodal import build_cross_modal_evidence
        result = build_cross_modal_evidence(resolved_manifest)
        result["operation_version"] = ANALYSIS_OPERATION_VERSIONS[operation_id]
        target = context.output_dir / "cross_modal_evidence.json"
        target.write_text(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + "\\n", encoding="utf-8")
        return result
    source_path = _resolve_task_source(context, config)
    source_hash_before = _sha256_file(source_path)
    output_dir = context.output_dir
    source_artifact_id = config.get("source_artifact_id")
    if source_artifact_id is not None and (
        not isinstance(source_artifact_id, str) or not source_artifact_id.strip()
    ):
        raise ValueError("source_artifact_id must be a non-empty string when supplied")

    # The allowlist is intentionally explicit: workflow JSON cannot import arbitrary code.
    if operation_id == "xrd.profile":
        from data_analysis.xrd import analyze_xrd_peaks

        report = analyze_xrd_peaks(source_path, output_dir, **parameters)
    elif operation_id == "xas.xanes_normalization":
        from data_analysis.xas import normalize_xanes

        report = normalize_xanes(source_path, output_dir, **parameters)
    elif operation_id == "eis.screening_metrics":
        from data_analysis.eis import analyze_eis

        if parameters:
            raise ValueError("eis.screening_metrics takes no extra parameters")
        report = analyze_eis(source_path, output_dir)
    elif operation_id == "eis.plot":
        from data_analysis.eis import plot_eis

        if parameters:
            raise ValueError("eis.plot takes no extra parameters")
        report = plot_eis(source_path, output_dir)
    elif operation_id == "eis.equivalent_circuit_fit":
        from data_analysis.eis import fit_randles

        report = fit_randles(source_path, output_dir, **parameters)
    elif operation_id == "battery.cycle_metrics":
        from data_analysis.battery import analyze_battery_steps

        report = analyze_battery_steps(
            source_path, output_dir, source_artifact_id=source_artifact_id, **parameters
        )
    elif operation_id == "statistics.descriptive":
        from data_analysis.statistics import summarize_table

        report = summarize_table(
            source_path, output_dir, source_artifact_id=source_artifact_id, **parameters
        )
    else:
        supported = (
            "xrd.profile", "xas.xanes_normalization", "eis.screening_metrics",
            "eis.plot", "eis.equivalent_circuit_fit", "battery.cycle_metrics", "statistics.descriptive",
        )
        raise KeyError(f"unknown analysis operation {operation_id!r}; supported: {', '.join(supported)}")

    if not isinstance(report, dict):
        raise TypeError(f"analysis operation {operation_id!r} did not return a JSON report")
    source_hash_after = _sha256_file(source_path)
    if source_hash_before != source_hash_after:
        raise RuntimeError("analysis source changed during operation execution")
    report_source_hash = report.get("source_sha256")
    if report_source_hash is not None and report_source_hash != source_hash_before:
        raise RuntimeError("analysis report source hash does not match the selected input")
    report.setdefault("operation_id", operation_id)
    report.setdefault("operation_version", ANALYSIS_OPERATION_VERSIONS[operation_id])
    report.setdefault("source_sha256", source_hash_before)
    if source_artifact_id is not None:
        report.setdefault("source_artifact_id", source_artifact_id)
    return report

def load_workflow_spec(source: str | Path | dict[str, Any]) -> tuple[str, list[WorkflowTask]]:
    if isinstance(source, dict):
        document = source
    else:
        spec_path = Path(source).expanduser().resolve()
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
        if handler_id not in {"adapter.parse", "analysis.run"}:
            raise ValueError(
                f"workflow tasks[{index}] handler_id must be one of adapter.parse, analysis.run"
            )
        config = item.get("config", {})
        if not isinstance(config, dict):
            raise ValueError(f"workflow tasks[{index}] config must be an object")
        source = config.get("source")
        source_from = config.get("source_from")
        if handler_id == "adapter.parse":
            adapter_id = config.get("adapter_id")
            if not isinstance(adapter_id, str) or not adapter_id.strip():
                raise ValueError(f"workflow tasks[{index}] adapter.parse requires adapter_id")
            if not isinstance(source, str) or not source.strip() or Path(source).is_absolute():
                raise ValueError(f"workflow tasks[{index}] config.source must be project-relative")
            if "source_from" in config:
                raise ValueError("adapter.parse currently reads project-relative source files")
        else:
            operation_id = config.get("operation_id")
            if not isinstance(operation_id, str) or not operation_id.strip():
                raise ValueError(f"workflow tasks[{index}] analysis.run requires operation_id")
            if operation_id not in ANALYSIS_OPERATION_VERSIONS:
                raise ValueError(f"workflow tasks[{index}] has unknown analysis operation: {operation_id!r}")
            if operation_id == "evidence.package":
                if source is not None or source_from is not None:
                    raise ValueError("evidence.package uses reports references, not source/source_from")
                if not isinstance(config.get("reports"), dict) or not config["reports"]:
                    raise ValueError(f"workflow tasks[{index}] evidence.package requires reports")
            elif operation_id == "evidence.cross_modal_link":
                if not isinstance(source, str) or not source.strip() or Path(source).is_absolute():
                    raise ValueError(f"workflow tasks[{index}] evidence.cross_modal_link requires project-relative source manifest")
                if source_from is not None:
                    raise ValueError("evidence.cross_modal_link currently requires a project-relative manifest path")
            else:
                if bool(source) == bool(source_from):
                    raise ValueError(f"workflow tasks[{index}] requires exactly one of source or source_from")
                if source is not None and (not isinstance(source, str) or not source.strip() or Path(source).is_absolute()):
                    raise ValueError(f"workflow tasks[{index}] config.source must be project-relative")
                if source_from is not None and (
                    not isinstance(source_from, dict)
                    or set(source_from) != {"task_id", "relative_path"}
                    or not all(isinstance(source_from.get(key), str) and source_from[key].strip()
                               for key in ("task_id", "relative_path"))
                ):
                    raise ValueError(f"workflow tasks[{index}] source_from requires task_id and relative_path")
        input_files = item.get("input_files", [])
        if not isinstance(input_files, list) or not all(isinstance(x, str) for x in input_files):
            raise ValueError(f"workflow tasks[{index}] input_files must be an array of strings")
        if isinstance(source, str) and source not in input_files:
            input_files = [*input_files, source]
        depends_on = item.get("depends_on", [])
        if not isinstance(depends_on, list) or not all(isinstance(x, str) and x.strip() for x in depends_on):
            raise ValueError(f"workflow tasks[{index}] depends_on must be an array of non-empty strings")
        if source_from is not None and source_from["task_id"] not in depends_on:
            raise ValueError(
                f"workflow tasks[{index}] source_from task must also be listed in depends_on"
            )
        if handler_id == "analysis.run" and config.get("operation_id") == "evidence.package":
            for category, references_for_category in config["reports"].items():
                if category not in {
                    "dataset_summaries", "battery_reports", "statistics_reports", "xrd_reports",
                    "xanes_reports", "eis_reports", "cross_modal_reports",
                }:
                    raise ValueError(f"workflow tasks[{index}] has unsupported evidence category: {category!r}")
                if not isinstance(references_for_category, list) or not references_for_category:
                    raise ValueError(f"workflow tasks[{index}] evidence category {category!r} must be non-empty")
                for reference in references_for_category:
                    if (
                        not isinstance(reference, dict)
                        or set(reference) != {"task_id", "relative_path"}
                        or not all(isinstance(reference.get(key), str) and reference[key].strip()
                                   for key in ("task_id", "relative_path"))
                    ):
                        raise ValueError(f"workflow tasks[{index}] evidence references must contain task_id and relative_path")
                    if reference["task_id"] not in depends_on:
                        raise ValueError(f"workflow tasks[{index}] evidence source task must also be listed in depends_on")
        requested_handler_version = item.get("handler_version", "1.0.0")
        if not isinstance(requested_handler_version, str) or not requested_handler_version.strip():
            raise ValueError(f"workflow tasks[{index}] handler_version must be a non-empty string")
        if handler_id == "adapter.parse":
            adapter = get_adapter(config["adapter_id"])
            runtime_component = f"{config['adapter_id']}@{adapter.descriptor.adapter_version}"
        else:
            runtime_component = f"{config['operation_id']}@{ANALYSIS_OPERATION_VERSIONS[config['operation_id']]}"
        effective_handler_version = (
            f"workflow-cli@{WORKFLOW_CLI_VERSION}|{requested_handler_version}|{runtime_component}"
        )
        tasks.append(
            WorkflowTask(
                task_id=task_id,
                handler_id=handler_id,
                handler_version=effective_handler_version,
                depends_on=tuple(depends_on),
                input_files=tuple(input_files),
                config=config,
                allow_partial_dependencies=item.get("allow_partial_dependencies", False),
            )
        )
    return workflow_id, tasks


def run_workflow_document(
    project_root: str | Path,
    workflow_document: dict[str, Any],
    run_id: str,
    *,
    resume: bool = False,
) -> dict[str, Any]:
    workflow_id, tasks = load_workflow_spec(workflow_document)
    root = Path(project_root).expanduser().resolve()
    # Include every manifest-referenced report in the task fingerprint. Otherwise
    # a changed report could incorrectly reuse a prior cross-modal result.
    expanded_tasks: list[WorkflowTask] = []
    for task in tasks:
        if task.handler_id == "analysis.run" and task.config.get("operation_id") == "evidence.cross_modal_link":
            manifest_rel = task.config["source"]
            manifest_path = (root / manifest_rel).resolve()
            try:
                manifest_path.relative_to(root)
            except ValueError as exc:
                raise ValueError("cross-modal manifest escapes project root") from exc
            manifest_doc = json.loads(manifest_path.read_text(encoding="utf-8"))
            records = manifest_doc.get("records") if isinstance(manifest_doc, dict) else None
            if not isinstance(records, list):
                raise ValueError("cross-modal manifest must contain a records array")
            report_inputs = []
            for index, item in enumerate(records):
                if not isinstance(item, dict) or not isinstance(item.get("report_path"), str):
                    raise ValueError(f"cross-modal manifest records[{index}] requires report_path")
                report_path = (manifest_path.parent / item["report_path"]).resolve()
                try:
                    report_path.relative_to(root)
                except ValueError as exc:
                    raise ValueError("cross-modal report path escapes project root") from exc
                report_inputs.append(report_path.relative_to(root).as_posix())
            task = WorkflowTask(
                task_id=task.task_id,
                handler_id=task.handler_id,
                handler_version=task.handler_version,
                depends_on=task.depends_on,
                input_files=tuple(dict.fromkeys((*task.input_files, *report_inputs))),
                config=task.config,
                allow_partial_dependencies=task.allow_partial_dependencies,
            )
        expanded_tasks.append(task)
    engine = WorkflowEngine(
        root,
        handlers={"adapter.parse": _adapter_parse, "analysis.run": _analysis_run},
    )
    return engine.execute(workflow_id, run_id, expanded_tasks, resume=resume)


def run_workflow_spec(
    project_root: str | Path,
    workflow_json: str | Path,
    run_id: str,
    *,
    resume: bool = False,
) -> dict[str, Any]:
    workflow_path = Path(workflow_json).expanduser().resolve()
    document = json.loads(workflow_path.read_text(encoding="utf-8"))
    if not isinstance(document, dict):
        raise ValueError("workflow spec root must be a JSON object")
    return run_workflow_document(project_root, document, run_id, resume=resume)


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
