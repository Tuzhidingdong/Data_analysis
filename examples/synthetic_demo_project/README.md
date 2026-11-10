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
da-review-batch --project-root ./synthetic_demo_project --run-id demo-001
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
- Review report: `results/reports/batch_review_demo-001.md`
- Review spreadsheet: `results/reports/batch_review_demo-001.csv`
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
  --batch-json ./synthetic_demo_project/workflows/demo_from_manifest.json \
  --run-id demo-from-manifest
```

The builder uses the IDs and source paths from the included manifest. It does
not derive IDs from the DEMO filenames.


## Demonstrate human-confirmed file mapping

The fixture also includes `metadata/sample_manifest_unmapped.csv`, which
contains explicit sample IDs but intentionally leaves `source_file` blank.
Generate mapping candidates:

```bash
da-suggest-sample-mappings --project-root ./synthetic_demo_project \
  --search-root data/original_received \
  --manifest-csv metadata/sample_manifest_unmapped.csv \
  --target-column source_file
```

Open `metadata/mapping_review.csv` in Excel or another spreadsheet
application. For each sample, set `selected` and `confirmed` to `true` on
the correct candidate row; leave the other candidates as `false`. Apply
the reviewed assignments to a new CSV:

```bash
da-apply-sample-mappings --project-root ./synthetic_demo_project \
  --suggestions-json metadata/mapping_suggestions.json \
  --manifest-csv metadata/sample_manifest_unmapped.csv \
  --confirmations-csv metadata/mapping_review.csv \
  --output-manifest metadata/sample_manifest_confirmed.csv

da-build-batch --project-root ./synthetic_demo_project \
  --workflow-json ./workflows/demo_batch.json \
  --manifest-csv metadata/sample_manifest_confirmed.csv \
  --batch-id demo-from-mapping

da-run-batch --project-root ./synthetic_demo_project \
  --batch-json ./synthetic_demo_project/workflows/generated_batch.json \
  --run-id demo-from-mapping
```

The original unmapped manifest is unchanged. No suggested path is applied
unless you explicitly confirm it in the report.


The applier also writes a `*.mapping_audit.json` sidecar beside the confirmed
manifest. It records the source manifest, mapping report and output hashes,
together with all applied sample-to-file selections.
