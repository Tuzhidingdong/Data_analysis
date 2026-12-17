"""Build XRD-specific, source-linked Evidence Packages without altering inputs.

The exporter consumes persisted JSON reports only. It never runs a fitting engine,
confirms a phase, or upgrades scientific quality control.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_SHA256 = re.compile(r"^[a-fA-F0-9]{64}$")
_NO_AMORPHOUS = "crystalline phases only; amorphous content not assessed"
def _canonical(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


def _sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _reject_json_constant(value: str) -> None:
    raise ValueError(f"non-standard JSON numeric constant is prohibited: {value}")


def _validate_finite(value: Any, source: str = "JSON") -> None:
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError(f"non-finite numeric value is prohibited in {source}")
    if isinstance(value, Mapping):
        for key, item in value.items():
            _validate_finite(item, f"{source}.{key}")
    elif isinstance(value, list):
        for index, item in enumerate(value):
            _validate_finite(item, f"{source}[{index}]")


def _walk_mappings(value: Any, location: str = "$"):
    if isinstance(value, Mapping):
        yield location, value
        for key, item in value.items():
            yield from _walk_mappings(item, f"{location}.{key}")
    elif isinstance(value, list):
        for index, item in enumerate(value):
            yield from _walk_mappings(item, f"{location}[{index}]")


def _validate_declared_hashes(payload: Any, source: str) -> None:
    for location, item in _walk_mappings(payload):
        for key, value in item.items():
            key_text = str(key).casefold()
            if value is None:
                continue
            if key_text.endswith("_sha256s"):
                if not isinstance(value, list) or any(
                    not isinstance(digest, str) or not _SHA256.fullmatch(digest)
                    for digest in value
                ):
                    raise ValueError(
                        f"invalid SHA-256 array at {source}:{location}.{key}"
                    )
            elif key_text.endswith("sha256"):
                if isinstance(value, Mapping):
                    values = list(value.values())
                elif isinstance(value, list):
                    values = value
                else:
                    values = [value]
                for digest in values:
                    if not isinstance(digest, str) or not _SHA256.fullmatch(digest):
                        raise ValueError(
                            f"invalid SHA-256 value at {source}:{location}.{key}"
                        )
            elif key_text.endswith("_hashes") or key_text == "source_hashes":
                if isinstance(value, Mapping):
                    values = list(value.values())
                elif isinstance(value, list):
                    values = value
                else:
                    raise ValueError(
                        f"hash collection must be an array or object at {source}:{location}.{key}"
                    )
                for digest in values:
                    if not isinstance(digest, str) or not _SHA256.fullmatch(digest):
                        raise ValueError(
                            f"invalid SHA-256 value at {source}:{location}.{key}"
                        )


def _resolve_referenced_file(base_dir: Path, raw_path: str, source: str) -> Path:
    candidate = Path(raw_path).expanduser()
    if not candidate.is_absolute():
        candidate = base_dir / candidate
    try:
        resolved = candidate.resolve(strict=True)
    except OSError as exc:
        raise FileNotFoundError(
            f"declared source artifact is missing in {source}: {candidate}"
        ) from exc
    if not resolved.is_file():
        raise FileNotFoundError(
            f"declared source artifact is not a regular file in {source}: {resolved}"
        )
    return resolved


def _verify_declared_path_hashes(payload: Any, base_dir: Path, source: str) -> None:
    """Verify explicit path/hash pairs and every producer-declared artifact."""
    checked: set[tuple[str, str]] = set()
    for _, item in _walk_mappings(payload):
        pairs: list[tuple[str, Any, Any]] = [
            ("path", item.get("path"), item.get("sha256")),
            ("source_path", item.get("source_path"), item.get("source_sha256")),
            ("input_path", item.get("input_path"), item.get("input_sha256")),
        ]
        for key, raw_path in item.items():
            key_text = str(key)
            if not key_text.endswith("_path") or key_text in {
                "source_path", "input_path"
            }:
                continue
            digest_key = key_text[:-5] + "_sha256"
            if digest_key in item:
                pairs.append((key_text, raw_path, item[digest_key]))
        for key, raw_path, digest in pairs:
            if raw_path is None or digest is None:
                continue
            if not isinstance(raw_path, str) or not raw_path:
                raise ValueError(f"{key} must be a non-empty path in {source}")
            if not isinstance(digest, str) or not _SHA256.fullmatch(digest):
                raise ValueError(f"invalid {key} SHA-256 in {source}")
            identity = (raw_path, digest.casefold())
            if identity in checked:
                continue
            checked.add(identity)
            artifact = _resolve_referenced_file(base_dir, raw_path, source)
            actual = _sha256_file(artifact)
            if actual.casefold() != digest.casefold():
                raise ValueError(
                    f"SHA-256 mismatch for declared artifact {raw_path!r} "
                    f"({key}) in {source}"
                )


def _verify_output_hashes(payload: Any, base_dir: Path, source: str) -> None:
    if not isinstance(payload, Mapping):
        return
    output_hashes = payload.get("output_sha256")
    if not isinstance(output_hashes, Mapping):
        return
    for raw_path, expected in output_hashes.items():
        if not isinstance(raw_path, str) or not isinstance(expected, str):
            raise ValueError(f"malformed output_sha256 entry in {source}")
        artifact = _resolve_referenced_file(base_dir, raw_path, source)
        if _sha256_file(artifact).casefold() != expected.casefold():
            raise ValueError(
                f"SHA-256 mismatch for output artifact {raw_path!r} in {source}"
            )


def _read_json_file(value: str | Path, role: str) -> dict[str, Any]:
    path = Path(value).expanduser().resolve(strict=True)
    if not path.is_file():
        raise FileNotFoundError(f"{role} JSON is not a regular file: {path}")
    try:
        raw = path.read_bytes()
        payload = json.loads(
            raw.decode("utf-8-sig"),
            parse_constant=_reject_json_constant,
        )
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"cannot read {role} JSON from {path}: {exc}") from exc
    if not isinstance(payload, dict):
        raise ValueError(f"{role} JSON must contain an object: {path}")
    _validate_finite(payload, str(path))
    _validate_declared_hashes(payload, str(path))
    _verify_declared_path_hashes(payload, path.parent, str(path))
    _verify_output_hashes(payload, path.parent, str(path))
    return {"path": path, "payload": payload, "sha256": _sha256_bytes(raw)}


def _read_scan_manifest(value: str | Path | Mapping[str, Any] | None):
    if value is None:
        return None
    if isinstance(value, Mapping):
        payload = dict(value)
        _validate_finite(payload, "scan_manifest")
        _validate_declared_hashes(payload, "scan_manifest")
        _verify_declared_path_hashes(payload, Path.cwd(), "scan_manifest")
        return {
            "path": None,
            "payload": payload,
            "sha256": _sha256_bytes(_canonical(payload).encode("utf-8")),
        }
    return _read_json_file(value, "scan_manifest")


def _collect_hash_values(payload: Any, *, include_path_hashes: bool = False) -> list[str]:
    values: list[str] = []
    for _, item in _walk_mappings(payload):
        source_hash = item.get("source_sha256")
        if isinstance(source_hash, str):
            values.append(source_hash)
        source_hashes = item.get("source_hashes")
        if isinstance(source_hashes, list):
            values.extend(value for value in source_hashes if isinstance(value, str))
        for key, hash_values in item.items():
            if not str(key).endswith("_hashes") or key == "source_hashes":
                continue
            if isinstance(hash_values, Mapping):
                values.extend(
                    value for value in hash_values.values() if isinstance(value, str)
                )
            elif isinstance(hash_values, list):
                values.extend(value for value in hash_values if isinstance(value, str))
        if include_path_hashes:
            if isinstance(item.get("path"), str) and isinstance(item.get("sha256"), str):
                values.append(item["sha256"])
            for key, raw_path in item.items():
                key_text = str(key)
                if not key_text.endswith("_path"):
                    continue
                digest = item.get(key_text[:-5] + "_sha256")
                if isinstance(raw_path, str) and isinstance(digest, str):
                    values.append(digest)
    return values


def _source_hashes(
    scan_manifest: dict[str, Any] | None,
    artifacts: Mapping[str, dict[str, Any] | None],
) -> list[str]:
    hashes: list[str] = []
    if scan_manifest is not None:
        hashes.extend(_collect_hash_values(scan_manifest["payload"], include_path_hashes=True))
    for role, artifact in artifacts.items():
        if artifact is None:
            continue
        payload = artifact["payload"]
        hashes.extend(_collect_hash_values(payload))
        if role == "phase_search":
            input_record = payload.get("input")
            if isinstance(input_record, Mapping):
                digest = input_record.get("sha256")
                if isinstance(digest, str):
                    hashes.append(digest)
    unique = sorted(set(hashes))
    if not unique:
        raise ValueError(
            "no original XRD scan SHA-256 is available; supply scan_manifest or "
            "a phase-search input record containing input.path and input.sha256"
        )
    return unique


def _source_identity(source_hashes: Sequence[str]) -> tuple[str, str]:
    if len(source_hashes) == 1:
        return source_hashes[0], "single_source"
    digest = _sha256_bytes(_canonical(sorted(source_hashes)).encode("utf-8"))
    return digest, "aggregate_source_hashes"


def _collect_provenance(artifacts: Mapping[str, dict[str, Any] | None]):
    ids_present = False
    artifact_ids: set[str] = set()
    run_ids: list[str] = []
    source_report_hashes: list[str] = []
    for artifact in artifacts.values():
        if artifact is None:
            continue
        report = artifact["payload"]
        source_report_hashes.append(artifact["sha256"])
        if "source_artifact_ids" in report:
            ids_present = True
            values = report.get("source_artifact_ids")
            if values is not None:
                if not isinstance(values, list) or any(
                    not isinstance(value, str) or not value.strip() for value in values
                ):
                    raise ValueError("source_artifact_ids must be null or an array of strings")
                artifact_ids.update(values)
        run_id = report.get("analysis_run_id")
        if isinstance(run_id, str) and run_id.strip():
            run_ids.append(run_id)
    return (
        sorted(artifact_ids) if ids_present else None,
        sorted(set(run_ids)),
        sorted(set(source_report_hashes)),
    )


def _collect_warnings_and_limitations(
    artifacts: Mapping[str, dict[str, Any] | None],
) -> tuple[list[str], list[str]]:
    warnings: list[str] = []
    limitations: list[str] = []
    for role, artifact in artifacts.items():
        if artifact is None:
            continue
        for location, item in _walk_mappings(artifact["payload"]):
            for key, target in (("warnings", warnings), ("limitations", limitations)):
                values = item.get(key)
                if values is None:
                    continue
                if not isinstance(values, list):
                    raise ValueError(f"{role} {location}.{key} must be an array or null")
                for value in values:
                    if not isinstance(value, str):
                        raise ValueError(
                            f"{role} {location}.{key} contains a non-string diagnostic"
                        )
                    target.append(f"{role}: {value}")
            if role == "diagnostics" and isinstance(item.get("severity"), str):
                severity = item["severity"].casefold()
                message = item.get("message")
                if severity in {"warning", "error"} and isinstance(message, str):
                    warnings.append(f"diagnostics: {message}")
    return warnings, limitations


def _collect_scan_manifest_warnings(scan_manifest: dict[str, Any] | None):
    warnings: list[str] = []
    limitations: list[str] = []
    if scan_manifest is None:
        return warnings, limitations
    for location, item in _walk_mappings(scan_manifest["payload"]):
        for key, target in (("warnings", warnings), ("limitations", limitations)):
            values = item.get(key)
            if values is None:
                continue
            if not isinstance(values, list):
                raise ValueError(f"scan_manifest {location}.{key} must be an array or null")
            for value in values:
                if not isinstance(value, str):
                    raise ValueError(
                        f"scan_manifest {location}.{key} contains a non-string diagnostic"
                    )
                target.append(f"scan_manifest: {value}")
    return warnings, limitations


def _analysis_parameters(artifacts: Mapping[str, dict[str, Any] | None]):
    parameters: dict[str, Any] = {}
    for role, artifact in artifacts.items():
        if artifact is None:
            continue
        report = artifact["payload"]
        value = next(
            (
                report[key]
                for key in ("analysis_parameters", "parameters", "configuration")
                if isinstance(report.get(key), Mapping)
            ),
            None,
        )
        if value is not None:
            parameters[role] = dict(value)
    return parameters or None


def _candidate_phase_claims(payload: Mapping[str, Any] | None) -> list[dict[str, Any]]:
    if payload is None:
        return []
    candidates = payload.get("candidates", [])
    if not isinstance(candidates, list):
        raise ValueError("phase-search candidates must be an array")
    claims: list[dict[str, Any]] = []
    for candidate in candidates:
        if not isinstance(candidate, Mapping):
            raise ValueError("phase-search candidate entries must be objects")
        candidate_id = candidate.get("candidate_id")
        rank = candidate.get("rank")
        groups = candidate.get("phase_groups", [])
        if not isinstance(groups, list):
            raise ValueError("candidate phase_groups must be an array")
        if not groups:
            claims.append({
                "candidate_id": candidate_id,
                "rank": rank,
                "status": candidate.get("status", "candidate"),
                "evidence_level": "candidate_screening_only",
                "candidate_record": dict(candidate),
            })
            continue
        for group in groups:
            if not isinstance(group, Mapping):
                raise ValueError("phase-search phase group entries must be objects")
            alternatives = group.get("alternatives", [])
            if not isinstance(alternatives, list):
                raise ValueError("phase-search alternatives must be an array")
            if not alternatives:
                alternatives = [None]
            for alternative in alternatives:
                if alternative is not None and not isinstance(alternative, Mapping):
                    raise ValueError("phase-search phase alternatives must be objects")
                record = dict(alternative) if isinstance(alternative, Mapping) else {}
                claims.append({
                    "phase_name": record.get("phase_name") or record.get("name"),
                    "candidate_id": candidate_id,
                    "rank": rank,
                    "phase_group": group.get("phase_group"),
                    "status": candidate.get("status", "candidate"),
                    "evidence_level": "candidate_screening_only",
                    "candidate_record": record or dict(candidate),
                })
    return claims


def _qpa_claims(payload: Mapping[str, Any] | None) -> list[dict[str, Any]]:
    if payload is None:
        return []
    phases = payload.get("phases", [])
    if not isinstance(phases, list):
        raise ValueError("QPA phases must be an array")
    quantitative = payload.get("status") == "completed" and payload.get("method") == "rietveld"
    level = (
        "rietveld_crystalline_phase_fraction"
        if quantitative
        else "qpa_reported_not_quantified"
    )
    return [
        {
            **dict(phase),
            "evidence_level": level,
            "scientific_qc": "not_assessed",
        }
        for phase in phases
        if isinstance(phase, Mapping)
    ]


def _cell_evidence(artifacts: Mapping[str, dict[str, Any] | None]) -> list[dict[str, Any]]:
    keys = {
        "cells_before",
        "cells_after",
        "unit_cell",
        "unit_cell_parameters",
        "lattice_parameters",
        "cell_parameters",
    }
    results: list[dict[str, Any]] = []
    for role, artifact in artifacts.items():
        if artifact is None:
            continue
        for location, item in _walk_mappings(artifact["payload"]):
            for key in keys:
                if key in item:
                    results.append({
                        "source_role": role,
                        "source_location": f"{location}.{key}",
                        "field": key,
                        "value": item[key],
                    })
    return results


def _peak_summary(
    scan_manifest: dict[str, Any] | None,
    phase_search: dict[str, Any] | None,
) -> tuple[int, bool, list[dict[str, Any]]]:
    possible_counts: list[int] = []
    if scan_manifest is not None:
        for _, item in _walk_mappings(scan_manifest["payload"]):
            for key in ("peak_count", "observed_peak_count"):
                value = item.get(key)
                if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
                    possible_counts.append(value)
    selected: list[dict[str, Any]] = []
    if phase_search is not None:
        candidates = phase_search.get("candidates", [])
        for candidate in candidates if isinstance(candidates, list) else []:
            if not isinstance(candidate, Mapping):
                continue
            evidence = candidate.get("supporting_evidence", {})
            if isinstance(evidence, Mapping):
                value = evidence.get("detected_observed_peak_count")
                if isinstance(value, int) and value >= 0:
                    possible_counts.append(value)
        best_id = phase_search.get("best_candidate_id")
        best = next(
            (
                item for item in candidates
                if isinstance(item, Mapping) and item.get("candidate_id") == best_id
            ),
            candidates[0] if candidates else None,
        )
        if isinstance(best, Mapping):
            risk = best.get("risk_evidence", {})
            unmatched = risk.get("unmatched_experimental_peaks", []) if isinstance(risk, Mapping) else []
            selected = [dict(item) for item in unmatched[:80] if isinstance(item, Mapping)]
    if possible_counts:
        return max(possible_counts), True, selected
    return 0, False, selected


def _has_valid_internal_standard(qpa: Mapping[str, Any] | None) -> bool:
    if qpa is None or not isinstance(qpa.get("internal_standard"), Mapping):
        return False
    standard = qpa["internal_standard"]
    amorphous = qpa.get("amorphous_weight_fraction")
    return (
        isinstance(standard.get("phase_name"), str)
        and bool(standard["phase_name"].strip())
        and qpa.get("amorphous_content_assessed") is True
        and isinstance(amorphous, (int, float))
        and not isinstance(amorphous, bool)
        and math.isfinite(float(amorphous))
    )


def _compact_report(artifact: dict[str, Any] | None) -> dict[str, Any] | None:
    if artifact is None:
        return None
    payload = artifact["payload"]
    return {
        "report_sha256": artifact["sha256"],
        "operation_id": payload.get("operation_id"),
        "operation": payload.get("operation"),
        "status": payload.get("status"),
        "scientific_qc": "not_assessed",
        "summary": dict(payload),
    }


def _build_xrd_summary(
    sample_id: str,
    scan_manifest: dict[str, Any] | None,
    artifacts: Mapping[str, dict[str, Any] | None],
    source_hashes: list[str],
    source_sha256: str,
    source_sha256_scope: str,
    warnings: list[str],
    limitations: list[str],
):
    phase_search = artifacts["phase_search"]["payload"] if artifacts["phase_search"] else None
    refinement = artifacts["refinement"]["payload"] if artifacts["refinement"] else None
    qpa = artifacts["qpa"]["payload"] if artifacts["qpa"] else None
    diagnostics = artifacts["diagnostics"]["payload"] if artifacts["diagnostics"] else None
    figure_manifest = (
        artifacts["figure_manifest"]["payload"] if artifacts["figure_manifest"] else None
    )

    phase_claims = _candidate_phase_claims(phase_search)
    qpa_phase_claims = _qpa_claims(qpa)
    if not _has_valid_internal_standard(qpa):
        if _NO_AMORPHOUS not in limitations:
            limitations.append(_NO_AMORPHOUS)

    peak_count, peak_count_reported, selected_peaks = _peak_summary(
        scan_manifest, phase_search
    )
    scan_payload = scan_manifest["payload"] if scan_manifest else {}
    dataset_id = scan_payload.get("dataset_id") if isinstance(scan_payload, Mapping) else None
    source_artifact_ids, run_ids, source_report_hashes = _collect_provenance(artifacts)
    summary = {
        "sample_id": sample_id,
        "dataset_id": dataset_id,
        "source_sha256": source_sha256,
        "source_sha256_scope": source_sha256_scope,
        "source_hashes": sorted(set(source_hashes)),
        "source_report_sha256s": source_report_hashes,
        "analysis_run_ids": run_ids,
        "source_artifact_ids": source_artifact_ids,
        "phase_claims": phase_claims,
        "qpa_phase_claims": qpa_phase_claims,
        "cell_evidence": _cell_evidence(artifacts),
        "peak_count": peak_count,
        "peak_count_reported": peak_count_reported,
        "selected_peaks": selected_peaks,
        "phase_search": _compact_report(artifacts["phase_search"]),
        "refinement": _compact_report(artifacts["refinement"]),
        "qpa": _compact_report(artifacts["qpa"]),
        "diagnostics": _compact_report(artifacts["diagnostics"]),
        "figure_manifest": _compact_report(artifacts["figure_manifest"]),
        "analysis_parameters": _analysis_parameters(artifacts),
        "warnings": list(warnings),
        "limitations": list(limitations),
        "scientific_qc": "not_assessed",
    }
    return summary


def _normalise_link_spec(
    cross_modal_links: Any,
    sample_id: str,
):
    base_dir = Path.cwd()
    manifest_path: Path | None = None
    if isinstance(cross_modal_links, (str, Path)):
        loaded = _read_json_file(cross_modal_links, "cross_modal_links manifest")
        manifest_path = loaded["path"]
        base_dir = manifest_path.parent
        spec = loaded["payload"]
        manifest_sha256 = loaded["sha256"]
    elif isinstance(cross_modal_links, Mapping):
        spec = dict(cross_modal_links)
        manifest_sha256 = _sha256_bytes(_canonical(spec).encode("utf-8"))
    elif isinstance(cross_modal_links, Sequence) and not isinstance(
        cross_modal_links, (str, bytes)
    ):
        spec = {"records": list(cross_modal_links)}
        manifest_sha256 = _sha256_bytes(_canonical(spec).encode("utf-8"))
    else:
        raise ValueError("cross_modal_links must be a manifest path, object, or array")

    records = spec.get("records")
    if not isinstance(records, list) or not records:
        raise ValueError("cross_modal_links must contain a non-empty records array")
    declared_sample = spec.get("sample_id")
    if declared_sample is not None and declared_sample != sample_id:
        raise ValueError("cross_modal_links sample_id must match the function sample_id")
    xrd_condition = spec.get("xrd_condition_id", spec.get("condition_id"))
    if not isinstance(xrd_condition, str) or not xrd_condition.strip():
        raise ValueError(
            "cross_modal_links must explicitly declare the XRD scan xrd_condition_id"
        )
    xrd_replicate = spec.get("xrd_replicate_id")
    if xrd_replicate is not None and (
        not isinstance(xrd_replicate, str) or not xrd_replicate.strip()
    ):
        raise ValueError(
            "xrd_replicate_id must be null or a non-empty string"
        )
    xrd_replicate = xrd_replicate.strip() if isinstance(xrd_replicate, str) else None
    study_id = spec.get("study_id", "xrd-evidence-linkset")
    if not isinstance(study_id, str) or not study_id.strip():
        raise ValueError("cross_modal_links study_id must be a non-empty string")
    normalised: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for index, item in enumerate(records):
        if not isinstance(item, Mapping):
            raise ValueError(f"cross-modal record {index} must be an object")
        modality = item.get("modality")
        if modality not in {"xanes", "eis", "dft"}:
            raise ValueError(
                f"cross-modal record {index} modality must be xanes, eis, or dft"
            )
        record_sample = item.get("sample_id", sample_id)
        if record_sample != sample_id:
            raise ValueError(
                f"cross-modal record {index} sample_id does not match {sample_id!r}"
            )
        condition = item.get("condition_id", xrd_condition)
        if not isinstance(condition, str) or not condition.strip():
            raise ValueError(
                f"cross-modal record {index} needs an explicit condition_id"
            )
        if condition.strip() != xrd_condition.strip():
            raise ValueError(
                f"cross-modal record {index} condition_id does not match the XRD scan condition"
            )
        replicate = item.get("replicate_id")
        if replicate is not None and (
            not isinstance(replicate, str) or not replicate.strip()
        ):
            raise ValueError(
                f"cross-modal record {index} replicate_id must be null or a non-empty string"
            )
        replicate = replicate.strip() if isinstance(replicate, str) else None
        if xrd_replicate is not None and replicate is not None and replicate != xrd_replicate:
            raise ValueError(
                f"cross-modal record {index} replicate_id does not match the XRD scan replicate"
            )
        replicate_aligned = xrd_replicate is not None and replicate is not None
        linked_replicate = xrd_replicate if replicate_aligned else None
        record_id = item.get("record_id", f"{modality}-{index + 1:03d}")
        if not isinstance(record_id, str) or not record_id.strip() or record_id in seen_ids:
            raise ValueError("cross-modal record_id values must be unique non-empty strings")
        seen_ids.add(record_id)
        report_value = (
            item.get("report_json")
            or item.get("report_path")
            or item.get("json_path")
        )
        if not isinstance(report_value, (str, Path)):
            raise ValueError(
                f"cross-modal record {record_id} requires report_json/report_path"
            )
        report_path = Path(report_value).expanduser()
        if not report_path.is_absolute():
            report_path = base_dir / report_path
        report = _read_json_file(report_path, f"{modality} report")
        normalised.append({
            "record_id": record_id,
            "modality": modality,
            "sample_id": sample_id,
            "condition_id": xrd_condition.strip(),
            "replicate_id": replicate,
            "linked_replicate_id": linked_replicate,
            "replicate_alignment_asserted": replicate_aligned,
            "report_path": str(report_path.resolve()),
            "report": report,
        })
    return (
        study_id,
        manifest_sha256,
        str(manifest_path) if manifest_path else None,
        normalised,
        xrd_condition.strip(),
        xrd_replicate,
    )


def _external_modality_summary(link: Mapping[str, Any]) -> dict[str, Any]:
    modality = link["modality"]
    artifact = link["report"]
    payload = artifact["payload"]
    if modality in {"xanes", "eis"}:
        source_digest = payload.get("source_sha256")
        if not isinstance(source_digest, str) or not _SHA256.fullmatch(source_digest):
            raise ValueError(
                f"{modality.upper()} cross-modal report requires a valid source_sha256"
            )
    common = {
        "analysis_run_id": payload.get("analysis_run_id"),
        "operation_id": payload.get("operation_id"),
        "report_sha256": artifact["sha256"],
        "source_sha256": payload.get("source_sha256"),
        "source_hashes": sorted(set(_collect_hash_values(payload))),
        "warnings": payload.get("warnings", []),
        "limitations": payload.get("limitations", []),
    }
    if modality == "xanes":
        if payload.get("operation_id") != "xas.xanes_normalization":
            raise ValueError("XANES cross-modal link requires xas.xanes_normalization")
        for key in ("edge_energy_eV", "edge_step"):
            if key not in payload:
                raise ValueError(f"XANES report is missing {key}")
        selected = {
            key: payload[key]
            for key in (
                "edge_energy_eV",
                "edge_energy_method",
                "edge_step",
                "pre_edge_range_eV",
                "post_edge_range_eV",
                "point_count",
            )
            if key in payload
        }
    elif modality == "eis":
        if payload.get("operation_id") not in {
            "eis.screening_metrics",
            "eis.equivalent_circuit_fit",
        }:
            raise ValueError("EIS link requires a supported EIS report operation")
        selected = {
            key: payload[key]
            for key in (
                "point_count",
                "frequency_min_hz",
                "frequency_max_hz",
                "high_frequency_point",
                "low_frequency_point",
                "most_negative_imaginary_point",
                "circuit",
                "fitted_parameters",
                "rmse_complex_ohm",
                "phase_degree_range",
            )
            if key in payload
        }
    else:
        if not isinstance(payload.get("input_hashes"), Mapping) or not isinstance(
            payload.get("output_hashes"), Mapping
        ):
            raise ValueError("DFT link requires input_hashes and output_hashes mappings")
        if not payload["input_hashes"] and not payload["output_hashes"]:
            raise ValueError("DFT link requires at least one input/output SHA-256")
        provenance = payload.get("dft_provenance", {})
        if not isinstance(provenance, Mapping):
            raise ValueError("DFT dft_provenance must be an object")
        selected = {
            "status": payload.get("status"),
            "software": payload.get("software", {}),
            "parameters": payload.get("parameters", {}),
            "units": payload.get("units", provenance.get("units", {})),
            "qc_status": "not_assessed",
            "input_artifact_ids": payload.get("input_artifact_ids", []),
            "output_artifact_ids": payload.get("output_artifact_ids", []),
            "input_hashes": dict(payload["input_hashes"]),
            "output_hashes": dict(payload["output_hashes"]),
        }
        for key in (
            "structure_artifact_id",
            "structure_sha256",
            "cell",
            "cell_parameters",
            "lattice",
            "lattice_parameters",
            "energy",
            "energy_eV",
            "total_energy_eV",
            "formation_energy",
            "formation_energy_eV",
        ):
            if key in payload:
                selected[key] = payload[key]
            elif key in provenance:
                selected[key] = provenance[key]
    return {**common, "summary": selected, "scientific_qc": "not_assessed"}


def _build_cross_modal_evidence(
    sample_id: str,
    xrd_summary: Mapping[str, Any],
    xrd_summary_sha256: str,
    cross_modal_links: Any,
):
    (
        study_id,
        manifest_sha256,
        manifest_path,
        links,
        xrd_condition_id,
        xrd_replicate_id,
    ) = _normalise_link_spec(cross_modal_links, sample_id)
    grouped: dict[tuple[str, str, str | None], list[dict[str, Any]]] = {}
    source_report_hashes = [xrd_summary_sha256]
    modality_counts: dict[str, int] = {"xrd": 0}
    warnings = list(xrd_summary["warnings"])
    limitations = list(xrd_summary["limitations"])
    for link in links:
        key = (link["sample_id"], link["condition_id"], link["linked_replicate_id"])
        summary = _external_modality_summary(link)
        grouped.setdefault(key, []).append({
            "record_id": link["record_id"],
            "modality": link["modality"],
            "report_path": link["report_path"],
            "sample_id": link["sample_id"],
            "condition_id": link["condition_id"],
            "replicate_id": link["replicate_id"],
            "replicate_alignment_asserted": link["replicate_alignment_asserted"],
            "analysis_run_id": summary.get("analysis_run_id"),
            "operation_id": summary.get("operation_id"),
            "source_sha256": summary.get("source_sha256"),
            "report_sha256": summary["report_sha256"],
            "summary": summary,
        })
        source_report_hashes.append(link["report"]["sha256"])
        modality_counts[link["modality"]] = modality_counts.get(link["modality"], 0) + 1
        for warning in summary.get("warnings") or []:
            if isinstance(warning, str):
                warnings.append(f"{link['modality']}: {warning}")
        for limitation in summary.get("limitations") or []:
            if isinstance(limitation, str):
                limitations.append(f"{link['modality']}: {limitation}")

    groups: list[dict[str, Any]] = []
    for index, (key, external_records) in enumerate(sorted(
        grouped.items(), key=lambda entry: (entry[0][0], entry[0][1], entry[0][2] or "")
    )):
        xrd_record = {
            "record_id": f"xrd-{index + 1:03d}",
            "modality": "xrd",
            "analysis_run_id": (
                xrd_summary["analysis_run_ids"][0]
                if xrd_summary["analysis_run_ids"] else None
            ),
            "operation_id": "xrd.evidence_export",
            "sample_id": sample_id,
            "condition_id": key[1],
            "replicate_id": key[2],
            "source_sha256": xrd_summary["source_sha256"],
            "report_sha256": xrd_summary_sha256,
            "summary": {
                "sample_id": sample_id,
                "phase_claims": xrd_summary["phase_claims"],
                "qpa_phase_claims": xrd_summary["qpa_phase_claims"],
                "cell_evidence": xrd_summary["cell_evidence"],
                "scientific_qc": "not_assessed",
                "limitations": xrd_summary["limitations"],
            },
        }
        records = [xrd_record, *external_records]
        modalities = sorted({record["modality"] for record in records})
        groups.append({
            "sample_id": key[0],
            "condition_id": key[1],
            "replicate_id": key[2],
            "replicate_alignment_asserted": key[2] is not None,
            "replicate_note": (
                "Replicate identity was explicitly supplied and matched."
                if key[2] is not None
                else "Replicate identity was not supplied; association is at sample/condition level only."
            ),
            "modalities_present": modalities,
            "cross_modal_match": len(modalities) >= 2,
            "records": records,
        })
        modality_counts["xrd"] += 1
    matched_count = sum(1 for item in groups if item["cross_modal_match"])
    identity = {
        "schema_version": "1.0.0",
        "study_id": study_id,
        "manifest_sha256": manifest_sha256,
        "sample_id": sample_id,
        "groups": [
            [item["sample_id"], item["condition_id"], item["replicate_id"]]
            for item in groups
        ],
        "source_report_sha256s": sorted(set(source_report_hashes)),
    }
    cross_modal_id = "XMOD-" + _sha256_bytes(_canonical(identity).encode("utf-8"))[:16]
    result = {
        "schema_version": "1.0.0",
        "cross_modal_evidence_id": cross_modal_id,
        "operation_id": "evidence.cross_modal_link",
        "study_id": study_id,
        "manifest_sha256": manifest_sha256,
        "xrd_condition_id": xrd_condition_id,
        "xrd_replicate_id": xrd_replicate_id,
        "record_count": sum(len(item["records"]) for item in groups),
        "group_count": len(groups),
        "matched_group_count": matched_count,
        "unmatched_group_count": len(groups) - matched_count,
        "modality_counts": modality_counts,
        "groups": groups,
        "source_report_sha256s": sorted(set(source_report_hashes)),
        "link_policy": [
            "Records are associated only through explicitly supplied sample_id, condition_id and replicate_id fields.",
            "The XRD sample_id is the function argument; every external record must explicitly match it.",
            "A missing replicate_id means replicate alignment is not asserted.",
            "A cross-modal match is an evidence association, not proof of causality, physical coupling or independent replication.",
            "XRD phase-search-only assignments remain candidate_screening_only and are not confirmed by linking.",
            "DFT lattice and energy fields are included only when present in the source DFT Analysis Run; no lattice matching is inferred.",
        ],
        "interpretation_prompt_guidance": [
            "Compare linked modalities within the explicit sample/condition group first.",
            "Compare XRD cell evidence only with explicitly reported DFT lattice fields and retain their uncertainty and conventions.",
            "Do not equate a DFT total energy with formation energy unless the source report explicitly labels it as formation_energy.",
            "Distinguish XANES edge evidence, EIS response, XRD phase/QPA evidence and DFT structure/energy evidence.",
            "Do not pool unmatched replicate IDs or infer causality from co-occurrence.",
        ],
        "phase_cell_qpa_evidence": {
            "phase_claims": xrd_summary["phase_claims"],
            "qpa_phase_claims": xrd_summary["qpa_phase_claims"],
            "cell_evidence": xrd_summary["cell_evidence"],
        },
        "warnings": warnings,
        "limitations": limitations,
        "scientific_qc": "not_assessed",
        "status": "completed",
    }
    if manifest_path is not None:
        result["manifest_path"] = manifest_path
    return result


def _build_evidence_package(
    sample_id: str,
    xrd_summary: Mapping[str, Any],
    cross_modal_report: Mapping[str, Any] | None,
    cross_modal_summary_sha256: str | None,
    input_report_hashes: Sequence[str],
):
    xrd_report_base = {
        "analysis_run_id": (xrd_summary["analysis_run_ids"][0] if xrd_summary["analysis_run_ids"] else None),
        "operation_id": "xrd.evidence_export",
        "source_sha256": xrd_summary["source_sha256"],
        "summary_sha256": "",
        "peak_count": xrd_summary["peak_count"],
        "omitted_peak_count": 0,
        "selected_peaks": xrd_summary["selected_peaks"],
        "source_artifact_ids": xrd_summary["source_artifact_ids"],
        "dataset_id": xrd_summary["dataset_id"],
        "source_hashes": xrd_summary["source_hashes"],
        "analysis_parameters": xrd_summary["analysis_parameters"],
        "warnings": xrd_summary["warnings"],
        "limitations": xrd_summary["limitations"],
        "sample_id": sample_id,
        "source_sha256_scope": xrd_summary["source_sha256_scope"],
        "peak_count_reported": xrd_summary["peak_count_reported"],
        "phase_claims": xrd_summary["phase_claims"],
        "qpa_phase_claims": xrd_summary["qpa_phase_claims"],
        "cell_evidence": xrd_summary["cell_evidence"],
        "phase_search": xrd_summary["phase_search"],
        "refinement": xrd_summary["refinement"],
        "qpa": xrd_summary["qpa"],
        "diagnostics": xrd_summary["diagnostics"],
        "figure_manifest": xrd_summary["figure_manifest"],
        "scientific_qc": "not_assessed",
    }
    xrd_report_base["summary_sha256"] = _sha256_bytes(
        _canonical(xrd_report_base).encode("utf-8")
    )
    cross_modal_reports: list[dict[str, Any]] = []
    if cross_modal_report is not None and cross_modal_summary_sha256 is not None:
        cross_modal_reports.append({
            "cross_modal_evidence_id": cross_modal_report["cross_modal_evidence_id"],
            "operation_id": cross_modal_report["operation_id"],
            "study_id": cross_modal_report["study_id"],
            "manifest_sha256": cross_modal_report["manifest_sha256"],
            "summary_sha256": cross_modal_summary_sha256,
            "record_count": cross_modal_report["record_count"],
            "group_count": cross_modal_report["group_count"],
            "matched_group_count": cross_modal_report["matched_group_count"],
            "unmatched_group_count": cross_modal_report["unmatched_group_count"],
            "omitted_group_count": 0,
            "groups": cross_modal_report["groups"],
            "modality_counts": cross_modal_report["modality_counts"],
            "link_policy": cross_modal_report["link_policy"],
            "source_artifact_ids": None,
            "dataset_id": None,
            "analysis_run_id": None,
            "source_hashes": sorted(set(
                [cross_modal_report["manifest_sha256"]]
                + list(cross_modal_report["source_report_sha256s"])
            )),
            "analysis_parameters": None,
            "warnings": cross_modal_report["warnings"],
            "limitations": cross_modal_report["limitations"],
            "source_sha256": None,
            "scientific_qc": "not_assessed",
        })
    identity = {
        "contract_id": "scientific-evidence-export",
        "contract_version": "1.1.0",
        "source_system": "Data_analysis",
        "sample_id": sample_id,
        "xrd_summary_sha256": xrd_report_base["summary_sha256"],
        "input_report_hashes": sorted(set(input_report_hashes)),
        "cross_modal_summary_sha256": cross_modal_summary_sha256,
    }
    package_id = "EV-" + _sha256_bytes(_canonical(identity).encode("utf-8"))[:16]
    return {
        "schema_version": "1.1.0",
        "contract_id": "scientific-evidence-export",
        "contract_version": "1.1.0",
        "source_system": "Data_analysis",
        "evidence_package_id": package_id,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "question": f"XRD evidence package for explicitly supplied sample_id {sample_id}",
        "dataset_count": 0,
        "datasets": [],
        "battery_report_count": 0,
        "battery_reports": [],
        "statistics_report_count": 0,
        "statistics_reports": [],
        "interpretation_rules": [
            "scientific_qc is always not_assessed; structural export and numerical convergence are not scientific validation.",
            "Any phase claim supplied only by phase_search has evidence_level candidate_screening_only.",
            "Do not convert candidate-screening evidence into a confirmed phase assignment.",
            "Without a valid internal standard, report crystalline phases only; amorphous content not assessed.",
            "A linked XANES/EIS/DFT record is an explicit sample/condition association, not evidence of causality or physical coupling.",
            "Only source-reported DFT fields are retained; total energy is not relabelled as formation energy.",
        ],
        "omission_policy": (
            "Raw scan arrays, full calculated profiles, CIF bodies, refinement project files and "
            "figure pixels are not embedded. All upstream warnings and limitations are retained; "
            "source files remain read-only and are referenced by SHA-256."
        ),
        "xrd_report_count": 1,
        "xrd_reports": [xrd_report_base],
        "xanes_report_count": 0,
        "xanes_reports": [],
        "eis_report_count": 0,
        "eis_reports": [],
        "cross_modal_report_count": len(cross_modal_reports),
        "cross_modal_reports": cross_modal_reports,
        "dft_report_count": 0,
        "dft_reports": [],
        "md_analysis_run_count": 0,
        "md_analysis_runs": [],
        "sample_id": sample_id,
        "scientific_qc": "not_assessed",
        "warnings": xrd_summary["warnings"],
        "limitations": xrd_summary["limitations"],
        "cross_modal_xrd_evidence_file": (
            "cross_modal_xrd_evidence.json" if cross_modal_report is not None else None
        ),
    }


def _write_json_new(path: Path, payload: Mapping[str, Any]) -> None:
    """Create a new JSON output exclusively; never truncate an existing file."""
    serialized = json.dumps(
        payload,
        ensure_ascii=False,
        indent=2,
        allow_nan=False,
    ) + "\n"
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(serialized)
    except Exception:
        try:
            path.unlink()
        except OSError:
            pass
        raise


def build_xrd_evidence_package(
    output_dir: str | Path,
    *,
    sample_id: str,
    scan_manifest: str | Path | Mapping[str, Any] | None = None,
    phase_search_json: str | Path | None = None,
    refinement_report_json: str | Path | None = None,
    qpa_report_json: str | Path | None = None,
    diagnostics_json: str | Path | None = None,
    figure_manifest_json: str | Path | None = None,
    cross_modal_links: Any = None,
) -> dict[str, Any]:
    """Export validated XRD reports and optional explicit XANES/EIS/DFT links.

    Input JSON files are opened read-only. Every input is SHA-256 hashed; declared
    path/hash pairs and producer output hashes are verified before any output is
    created. Existing output files are never overwritten.
    """
    if not isinstance(sample_id, str) or not sample_id.strip():
        raise ValueError("sample_id must be an explicit non-empty string")
    sample_id = sample_id.strip()
    target = Path(output_dir).expanduser().resolve()
    if any(part.casefold() in {"raw", "original_received"} for part in target.parts):
        raise ValueError("Evidence Package outputs must be outside raw/original_received")

    manifest = _read_scan_manifest(scan_manifest)
    if manifest is not None:
        manifest_sample = manifest["payload"].get("sample_id")
        if manifest_sample is not None and manifest_sample != sample_id:
            raise ValueError("scan_manifest sample_id must match the function sample_id")
    supplied = {
        "phase_search": phase_search_json,
        "refinement": refinement_report_json,
        "qpa": qpa_report_json,
        "diagnostics": diagnostics_json,
        "figure_manifest": figure_manifest_json,
    }
    artifacts: dict[str, dict[str, Any] | None] = {
        role: _read_json_file(value, role) if value is not None else None
        for role, value in supplied.items()
    }
    if manifest is None and not any(artifacts.values()):
        raise ValueError("provide at least one XRD manifest or report JSON")

    package_path = target / "xrd_evidence_package.json"
    cross_modal_path = target / "cross_modal_xrd_evidence.json"
    if package_path.exists():
        raise FileExistsError(f"refusing to overwrite existing Evidence Package: {package_path}")
    if cross_modal_links is not None and cross_modal_path.exists():
        raise FileExistsError(
            f"refusing to overwrite existing cross-modal evidence: {cross_modal_path}"
        )

    source_hashes = _source_hashes(manifest, artifacts)
    source_sha256, source_sha256_scope = _source_identity(source_hashes)
    warnings, limitations = _collect_warnings_and_limitations(artifacts)
    manifest_warnings, manifest_limitations = _collect_scan_manifest_warnings(manifest)
    warnings.extend(manifest_warnings)
    limitations.extend(manifest_limitations)
    if not _has_valid_internal_standard(
        artifacts["qpa"]["payload"] if artifacts["qpa"] else None
    ):
        if _NO_AMORPHOUS not in limitations:
            limitations.append(_NO_AMORPHOUS)

    xrd_summary = _build_xrd_summary(
        sample_id,
        manifest,
        artifacts,
        source_hashes,
        source_sha256,
        source_sha256_scope,
        warnings,
        limitations,
    )
    input_report_hashes = [
        artifact["sha256"] for artifact in artifacts.values() if artifact is not None
    ]
    cross_modal_report = None
    cross_modal_sha256 = None
    cross_modal_serialized = None
    if cross_modal_links is not None:
        cross_modal_report = _build_cross_modal_evidence(
            sample_id,
            xrd_summary,
            _sha256_bytes(_canonical(xrd_summary).encode("utf-8")),
            cross_modal_links,
        )
        cross_modal_serialized = json.dumps(
            cross_modal_report,
            ensure_ascii=False,
            indent=2,
            allow_nan=False,
        ) + "\n"
        cross_modal_sha256 = _sha256_bytes(cross_modal_serialized.encode("utf-8"))
        input_report_hashes.extend(cross_modal_report["source_report_sha256s"])

    package = _build_evidence_package(
        sample_id,
        xrd_summary,
        cross_modal_report,
        cross_modal_sha256,
        input_report_hashes,
    )
    _validate_finite(package, "Evidence Package")
    target.mkdir(parents=True, exist_ok=True)
    # Recheck immediately before exclusive creation; O_EXCL remains the final
    # no-overwrite guard in the event another process races this exporter.
    if package_path.exists():
        raise FileExistsError(f"refusing to overwrite existing Evidence Package: {package_path}")
    if cross_modal_links is not None and cross_modal_path.exists():
        raise FileExistsError(
            f"refusing to overwrite existing cross-modal evidence: {cross_modal_path}"
        )
    if cross_modal_report is not None and cross_modal_serialized is not None:
        descriptor = os.open(
            cross_modal_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644
        )
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as stream:
                stream.write(cross_modal_serialized)
        except Exception:
            try:
                cross_modal_path.unlink()
            except OSError:
                pass
            raise
    try:
        _write_json_new(package_path, package)
    except Exception:
        if cross_modal_report is not None:
            try:
                cross_modal_path.unlink()
            except OSError:
                pass
        raise
    return package
