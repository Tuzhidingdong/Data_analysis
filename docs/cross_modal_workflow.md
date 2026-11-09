# Cross-modal evidence in local workflows

Cross-modal linking is available as the explicit workflow operation
`evidence.cross_modal_link`. It consumes a researcher-authored manifest and
produces `cross_modal_evidence.json` inside the task's derived output directory.

## Manifest location and report paths

The workflow config's `source` is a project-relative path to the manifest.
Each `report_path` inside that manifest is relative to the manifest's own
directory, not the project root. Place the manifest and its referenced reports
so those relative paths resolve without escaping the manifest directory.

Every record must explicitly provide:
- a unique `record_id`;
- modality (`xrd`, `xanes`, `eis`, `statistics`, or `battery`);
- `sample_id` and `condition_id`;
- a report path containing a supported source-linked analysis report;
- optional `replicate_id`.

No identity is inferred from filenames, folder names, numerical similarity or
other metadata. A missing replicate ID does not establish replicate alignment.
A cross-modal match is an evidence association, not proof of causality,
physical coupling or independent replication.

## Execute

Copy and adapt
`examples/workflows/cross_modal_evidence.json`, then run:

```bash
da-run-workflow --project-root ./research_project \
  --workflow-json ./examples/workflows/cross_modal_evidence.json \
  --run-id study-cross-modal-001
```

The example's second task builds a compact evidence package from the cross-modal
report. The operation is deterministic and does not require an LLM. It does not
perform cross-sample correlation or hypothesis testing.

The workflow currently expects the manifest and its report files to exist before
the linking task starts. Generating modality reports in earlier workflow tasks
and then synthesizing a manifest dynamically is a separate future capability.
