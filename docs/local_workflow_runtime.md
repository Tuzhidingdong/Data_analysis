# Local Workflow Runtime v1

## What is implemented

The first local workflow runtime is deliberately small and sequential:

- Validates task IDs, dependencies and DAG acyclicity before execution.
- Runs handlers in topological order; independent tasks are not blocked by an unrelated failure.
- Persists task states after each task under `registry/workflow_runs/<run_id>.json`.
- Records each attempt separately and never overwrites a previous attempt's output directory.
- Hashes declared input files and every output file.
- On resume, reuses a succeeded/partial task only when its task fingerprint matches and every recorded output still exists with the same hash.
- Dependency fingerprints include upstream task fingerprints and output hashes, so changed inputs or outputs invalidate downstream tasks.
- A failed/skipped/cancelled dependency blocks downstream tasks. Partial dependencies are blocked by default and require explicit `allow_partial_dependencies: true`.
- Uses JSON-serializable compact task results; large arrays remain in derived files.
- Rejects project-root escapes for task inputs, state and derived output paths; task output symlinks are refused.

No parallel scheduling, distributed queue, database server or implicit retries are included. A failed task is retried only when the workflow is resumed or re-executed with a new run ID.

## Run a parser workflow

The CLI currently accepts a JSON workflow spec and supports the explicit `adapter.parse` handler for built-in parsers. The existing YAML file remains a human/agent workflow blueprint; it is not silently interpreted as executable configuration.

Example `parse_batch.json`:

    {
      "schema_version": "1.0.0",
      "workflow_id": "eis-xrd-intake",
      "tasks": [
        {
          "task_id": "parse-eis-01",
          "handler_id": "adapter.parse",
          "config": {
            "adapter_id": "stdlib.eis-table",
            "source": "data/original_received/eis_01.csv",
            "source_artifact_id": "ART-EIS-01"
          }
        },
        {
          "task_id": "parse-xrd-01",
          "handler_id": "adapter.parse",
          "config": {
            "adapter_id": "stdlib.xrd-1d",
            "source": "data/original_received/xrd_01.xy",
            "source_artifact_id": "ART-XRD-01"
          }
        }
      ]
    }

Run:

    da-run-workflow --project-root ./research_project --workflow-json ./parse_batch.json --run-id intake-001

Resume the same run:

    da-run-workflow --project-root ./research_project --workflow-json ./parse_batch.json --run-id intake-001 --resume

The input source is automatically included in the task fingerprint. Additional `input_files` may be supplied per task when sidecar files or other inputs affect parsing.

## Python API for custom deterministic handlers

The Python API accepts explicitly supplied handlers. A handler receives a `TaskContext` with project root, task-specific output directory and dependency results; it returns a JSON-compatible value or one of the shared result dataclasses.

    from data_analysis.core.workflow import WorkflowEngine, WorkflowTask

    def parse_input(context, config):
        value = {"metadata": {"row_count": 10}}
        (context.output_dir / "parse.json").write_text(
            '{"metadata": {"row_count": 10}}', encoding="utf-8"
        )
        return value

    def summarize(context, config):
        previous = context.dependencies["parse"]
        value = previous["metadata"]["row_count"]
        (context.output_dir / "summary.txt").write_text(str(value), encoding="utf-8")
        return {"row_count": value}

    engine = WorkflowEngine(
        "./research_project", {"parse-input": parse_input, "summarize": summarize}
    )
    tasks = [
        WorkflowTask(
            task_id="parse",
            handler_id="parse-input",
            config={"source": "data/original_received/input.csv"},
        ),
        WorkflowTask(
            task_id="summarize",
            handler_id="summarize",
            depends_on=("parse",),
        ),
    ]

    result = engine.execute("custom-workflow", "run-001", tasks)

Custom handlers must be supplied by the application; the runner does not dynamically import arbitrary functions from workflow files. This is intentional for safety and reproducibility.

## Current limits

- JSON CLI v1 invokes built-in parser adapters only; analysis-operation handlers will be added as real supported operations are wrapped.
- The general Python engine supports custom handlers and dependency result passing.
- The task state record is the durable execution record. The state directory is local to the project and should be included in project backup/versioning as appropriate.
- Resume is execution reuse, not scientific approval. A reused result retains its original assurance and warnings.
