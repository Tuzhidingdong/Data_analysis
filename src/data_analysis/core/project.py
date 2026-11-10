"""Create a standard, local-first workspace for a scientific data project."""
from __future__ import annotations

import argparse
import csv
import json
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def _slug(value: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9]+", "-", value.strip()).strip("-").lower()
    return slug or "scientific-project"


def _write_json(path: Path, value: dict[str, Any]) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def initialize_project(project_root: str | Path, project_name: str | None = None) -> dict[str, Any]:
    """Create the standard project layout without overwriting existing user files.

    The target may be absent or an existing empty directory. A non-empty target
    is refused so initialization can never silently replace researcher data.
    """
    root = Path(project_root).expanduser().resolve()
    name = (project_name or root.name or "Scientific project").strip()
    if not name:
        raise ValueError("project_name must be non-empty")
    if root.exists() and (not root.is_dir() or any(root.iterdir())):
        raise FileExistsError(f"project target must be absent or empty; refusing to overwrite: {root}")

    directories = [
        "data/original_received",
        "data/derived",
        "registry/artifacts",
        "registry/events",
        "registry/datasets",
        "registry/decisions",
        "registry/analyses",
        "registry/workflow_runs",
        "registry/batch_runs",
        "metadata",
        "workflows",
        "results/tables",
        "results/figures",
        "results/reports",
    ]
    for relative in directories:
        (root / relative).mkdir(parents=True, exist_ok=True)

    project_id = f"PRJ-{uuid.uuid4().hex[:12].upper()}"
    created_at = datetime.now(timezone.utc).isoformat()
    _write_json(root / "metadata" / "project.json", {
        "schema_version": "1.0.0",
        "project_id": project_id,
        "project_name": name,
        "created_at": created_at,
        "workspace_policy": {
            "original_received_is_immutable": True,
            "derived_outputs_are_separate": True,
            "sample_condition_replicate_links_require_explicit_values": True,
        },
    })

    with (root / "metadata" / "sample_manifest.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow([
            "sample_id", "sample_name", "condition_id", "replicate_id", "source_file", "notes"
        ])

    batch_template = {
        "schema_version": "1.0.0",
        "batch_id": "replace-with-study-or-batch-id",
        "description": "Replace the sample placeholders and use one explicit workflow for this sample series.",
        "workflow": {
            "schema_version": "1.0.0",
            "workflow_id": "tabular-parse-statistics-evidence",
            "tasks": [
                {
                    "task_id": "parse-table",
                    "handler_id": "adapter.parse",
                    "config": {
                        "adapter_id": "stdlib.delimited-table",
                        "source": "${sample.source_file}",
                        "source_artifact_id": "${sample_id}",
                    },
                },
                {
                    "task_id": "descriptive-statistics",
                    "handler_id": "analysis.run",
                    "depends_on": ["parse-table"],
                    "config": {
                        "operation_id": "statistics.descriptive",
                        "source_artifact_id": "${sample_id}",
                        "source_from": {
                            "task_id": "parse-table",
                            "relative_path": "table.csv",
                        },
                        "parameters": {
                            "value_columns": ["${sample.value_column}"],
                            "group_columns": ["${sample.group_column}"],
                        },
                    },
                },
                {
                    "task_id": "evidence-package",
                    "handler_id": "analysis.run",
                    "depends_on": ["descriptive-statistics"],
                    "config": {
                        "operation_id": "evidence.package",
                        "question": "Summarize the supplied descriptive statistics and their limitations.",
                        "reports": {
                            "statistics_reports": [
                                {
                                    "task_id": "descriptive-statistics",
                                    "relative_path": "statistics_summary.json",
                                }
                            ]
                        },
                    },
                },
            ],
        },
        "samples": [
            {
                "sample_id": "REPLACE_WITH_SAMPLE_ID",
                "variables": {
                    "source_file": "data/original_received/REPLACE_WITH_FILE.csv",
                    "value_column": "REPLACE_WITH_NUMERIC_COLUMN",
                    "group_column": "REPLACE_WITH_CONDITION_COLUMN",
                },
            }
        ],
    }
    _write_json(root / "workflows" / "batch_template.json", batch_template)

    readme = f"""# {name}

This is a local-first scientific data workspace initialized by Data_analysis.

## First use

1. Put received source files in `data/original_received/`. Do not edit them in place.
2. Enter explicit `sample_id` values and any known sample names, conditions and replicate IDs in `metadata/sample_manifest.csv`. Leave `source_file` blank when its assignment is not yet confirmed.
3. Generate a hashed file inventory and review-only mapping suggestions:

```bash
da-suggest-sample-mappings --project-root . --search-root data/original_received --manifest-csv metadata/sample_manifest.csv --target-column source_file
```

4. Inspect `metadata/mapping_suggestions.json`. For every correct candidate, set `selected_relative_path` to its path and `confirmed` to `true`. Then apply the confirmations into a new manifest:

```bash
da-apply-sample-mappings --project-root . --suggestions-json metadata/mapping_suggestions.json --output-manifest metadata/sample_manifest_confirmed.csv
```

5. Generate a batch from the starter workflow. The numeric value and grouping column names must match your actual table:

```bash
da-build-batch --project-root . --workflow-json ./workflows/batch_template.json --manifest-csv metadata/sample_manifest_confirmed.csv --batch-id first-batch --set value_column=capacity_mAh --set group_column=condition
```

If every `source_file` value was already entered and reviewed in the original manifest, you may use `--manifest-csv metadata/sample_manifest.csv` and skip steps 3–4.

6. Run the generated batch:

```bash
da-run-batch --project-root . --batch-json ./workflows/generated_batch.json --run-id first-batch
da-review-batch --project-root . --run-id first-batch
```

7. Inspect `data/derived/batches/first-batch/batch_summary.json` and linked sample workflow states. Correct failed inputs or mappings, regenerate the batch if the definition changes, and resume only with the unchanged generated batch definition:

```bash
da-run-batch --project-root . --batch-json ./workflows/generated_batch.json --run-id first-batch --resume
```

The starter workflow parses a delimited table, computes descriptive statistics
and creates a compact evidence package. It requires explicit numeric and
condition column names. It does not assume that rows are independent replicates.

## Workspace

- `data/original_received/`: immutable received files
- `data/derived/`: parsed and transformed artifacts
- `metadata/`: project and sample inventory
- `registry/`: artifact, decision, analysis and workflow records
- `workflows/`: reusable workflow and batch definitions
- `results/`: curated tables, figures and reports

Optional analysis dependencies are installed only when the corresponding
operation is needed. See the Data_analysis repository Skill and operation docs.
"""
    (root / "README.md").write_text(readme, encoding="utf-8")

    return {
        "project_id": project_id,
        "project_name": name,
        "project_root": str(root),
        "created_directories": directories,
        "starter_workflow": "workflows/batch_template.json",
        "sample_manifest": "metadata/sample_manifest.csv",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-root", required=True, type=Path)
    parser.add_argument("--name")
    args = parser.parse_args()
    result = initialize_project(args.project_root, args.name)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
