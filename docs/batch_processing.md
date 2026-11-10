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
- Preserves numeric and boolean types when a template value consists of one complete placeholder.

Execution is sequential in v1. This keeps resource usage predictable and prevents
multiple instrument-analysis jobs from competing for memory. Parallel scheduling
can be added later without changing the batch manifest.

## Batch manifest

See `examples/batches/tabular_sample_batch.json` for the minimal version and `examples/batches/multimodal_sample_batch.json` for a broader XRD/XANES/EIS/Battery/Statistics workflow. The manifest contains:

- `workflow`: an ordinary workflow JSON object, with one reusable task graph;
- `samples`: unique sample IDs and a `variables` mapping for each sample.

Use these placeholders inside string values:

- `${sample_id}`: the current sample ID;
- `${sample.variable_name}`: a scalar value from that sample's `variables` object.

Sample variables must be scalar values. A placeholder used as the entire string
retains its original scalar type (for example, a numeric threshold stays numeric);
embedded placeholders are rendered as text. The values are substituted before
the ordinary workflow validation runs. File paths remain project-relative and
path containment is enforced by the workflow runtime. Do not put sample-specific
scientific assumptions into a variable unless those assumptions are actually
valid for that sample.

## Supported workflow operations

The batch runner reuses the same explicit operation allowlist as `da-run-workflow`.
Any supported operation can be placed in the shared per-sample workflow:

| Operation ID | Purpose |
|---|---|
| `xrd.profile` | Conservative XRD peak screening |
| `xas.xanes_normalization` | XANES edge-jump normalization with explicit windows |
| `eis.screening_metrics` | EIS screening metrics |
| `eis.plot` | Nyquist/Bode plots |
| `eis.equivalent_circuit_fit` | Explicit Randles RC/CPE fit; requires user topology and initial guesses |
| `battery.cycle_metrics` | Battery cycle capacity/efficiency metrics with explicit column and mode mappings |
| `statistics.descriptive` | Descriptive statistics with explicit columns and replicate semantics |
| `evidence.cross_modal_link` | Link reports by explicit sample/condition/replicate manifest |
| `evidence.package` | Build compact source-linked evidence from declared report outputs |

A multimodal sample workflow can contain multiple parse tasks (for example, one
each for XRD, XDI/XAS and EIS), followed by the relevant analysis operations,
battery/statistics analysis on their explicitly mapped tables, cross-modal
linking, and evidence packaging. Every sample in a batch must provide the
inputs required by that shared graph. Samples with materially different
measurement availability should use separate batches for v1 rather than silently
skipping missing modalities. A later conditional-task feature can be added if
real usage demonstrates the need.

## Batch QC summary

The batch summary distinguishes task status, method warnings and known
data-quality findings. The current first-pass checks aggregate:

- partial parses, irregular generic-table rows and malformed XRD XY rows;
- missing and invalid numeric observations in descriptive statistics;
- incomplete battery cycles and unmapped battery mode rows;
- EIS duplicate-frequency counts as an informational diagnostic (not an automatic failure);
- failed/skipped workflow tasks and their recorded causes.

These are actionable screening signals, not a universal scientific quality
score. Passing them does not certify calibration, measurement validity,
statistical independence or mechanistic interpretation. Inspect source reports
and decide analysis eligibility according to the experiment.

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

For the multimodal template, first edit
`examples/batches/multimodal_sample_batch.json` so its sample variables match
the actual files, column labels, units, XANES windows and battery mode labels:

```bash
da-run-batch --project-root ./research_project \
  --batch-json ./examples/batches/multimodal_sample_batch.json \
  --run-id multimodal-study-001
```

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
task counts, task reuse, warnings, QC metrics and findings, task-level failure
diagnostics, an `attention_required` flag and the workflow-state reference.
The top-level `attention_sample_ids` lists samples with failed/partial execution
or known QC findings. General method notes remain visible as warnings but do not
automatically mark every sample as requiring attention.

Batch status is `succeeded` only when all samples succeed; it is `partial` when
some but not all samples fail or return partial results; it is `failed` when
every sample fails. The command returns exit code 0 only for a fully successful
batch.

## Multimodal example

