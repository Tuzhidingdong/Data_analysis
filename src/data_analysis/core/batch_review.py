"""Create a human-readable review report from an existing sample-batch summary."""
from __future__ import annotations

import argparse
import csv
import json
import re
from pathlib import Path
from typing import Any

from data_analysis.inventory import sha256_file

_SAFE_RUN_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,99}$")


def _inside_project(root: Path, value: str | Path, label: str) -> Path:
    candidate = Path(value).expanduser()
    resolved = (candidate if candidate.is_absolute() else root / candidate).resolve()
    try:
        resolved.relative_to(root)
    except ValueError as exc:
        raise ValueError(f"{label} must remain inside project root: {value}") from exc
    return resolved


def _review_record(
    sample: dict[str, Any],
    project_root: Path,
    *,
    verify_output_hashes: bool,
) -> dict[str, Any]:
    qc = sample.get("qc") if isinstance(sample.get("qc"), dict) else {}
    status = sample.get("status", "unknown")
    issue_count = int(qc.get("issue_count", 0) or 0)
    warning_count = int(qc.get("warning_count", 0) or 0)
    task_failure_count = int(qc.get("task_failure_count", 0) or 0)
    findings = qc.get("findings", [])
    failures = qc.get("task_failures", [])
    warnings = qc.get("warnings", [])
    attention = (
        status != "succeeded"
        or bool(qc.get("attention_required"))
        or issue_count > 0
        or task_failure_count > 0
    )
    workflow_state_path = sample.get("workflow_state_path")
    task_outputs: list[dict[str, Any]] = []
    state_load_error = None
    if workflow_state_path:
        try:
            state_path = _inside_project(
                project_root, workflow_state_path, "workflow state"
            )
            if not state_path.is_file():
                state_load_error = "workflow state file is missing"
            else:
                workflow_state = json.loads(state_path.read_text(encoding="utf-8"))
                tasks = workflow_state.get("tasks", {}) if isinstance(workflow_state, dict) else {}
                if not isinstance(tasks, dict):
                    state_load_error = "workflow state tasks field is malformed"
                else:
                    for task_id, task_record in tasks.items():
                        if not isinstance(task_record, dict):
                            continue
                        outputs = task_record.get("outputs", [])
                        if not isinstance(outputs, list):
                            continue
                        for output in outputs:
                            if not isinstance(output, dict) or not isinstance(output.get("path"), str):
                                continue
                            try:
                                output_path = _inside_project(
                                    project_root, output["path"], "workflow output"
                                )
                                exists = output_path.is_file()
                                expected_hash = output.get("sha256")
                                actual_hash = (
                                    sha256_file(output_path)
                                    if exists and verify_output_hashes
                                    else None
                                )
                                task_outputs.append({
                                    "task_id": str(task_id),
                                    "task_state": task_record.get("state"),
                                    "reused": bool(task_record.get("reused")),
                                    "path": output_path.relative_to(project_root).as_posix(),
                                    "sha256": expected_hash,
                                    "exists": exists,
                                    "hash_verified": bool(
                                        verify_output_hashes and expected_hash is not None and exists
                                    ),
                                    "hash_matches": (
                                        actual_hash == expected_hash
                                        if expected_hash is not None and exists and verify_output_hashes
                                        else None
                                    ),
                                })
                            except (OSError, ValueError) as exc:
                                task_outputs.append({
                                    "task_id": str(task_id),
                                    "path": str(output.get("path")),
                                    "exists": False,
                                    "hash_matches": False,
                                    "inspection_error": str(exc),
                                })
        except (OSError, json.JSONDecodeError, ValueError) as exc:
            state_load_error = f"{type(exc).__name__}: {exc}"
    else:
        state_load_error = "workflow state path is not available"
    output_integrity_issue_count = sum(
        not item.get("exists", False)
        or bool(item.get("inspection_error"))
        or (
            item.get("hash_verified") is True
            and item.get("hash_matches") is False
        )
        for item in task_outputs
    )
    attention = attention or bool(state_load_error) or output_integrity_issue_count > 0
    return {
        "sample_id": str(sample.get("sample_id", "")),
        "status": str(status),
        "attention_required": attention,
        "issue_count": issue_count,
        "output_integrity_issue_count": output_integrity_issue_count,
        "warning_count": warning_count,
        "task_failure_count": task_failure_count,
        "findings": findings if isinstance(findings, list) else [],
        "task_failures": failures if isinstance(failures, list) else [],
        "warnings": warnings if isinstance(warnings, list) else [],
        "workflow_state_path": workflow_state_path,
        "workflow_state_error": state_load_error,
        "task_outputs": task_outputs,
        "failure": sample.get("failure"),
    }


