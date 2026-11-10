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

The CLI accepts a JSON workflow spec and supports two explicit handlers: `adapter.parse` for built-in parsers and `analysis.run` for the allowlisted scientific operations below. The existing YAML file remains a human/agent workflow blueprint; it is not silently interpreted as executable configuration.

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


Run the checked-in EIS example after placing an EIS export at `data/original_received/eis_export.csv`:

    da-run-workflow --project-root ./research_project --workflow-json ./examples/workflows/eis_parse_metrics_evidence.json --run-id eis-screen-001

The sample expects frequency, real impedance and imaginary impedance columns with units declared in their headers. Edit the JSON parameters or provide a neutral export when the source format does not meet that mapping.

## Explicit analysis operation allowlist

Use an `analysis.run` task after parsing, or point it directly at a project-relative source file. A downstream task can select an exact output from an upstream task using `source_from`; the workflow engine checks the dependency output hash before using it.

| Operation ID | Function | Required user decisions |
|---|---|---|
| `xrd.profile` | `analyze_xrd_peaks` | Peak thresholds; wavelength and `x_axis_kind` when d-spacing is requested |
| `xas.xanes_normalization` | `normalize_xanes` | Energy/mu columns; pre/post-edge windows; explicit edge energy or search window |
| `eis.screening_metrics` | `analyze_eis` | Canonical EIS spectrum input |
| `eis.plot` | `plot_eis` | Canonical EIS spectrum; optional `.[eis]` dependencies |
| `eis.equivalent_circuit_fit` | `fit_randles` | Explicit circuit, initial guesses and weighting; optional `.[eis]` dependencies |
| `battery.cycle_metrics` | `analyze_battery_steps` | Cycle/mode/capacity mappings, charge/discharge labels and capacity unit |
| `statistics.descriptive` | `summarize_table` | Value columns and any grouping/replicate semantics |
| `evidence.package` | `build_evidence_package` | Explicit report references from declared upstream tasks; optional question and sampling limits |

No operation is chosen automatically. The allowlist is enforced in Python; workflow JSON cannot import an arbitrary module or function. EIS fitting still requires the exact supported circuit and explicit initial guesses. Statistical independence is never inferred: use `replicate_kind: "independent"` only when that is scientifically justified. Evidence packaging consumes only explicitly referenced upstream reports, verifies their file hashes, and omits raw rows and large arrays.

### Example: EIS parsing followed by screening metrics

    {
      "schema_version": "1.0.0",
      "workflow_id": "eis-screen",
      "tasks": [
        {
          "task_id": "parse-eis",
          "handler_id": "adapter.parse",
          "config": {
            "adapter_id": "stdlib.eis-table",
            "source": "data/original_received/eis_01.csv"
          }
        },
        {
          "task_id": "eis-metrics",
          "handler_id": "analysis.run",
          "depends_on": ["parse-eis"],
          "config": {
            "operation_id": "eis.screening_metrics",
            "source_from": {
              "task_id": "parse-eis",
              "relative_path": "eis_spectrum.csv"
            }
          }
        }
      ]
    }

This pattern also applies to `scan_001.csv` from `stdlib.xrd-1d` and `spectrum.csv` from `stdlib.xdi`. The relative output name is resolved only within a declared dependency; it cannot reach into an unrelated task's output.


### Example: build a compact evidence package

Add an evidence task after the analysis tasks, declaring every report-producing task as a dependency:

    {
      "task_id": "evidence",
      "handler_id": "analysis.run",
      "depends_on": ["eis-metrics", "xrd-peaks", "xanes-normalize"],
      "config": {
        "operation_id": "evidence.package",
        "question": "Compare the electrochemical and structural evidence.",
        "reports": {
          "eis_reports": [
            {"task_id": "eis-metrics", "relative_path": "eis_metrics.json"}
          ],
          "xrd_reports": [
            {"task_id": "xrd-peaks", "relative_path": "xrd_peak_report.json"}
          ],
          "xanes_reports": [
            {"task_id": "xanes-normalize", "relative_path": "xanes_normalization.json"}
          ]
        }
      }
    }

The result is written as `evidence_package.json` in the evidence task's derived output directory. The package records the exact upstream report references and hashes and stays compact enough for a downstream reasoning agent.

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

- JSON CLI v1 runs the built-in parser adapters and the eight analysis operations listed above. The operation allowlist and versions are checked into `registries/operations.json` and must stay synchronized with the runtime.
- The general Python engine supports custom handlers and dependency result passing.
- The task state record is the durable execution record. The state directory is local to the project and should be included in project backup/versioning as appropriate.
- Resume is execution reuse, not scientific approval. A reused result retains its original assurance and warnings.


## Run one workflow across many samples

When the same task graph applies to a sample series, use `da-run-batch` with one
batch manifest rather than duplicating workflow JSON by hand. Each sample is
executed in its own workflow run; failures are isolated, and the batch summary
aggregates task statuses and warnings. See `docs/batch_processing.md` and
`examples/batches/tabular_sample_batch.json`.