`examples/batches/multimodal_sample_batch.json` shows how one sample workflow
can parse XRDML/XY, XDI and EIS files, calculate XRD peaks, XANES normalization,
EIS screening metrics, battery cycle metrics and descriptive statistics, then
package the reports. Edit the XANES fitting windows, EIS header/unit mappings,
battery mode labels and numeric columns to match the actual study before use.
The XRD example leaves the axis kind as unknown; set it to `two_theta` and
supply the correct wavelength only when the source axis and radiation are known.

A matching sample metadata template is provided at
`examples/batches/multimodal_sample_manifest_template.csv`. It declares
every `${sample.*}` variable used by the multimodal workflow. Copy both
templates into the project and edit one manifest row per sample:

```powershell
Copy-Item .\examples\batches\multimodal_sample_batch.json .\research_project\workflows\multimodal_template.json
Copy-Item .\examples\batches\multimodal_sample_manifest_template.csv .\research_project\metadata\multimodal_manifest.csv
```

Replace every placeholder path, column name, unit, label and sample/condition/
replicate ID with confirmed values. The `measurement_table` column is a
project-relative path but does not end in `_file` or `_path`, so pass
`--path-column measurement_table` when building the batch. CSV values are
strings; cast numeric variables explicitly, e.g.
`--cast xrd_min_prominence=float`.

When file-to-sample assignments are not already known, generate one mapping
report per modality using `--target-column` (for example `xrd_file`,
`xdi_file`, `eis_file` and `battery_steps_file`). Use distinct
`--inventory-output` and `--suggestions-output` paths for each report.
Filter by `--format-id` when the file format is known, then review and apply
each report to the previous confirmed manifest so that earlier modality
assignments are preserved. EIS, battery-step and measurement CSVs may share
the same generic format; the tool cannot determine their experimental role
from the extension. Resolve those candidates from instrument context and
file contents, and confirm the mapping yourself.

After every required modality path and setting is explicitly filled, build
and run the batch:

```bash
da-build-batch --project-root ./research_project \
  --workflow-json ./workflows/multimodal_template.json \
  --manifest-csv metadata/multimodal_manifest_confirmed.csv \
  --path-column measurement_table \
  --cast xrd_min_prominence=float \
  --batch-id zinc-multimodal-001
da-run-batch --project-root ./research_project \
  --batch-json ./research_project/workflows/generated_batch.json \
  --run-id zinc-multimodal-001
```

The template is intentionally strict: every sample in one batch must provide
the inputs required by the shared workflow. Split samples with different
measurement availability into separate batches rather than creating guessed
or empty placeholder files.

Install only the dependencies needed by the selected operations. The example
above does not invoke EIS plotting or fitting, so the base `.[dev]` extra is
sufficient. Add `.[eis]` when using `eis.plot` or `eis.equivalent_circuit_fit`.

The example leaves cross-modal linking out of the per-sample workflow because
that operation consumes a researcher-authored manifest with report paths.
After a batch produces its reports, create the manifest from the actual output
paths and run the cross-modal linking workflow explicitly; never guess those
paths or sample/replicate relationships.

## Current boundaries

- One shared workflow template per batch; samples may vary scalar values and input paths.
- No automatic sample discovery, filename-to-sample inference or condition inference.
- No automatic parallel execution or resource scheduling.
- A missing or invalid input is recorded as a sample failure; other samples continue.
- Per-sample task resume and input/output hash validation are delegated to the existing workflow engine.


## Copyable demonstration project

For a runnable example with source files included, copy
`examples/synthetic_demo_project/` to a writable location and run the
included `workflows/demo_batch.json`. The fixture exercises one shared
parse → grouped statistics → evidence workflow over three samples. It
intentionally includes one missing capacity observation in `DEMO-02`, so
the expected result is a successful batch with a QC attention flag for that
sample. See the fixture README for the exact command and output locations.


## Generate a batch from the sample manifest

When a project has many samples, do not hand-copy sample objects into a batch
JSON file. Keep sample identity and source-file mapping in
`metadata/sample_manifest.csv`, then use `da-build-batch` to render the
declared rows against an explicit workflow template:

```bash
da-build-batch --project-root ./research_project \
  --workflow-json ./workflows/batch_template.json \
  --batch-id zinc-series-001 \
  --set value_column=capacity_mAh \
  --set group_column=condition
```

The default output is `workflows/generated_batch.json`. Run it with:

```bash
da-run-batch --project-root ./research_project \
  --batch-json ./research_project/workflows/generated_batch.json \
  --run-id zinc-series-001
```

