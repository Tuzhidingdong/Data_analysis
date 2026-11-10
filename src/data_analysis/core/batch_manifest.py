"""Build a batch manifest from a researcher-maintained sample CSV.

The builder copies sample IDs and declared metadata verbatim. It never derives
sample identity, condition, replicate or source paths from filenames.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import re
from pathlib import Path
from typing import Any, Mapping

from data_analysis.core.batch import _prepare_batch

_SCHEMA_VERSION = "1.0.0"
_VARIABLE_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_PATH_SUFFIXES = ("_file", "_path")


def _project_path(root: Path, value: str | Path, label: str) -> Path:
    candidate = Path(value).expanduser()
    resolved = (candidate if candidate.is_absolute() else root / candidate).resolve()
    try:
        resolved.relative_to(root)
    except ValueError as exc:
        raise ValueError(f"{label} must remain inside project root: {value}") from exc
    return resolved


def _parse_defaults(items: list[str] | None) -> dict[str, str]:
    defaults: dict[str, str] = {}
    for item in items or []:
        if "=" not in item:
            raise ValueError(f"--set must use KEY=VALUE syntax: {item!r}")
        key, value = item.split("=", 1)
        key = key.strip()
        if not _VARIABLE_NAME.fullmatch(key) or key == "sample_id":
            raise ValueError(f"invalid or reserved --set variable name: {key!r}")
        if key in defaults:
            raise ValueError(f"duplicate --set variable: {key!r}")
        if value == "":
            raise ValueError(f"--set value must be non-empty for {key!r}")
        defaults[key] = value
    return defaults


def _cast_value(sample_id: str, key: str, value: Any, kind: str) -> Any:
    try:
        if kind == "str":
            return str(value)
        if kind == "int":
            return int(str(value).strip())
        if kind == "float":
            parsed = float(str(value).strip())
            if not math.isfinite(parsed):
                raise ValueError("must be finite")
            return parsed
        if kind == "bool":
            lowered = str(value).strip().lower()
            if lowered not in {"true", "false"}:
                raise ValueError("must be true or false")
            return lowered == "true"
    except (TypeError, ValueError) as exc:
        raise ValueError(
            f"sample {sample_id!r} variable {key!r} cannot be cast to {kind}: {value!r}"
        ) from exc
    raise ValueError(f"unsupported cast type for {key!r}: {kind!r}")


def _parse_casts(items: list[str] | None) -> dict[str, str]:
    casts: dict[str, str] = {}
    for item in items or []:
        if "=" not in item:
            raise ValueError(f"--cast must use KEY=TYPE syntax: {item!r}")
        key, kind = (part.strip() for part in item.split("=", 1))
        if not _VARIABLE_NAME.fullmatch(key) or key == "sample_id":
            raise ValueError(f"invalid or reserved --cast variable name: {key!r}")
        if kind not in {"str", "int", "float", "bool"}:
            raise ValueError(f"unsupported --cast type for {key!r}: {kind!r}")
        if key in casts:
            raise ValueError(f"duplicate --cast variable: {key!r}")
        casts[key] = kind
    return casts


def build_batch_document(
    project_root: str | Path,
    workflow_json: str | Path,
    *,
    batch_id: str,
    manifest_csv: str | Path = "metadata/sample_manifest.csv",
    defaults: Mapping[str, Any] | None = None,
    path_columns: tuple[str, ...] = (),
    casts: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Build and validate a batch document using only explicit manifest values.

    workflow_json may be a normal workflow document or an existing batch
    document; in the latter case only its workflow and optional description
    are reused. Non-empty manifest columns other than sample_id become
    per-sample variables under their exact column names.
    """
    root = Path(project_root).expanduser().resolve()
    if not root.is_dir():
        raise FileNotFoundError(f"project root is not a directory: {root}")
    if not isinstance(batch_id, str) or not batch_id.strip():
        raise ValueError("batch_id must be a non-empty string")

    workflow_path = _project_path(root, workflow_json, "workflow JSON")
    manifest_path = _project_path(root, manifest_csv, "sample manifest")
    if not workflow_path.is_file():
        raise FileNotFoundError(workflow_path)
    if not manifest_path.is_file():
        raise FileNotFoundError(manifest_path)

    source_document = json.loads(workflow_path.read_text(encoding="utf-8"))
    if not isinstance(source_document, dict):
        raise ValueError("workflow JSON root must be an object")
    workflow = source_document.get("workflow", source_document)
    if not isinstance(workflow, dict) or not isinstance(workflow.get("tasks"), list):
        raise ValueError("workflow JSON must be a workflow object with a tasks array")

    default_values = dict(defaults or {})
    for key, value in default_values.items():
        if not isinstance(key, str) or not _VARIABLE_NAME.fullmatch(key) or key == "sample_id":
            raise ValueError(f"invalid or reserved default variable name: {key!r}")
        if value is None or isinstance(value, (dict, list)):
            raise ValueError(f"default variable {key!r} must be a non-null scalar")

    cast_types = dict(casts or {})
    for key, kind in cast_types.items():
        if not isinstance(key, str) or not _VARIABLE_NAME.fullmatch(key) or key == "sample_id":
            raise ValueError(f"invalid or reserved cast variable name: {key!r}")
        if kind not in {"str", "int", "float", "bool"}:
            raise ValueError(f"unsupported cast type for {key!r}: {kind!r}")

    explicit_path_columns = set(path_columns)
    for key in explicit_path_columns:
        if not isinstance(key, str) or not _VARIABLE_NAME.fullmatch(key) or key == "sample_id":
            raise ValueError(f"invalid or reserved path column name: {key!r}")

    samples: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    with manifest_path.open("r", encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        headers = reader.fieldnames
        if not headers:
            raise ValueError("sample manifest is empty or has no header row")
        if len(headers) != len(set(headers)):
            raise ValueError("sample manifest contains duplicate column names")
        if "sample_id" not in headers:
            raise ValueError("sample manifest requires a sample_id column")
        invalid_headers = [name for name in headers if not name or not _VARIABLE_NAME.fullmatch(name)]
        if invalid_headers:
            raise ValueError(f"sample manifest has invalid column names: {invalid_headers}")
        unknown_casts = sorted(set(cast_types) - set(headers) - set(default_values))
        if unknown_casts:
            raise ValueError(f"--cast variables are not present in the manifest or defaults: {unknown_casts}")
        unknown_path_columns = sorted(explicit_path_columns - set(headers) - set(default_values))
        if unknown_path_columns:
            raise ValueError(f"--path-column variables are not present in the manifest or defaults: {unknown_path_columns}")

        for line_number, row in enumerate(reader, start=2):
            if None in row:
                raise ValueError(f"sample manifest row {line_number} has more values than its header")
            normalized = {
                key: (value.strip() if isinstance(value, str) else "")
                for key, value in row.items()
            }
            if not any(normalized.values()):
                continue
            sample_id = normalized.get("sample_id", "")
            if not sample_id:
                raise ValueError(f"sample manifest row {line_number} has data but no sample_id")
            if sample_id in seen_ids:
                raise ValueError(f"duplicate sample_id {sample_id!r} in sample manifest")
            seen_ids.add(sample_id)

            variables: dict[str, Any] = {
                key: value
                for key, value in normalized.items()
                if key != "sample_id" and value != ""
            }
            for key, value in default_values.items():
                variables.setdefault(key, value)

            for key in list(variables):
                if key in cast_types:
                    variables[key] = _cast_value(
                        sample_id, key, variables[key], cast_types[key]
                    )

            for key, value in variables.items():
                looks_like_path = (
                    key in explicit_path_columns
                    or key == "source_file"
                    or key.endswith(_PATH_SUFFIXES)
                )
                if not looks_like_path:
                    continue
                if not isinstance(value, str):
                    raise ValueError(
                        f"sample {sample_id!r} path variable {key!r} must remain a string"
                    )
                candidate = Path(value).expanduser()
                if candidate.is_absolute():
                    raise ValueError(
                        f"sample {sample_id!r} path variable {key!r} must be project-relative"
                    )
                source_path = _project_path(
                    root, candidate, f"sample {sample_id!r} path variable {key!r}"
                )
                if not source_path.is_file():
                    raise FileNotFoundError(
                        f"sample {sample_id!r} path variable {key!r} does not exist: {value}"
                    )

            samples.append({"sample_id": sample_id, "variables": variables})

    if not samples:
        raise ValueError("sample manifest contains no populated sample rows")

    description = source_document.get(
        "description",
        "Batch generated from explicit sample_manifest.csv entries.",
    )
    document = {
        "schema_version": _SCHEMA_VERSION,
        "batch_id": batch_id.strip(),
        "description": description,
        "workflow": workflow,
        "samples": samples,
        "generation": {
            "source_manifest": manifest_path.relative_to(root).as_posix(),
            "source_workflow": workflow_path.relative_to(root).as_posix(),
            "sample_identity_policy": "explicit_sample_manifest_only",
        },
    }
    _prepare_batch(document)
    return document


def build_batch_file(
    project_root: str | Path,
    workflow_json: str | Path,
    output_json: str | Path,
    *,
    batch_id: str,
    manifest_csv: str | Path = "metadata/sample_manifest.csv",
    defaults: Mapping[str, Any] | None = None,
    path_columns: tuple[str, ...] = (),
    casts: Mapping[str, str] | None = None,
    overwrite: bool = False,
) -> dict[str, Any]:
    root = Path(project_root).expanduser().resolve()
    output_path = _project_path(root, output_json, "batch output")
    workflow_path = _project_path(root, workflow_json, "workflow JSON")
    manifest_path = _project_path(root, manifest_csv, "sample manifest")
    if output_path in {workflow_path, manifest_path}:
        raise ValueError("batch output must not overwrite the workflow or sample manifest")
    temporary_path = output_path.with_name(output_path.name + ".tmp")
    if temporary_path in {workflow_path, manifest_path, output_path}:
        raise ValueError("batch output temporary file must not overwrite the workflow or sample manifest")
    if temporary_path.exists() or temporary_path.is_symlink():
        raise FileExistsError(
            f"batch output temporary file already exists; inspect or remove it before retrying: {temporary_path}"
        )
    if (output_path.exists() or output_path.is_symlink()) and not overwrite:
        raise FileExistsError(
            f"batch output already exists; choose another path or enable overwrite: {output_path}"
        )
    document = build_batch_document(
        root,
        workflow_json,
        batch_id=batch_id,
        manifest_csv=manifest_csv,
        defaults=defaults,
        path_columns=path_columns,
        casts=casts,
    )
    output_path.parent.mkdir(parents=True, exist_ok=True)
    temporary = temporary_path
    temporary.write_text(
        json.dumps(document, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
        encoding="utf-8",
    )
    temporary.replace(output_path)
    return {
        "batch_id": document["batch_id"],
        "sample_count": len(document["samples"]),
        "output": output_path.relative_to(root).as_posix(),
        "manifest": document["generation"]["source_manifest"],
        "workflow": document["generation"]["source_workflow"],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-root", required=True, type=Path)
    parser.add_argument("--workflow-json", required=True, type=Path)
    parser.add_argument("--manifest-csv", default="metadata/sample_manifest.csv")
    parser.add_argument("--output-json", default="workflows/generated_batch.json")
    parser.add_argument("--batch-id", required=True)
    parser.add_argument(
        "--set",
        dest="defaults",
        action="append",
        metavar="KEY=VALUE",
        help="shared default variable used only when a manifest cell is blank",
    )
    parser.add_argument(
        "--path-column",
        action="append",
        default=[],
        help="additional manifest variable that must resolve to an existing project-relative file",
    )
    parser.add_argument(
        "--cast",
        dest="casts",
        action="append",
        metavar="KEY=TYPE",
        help="explicitly cast a manifest variable using str, int, float or bool",
    )
    parser.add_argument("--overwrite", action="store_true")
    args = parser.parse_args()

    result = build_batch_file(
        args.project_root,
        args.workflow_json,
        args.output_json,
        batch_id=args.batch_id,
        manifest_csv=args.manifest_csv,
        defaults=_parse_defaults(args.defaults),
        path_columns=tuple(args.path_column),
        casts=_parse_casts(args.casts),
        overwrite=args.overwrite,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
