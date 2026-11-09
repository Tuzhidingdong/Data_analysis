"""Build compact, source-linked evidence packages without loading raw arrays."""
from __future__ import annotations

import argparse
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Sequence

SUMMARY_FIELDS = (
    "name", "source_label", "non_empty", "missing_count", "numeric_fraction",
    "numeric_candidate", "minimum", "maximum", "mean", "sample_std",
)

def _canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))

def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()

def _load_summary(path: Path) -> dict[str, Any]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict) or not isinstance(payload.get("columns"), list):
        raise ValueError(f"not a supported dataset summary: {path}")
    if not payload.get("dataset_id") or not payload.get("source_sha256"):
        raise ValueError(f"dataset summary lacks stable identity/hash: {path}")
    return payload

def build_evidence_package(
    dataset_summaries: Sequence[str | Path],
    *,
    question: str | None = None,
    max_columns_per_dataset: int = 100,
) -> dict[str, Any]:
    """Create a compact evidence package containing summaries, never raw rows."""
    if not dataset_summaries:
        raise ValueError("at least one dataset summary is required")
    if max_columns_per_dataset < 1:
        raise ValueError("max_columns_per_dataset must be positive")

    datasets: list[dict[str, Any]] = []
    source_hashes: list[str] = []
    for supplied in dataset_summaries:
        path = Path(supplied).expanduser().resolve()
        summary = _load_summary(path)
        source_hashes.append(str(summary["source_sha256"]))
        columns = summary["columns"]
        compact_columns = [
            {key: column.get(key) for key in SUMMARY_FIELDS if key in column}
            for column in columns[:max_columns_per_dataset]
            if isinstance(column, dict)
        ]
        datasets.append({
            "dataset_id": summary["dataset_id"],
            "source_artifact_ids": summary.get("source_artifact_ids", []),
            "source_sha256": summary["source_sha256"],
            "summary_sha256": _sha256_file(path),
            "source_name": Path(summary.get("source_path", "")).name or None,
            "row_count": summary.get("row_count"),
            "delimiter": summary.get("delimiter"),
            "encoding": summary.get("encoding"),
            "has_header": summary.get("has_header"),
            "decimal_comma_candidate": summary.get("decimal_comma_candidate"),
            "decimal_comma_applied": summary.get("decimal_comma_applied", False),
            "columns": compact_columns,
            "column_count": len(columns),
            "omitted_column_count": max(0, len(columns) - len(compact_columns)),
            "irregular_row_count": summary.get("irregular_row_count", 0),
            "irregular_rows_sample": summary.get("irregular_rows_sample", [])[:50],
            "warnings": summary.get("warnings", []),
            "notes": [
                "Column summaries are parser screening statistics, not scientific QC or hypothesis tests.",
                "Raw rows and large numerical arrays are intentionally omitted from this evidence package.",
            ],
        })

    identity = {
        "schema_version": "1.0.0",
        "question": question,
        "source_hashes": sorted(source_hashes),
        "summary_hashes": sorted(item["summary_sha256"] for item in datasets),
        "dataset_ids": sorted(item["dataset_id"] for item in datasets),
        "max_columns_per_dataset": max_columns_per_dataset,
    }
    package_id = "EV-" + hashlib.sha256(_canonical(identity).encode("utf-8")).hexdigest()[:16]
    return {
        "schema_version": "1.0.0",
        "evidence_package_id": package_id,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "question": question,
        "dataset_count": len(datasets),
        "datasets": datasets,
        "interpretation_rules": [
            "Separate source observations from script-derived statistics and scientific interpretation.",
            "Do not infer units, sample identity, independent replicates or experimental conditions from filenames.",
            "Do not interpret parse success as data-quality acceptance.",
            "State uncertainty and unresolved metadata before proposing explanations.",
        ],
        "omission_policy": "No raw rows, complete spectra, image pixels, trajectories, model checkpoints or large arrays are embedded.",
    }

def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset-json", action="append", required=True, type=Path,
                        help="parser-generated dataset.json; may be repeated")
    parser.add_argument("--question")
    parser.add_argument("--max-columns-per-dataset", type=int, default=100)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    package = build_evidence_package(
        args.dataset_json,
        question=args.question,
        max_columns_per_dataset=args.max_columns_per_dataset,
    )
    output = args.output.expanduser().resolve()
    if output.exists():
        parser.error("refusing to overwrite an existing evidence package")
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_name(output.name + ".tmp")
    temporary.write_text(json.dumps(package, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(output)
    print(json.dumps({
        "evidence_package_id": package["evidence_package_id"],
        "dataset_count": package["dataset_count"],
        "output": str(output),
    }, ensure_ascii=False, indent=2))
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
