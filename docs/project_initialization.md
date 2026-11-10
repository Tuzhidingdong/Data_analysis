# Initialize a Scientific Research Project

Use `da-init-project` to create a standard local-first workspace. The command
creates directory structure and starter files only; it does not import,
rename, classify or modify any research data.

## Create a workspace

```bash
da-init-project --project-root ./zinc-cell-study --name "Zinc cell study"
```

The target directory must be absent or empty. Existing non-empty directories are
refused; the initializer never merges into or overwrites an existing project.

## Created layout

```text
zinc-cell-study/
├── data/
│   ├── original_received/      # immutable received files
│   └── derived/                # parser and analysis outputs
├── metadata/
│   ├── project.json
│   └── sample_manifest.csv
├── registry/
│   ├── artifacts/
│   ├── events/
│   ├── datasets/
│   ├── decisions/
│   ├── analyses/
│   ├── workflow_runs/
│   └── batch_runs/
├── workflows/
│   └── batch_template.json
└── results/
    ├── tables/
    ├── figures/
    └── reports/
```

The project metadata gets a generated project ID. The sample manifest is
the researcher-maintained source of sample identity and metadata. Enter
`sample_id` explicitly; add sample names, conditions, replicate IDs, source
paths and any study-specific columns when known. Do not derive identity or
relationships from filenames.

## Starter workflow

`workflows/batch_template.json` is a reusable tabular pipeline:

1. parse each declared sample table with `stdlib.delimited-table`;
2. calculate descriptive statistics on explicitly selected numeric/group columns;
3. package the statistics into source-linked evidence.

The template is a workflow definition, not an executable batch by itself.
Use `da-build-batch` to render it against the sample manifest. Supply the
actual numeric value and grouping columns; the builder validates every sample
before writing the generated batch.

If file paths are not yet mapped, first use the review-only file-mapping
assistant described below. The mapping assistant never writes assignments
without an explicit human confirmation.

For a more complete multimodal example covering XRD, XANES, EIS, battery
cycling, statistics and evidence packaging, see
`examples/batches/multimodal_sample_batch.json`. Its example columns and
normalization windows are placeholders for researcher confirmation, not
universal instrument defaults.


## Runnable synthetic demonstration

The repository includes a complete, small synthetic project at
`examples/synthetic_demo_project/`. It contains three clearly labeled
synthetic CSV inputs, an explicit sample manifest and a shared batch workflow.
One input intentionally contains a missing capacity value so the QC summary
demonstrates how a sample can finish execution and still require data review.

Copy the directory before running, keeping generated outputs out of the
framework repository:

```bash
python -c "import shutil; shutil.copytree('examples/synthetic_demo_project', 'synthetic_demo_project')"
da-run-batch --project-root ./synthetic_demo_project --batch-json ./synthetic_demo_project/workflows/demo_batch.json --run-id demo-001
```

Expected high-level behavior: all three sample workflows complete, while
`DEMO-02` appears in `attention_sample_ids` because of the intentional
missing value. The fixture is for software demonstration only, not a
scientific reference dataset. See the demo project's own README for output
locations and interpretation boundaries.


## Build a batch from the sample manifest

After putting files under `data/original_received/`, fill the explicit
`sample_id` and `source_file` cells in `metadata/sample_manifest.csv`.
For the default tabular workflow, create a batch with the columns selected for
your data:

```bash
da-build-batch --project-root . \
  --workflow-json ./workflows/batch_template.json \
  --batch-id first-batch \
  --set value_column=capacity_mAh \
  --set group_column=condition
```

Then execute `workflows/generated_batch.json` with `da-run-batch`. The
manifest can include further explicit columns for per-sample inputs or
parameters. Non-empty manifest cells override matching `--set` defaults.
See `docs/batch_processing.md` for multimodal path checks and validation
rules.


## Inventory and map received files

When the source folder contains many exports, use the mapping assistant before
building a batch:

```bash
da-suggest-sample-mappings --project-root . \
  --search-root data/original_received \
  --manifest-csv metadata/sample_manifest.csv \
  --target-column source_file
```

Open `metadata/mapping_review.csv` in Excel or another spreadsheet
application. For each correct candidate row, set `selected` and
`confirmed` to `true`; leave the other candidates `false`. Apply those
confirmations into a separate manifest:

```bash
da-apply-sample-mappings --project-root . \
  --suggestions-json metadata/mapping_suggestions.json \
  --confirmations-csv metadata/mapping_review.csv \
  --output-manifest metadata/sample_manifest_confirmed.csv
```

The original sample manifest remains unchanged. Use the confirmed copy with
`da-build-batch --manifest-csv metadata/sample_manifest_confirmed.csv`.
Suggestions are name/path hints, not proof of sample identity; no candidate
is applied without your explicit confirmation.


A `*.mapping_audit.json` sidecar is written next to the confirmed manifest.
It records the source/report/output hashes and the explicit sample-to-file
selections, allowing the mapping step to remain auditable.


## Review a batch

After running a batch, generate a combined Markdown and CSV review:

```bash
da-review-batch --project-root . --run-id first-batch
```

The files are written to `results/reports/`. The Markdown version groups
samples requiring attention and displays their findings and failed tasks; the
CSV version supports sorting/filtering across all samples. These reports
summarize recorded QC and execution information and do not replace scientific
review.


The audit sidecar also records the hash of the editable review CSV when that
mode is used, so the exact researcher confirmation sheet can be traced later.

The audit sidecar also records the edited `mapping_review.csv` hash, so
the human confirmation sheet can be traced to the resulting manifest.
