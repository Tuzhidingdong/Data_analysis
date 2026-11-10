# Synthetic batch-analysis demo

This directory is a **small, synthetic example project**, not experimental data.
Copy it to a writable location before running so generated workflow state and
analysis outputs stay outside the reusable framework repository.

## Run the demo

From the root of a clone of Data_analysis:

```bash
python -m pip install -e ".[dev]"
python -c "import shutil; shutil.copytree('examples/synthetic_demo_project', 'synthetic_demo_project')"
da-run-batch --project-root ./synthetic_demo_project --batch-json ./synthetic_demo_project/workflows/demo_batch.json --run-id demo-001
```

The example runs the same explicit workflow for three synthetic samples:

1. Parse each CSV into a structured table.
2. Calculate grouped descriptive statistics for capacity and energy.
3. Package the reports as compact evidence.

One row in `DEMO-02.csv` intentionally has a missing capacity value. The
workflow should still finish for all three samples, while the batch QC summary
flags `DEMO-02` for review. This demonstrates the distinction between
successful execution and data-quality attention; it does not imply scientific
acceptability.

## Inspect the result

- Batch summary: `data/derived/batches/demo-001/batch_summary.json`
- Per-sample workflow states: `registry/workflow_runs/`
- Per-sample parsed/analysis outputs: `data/derived/workflows/`
- Original synthetic inputs: `data/original_received/`

Expected high-level result: batch status `succeeded`, three successful sample
workflows, one known missing-value finding, and `DEMO-02` in
`attention_sample_ids`.

The rows are illustrative observations only. Replace the synthetic files and
column mappings with researcher-reviewed inputs before using this workflow for
real experimental data.


## Generate the batch from the sample manifest

The same project can exercise the new manifest builder instead of using the
prewritten batch JSON:

```bash
da-build-batch --project-root ./synthetic_demo_project \
  --workflow-json ./workflows/demo_batch.json \
  --batch-id demo-from-manifest \
  --output-json ./workflows/demo_from_manifest.json

da-run-batch --project-root ./synthetic_demo_project \
  --batch-json ./workflows/demo_from_manifest.json \
  --run-id demo-from-manifest
```

The builder uses the IDs and source paths from the included manifest. It does
not derive IDs from the DEMO filenames.
