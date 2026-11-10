# Sample Batch Processing v1

The batch runner applies one explicit workflow template independently to each
sample. It is intended for repeated instrument exports or sample series where
the analysis steps are the same but input paths and sample identifiers differ.

## What it does

- Validates all sample IDs and renders every sample workflow before starting the batch.
- Uses the existing workflow DAG engine for each sample; parser and analysis behavior is unchanged.
- Gives every sample a separate workflow run ID, state file, attempt history and derived-output directory.
- Continues to the next sample when one sample fails.
- Writes the batch state after each sample, so an interrupted batch can be resumed.
- On resume, unchanged successful sample tasks are reused by the workflow engine; changed inputs are recalculated.
- Refuses to resume a batch when its batch definition (workflow template or sample list) has changed.

Execution is sequential in v1. This keeps resource usage predictable and prevents
multiple instrument-analysis jobs from competing for memory. Parallel scheduling
can be added later without changing the batch manifest.

## Batch manifest

See `examples/batches/tabular_sample_batch.json`. The manifest contains:

- `workflow`: an ordinary workflow JSON object, with one reusable task graph;
- `samples`: unique sample IDs and a `variables` mapping for each sample.

Use these placeholders inside string values:

- `${sample_id}`: the current sample ID;
- `${sample.variable_name}`: a scalar value from that sample's `variables` object.

Sample variables must be scalar values. The values are substituted into strings
before the ordinary workflow validation runs. File paths remain project-relative;
path containment is enforced by the workflow runtime. Do not put sample-specific
scientific assumptions into a variable unless those assumptions are actually
valid for that sample.

## Run

Place source files under the project's `data/original_received/` directory,
then run:

```bash
python -m pip install -e ".[dev]"
da-run-batch --project-root ./research_project \
  --batch-json ./examples/batches/tabular_sample_batch.json \
  --run-id zinc-series-001
```

Resume the same batch after an interruption or after correcting a failed sample:

```bash
da-run-batch --project-root ./research_project \
  --batch-json ./examples/batches/tabular_sample_batch.json \
  --run-id zinc-series-001 --resume
```

The batch definition must remain unchanged when resuming. To add/remove samples
or change the workflow, use a new run ID.

## Outputs

Batch state is written to:

```text
registry/batch_runs/<run_id>.json
```

A compact summary is written to:

```text
data/derived/batches/<run_id>/batch_summary.json
```

Each sample's normal workflow state and outputs remain separate:

```text
registry/workflow_runs/<sample_run_id>.json
data/derived/workflows/<sample_run_id>/<task_id>/<fingerprint>/attempt-*/
```

The summary reports per-sample status (`succeeded`, `partial` or `failed`),
task counts, task reuse, parser/analysis warnings, task-level failure diagnostics,
an `attention_required` flag and the workflow-state reference. The top-level `attention_sample_ids` lists
samples that failed, were partial, or returned warnings. These are operational
QC signals only; they do not establish scientific validity or analysis eligibility.
Batch status is `succeeded`
only when all samples succeed; it is `partial` when any sample is partial
or failed while another sample completed; it is `failed` when every sample
failed. The command returns exit code 0 only for a fully successful batch.

## Current boundaries

- One shared workflow template per batch; samples may vary scalar values and input paths.
- No automatic sample discovery, filename-to-sample inference or condition inference.
- No automatic parallel execution or resource scheduling.
- A missing or invalid input is recorded as a sample failure; other samples continue.
- Per-sample task resume and input/output hash validation are delegated to the existing workflow engine.
