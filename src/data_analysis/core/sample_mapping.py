"""Inventory received files and suggest, but never apply, sample-file mappings.

Candidate ranking is a convenience for human review. It does not establish
sample identity or write to the sample manifest.
"""
from __future__ import annotations

import argparse
import csv
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from data_analysis.inventory import inventory_directory, sha256_file

_SCHEMA_VERSION = "1.0.0"
_TOKEN = re.compile(r"[a-z0-9]+")


def _tokens(value: str) -> list[str]:
    return _TOKEN.findall(value.casefold())


def _normal(value: str) -> str:
    return "".join(_tokens(value))


def _candidate_score(
    sample_id: str, sample_name: str, relative_path: str
) -> tuple[float, list[str]]:
    """Return conservative lexical evidence; no fuzzy edit-distance matches."""
    path = Path(relative_path)
    stem = path.stem
    stem_normal = _normal(stem)
    path_parts = [_normal(part) for part in path.parts]
    path_tokens = [token for part in path.parts for token in _tokens(part)]
    reasons: list[str] = []
    score = 0.0

    identifiers = [("sample_id", sample_id), ("sample_name", sample_name)]
    for label, raw in identifiers:
        if not raw.strip():
            continue
        normalized = _normal(raw)
        if not normalized:
            continue
        if stem_normal == normalized:
            reasons.append(f"{label}_exact_filename_stem")
            score = max(score, 1.0 if label == "sample_id" else 0.96)
        elif normalized in path_parts:
            reasons.append(f"{label}_exact_path_segment")
            score = max(score, 0.95 if label == "sample_id" else 0.90)
        else:
            identity_tokens = _tokens(raw)
            stem_tokens = _tokens(stem)
            if identity_tokens and len(identity_tokens) <= len(stem_tokens):
                for start in range(len(stem_tokens) - len(identity_tokens) + 1):
                    if stem_tokens[start:start + len(identity_tokens)] == identity_tokens:
                        reasons.append(f"{label}_token_sequence_in_filename")
                        score = max(score, 0.86 if label == "sample_id" else 0.82)
                        break
            if identity_tokens and all(token in path_tokens for token in identity_tokens):
                if not any(reason.startswith(f"{label}_") for reason in reasons):
                    reasons.append(f"{label}_tokens_across_path")
                    score = max(score, 0.72 if label == "sample_id" else 0.68)

    return score, reasons



_REVIEW_CSV_FIELDS = (
    "sample_id",
    "sample_name",
    "target_column",
    "current_value",
    "status",
    "candidate_rank",
    "relative_path",
    "format_id",
    "format_confidence",
    "match_score",
    "match_reasons",
    "sha256",
    "selected",
    "confirmed",
)


def _write_mapping_review_csv(report: dict[str, Any], path: Path) -> None:
    """Write one editable row per candidate; only explicit selections can be applied."""
    temporary = path.with_name(path.name + ".tmp")
    path.parent.mkdir(parents=True, exist_ok=True)
    with temporary.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(
            stream,
            fieldnames=_REVIEW_CSV_FIELDS,
            lineterminator="\n",
        )
        writer.writeheader()
        for sample in report.get("samples", []):
            candidates = sample.get("candidates", [])
            if not candidates:
                writer.writerow({
                    "sample_id": sample.get("sample_id", ""),
                    "sample_name": sample.get("sample_name", ""),
                    "target_column": sample.get("target_column", ""),
                    "current_value": sample.get("current_value", ""),
                    "status": sample.get("status", ""),
                    "selected": "false",
                    "confirmed": "false",
                })
                continue
            for index, candidate in enumerate(candidates, start=1):
                writer.writerow({
                    "sample_id": sample.get("sample_id", ""),
                    "sample_name": sample.get("sample_name", ""),
                    "target_column": sample.get("target_column", ""),
                    "current_value": sample.get("current_value", ""),
                    "status": sample.get("status", ""),
                    "candidate_rank": index,
                    "relative_path": candidate.get("relative_path", ""),
                    "format_id": candidate.get("format_id", ""),
                    "format_confidence": candidate.get("format_confidence", ""),
                    "match_score": candidate.get("match_score", ""),
                    "match_reasons": "; ".join(candidate.get("match_reasons", [])),
                    "sha256": candidate.get("sha256") or "",
                    "selected": "false",
                    "confirmed": "false",
                })
    temporary.replace(path)