The builder reads the manifest's `sample_id` as the exact sample identity.
Every other non-empty column becomes a variable with the same name:
`source_file`, `condition_id`, `replicate_id`, `sample_name`, and any
researcher-added columns. It does not match filenames to sample IDs or infer
conditions and replicates. Workflow placeholders must match these column
names exactly, for example `${sample.source_file}` or
`${sample.condition_id}`.

Use `--set KEY=VALUE` for shared defaults when a manifest cell is empty or
the column is absent. Explicit non-empty values in the manifest take
precedence. Add a custom column when a parameter or input differs by sample.
For example, a multimodal manifest can declare `xrd_file`, `xas_file` and
`eis_file`; those values can be referenced as
`${sample.xrd_file}`, `${sample.xas_file}` and
`${sample.eis_file}`.

CSV cells are strings by default. When a workflow parameter requires a numeric
or boolean scalar, declare the conversion explicitly:

```bash
da-build-batch --project-root . --workflow-json ./workflows/analysis.json \
  --batch-id series-001 --cast min_prominence=float \
  --cast fit_max_iterations=int --cast use_baseline=bool
```

Boolean cells must contain `true` or `false`. Integer, floating-point and
boolean conversions are strict, and non-finite floating-point values are
rejected. This avoids silently guessing scientific parameter types from their
textual representation.

By default, `source_file` and columns ending in `_file` or `_path` are
checked as project-relative file paths: the file must exist and resolve
inside the project root. Use `--path-column NAME` for additional path-valued
columns such as a column named `xrd_source`. Workflow placeholders, task
configuration and DAG dependencies are validated for every sample before
the batch file is written. Existing output files are not overwritten unless
`--overwrite` is explicitly supplied; the source workflow and manifest can
never be selected as the output.

The builder is a configuration convenience, not a scientific mapper. It
cannot decide which files belong to a sample, select numerical columns,
choose units, determine replicate independence, or fill instrument-specific
parameters. Researchers must enter and review those mappings explicitly.


## Inventory files and review sample-mapping suggestions

When an intake directory contains many files, first generate a hashed inventory
and a review-only mapping report:

```bash
da-suggest-sample-mappings --project-root ./research_project \
  --search-root data/original_received \
  --manifest-csv metadata/sample_manifest.csv \
  --target-column source_file
```

The command writes three files: `metadata/inventory.jsonl`,
`metadata/mapping_suggestions.json` and an editable
`metadata/mapping_review.csv`. By default it computes SHA-256 hashes for
exact-duplicate tracking; add `--no-hash` to avoid reading every byte of
large files when you only need a first-pass index. It compares explicit
`sample_id` and optional `sample_name` values against filename/path tokens.
Candidates include the matched path, detected format, hash, score and match
reason. Exact filename-stem matches rank above token matches. This is lexical
assistance only; it does not inspect scientific content or prove that a file
belongs to a sample.

Open `mapping_review.csv` in Excel or another spreadsheet application. Each
candidate is a separate row. For the correct row, set both `selected` and
`confirmed` to `true`; leave all other rows as `false`. Then apply only
those explicit confirmations to a **new** manifest file:

```bash
da-apply-sample-mappings --project-root ./research_project \
  --suggestions-json metadata/mapping_suggestions.json \
  --confirmations-csv metadata/mapping_review.csv \
  --output-manifest metadata/sample_manifest_confirmed.csv
```

The applier checks that every selected path was listed for that sample in the
JSON report, is still present inside the project, and has not changed since
inventory when a candidate hash is available. It also rejects a source
manifest changed after suggestion generation. JSON can still be edited
directly by setting `selected_relative_path` and `confirmed=true`, but the
CSV review sheet is easier to inspect and edit in bulk.

The command accepts only a path listed among that sample's candidates, checks
that the file still exists inside the project, and refuses to overwrite the
source manifest. The output can then be used with `da-build-batch`:

```bash
da-build-batch --project-root ./research_project \
  --workflow-json ./workflows/batch_template.json \
  --manifest-csv metadata/sample_manifest_confirmed.csv \
  --batch-id zinc-series-001 \
  --set value_column=capacity_mAh --set group_column=condition
```

