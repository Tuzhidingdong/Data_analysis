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

The project metadata gets a generated project ID. The sample manifest is a
blank inventory template with explicit columns for sample, condition,
replicate and source-file identity. It is an inventory aid; v1 does not
automatically convert it into an executable batch. Copy only the samples and
mappings you have confirmed into the batch template. No IDs or relationships
are inferred.

## Starter workflow

`workflows/batch_template.json` is a simple end-to-end starting point:

1. parse one delimited table with `stdlib.delimited-table`;
2. compute descriptive statistics on explicitly selected numeric/group columns;
3. generate a compact statistics evidence package.

Replace the sample ID, source path, value column and condition/group column in
the template. Add further sample objects to the `samples` array. Keep the
batch definition unchanged when resuming a run.

Run it from the project root:

```bash
da-run-batch --project-root . --batch-json ./workflows/batch_template.json --run-id first-batch
```

The command writes per-sample workflow records, a batch state file and a
summary under `registry/` and `data/derived/batches/`. See
`docs/batch_processing.md` for multimodal workflows, supported operations,
resume behavior and QC boundaries.

For a more complete multimodal example covering XRD, XANES, EIS, battery
cycling, statistics and evidence packaging, see
`examples/batches/multimodal_sample_batch.json`. Its example columns and
normalization windows are placeholders for researcher confirmation, not
universal instrument defaults.