def build_mapping_suggestions(
    project_root: str | Path,
    *,
    search_root: str | Path = "data/original_received",
    manifest_csv: str | Path = "metadata/sample_manifest.csv",
    target_column: str = "source_file",
    format_ids: Iterable[str] = (),
    top_k: int = 10,
    registry_json: str | Path | None = None,
    hash_files: bool = True,
    exclude_paths: Iterable[str | Path] = (),
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Inventory one declared intake scope and prepare review-only candidates."""
    root = Path(project_root).expanduser().resolve()
    if not root.is_dir():
        raise NotADirectoryError(f"project root is not a directory: {root}")
    search = Path(search_root).expanduser()
    search = (search if search.is_absolute() else root / search).resolve()
    try:
        search_relative = search.relative_to(root).as_posix()
    except ValueError as exc:
        raise ValueError("search_root must remain inside project root") from exc
    if not search.is_dir():
        raise NotADirectoryError(f"mapping search root is not a directory: {search}")

    manifest_path = Path(manifest_csv).expanduser()
    manifest_path = (manifest_path if manifest_path.is_absolute() else root / manifest_path).resolve()
    try:
        manifest_relative = manifest_path.relative_to(root).as_posix()
    except ValueError as exc:
        raise ValueError("sample manifest must remain inside project root") from exc
    if not manifest_path.is_file():
        raise FileNotFoundError(manifest_path)
    manifest_sha256 = sha256_file(manifest_path)

    if (
        not isinstance(target_column, str)
        or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", target_column)
    ):
        raise ValueError("target_column must be a valid manifest column name")
    if target_column == "sample_id":
        raise ValueError("sample_id cannot be used as a file-path target column")
    if isinstance(top_k, bool) or not isinstance(top_k, int) or top_k < 1 or top_k > 100:
        raise ValueError("top_k must be an integer between 1 and 100")
    if not isinstance(hash_files, bool):
        raise ValueError("hash_files must be boolean")

    registry_path = None
    if registry_json is not None:
        registry_path = Path(registry_json).expanduser().resolve()
    else:
        candidate = Path(__file__).resolve().parents[3] / "registries" / "formats.json"
        if candidate.is_file():
            registry_path = candidate

    with manifest_path.open("r", encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        headers = reader.fieldnames
        if not headers or "sample_id" not in headers:
            raise ValueError("sample manifest requires a sample_id header")
        if target_column not in headers:
            raise ValueError(f"sample manifest has no target column {target_column!r}")
        if len(headers) != len(set(headers)):
            raise ValueError("sample manifest contains duplicate column names")
        invalid_headers = [
            name for name in headers
            if not name or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name)
        ]
        if invalid_headers:
            raise ValueError(f"sample manifest has invalid column names: {invalid_headers}")
        samples: list[dict[str, str]] = []
        seen: set[str] = set()
        for line_number, row in enumerate(reader, start=2):
            if None in row:
                raise ValueError(f"sample manifest row {line_number} has too many values")
            normalized = {
                key: value.strip() if isinstance(value, str) else ""
                for key, value in row.items()
            }
            if not any(normalized.values()):
                continue
            sample_id = normalized.get("sample_id", "")
            if not sample_id:
                raise ValueError(f"sample manifest row {line_number} has data but no sample_id")
            if sample_id in seen:
                raise ValueError(f"duplicate sample_id {sample_id!r}")
            seen.add(sample_id)
            samples.append({
                "sample_id": sample_id,
                "sample_name": normalized.get("sample_name", ""),
                "current_value": normalized.get(target_column, ""),
            })
    if not samples:
        raise ValueError("sample manifest contains no populated sample rows")

    inventory = inventory_directory(
        search,
        registry_path=registry_path,
        hash_files=hash_files,
        exclude_paths=exclude_paths,
    )
    inventory_records: list[dict[str, Any]] = []
    candidates_by_sample: list[dict[str, Any]] = []
    format_filter = set(format_ids)

    for record in inventory:
        enriched = dict(record)
        enriched["relative_path"] = (
            Path(search_relative) / record["relative_path"]
        ).as_posix()
        if record.get("canonical_relative_path"):
            enriched["canonical_relative_path"] = (
                Path(search_relative) / record["canonical_relative_path"]
            ).as_posix()
        inventory_records.append(enriched)

    for sample in samples:
        if sample["current_value"]:
            candidates_by_sample.append({
                "sample_id": sample["sample_id"],
                "sample_name": sample["sample_name"],
                "target_column": target_column,
                "current_value": sample["current_value"],
                "selected_relative_path": None,
                "confirmed": False,
                "status": "already_mapped",
                "candidates": [],
                "review_required": False,
            })
            continue

        ranked: list[dict[str, Any]] = []
        for record in inventory_records:
            if record.get("kind") != "file" or record.get("status") == "READ_ERROR":
                continue
            file_format = record.get("format", {})
            format_id = file_format.get("format_id", "unknown")
            if format_filter and format_id not in format_filter:
                continue
            score, reasons = _candidate_score(
                sample["sample_id"], sample["sample_name"], record["relative_path"]
            )
            if score <= 0:
                continue
            ranked.append({
                "relative_path": record["relative_path"],
                "format_id": format_id,
                "format_confidence": file_format.get("confidence", "unknown"),
                "sha256": record.get("sha256"),
                "size_bytes": record.get("size_bytes"),
                "match_score": round(score, 3),
                "match_reasons": reasons,
                "exact_duplicate_group": record.get("exact_duplicate_group"),
                "canonical_relative_path": record.get("canonical_relative_path"),
            })
        ranked.sort(key=lambda item: (-item["match_score"], item["relative_path"]))
        ranked = ranked[:top_k]
        candidates_by_sample.append({
            "sample_id": sample["sample_id"],
            "sample_name": sample["sample_name"],
            "target_column": target_column,
            "current_value": "",
            "selected_relative_path": None,
            "confirmed": False,
            "status": "review_required" if ranked else "no_candidates",
            "candidates": ranked,
            "review_required": bool(ranked),
        })

    report = {
        "schema_version": _SCHEMA_VERSION,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "project_root_label": ".",
        "search_root": search_relative,
        "manifest": manifest_relative,
        "manifest_sha256": manifest_sha256,
        "target_column": target_column,
        "format_filter": sorted(format_filter),
        "hashing_enabled": hash_files,
        "sample_identity_policy": "explicit_manifest_identity_only",
        "candidate_policy": (
            "Lexical filename/path hints only. Suggestions are not assignments; "
            "the sample manifest is never modified."
        ),
        "summary": {
            "sample_count": len(samples),
            "already_mapped_count": sum(x["status"] == "already_mapped" for x in candidates_by_sample),
            "review_required_count": sum(x["status"] == "review_required" for x in candidates_by_sample),
            "no_candidates_count": sum(x["status"] == "no_candidates" for x in candidates_by_sample),
            "inventory_file_count": sum(x.get("kind") == "file" for x in inventory_records),
        },
        "samples": candidates_by_sample,
    }
    return inventory_records, report


def generate_mapping_files(
    project_root: str | Path,
    *,
    search_root: str | Path = "data/original_received",
    manifest_csv: str | Path = "metadata/sample_manifest.csv",
    target_column: str = "source_file",
    inventory_output: str | Path = "metadata/inventory.jsonl",
    suggestions_output: str | Path = "metadata/mapping_suggestions.json",
    review_csv_output: str | Path = "metadata/mapping_review.csv",
    format_ids: Iterable[str] = (),
    top_k: int = 10,
    registry_json: str | Path | None = None,
    hash_files: bool = True,
    overwrite: bool = False,
) -> dict[str, Any]:
    root = Path(project_root).expanduser().resolve()
    inv_path = Path(inventory_output).expanduser()
    inv_path = (inv_path if inv_path.is_absolute() else root / inv_path).resolve()
    suggestion_path = Path(suggestions_output).expanduser()
    suggestion_path = (suggestion_path if suggestion_path.is_absolute() else root / suggestion_path).resolve()
    review_csv_path = Path(review_csv_output).expanduser()
    review_csv_path = (review_csv_path if review_csv_path.is_absolute() else root / review_csv_path).resolve()
    manifest_path = Path(manifest_csv).expanduser()
    manifest_path = (manifest_path if manifest_path.is_absolute() else root / manifest_path).resolve()
    search = Path(search_root).expanduser()
    search = (search if search.is_absolute() else root / search).resolve()

    for label, path in (
        ("inventory output", inv_path),
        ("suggestion output", suggestion_path),
        ("mapping review CSV output", review_csv_path),
    ):
        try:
            relative = path.relative_to(root)
        except ValueError as exc:
            raise ValueError(f"{label} must remain inside project root") from exc
        if any(
            part.lower() in {"raw", "original_received"}
            for part in relative.parts[:-1]
        ):
            raise ValueError(f"{label} cannot be written inside the input/original data tree")
    output_paths = (inv_path, suggestion_path, review_csv_path)
    temporary_paths = tuple(
        path.with_name(path.name + ".tmp") for path in output_paths
    )
    all_write_paths = output_paths + temporary_paths
    if (
        inv_path in {manifest_path, search}
        or suggestion_path in {manifest_path, search}
        or review_csv_path in {manifest_path, search}
        or len(set(output_paths)) != len(output_paths)
        or len(set(all_write_paths)) != len(all_write_paths)
        or any(path in {manifest_path, search} for path in temporary_paths)
    ):
        raise ValueError(
            "outputs and temporary files must not overwrite the manifest, search directory or each other"
        )
    if not overwrite and any(path.exists() or path.is_symlink() for path in output_paths):
        raise FileExistsError(
            "inventory, mapping report or review CSV already exists; choose new paths or use --overwrite"
        )
    if any(path.exists() or path.is_symlink() for path in temporary_paths):
        raise FileExistsError(
            "a mapping output temporary file already exists; inspect or remove it before retrying"
        )

    inventory, report = build_mapping_suggestions(
        root,
        search_root=search,
        manifest_csv=manifest_path,
        target_column=target_column,
        format_ids=format_ids,
        top_k=top_k,
        registry_json=registry_json,
        hash_files=hash_files,
        exclude_paths=(manifest_path, inv_path, suggestion_path, review_csv_path),
    )
    report["review_csv"] = review_csv_path.relative_to(root).as_posix()
    for record in inventory:
        record["relative_path"] = Path(record["relative_path"]).as_posix()
    jsonl_tmp = inv_path.with_name(inv_path.name + ".tmp")
    jsonl_tmp.parent.mkdir(parents=True, exist_ok=True)
    with jsonl_tmp.open("w", encoding="utf-8", newline="\n") as stream:
        for record in inventory:
            stream.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")
    json_tmp = suggestion_path.with_name(suggestion_path.name + ".tmp")
    json_tmp.parent.mkdir(parents=True, exist_ok=True)
    json_tmp.write_text(
        json.dumps(report, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
        encoding="utf-8",
    )
    jsonl_tmp.replace(inv_path)
    json_tmp.replace(suggestion_path)
    _write_mapping_review_csv(report, review_csv_path)
    return {
        "inventory_output": inv_path.relative_to(root).as_posix(),
        "suggestions_output": suggestion_path.relative_to(root).as_posix(),
        "review_csv_output": review_csv_path.relative_to(root).as_posix(),
        "summary": report["summary"],
        "manifest_unchanged": True,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-root", required=True, type=Path)
    parser.add_argument("--search-root", default="data/original_received")
    parser.add_argument("--manifest-csv", default="metadata/sample_manifest.csv")
    parser.add_argument("--target-column", default="source_file")
    parser.add_argument("--inventory-output", default="metadata/inventory.jsonl")
    parser.add_argument("--suggestions-output", default="metadata/mapping_suggestions.json")
    parser.add_argument("--review-csv-output", default="metadata/mapping_review.csv")
    parser.add_argument("--format-id", action="append", default=[])
    parser.add_argument("--top-k", type=int, default=10)
    parser.add_argument("--registry", type=Path)
    parser.add_argument("--no-hash", action="store_true", help="skip full-file SHA-256 hashing")
    parser.add_argument("--overwrite", action="store_true")
    args = parser.parse_args()
    result = generate_mapping_files(
        args.project_root,
        search_root=args.search_root,
        manifest_csv=args.manifest_csv,
        target_column=args.target_column,
        inventory_output=args.inventory_output,
        suggestions_output=args.suggestions_output,
        review_csv_output=args.review_csv_output,
        format_ids=args.format_id,
        top_k=args.top_k,
        registry_json=args.registry,
        hash_files=not args.no_hash,
        overwrite=args.overwrite,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0






def apply_confirmed_mappings(
    project_root: str | Path,
    suggestions_json: str | Path,
    *,
    output_manifest: str | Path = "metadata/sample_manifest_confirmed.csv",
    manifest_csv: str | Path | None = None,
    confirmations_csv: str | Path | None = None,
    overwrite: bool = False,
) -> dict[str, Any]:
    """Apply only explicit human confirmations to a new manifest CSV.

    A selected path must already exist in that sample's candidate list and
    must resolve to a regular file inside the project root. The source
    manifest is never overwritten.
    """
    root = Path(project_root).expanduser().resolve()
    if not root.is_dir():
        raise NotADirectoryError(f"project root is not a directory: {root}")
    report_path = Path(suggestions_json).expanduser()
    report_path = (report_path if report_path.is_absolute() else root / report_path).resolve()
    try:
        report_path.relative_to(root)
    except ValueError as exc:
        raise ValueError("suggestions report must remain inside project root") from exc
    if not report_path.is_file():
        raise FileNotFoundError(report_path)

    report_sha256 = sha256_file(report_path)
    report = json.loads(report_path.read_text(encoding="utf-8"))
    if not isinstance(report, dict) or report.get("schema_version") != _SCHEMA_VERSION:
        raise ValueError("unsupported or malformed sample-mapping report")
    target_column = report.get("target_column")
    if (
        not isinstance(target_column, str)
        or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", target_column)
        or target_column == "sample_id"
    ):
        raise ValueError("mapping report has an invalid target column")

    source_value = manifest_csv if manifest_csv is not None else report.get("manifest")
    if not isinstance(source_value, str) or not source_value:
        raise ValueError("source manifest path is missing")
    source_path = Path(source_value).expanduser()
    source_path = (source_path if source_path.is_absolute() else root / source_path).resolve()
    try:
        source_relative = source_path.relative_to(root).as_posix()
    except ValueError as exc:
        raise ValueError("source manifest must remain inside project root") from exc
    if report.get("manifest") != source_relative:
        raise ValueError("mapping report manifest does not match the requested source manifest")
    if not source_path.is_file():
        raise FileNotFoundError(source_path)
    source_manifest_sha256 = sha256_file(source_path)
    report_manifest_hash = report.get("manifest_sha256")
    if not isinstance(report_manifest_hash, str) or report_manifest_hash != source_manifest_sha256:
        raise ValueError(
            "sample manifest changed after mapping suggestions were generated; regenerate suggestions"
        )

    output_path = Path(output_manifest).expanduser()
    output_path = (output_path if output_path.is_absolute() else root / output_path).resolve()
    try:
        output_relative = output_path.relative_to(root)
    except ValueError as exc:
        raise ValueError("output manifest must remain inside project root") from exc
    if output_path == source_path or output_path == report_path:
        raise ValueError("output manifest must not overwrite the source manifest or mapping report")
    if any(part.lower() in {"raw", "original_received"} for part in output_relative.parts[:-1]):
        raise ValueError("output manifest cannot be written inside the original data tree")
    if (output_path.exists() or output_path.is_symlink()) and not overwrite:
        raise FileExistsError(f"refusing to overwrite existing output manifest: {output_path}")
    audit_path = output_path.with_suffix(output_path.suffix + ".mapping_audit.json")
    if audit_path in {source_path, report_path, output_path}:
        raise ValueError(
            "mapping audit sidecar must not overwrite the source manifest, report or output"
        )
    if (audit_path.exists() or audit_path.is_symlink()) and not overwrite:
        raise FileExistsError(f"refusing to overwrite existing mapping audit: {audit_path}")

    confirmations_csv_path = None
    confirmations_csv_sha256 = None
    if confirmations_csv is not None:
        confirmations_csv_path = Path(confirmations_csv).expanduser()
        confirmations_csv_path = (
            confirmations_csv_path
            if confirmations_csv_path.is_absolute()
            else root / confirmations_csv_path
        ).resolve()
        try:
            confirmations_csv_path.relative_to(root)
        except ValueError as exc:
            raise ValueError("confirmations CSV must remain inside project root") from exc
        if confirmations_csv_path in {source_path, report_path, output_path, audit_path}:
            raise ValueError(
                "confirmations CSV must not overwrite the source manifest, report, output or audit"
            )
        if not confirmations_csv_path.is_file():
            raise FileNotFoundError(confirmations_csv_path)
        confirmations_csv_sha256 = sha256_file(confirmations_csv_path)

    report_samples = report.get("samples")
    if not isinstance(report_samples, list):
        raise ValueError("mapping report samples must be an array")
    if any(not isinstance(item, dict) for item in report_samples):
        raise ValueError("mapping report contains a non-object sample entry")

    if confirmations_csv_path is not None:
        candidate_index = {
            sample.get("sample_id"): {
                candidate.get("relative_path"): candidate
                for candidate in sample.get("candidates", [])
                if isinstance(candidate, dict)
                and isinstance(candidate.get("relative_path"), str)
            }
            for sample in report_samples
            if isinstance(sample.get("sample_id"), str)
        }
        confirmed_entries: list[dict[str, Any]] = []
        selected_sample_ids: set[str] = set()
        with confirmations_csv_path.open("r", encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream)
            required_headers = {"sample_id", "relative_path", "selected", "confirmed"}
            if (
                not reader.fieldnames
                or not required_headers.issubset(reader.fieldnames)
                or len(reader.fieldnames) != len(set(reader.fieldnames))
            ):
                raise ValueError(
                    "confirmations CSV requires unique sample_id, relative_path, selected and confirmed columns"
                )
            for line_number, row in enumerate(reader, start=2):
                if None in row:
                    raise ValueError(f"confirmations CSV row {line_number} has too many values")
                selected_value = (row.get("selected") or "").strip().lower()
                confirmed_value = (row.get("confirmed") or "").strip().lower()
                if selected_value not in {"", "true", "false"}:
                    raise ValueError(
                        f"confirmations CSV row {line_number}: selected must be true or false"
                    )
                if confirmed_value not in {"", "true", "false"}:
                    raise ValueError(
                        f"confirmations CSV row {line_number}: confirmed must be true or false"
                    )
                selected = selected_value == "true"
                confirmed = confirmed_value == "true"
                if confirmed and not selected:
                    raise ValueError(
                        f"confirmations CSV row {line_number}: confirmed candidate must also be selected"
                    )
                if not selected:
                    continue
                sample_id = (row.get("sample_id") or "").strip()
                relative_path = (row.get("relative_path") or "").strip()
                if not sample_id or not relative_path:
                    raise ValueError(
                        f"confirmations CSV row {line_number}: selected row requires sample_id and relative_path"
                    )
                if sample_id in selected_sample_ids:
                    raise ValueError(
                        f"confirmations CSV contains more than one selected candidate for {sample_id!r}"
                    )
                candidate = candidate_index.get(sample_id, {}).get(relative_path)
                if candidate is None:
                    raise ValueError(
                        f"selected CSV path for {sample_id!r} is not listed in the mapping report"
                    )
                selected_sample_ids.add(sample_id)
                if confirmed:
                    confirmed_entries.append({
                        "sample_id": sample_id,
                        "selected_relative_path": relative_path,
                        "candidates": [candidate],
                    })
    else:
        confirmed_entries = [
            item for item in report_samples if item.get("confirmed") is True
        ]

    confirmations: dict[str, str] = {}
    confirmation_hashes: dict[str, str | None] = {}
    for item in confirmed_entries:
        sample_id = item.get("sample_id")
        selected = item.get("selected_relative_path")
        candidates = item.get("candidates")
        candidate_records = {
            candidate.get("relative_path"): candidate
            for candidate in candidates
            if isinstance(candidate, dict) and isinstance(candidate.get("relative_path"), str)
        } if isinstance(candidates, list) else {}
        allowed = set(candidate_records)
        if not isinstance(sample_id, str) or not sample_id.strip():
            raise ValueError("confirmed mapping requires a non-empty sample_id")
        if sample_id in confirmations:
            raise ValueError(f"mapping report contains duplicate confirmation for {sample_id!r}")
        if not isinstance(selected, str) or selected not in allowed:
            raise ValueError(
                f"confirmed mapping for {sample_id!r} must select one of its listed candidates"
            )
        selected_path = Path(selected)
        if selected_path.is_absolute():
            raise ValueError(f"selected path for {sample_id!r} must be project-relative")
        resolved = (root / selected_path).resolve()
        try:
            resolved.relative_to(root)
        except ValueError as exc:
            raise ValueError(f"selected path for {sample_id!r} escapes project root") from exc
        if not resolved.is_file():
            raise FileNotFoundError(f"selected file for {sample_id!r} does not exist: {selected}")
        expected_hash = candidate_records[selected].get("sha256")
        if expected_hash:
            actual_hash = sha256_file(resolved)
            if actual_hash != expected_hash:
                raise ValueError(
                    f"selected file for {sample_id!r} changed after inventory; regenerate suggestions"
                )
        confirmations[sample_id] = selected
        confirmation_hashes[sample_id] = expected_hash

    if not confirmations:
        raise ValueError(
            "no human-confirmed mappings found; set confirmed=true and select a candidate"
        )

    with source_path.open("r", encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        headers = reader.fieldnames
        if not headers or "sample_id" not in headers or target_column not in headers:
            raise ValueError("source manifest is missing sample_id or the target column")
        rows = list(reader)
    if len(headers) != len(set(headers)):
        raise ValueError("source manifest contains duplicate column names")

    seen: set[str] = set()
    applied: list[dict[str, str]] = []
    for line_number, row in enumerate(rows, start=2):
        if None in row:
            raise ValueError(f"source manifest row {line_number} has too many values")
        sample_id = (row.get("sample_id") or "").strip()
        if not sample_id:
            if any((value or "").strip() for value in row.values() if isinstance(value, str)):
                raise ValueError(f"source manifest row {line_number} has data but no sample_id")
            continue
        if sample_id in seen:
            raise ValueError(f"duplicate sample_id {sample_id!r} in source manifest")
        seen.add(sample_id)
        if sample_id not in confirmations:
            continue
        if (row.get(target_column) or "").strip():
            raise ValueError(
                f"sample {sample_id!r} already has {target_column}; create a fresh report or clear it explicitly"
            )
        row[target_column] = confirmations[sample_id]
        applied.append({
            "sample_id": sample_id,
            "relative_path": confirmations[sample_id],
            "sha256": confirmation_hashes.get(sample_id),
        })

    missing = sorted(set(confirmations) - seen)
    if missing:
        raise ValueError(f"confirmed sample IDs are not present in source manifest: {missing}")
    if not applied:
        raise ValueError("no confirmed mappings were applied")

    temporary = output_path.with_name(output_path.name + ".tmp")
    audit_temporary = audit_path.with_name(audit_path.name + ".tmp")
    protected_paths = {
        source_path,
        report_path,
        output_path,
        audit_path,
    }
    if confirmations_csv_path is not None:
        protected_paths.add(confirmations_csv_path)
    if temporary in protected_paths or audit_temporary in protected_paths:
        raise ValueError(
            "mapping output temporary files must not overwrite the source manifest, report, confirmations or final outputs"
        )
    if temporary == audit_temporary:
        raise ValueError("mapping output and audit temporary files must be distinct")
    if any(path.exists() or path.is_symlink() for path in (temporary, audit_temporary)):
        raise FileExistsError(
            "a mapping application temporary file already exists; inspect or remove it before retrying"
        )
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with temporary.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=headers, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    output_manifest_sha256 = sha256_file(temporary)
    audit = {
        "schema_version": _SCHEMA_VERSION,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "source_manifest": source_relative,
        "source_manifest_sha256": source_manifest_sha256,
        "mapping_report": report_path.relative_to(root).as_posix(),
        "mapping_report_sha256": report_sha256,
        "confirmations_csv": (
            confirmations_csv_path.relative_to(root).as_posix()
            if confirmations_csv_path is not None else None
        ),
        "confirmations_csv_sha256": confirmations_csv_sha256,
        "output_manifest": output_relative.as_posix(),
        "output_manifest_sha256": output_manifest_sha256,
        "target_column": target_column,
        "confirmation_policy": "researcher_selected_candidate_and_set_confirmed_true",
        "applied_count": len(applied),
        "applied": applied,
    }
    audit_temporary.write_text(
        json.dumps(audit, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
        encoding="utf-8",
    )
    temporary.replace(output_path)
    audit_temporary.replace(audit_path)
    return {
        "source_manifest": source_relative,
        "output_manifest": output_relative.as_posix(),
        "audit_record": audit_path.relative_to(root).as_posix(),
        "target_column": target_column,
        "applied_count": len(applied),
        "applied": applied,
        "source_manifest_unchanged": True,
    }


def apply_main() -> int:
    parser = argparse.ArgumentParser(
        description="Apply only human-confirmed file mappings to a new sample manifest."
    )
    parser.add_argument("--project-root", required=True, type=Path)
    parser.add_argument("--suggestions-json", required=True, type=Path)
    parser.add_argument("--manifest-csv")
    parser.add_argument("--confirmations-csv")
    parser.add_argument("--output-manifest", default="metadata/sample_manifest_confirmed.csv")
    parser.add_argument("--overwrite", action="store_true")
    args = parser.parse_args()
    result = apply_confirmed_mappings(
        args.project_root,
        args.suggestions_json,
        output_manifest=args.output_manifest,
        manifest_csv=args.manifest_csv,
        confirmations_csv=args.confirmations_csv,
        overwrite=args.overwrite,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