For separate modalities, add explicit columns such as `xrd_file`,
`xas_file`, `eis_file` or `battery_steps_file` to the manifest, then run the
suggestion command for each target column (and, when useful, a registered
`--format-id` filter). Each modality mapping must be reviewed and applied
separately. When mapping a second modality, use the previously confirmed
manifest as the new `--manifest-csv` input and write to a new output
manifest, so earlier confirmed columns are preserved. Give every modality
its own inventory, JSON report and review CSV paths; the default output names
will otherwise collide:

```bash
# XRD candidate list
da-suggest-sample-mappings --project-root ./research_project \
  --manifest-csv metadata/sample_manifest.csv --target-column xrd_file \
  --inventory-output metadata/inventory_xrd.jsonl \
  --suggestions-output metadata/mapping_xrd.json \
  --review-csv-output metadata/mapping_xrd_review.csv --format-id panalytical_xrdml

# After reviewing mapping_xrd_review.csv and setting selected/confirmed:
da-apply-sample-mappings --project-root ./research_project \
  --suggestions-json metadata/mapping_xrd.json \
  --confirmations-csv metadata/mapping_xrd_review.csv \
  --output-manifest metadata/sample_manifest_xrd_confirmed.csv

# XAS mapping starts from the XRD-confirmed manifest
da-suggest-sample-mappings --project-root ./research_project \
  --manifest-csv metadata/sample_manifest_xrd_confirmed.csv --target-column xdi_file \
  --inventory-output metadata/inventory_xas.jsonl \
  --suggestions-output metadata/mapping_xas.json \
  --review-csv-output metadata/mapping_xas_review.csv --format-id xdi
da-apply-sample-mappings --project-root ./research_project \
  --suggestions-json metadata/mapping_xas.json \
  --confirmations-csv metadata/mapping_xas_review.csv \
  --manifest-csv metadata/sample_manifest_xrd_confirmed.csv \
  --output-manifest metadata/sample_manifest_modalities_confirmed.csv
```

A file may legitimately contain multiple samples; the system does not
prohibit or infer one-to-one mappings. EIS, battery-step and generic
measurement CSVs can share the same detected format, so their experimental
roles must be resolved from study context and contents rather than extension
alone.

If either default output already exists, the generator refuses to overwrite it.
Use a new output path or pass `--overwrite` deliberately. If a source file's
hash changes after suggestions were generated, the applier rejects that
candidate and asks you to regenerate the inventory/report.

The suggestion generator never changes the manifest. Applying a confirmation
writes a new CSV and preserves the original, so uncertain candidates cannot
silently enter a batch.


The applier also writes a sidecar audit record next to the confirmed manifest
(`<manifest>.mapping_audit.json`). It records SHA-256 hashes for the source
manifest, edited mapping report and output manifest, plus every applied
sample/path and the candidate hash. When inventory hashing was disabled,
candidate hashes remain null and the audit records that limitation.


## Review a completed batch

After a batch finishes, create a compact review report:

```bash
da-review-batch --project-root ./research_project --run-id zinc-series-001
```

The command reads
`data/derived/batches/zinc-series-001/batch_summary.json` and writes:

- `results/reports/batch_review_zinc-series-001.md`: overall status, sample overview, attention list, QC findings, task failures, warnings and workflow-state paths;
- `results/reports/batch_review_zinc-series-001.csv`: one row per sample, suitable for filtering in Excel or another spreadsheet.

The report includes the SHA-256 of the source batch summary and does not alter
batch states, raw inputs, QC findings or the sample manifest. It consolidates
the currently recorded operational checks; it does not decide scientific
validity or publication eligibility. Existing reports are not overwritten
unless `--overwrite` is explicitly supplied. Use `--format csv` or
`--format markdown` when only one output is needed.


The review report also inspects each sample's workflow state and lists every
recorded task output with its project-relative path and existence status.
Missing state files, outputs that no longer exist, or paths that escape the
project are flagged as output-integrity issues. By default, output hashes are
not recomputed, so this step remains lightweight. To detect files modified
after workflow completion, request full hash verification:

```bash
da-review-batch --project-root ./research_project \
  --run-id zinc-series-001 --verify-output-hashes
```

A hash mismatch is flagged for attention. Rehashing all outputs can take time
for large microscopy images, trajectories or simulation data, so it is
explicitly opt-in.

When the spreadsheet review mode is used, the audit sidecar also records
the exact `mapping_review.csv` path and SHA-256, in addition to the source
manifest, JSON candidate report, confirmed manifest and candidate file hashes.