def _markdown_report(summary: dict[str, Any], records: list[dict[str, Any]], source_hash: str) -> str:
    counts = summary.get("counts", {})
    attention = [item for item in records if item["attention_required"]]
    lines = [
        f"# Batch review: {summary.get('batch_id', 'unknown')}",
        "",
        f"- Batch run: `{summary.get('batch_run_id', 'unknown')}`",
        f"- Overall status: **{summary.get('status', 'unknown')}**",
        f"- Samples: {summary.get('sample_count', len(records))}",
        f"- Succeeded: {counts.get('succeeded', 0)} | Partial: {counts.get('partial', 0)} | Failed: {counts.get('failed', 0)} | Pending: {counts.get('pending', 0)}",
        f"- Total QC findings: {summary.get('total_issue_count', 0)}",
        f"- Total warnings: {summary.get('total_warning_count', 0)}",
        f"- Output integrity issues: {sum(item['output_integrity_issue_count'] for item in records)}",
        f"- Source batch summary SHA-256: `{source_hash}`",
        f"- Batch state: `{summary.get('batch_state_path', 'not available')}`",
        "",
        "## Sample overview",
        "",
        "| Sample | Status | Review required | QC issues | Output integrity | Warnings | Task failures |",
        "|---|---|---:|---:|---:|---:|---:|",
    ]
    for item in records:
        lines.append(
            f"| {item['sample_id']} | {item['status']} | "
            f"{'yes' if item['attention_required'] else 'no'} | "
            f"{item['issue_count']} | {item['output_integrity_issue_count']} | "
            f"{item['warning_count']} | {item['task_failure_count']} |"
        )
    lines.extend(["", "## Generated outputs", ""])
    output_count = 0
    for item in records:
        for output in item["task_outputs"]:
            output_count += 1
            if output.get("hash_verified"):
                hash_status = "match" if output.get("hash_matches") else "MISMATCH"
            else:
                hash_status = "not checked"
            lines.append(
                f"- `{item['sample_id']}` / `{output.get('task_id', 'unknown')}`: "
                f"`{output.get('path', 'unavailable')}` "
                f"(exists: {'yes' if output.get('exists') else 'no'}; hash: {hash_status})"
            )
        if item["workflow_state_error"]:
            lines.append(
                f"- `{item['sample_id']}`: workflow-state inspection error: "
                f"`{item['workflow_state_error']}`"
            )
    if output_count == 0:
        lines.append("No task output paths were available from the workflow state files.")
    lines.append("")
    lines.extend(["", "## Samples requiring review", ""])
    if not attention:
        lines.append("No samples were flagged by the current operational QC rules.")
    for item in attention:
        lines.extend([
            f"### {item['sample_id']}",
            "",
            f"- Status: {item['status']}",
            f"- Workflow state: `{item['workflow_state_path'] or 'not available'}`",
        ])
        if item["failure"]:
            lines.extend(["- Batch-level failure:", f"  - `{json.dumps(item['failure'], ensure_ascii=False)}`"])
        if item["findings"]:
            lines.append("- QC findings:")
            for finding in item["findings"]:
                lines.append(f"  - `{json.dumps(finding, ensure_ascii=False)}`")
        if item["task_failures"]:
            lines.append("- Failed or skipped tasks:")
            for failure in item["task_failures"]:
                lines.append(f"  - `{json.dumps(failure, ensure_ascii=False)}`")
        if item["task_outputs"]:
            lines.append("- Generated task outputs (paths are project-relative):")
            for output in item["task_outputs"]:
                lines.append(f"  - `{json.dumps(output, ensure_ascii=False)}`")
        if item["workflow_state_error"]:
            lines.append(f"- Workflow-state inspection: `{item['workflow_state_error']}`")
        if item["warnings"]:
            lines.append("- Method and parser warnings:")
            for warning in item["warnings"]:
                lines.append(f"  - `{json.dumps(warning, ensure_ascii=False)}`")
        lines.append("")
    lines.extend([
        "## Interpretation boundary",
        "",
        "This report consolidates execution status and registered screening findings. "
        "It is not a scientific validation, calibration certificate, assessment of "
        "replicate independence, or decision that data are suitable for publication. "
        "Review the linked task outputs and source data before deciding how to use a result.",
        "",
    ])
    return "\n".join(lines)


