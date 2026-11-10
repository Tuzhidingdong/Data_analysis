"""Command-line entry point for isolated sample batch processing."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from data_analysis.core.batch import run_batch_document


def run_batch_spec(
    project_root: str | Path,
    batch_json: str | Path,
    run_id: str,
    *,
    resume: bool = False,
) -> dict:
    spec_path = Path(batch_json).expanduser().resolve()
    document = json.loads(spec_path.read_text(encoding="utf-8"))
    if not isinstance(document, dict):
        raise ValueError("batch spec root must be a JSON object")
    return run_batch_document(project_root, document, run_id, resume=resume)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-root", required=True, type=Path)
    parser.add_argument("--batch-json", required=True, type=Path)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args()
    result = run_batch_spec(
        args.project_root, args.batch_json, args.run_id, resume=args.resume
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["status"] == "succeeded" else 1


if __name__ == "__main__":
    raise SystemExit(main())