def build_batch_review(
    project_root: str | Path,
    run_id: str,
    *,
    summary_json: str | Path | None = None,
    output_dir: str | Path = "results/reports",
    output_format: str = "both",
    verify_output_hashes: bool = False,
    overwrite: bool = False,
) -> dict[str, Any]:
    root = Path(project_root).expanduser().resolve()
    if not root.is_dir():
        raise NotADirectoryError(f"project root is not a directory: {root}")
    if not isinstance(run_id, str) or not _SAFE_RUN_ID.fullmatch(run_id):
        raise ValueError("run_id must use 1-100 safe filename characters")
    if output_format not in {"both", "markdown", "csv"}:
        raise ValueError("output_format must be one of: both, markdown, csv")

    summary_path = _inside_project(
        root,
        summary_json or (Path("data/derived/batches") / run_id / "batch_summary.json"),
        "batch summary",
    )
    if not summary_path.is_file():
        raise FileNotFoundError(summary_path)
    source_hash = sha256_file(summary_path)
    summary = json.loads(summary_path.read_text(encoding="utf-8"))
    if (
        not isinstance(summary, dict)
        or summary.get("schema_version") != "1.0.0"
        or not isinstance(summary.get("samples"), list)
    ):
        raise ValueError("unsupported or malformed batch summary")
    recorded_run_id = summary.get("batch_run_id")
    if recorded_run_id and recorded_run_id != run_id:
        raise ValueError(
            f"batch summary run ID {recorded_run_id!r} does not match requested {run_id!r}"
        )
    if not summary["samples"]:
        raise ValueError("batch summary contains no sample records")

    records = [
        _review_record(item, root, verify_output_hashes=verify_output_hashes)
        for item in summary["samples"]
        if isinstance(item, dict)
    ]
    if len(records) != len(summary["samples"]):
        raise ValueError("batch summary contains a non-object sample record")

    directory = _inside_project(root, output_dir, "review output directory")
    relative_dir = directory.relative_to(root)
    if any(part.lower() in {"raw", "original_received"} for part in relative_dir.parts):
        raise ValueError("review reports cannot be written inside original data directories")
    directory.mkdir(parents=True, exist_ok=True)

    markdown_path = directory / f"batch_review_{run_id}.md"
    csv_path = directory / f"batch_review_{run_id}.csv"
    requested = []
    if output_format in {"both", "markdown"}:
        requested.append(markdown_path)
    if output_format in {"both", "csv"}:
        requested.append(csv_path)
    temporary_paths = [
        path.with_name(path.name + ".tmp") for path in requested
    ]
    if summary_path in requested or summary_path in temporary_paths:
        raise ValueError("review output or temporary file must not overwrite the source batch summary")
    if len(set(requested + temporary_paths)) != len(requested + temporary_paths):
        raise ValueError("review output paths and temporary files must be distinct")

    protected_paths = {summary_path}
    for item in records:
        state_value = item.get("workflow_state_path")
        if isinstance(state_value, str) and state_value:
            try:
                protected_paths.add(
                    _inside_project(root, state_value, "workflow state")
                )
            except ValueError:
                pass
        for output in item.get("task_outputs", []):
            output_value = output.get("path")
            if isinstance(output_value, str) and output_value:
                try:
                    protected_paths.add(
                        _inside_project(root, output_value, "workflow output")
                    )
                except ValueError:
                    pass
    if protected_paths.intersection(requested + temporary_paths):
        raise ValueError(
            "review output or temporary file must not overwrite a batch summary, workflow state or task output"
        )

    if not overwrite:
        existing = [path for path in requested if path.exists() or path.is_symlink()]
        if existing:
            raise FileExistsError(
                "review output already exists; choose another run ID/directory or use --overwrite"
            )
    if any(path.exists() or path.is_symlink() for path in temporary_paths):
        raise FileExistsError(
            "a batch review temporary file already exists; inspect or remove it before retrying"
        )

    if markdown_path in requested:
        temporary = markdown_path.with_name(markdown_path.name + ".tmp")
        temporary.write_text(
            _markdown_report(summary, records, source_hash),
            encoding="utf-8",
        )
        temporary.replace(markdown_path)

    if csv_path in requested:
        temporary = csv_path.with_name(csv_path.name + ".tmp")
        fields = [
            "sample_id",
            "status",
            "attention_required",
            "issue_count",
            "output_integrity_issue_count",
            "warning_count",
            "task_failure_count",
            "findings_json",
            "task_failures_json",
            "warnings_json",
            "workflow_state_path",
            "workflow_state_error",
            "task_outputs_json",
            "failure_json",
        ]
        with temporary.open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=fields, lineterminator="\n")
            writer.writeheader()
            for item in records:
                writer.writerow({
                    "sample_id": item["sample_id"],
                    "status": item["status"],
                    "attention_required": item["attention_required"],
                    "issue_count": item["issue_count"],
                    "output_integrity_issue_count": item["output_integrity_issue_count"],
                    "warning_count": item["warning_count"],
                    "task_failure_count": item["task_failure_count"],
                    "findings_json": json.dumps(item["findings"], ensure_ascii=False),
                    "task_failures_json": json.dumps(item["task_failures"], ensure_ascii=False),
                    "warnings_json": json.dumps(item["warnings"], ensure_ascii=False),
                    "workflow_state_path": item["workflow_state_path"] or "",
                    "workflow_state_error": item["workflow_state_error"] or "",
                    "task_outputs_json": json.dumps(item["task_outputs"], ensure_ascii=False),
                    "failure_json": json.dumps(item["failure"], ensure_ascii=False),
                })
        temporary.replace(csv_path)

    return {
        "batch_run_id": run_id,
        "sample_count": len(records),
        "total_output_integrity_issue_count": sum(
            item["output_integrity_issue_count"] for item in records
        ),
        "attention_sample_ids": [item["sample_id"] for item in records if item["attention_required"]],
        "markdown_report": markdown_path.relative_to(root).as_posix() if markdown_path in requested else None,
        "csv_report": csv_path.relative_to(root).as_posix() if csv_path in requested else None,
        "source_batch_summary": summary_path.relative_to(root).as_posix(),
        "source_batch_summary_sha256": source_hash,
        "output_hash_verification_enabled": verify_output_hashes,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-root", required=True, type=Path)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--summary-json", type=Path)
    parser.add_argument("--output-dir", default="results/reports")
    parser.add_argument("--format", choices=("both", "markdown", "csv"), default="both")
    parser.add_argument(
        "--verify-output-hashes",
        action="store_true",
        help="rehash every task output file; may take time for large data products",
    )
    parser.add_argument("--overwrite", action="store_true")
    args = parser.parse_args()
    result = build_batch_review(
        args.project_root,
        args.run_id,
        summary_json=args.summary_json,
        output_dir=args.output_dir,
        output_format=args.format,
        verify_output_hashes=args.verify_output_hashes,
        overwrite=args.overwrite,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
